"""Portable reading choices and room links, without local service authority."""
from copy import deepcopy
import hashlib

from .sync_canonical import encode, parse, normalize_revision
from .sync_assessment import _shape, _id, _s, _i, _nullable, _enum, _array
from .sync_storage import SyncStorageError

KINDS=frozenset({'reading_state','learning_room_link'})
PARTITION='learning'


def fail(reason='payload'):
    raise SyncStorageError('sync_reading_'+reason)


def state_id(kind,scope):
    return encode([kind,scope]).decode()


def scope(value):
    _shape(dict(mode=_enum('unspecified','reference','only'),version_ids=_array(_id),
        conflict_policy=_enum('ask','balanced','materials'),image_version_ids=_array(_id),
        knowledge_base=_nullable(_shape(dict(kind=_enum('obsidian_local'))))),
        optional=('conflict_policy','image_version_ids','knowledge_base'))(value)
    if len(set(value['version_ids']))!=len(value['version_ids']) or not set(value.get('image_version_ids',[]))<=set(value['version_ids']):fail('scope')


def paths(value):
    if type(value) is not dict:fail('paths')
    for key,item in value.items():_id(key);_id(item)


STATE=_shape(dict(revision=_i,leaf_id=_nullable(_id),paths=paths,source_scope=scope,
    search_override=_nullable(_shape(dict(mode=_enum('off','external','native')))),updated_at=_s))


def validate(kind,body):
    if kind=='reading_state':
        _shape(dict(id=_id,owner_id=_id,scope_kind=_enum('conversation','discussion'),scope_id=_id,state=_nullable(STATE)))(body)
        if body['id']!=state_id(body['scope_kind'],body['scope_id']):fail('identity')
    elif kind=='learning_room_link':
        _shape(dict(id=_id,owner_id=_id,session_id=_id,conversation_id=_id,selected_at=_s))(body)
        if body['id']!=body['conversation_id']:fail('identity')
    else:fail('kind')


def snapshot(c,kind,object_id,workspace_owner):
    mapping=c.execute('SELECT local_owner FROM sync_owner_map WHERE workspace_owner=?',(workspace_owner,)).fetchone()
    if mapping is None:fail('owner')
    owner=mapping[0];body=dict(id=object_id,owner_id=workspace_owner)
    if kind=='reading_state':
        scope_kind,scope_id=parse(object_id.encode())
        body.update(scope_kind=scope_kind,scope_id=scope_id,state=None)
        row=c.execute('SELECT * FROM learning_conversation_current_state WHERE owner_id=? AND kind=? AND scope_id=?',(owner,scope_kind,scope_id)).fetchone()
        if row:
            source=parse(row['source_scope_json'].encode())
            if source.get('knowledge_base') is not None:
                source['knowledge_base']={'kind':source['knowledge_base']['kind']}
            search=parse(row['search_override_json'].encode()) if row['search_override_json'] else None
            body['state']=dict(revision=row['revision'],leaf_id=row['leaf_id'],paths=parse(row['paths_json'].encode()),
                source_scope=source,search_override={'mode':search['mode']} if search else None,updated_at=row['updated_at'])
    else:
        row=c.execute('SELECT * FROM learning_room_conversation WHERE owner_id=? AND conversation_id=?',(owner,object_id)).fetchone()
        if row is None:return None
        body.update({key:row[key] for key in ('session_id','conversation_id','selected_at')})
    validate(kind,body)
    return body


def validate_payload(revision,body):
    if body.get('native_history') is True:
        from .sync_native_redaction import validate_payload as validate_view
        return validate_view(revision, body)
    revision=normalize_revision(revision)
    if revision['schema_version']==5:
        if revision['kind']!='reading_state':fail('kind')
        from .sync_baseline_conversation import validate_payload as validate_native
        validate_native(revision,body)
        return
    if revision['kind']=='reading_state' and revision['schema_version']==3:
        from .sync_reading_redaction import validate_payload as validate_safe
        validate_safe(revision,body)
        return
    if revision['schema_version']!=1 or revision['operation'] not in {'put','resolve'}:fail('revision')
    validate(revision['kind'],body)
    raw=encode(body)
    if revision['object_id']!=body['id'] or revision['payload']!=dict(sha256=hashlib.sha256(raw).hexdigest(),byte_length=len(raw),codec='json'):fail('digest')


def required_blobs(revision,body):
    if body.get('native_history') is True:
        from .sync_native_redaction import required_blobs as view_blobs
        return view_blobs(revision, body)
    validate_payload(revision,body)
    if revision['schema_version']==5:
        from .sync_baseline_conversation import required_blobs as native_blobs
        return native_blobs(revision,body)
    return []


def payload_schema(body):
    if type(body) is dict and body.get('reading_schema')==5:
        from .sync_baseline_conversation import validate_body
        validate_body(body)
        return 5
    if type(body) is dict and body.get('reading_schema')==3:
        from .sync_reading_redaction import validate_body
        validate_body(body)
        return 3
    return 1


def represented_objects(kind,body):
    if body.get('native_history') is True:
        from .sync_native_redaction import represented_objects as view_objects
        return view_objects(body)
    if type(body) is dict and body.get('reading_schema')==5:
        if kind!='reading_state':fail('kind')
        from .sync_baseline_conversation import represented_objects as native_objects
        return native_objects(body)
    if kind=='reading_state' and type(body) is dict and body.get('reading_schema')==3:
        from .sync_reading_redaction import represented_objects as represented_safe
        return represented_safe(body)
    validate(kind,body)
    return {(kind,body['id'])}


def dependencies(kind,body):
    if body.get('native_history') is True:
        from .sync_native_redaction import dependencies as view_dependencies
        return view_dependencies(body)
    if type(body) is dict and body.get('reading_schema')==5:
        if kind!='reading_state':fail('kind')
        from .sync_baseline_conversation import dependencies as native_dependencies
        return native_dependencies(body)
    if kind=='reading_state' and type(body) is dict and body.get('reading_schema')==3:
        from .sync_reading_redaction import dependencies as safe_dependencies
        return safe_dependencies(body)
    validate(kind,body)
    if kind=='learning_room_link':
        return [('learning_session',body['session_id'],'organization'),('conversation',body['conversation_id'],'organization')]
    result={('conversation' if body['scope_kind']=='conversation' else 'learning_question_discussion',body['scope_id'],'organization')}
    state=body['state']
    if state:
        node='message' if body['scope_kind']=='conversation' else 'learning_discussion_turn'
        ids=set(state['paths'].values())|{key for key in state['paths'] if not key.startswith('group:')}
        if state['leaf_id']:ids.add(state['leaf_id'])
        result.update((node,value,'content') for value in ids)
        result.update(('material_version',value,'content') for value in state['source_scope']['version_ids'])
    return sorted(result)


def project(c,revision,body,local_owner,read_blob):
    validate_payload(revision,body)
    if revision['schema_version']==5:fail('fence_authority_required')
    if revision['schema_version']==3:fail('proof_required')
    if not c.in_transaction:fail('transaction')
    mapping=c.execute('SELECT workspace_owner FROM sync_owner_map WHERE local_owner=?',(local_owner,)).fetchone()
    if mapping is None or mapping[0]!=body['owner_id']:fail('owner')
    if revision['kind']=='learning_room_link':
        row=c.execute('SELECT owner_id FROM learning_session WHERE id=?',(body['session_id'],)).fetchone()
        if row is None or row[0]!=local_owner:fail('session_owner')
        old=c.execute('SELECT session_id FROM learning_room_conversation WHERE owner_id=? AND conversation_id=?',(local_owner,body['conversation_id'])).fetchone()
        if old and old[0]!=body['session_id']:fail('session_changed')
        c.execute('INSERT INTO learning_room_conversation VALUES (?,?,?,?) ON CONFLICT(owner_id,conversation_id) DO UPDATE SET selected_at=excluded.selected_at',
            (local_owner,body['session_id'],body['conversation_id'],body['selected_at']))
        return
    key=(local_owner,body['scope_kind'],body['scope_id'])
    old=c.execute('SELECT * FROM learning_conversation_current_state WHERE owner_id=? AND kind=? AND scope_id=?',key).fetchone()
    state=body['state']
    if state is None:
        c.execute('DELETE FROM learning_conversation_current_state WHERE owner_id=? AND kind=? AND scope_id=?',key)
        return
    source=deepcopy(state['source_scope']);search=deepcopy(state['search_override'])
    if source.get('knowledge_base') is not None and old:
        local=parse(old['source_scope_json'].encode()).get('knowledge_base')
        if local and local.get('kind')==source['knowledge_base']['kind']:source['knowledge_base']=local
    if search and search['mode']=='external' and old and old['search_override_json']:
        local=parse(old['search_override_json'].encode())
        if local.get('mode')=='external':search=local
    # The API revision is a local optimistic-lock counter. Remote ordinals may
    # be smaller; increment locally so existing browser clients see the change.
    local_revision=(old['revision'] if old else 0)+1
    c.execute('''INSERT INTO learning_conversation_current_state VALUES (?,?,?,?,?,?,?,?,?)
        ON CONFLICT(owner_id,kind,scope_id) DO UPDATE SET revision=excluded.revision,leaf_id=excluded.leaf_id,
        paths_json=excluded.paths_json,source_scope_json=excluded.source_scope_json,
        search_override_json=excluded.search_override_json,updated_at=excluded.updated_at''',
        (*key,local_revision,state['leaf_id'],encode(state['paths']).decode(),encode(source).decode(),
         encode(search).decode() if search is not None else None,state['updated_at']))
