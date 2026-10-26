"""Archive concurrent Core facts and materialize only an explicit chosen path."""
from copy import deepcopy

from .sync_canonical import parse, revision_id
from .sync_storage import SyncStorageError


def fail(reason):
    raise SyncStorageError('sync_core_branch_'+reason)


def path(runtime, identifier):
    from .sync_history_store import archive_lookup
    from .sync_learning_resolution import chain
    return chain(identifier,lambda rid:archive_lookup(runtime,rid))


def portable(revision, body):
    if revision['schema_version']==1:
        from .sync_history_redaction import _from_v1
        return _from_v1(revision,body)
    return body


def select_path(c, owner, segments):
    first=segments[0][1]
    scope=(owner,first['aggregate_type'],first['aggregate_id'])
    identifiers=[entry.get('event',entry)['event_id'] for _,body in segments for entry in body['events']]
    c.execute('DELETE FROM learning_event_selection WHERE owner_id=? AND aggregate_type=? AND aggregate_id=?',scope)
    for identifier in identifiers:
        event=c.execute('SELECT owner_id,aggregate_type,aggregate_id,aggregate_version,event_id FROM learning_event WHERE event_id=?',(identifier,)).fetchone()
        if event is None or tuple(event[:3])!=scope:fail('history_unavailable')
        c.execute('INSERT INTO learning_event_selection VALUES (?,?,?,?,?)',tuple(event))


def stage_events(runtime,c,revision,body,owner):
    from .core.events import canonical,event_digest
    from .sync_learning_stream import _mapped_command,_insert,_row,_source_hash,event_ext
    from .sync_history_redaction import seed_private
    value=portable(revision,body)
    if revision['schema_version']==5:
        from .sync_baseline_history import validate_fences, remember_scope
        validate_fences(revision,body,runtime.purges.all_fences())
        remember_scope(c,body,owner)
    commands={item['id']:_mapped_command(c,item,owner,revision['origin_device_id']) for item in value['commands']}
    c.execute('PRAGMA defer_foreign_keys=ON')
    for envelope in value['events']:
        source=envelope['event']
        old=_row(c,'SELECT * FROM learning_event WHERE event_id=?',(source['event_id'],))
        if old is not None:
            if old['owner_id']!=owner or _source_hash(c,old)!=envelope['source_event_hash'] or old['event_hash']!=event_digest(old):
                fail('event_collision')
            comparable={key:old[key] for key in source}
            if source['event_type']=='coach.settings_saved':
                comparable['payload_json']=canonical(event_ext.portable_payload(source['event_type'],parse(old['payload_json'].encode())))
            if source['event_type']=='organization.initialized':
                comparable['payload_json']=canonical(parse(old['payload_json'].encode())|{'cutoff_position':parse(source['payload_json'].encode())['cutoff_position']})
            if any(comparable[key]!=source[key] for key in source if key not in {'owner_id','actor_id','previous_hash'}):fail('event_collision')
            continue
        previous=None
        if envelope['previous_event_id']:
            previous=_row(c,'SELECT * FROM learning_event WHERE owner_id=? AND event_id=?',(owner,envelope['previous_event_id']))
            if (previous is None or previous['aggregate_type']!=source['aggregate_type'] or previous['aggregate_id']!=source['aggregate_id']
                    or previous['aggregate_version']+1!=source['aggregate_version']):fail('parent_unavailable')
        elif source['aggregate_version']!=1:fail('parent_unavailable')
        local=source|dict(owner_id=owner,actor_id=commands[source['command_id']]['actor_id'],previous_hash=previous['event_hash'] if previous else None)
        if source['event_type']=='organization.initialized':
            local['payload_json']=canonical(parse(source['payload_json'].encode())|{'cutoff_position':c.execute('SELECT COALESCE(MAX(position),0) FROM learning_event').fetchone()[0]})
        if source['event_type']=='coach.settings_saved':
            current=_row(c,'SELECT enabled,enabled_position FROM learning_coach_settings WHERE owner_id=?',(owner,))
            local['payload_json']=canonical(parse(source['payload_json'].encode())|dict(enabled=bool(current['enabled']) if current else False,enabled_position=current['enabled_position'] if current else 0))
        local['event_hash']=event_digest(local)
        _insert(c,'learning_event',local)
        c.execute('INSERT INTO sync_event_origin VALUES (?,?,?,?)',(source['event_id'],revision_id(revision),envelope['source_event_hash'],local['event_hash']))
    seeded=value|{'private_dispositions':value.get('private_dispositions',[])}
    for envelope in value['events']:
        seed_private(c,envelope['event'],seeded,owner)


def materialize(runtime,c,owner,segments,*,selected):
    from .core.learning import LearningCore
    from .core.branch_projection import retained_records,restore_records,advance_historical_records
    from .learning_domain import Principal
    c.execute('SAVEPOINT core_branch_view')
    try:
        select_path(c,owner,segments)
        LearningCore(runtime.databases['learning']).rebuild_selected(c,Principal.user(owner),sync_runtime=runtime)
        facts=retained_records(c,owner)
        if not selected:
            c.execute('ROLLBACK TO core_branch_view')
            restore_records(c,facts)
            events=[entry['event'] for revision,body in segments for entry in portable(revision,body)['events']]
            advance_historical_records(c,facts,events,owner)
        c.execute('RELEASE core_branch_view')
    except BaseException:
        c.execute('ROLLBACK TO core_branch_view')
        c.execute('RELEASE core_branch_view')
        raise
    if c.execute('PRAGMA foreign_key_check').fetchone() is not None:fail('fact_dependencies')


def project(runtime,c,revision,body,owner,*,selected):
    from .sync_learning_stream import validate_payload
    validate_payload(revision,body)
    if revision['schema_version']==6:
        from .sync_history_store import archive_lookup
        from .sync_learning_resolution import validate_selection
        selection=validate_selection(revision,body,lambda rid:archive_lookup(runtime,rid))
        if selected:materialize(runtime,c,owner,selection['path'],selected=True)
        return
    stage_events(runtime,c,revision,body,owner)
    materialize(runtime,c,owner,path(runtime,revision_id(revision)),selected=selected)


def preview(runtime,identity,object_id):
    from .sync_conflicts import _scope
    from .sync_history_store import archive_lookup
    partition,owner,_=_scope(runtime,identity,'learning_stream',object_id)
    heads=sorted(runtime.stores[partition].heads('learning_stream',object_id))
    versions=[]
    for identifier in heads:
        revision,body,*_=archive_lookup(runtime,identifier)
        segments=path(runtime,identifier)
        # The history view contains only checked surviving originals. It is
        # separate from the immutable selector payload and cannot be submitted
        # as edited event content by the selection API.
        history=[]
        for metadata,value in segments:
            value=portable(metadata,value)
            for entry in value['events']:
                history.append(dict(event=entry['event'],source_device_id=entry['source_device_id'],
                    private_content=[record for record in value['private_content'] if record['source_event_id']==entry['event']['event_id']],
                    content_cleared=any(record['source_event_id']==entry['event']['event_id'] for record in [*value.get('private_dispositions',[]),*value.get('inline_dispositions',[])])))
        versions.append(dict(revision_id=identifier,revision=revision,body=body,history=history))
    selected=runtime.databases[partition].fetchone('SELECT revision_id FROM sync_selected WHERE kind=? AND object_id=?',('learning_stream',object_id))
    return dict(kind='learning_stream',object_id=object_id,partition=partition,heads=heads,selected=selected[0] if selected else None,versions=versions)


def resolve(runtime,identity,object_id,expected_heads,selected_head):
    from datetime import datetime,timezone
    from .sync_conflicts import _scope,_digest,_fail
    from .sync_learning_stream import stream_id
    if type(expected_heads) is not list or len(expected_heads)<2 or len(set(expected_heads))!=len(expected_heads):_fail('expected_heads')
    for identifier in [*expected_heads,selected_head]:_digest(identifier)
    if selected_head not in expected_heads:_fail('selection')
    current=preview(runtime,identity,object_id)
    if set(expected_heads)!=set(current['heads']):_fail('heads_changed')
    partition,owner,_=_scope(runtime,identity,'learning_stream',object_id)
    segments=path(runtime,selected_head)
    final=portable(*segments[-1])['events'][-1]['event']
    body=dict(history_schema=6,owner_id=runtime.owner_mapping[owner],id=object_id,
        aggregate_type=final['aggregate_type'],aggregate_id=final['aggregate_id'],
        selected_revision_id=selected_head,selected_event_id=final['event_id'],through_version=final['aggregate_version'])
    if object_id!=stream_id(body['aggregate_type'],body['aggregate_id']):fail('scope')
    if runtime.internal_active or runtime.source_units.active or getattr(runtime.local,'capture_override',None) is not None:_fail('operation_busy')
    at=datetime.now(timezone.utc).isoformat().replace('+00:00','Z');result={}
    def capture(group):
        c=runtime.databases[partition].connection
        if runtime.stores[partition].heads('learning_stream',object_id)!=set(expected_heads):_fail('heads_changed')
        recorded=runtime._record(partition,c,group,owner,'learning_stream',object_id,body,at=at,schema_version=6,operation='resolve')
        if recorded is None:fail('record_missing')
        result['revision_id']=recorded[0]['revision_id']
        return [recorded]
    runtime.local.capture_override=capture
    try:
        with runtime.source_units.operation():
            materialize(runtime,runtime.databases[partition].connection,owner,segments,selected=True)
    finally:
        del runtime.local.capture_override
    return dict(revision_id=result['revision_id'],preview=preview(runtime,identity,object_id))
