"""Immutable submission input preceding its linked Core artifact.

The final verification aggregate references that artifact. This input revision
breaks the genuine producer/result dependency cycle without losing either fact.
"""
import hashlib
from .sync_canonical import encode,parse,normalize_revision
from .sync_assessment import _shape,_id,_s,_nullable,_submission
from .sync_storage import SyncStorageError

KINDS=frozenset({'verification_submission_source'})
PARTITION='learning'
FIELDS=dict(id=_id,owner_id=_id,verification_id=_id,request_key=_id,request_fingerprint=_id,
            content=_submission,artifact_id=_nullable(_id),created_at=_s)


def fail(reason):
    raise SyncStorageError('sync_submission_'+reason)


def snapshot(c,kind,object_id,workspace_owner):
    from .verification_content import submission_content
    row=c.execute('SELECT * FROM learning_verification_submission WHERE id=?',(object_id,)).fetchone()
    if row is None:return None
    mapping=c.execute('SELECT workspace_owner FROM sync_owner_map WHERE local_owner=?',(row['owner_id'],)).fetchone()
    if mapping is None or mapping[0]!=workspace_owner:fail('owner')
    if row['purged_at']:fail('purged')
    body={key:row[key] for key in FIELDS if key not in {'owner_id','content'}}
    body.update(owner_id=workspace_owner,content=submission_content(c,row['owner_id'],row))
    _shape(FIELDS)(body)
    return body


def validate_payload(revision,body):
    if body.get('native_history') is True:
        from .sync_native_redaction import validate_payload as validate_view
        return validate_view(revision, body)
    revision=normalize_revision(revision)
    if revision['schema_version']==5:
        if revision['kind'] not in KINDS:fail('kind')
        from .sync_baseline_assessment import validate_payload as validate_native
        validate_native(revision,body)
        return
    if revision['schema_version']==3:
        from .sync_assessment_redaction import validate_payload as validate_safe
        validate_safe(revision,body)
        return
    _shape(FIELDS)(body)
    if revision['kind'] not in KINDS or revision['schema_version']!=1 or revision['operation']!='put':fail('revision')
    raw=encode(body)
    if revision['object_id']!=body['id'] or revision['payload']!=dict(sha256=hashlib.sha256(raw).hexdigest(),byte_length=len(raw),codec='json'):fail('digest')


def required_blobs(revision,body):
    if body.get('native_history') is True:
        from .sync_native_redaction import required_blobs as view_blobs
        return view_blobs(revision, body)
    validate_payload(revision,body)
    if revision['schema_version']==5:
        from .sync_baseline_assessment import required_blobs as native_blobs
        return native_blobs(revision,body)
    return []


def payload_schema(body):
    if type(body) is dict and body.get('assessment_schema')==5:
        from .sync_baseline_assessment import validate_body
        validate_body(body)
        if body['source_kind'] not in KINDS:fail('kind')
        return 5
    if type(body) is dict and body.get('assessment_schema')==3:
        from .sync_assessment_redaction import validate_body
        validate_body(body)
        if body['source_kind'] not in KINDS:fail('kind')
        return 3
    return 1


def represented_objects(kind,body):
    if body.get('native_history') is True:
        from .sync_native_redaction import represented_objects as view_objects
        return view_objects(body)
    if type(body) is dict and body.get('assessment_schema')==5:
        if kind not in KINDS:fail('kind')
        from .sync_baseline_assessment import represented_objects as native_objects
        return native_objects(kind,body)
    if type(body) is dict and body.get('assessment_schema')==3:
        from .sync_assessment_redaction import represented_objects as safe_objects
        if body.get('source_kind')!=kind:fail('kind')
        return safe_objects(body)
    _shape(FIELDS)(body)
    return {(kind,body['id']),('learning_verification_submission',body['id'])}


def lineage(kind,body):
    if type(body) is dict and body.get('assessment_schema')==5:
        if kind not in KINDS:fail('kind')
        from .sync_baseline_assessment import dependencies as native_dependencies
        return [(logical,identifier) for logical,identifier,role in native_dependencies(kind,body) if role=='content']
    if type(body) is dict and body.get('assessment_schema')==3:
        from .sync_assessment_redaction import validate_body
        validate_body(body)
        return []
    return [('learning_artifact',body['artifact_id'])] if body['artifact_id'] else []


def dependencies(kind,body):
    if body.get('native_history') is True:
        from .sync_native_redaction import dependencies as view_dependencies
        return view_dependencies(body)
    if type(body) is dict and body.get('assessment_schema')==5:
        if kind not in KINDS:fail('kind')
        from .sync_baseline_assessment import dependencies as native_dependencies
        return native_dependencies(kind,body)
    if type(body) is dict and body.get('assessment_schema')==3:
        from .sync_assessment_redaction import logical_dependencies
        if body.get('source_kind')!=kind:fail('kind')
        return [(item['kind'],item['object_id'],item['role']) for item in logical_dependencies(body)]
    _shape(FIELDS)(body)
    refs={('learning_verification',body['verification_id'],'organization')}
    for record in body['content'].get('help_context',{}).get('records',[]):
        if record['kind']=='reference_answer':refs.add(('learning_verification_evaluation',record['evaluation_id'],'content'))
        else:
            refs.add(('learning_question_discussion',record['discussion_id'],'content'))
            refs.add(('learning_discussion_turn',record['turn_id'],'content'))
    return sorted(refs)


def project(c,revision,body,local_owner,read_blob):
    from .verification_content import submission_content
    validate_payload(revision,body)
    if revision['schema_version']==5:fail('fence_authority_required')
    if revision['schema_version']==3:fail('replacement_authority_required')
    if not c.in_transaction:fail('transaction')
    mapping=c.execute('SELECT workspace_owner FROM sync_owner_map WHERE local_owner=?',(local_owner,)).fetchone()
    if mapping is None or mapping[0]!=body['owner_id']:fail('owner')
    verification=c.execute('SELECT owner_id,purged_at FROM learning_verification WHERE id=?',(body['verification_id'],)).fetchone()
    if verification is None or verification[0]!=local_owner or verification[1]:fail('verification')
    old=c.execute('SELECT * FROM learning_verification_submission WHERE id=?',(body['id'],)).fetchone()
    if old:
        if old['owner_id']!=local_owner or old['purged_at']:fail('owner_or_purged')
        if any(old[key]!=body[key] for key in ('verification_id','request_key','request_fingerprint','created_at')):fail('immutable')
        if submission_content(c,local_owner,old)!=body['content']:fail('immutable')
        if old['artifact_id'] not in (None,body['artifact_id']):fail('artifact')
        return
    c.execute('''INSERT INTO learning_verification_submission(id,owner_id,verification_id,request_key,
        request_fingerprint,content_json,created_at) VALUES (?,?,?,?,?,?,?)''',
        (body['id'],local_owner,body['verification_id'],body['request_key'],body['request_fingerprint'],
         encode(body['content']).decode(),body['created_at']))
