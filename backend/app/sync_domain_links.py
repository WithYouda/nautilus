"""Explicit logical-ID to portable-aggregate relationships for capture.

These lookups use stable IDs and indexed domain keys. They never search all
revision bodies, infer ownership from an incoming ID, or grant permissions.
"""
from .sync_canonical import encode,parse
from .sync_storage import SyncStorageError


def fail(reason='dependency_unavailable'):
    raise SyncStorageError('sync_domain_' + reason)


def represented(runtime,identifier,seen=None):
    from .sync_history_store import resolved_id,base_revision
    from .sync_learning_stream import represented_objects
    from .sync_domain_capture import adapter
    identifier=resolved_id(runtime,identifier)
    seen=set() if seen is None else seen
    if identifier in seen:fail('cycle')
    seen.add(identifier)
    for store in runtime.stores.values():
        row=store.db.fetchone('SELECT revision_cipher FROM sync_revision WHERE revision_id=?',(identifier,))
        if row:
            revision=parse(store.cipher.open(row[0]));break
    else:fail()
    kind=revision['kind'];body=runtime.read_archive(identifier)
    from .sync_snapshot_selection import is_selection,selected_archive
    if is_selection(revision):
        from .sync_history_store import archive_lookup
        selected_archive(revision,body,lambda pin:archive_lookup(runtime,pin))
        return represented(runtime,body['selected_revision_id'],set(seen))
    if kind in {'learning_stream','standard_package'}:result=represented_objects(body)
    else:
        try:component=adapter(kind)
        except SyncStorageError:result={(kind,revision['object_id'])}
        else:result=component.represented_objects(kind,body)
    result=set(result)
    parents=revision['parents']
    if revision['schema_version']==3:
        from .sync_history_store import TABLES
        if kind in {'learning_stream','learning_evidence_stream'}:
            parent=base_revision(runtime,kind,body['base']['event_id']) if body.get('base') else None
            parents=[parent] if parent else []
        elif kind in TABLES:parents=[]
    for parent in parents:result.update(represented(runtime,parent,set(seen)))
    return result


def target(runtime, kind, identifier, owner):
    main=runtime.databases['main'].connection
    learning=runtime.databases['learning'].connection
    def owned(c, table, key='id', *, owner_key='owner_id'):
        row=c.execute('SELECT * FROM '+table+' WHERE '+key+'=?',(identifier,)).fetchone()
        if row is None:fail()
        if owner_key and row[owner_key]!=owner:fail('owner_mismatch')
        return row
    if kind in {'conversation','conversation_identity'}:
        owned(main,'conversation',owner_key='identity_id')
        return 'main',kind,identifier
    if kind in {'legacy_plan','legacy_goal','legacy_subject','legacy_topic','legacy_task'}:
        if kind in {'legacy_plan','legacy_goal'}:
            result=owned(main,'learning_goal',owner_key='identity_id')
            return 'main','legacy_plan',result['id']
        joins={
            'legacy_subject':'SELECT g.id,g.identity_id FROM subject s JOIN learning_goal g ON g.id=s.goal_id WHERE s.id=?',
            'legacy_topic':'SELECT g.id,g.identity_id FROM topic t JOIN subject s ON s.id=t.subject_id JOIN learning_goal g ON g.id=s.goal_id WHERE t.id=?',
            'legacy_task':'SELECT g.id,g.identity_id FROM task t JOIN topic p ON p.id=t.topic_id JOIN subject s ON s.id=p.subject_id JOIN learning_goal g ON g.id=s.goal_id WHERE t.id=?',
        }
        result=main.execute(joins[kind],(identifier,)).fetchone()
        if result is None:fail()
        if result[1]!=owner:fail('owner_mismatch')
        return 'main','legacy_plan',result[0]
    if kind=='conversation_title_run':
        owned(main,kind,owner_key='identity_id')
        return 'main',kind,identifier
    if kind in {'ordinary_answer','message'}:
        if kind=='message':
            message=owned(main,'message',owner_key=None)
            chat=main.execute('SELECT identity_id FROM conversation WHERE id=?',(message['conversation_id'],)).fetchone()
            if chat is None or chat[0]!=owner:fail('owner_mismatch')
            row=main.execute('''SELECT r.id FROM ai_run r JOIN sync_selected s ON s.kind='ordinary_answer' AND s.object_id=r.id
                WHERE r.response_message_id=? OR r.request_message_id=? ORDER BY CASE WHEN r.response_message_id=? THEN 0 ELSE 1 END,r.created_at,r.id LIMIT 1''',
                (identifier,identifier,identifier)).fetchone()
            if row is None:fail()
            identifier=row[0]
        else:
            owned(main,'ai_run',owner_key='identity_id')
        return 'main','ordinary_answer',identifier
    if kind=='learning_verification_submission':
        owned(learning,kind)
        return 'learning','verification_submission_source',identifier
    if kind=='verification_identity':
        owned(learning,'learning_verification')
        return 'learning','verification_identity',identifier
    assessment={
        'verification':('learning_verification','verification',None),
        'learning_verification':('learning_verification','verification',None),
        'learning_verification_submission':('learning_verification_submission','verification','verification_id'),
        'question_discussion':('learning_question_discussion','question_discussion',None),
        'learning_question_discussion':('learning_question_discussion','question_discussion',None),
        'learning_discussion_turn':('learning_discussion_turn','question_discussion','discussion_id'),
        'targeted_practice':('learning_practice','targeted_practice',None),
        'learning_practice':('learning_practice','targeted_practice',None),
        'learning_practice_attempt':('learning_practice_attempt','targeted_practice','practice_id'),
        'learning_practice_run':('learning_practice_run','targeted_practice','practice_id'),
    }
    if kind in assessment:
        table,aggregate,parent=assessment[kind]
        row=owned(learning,table,owner_key=None if kind=='learning_discussion_turn' else 'owner_id')
        result=row[parent] if parent else identifier
        if kind=='learning_discussion_turn':
            row=learning.execute('SELECT owner_id FROM learning_question_discussion WHERE id=?',(result,)).fetchone()
            if row is None or row[0]!=owner:fail('owner_mismatch')
        return 'learning',aggregate,result
    if kind=='learning_verification_evaluation':
        row=owned(learning,kind)
        parent=learning.execute('SELECT verification_id,owner_id FROM learning_verification_submission WHERE id=?',(row['submission_id'],)).fetchone()
        if parent is None or parent[1]!=owner:fail('owner_mismatch')
        return 'learning','verification',parent[0]
    if kind in {'material_version','learning_task_material'}:
        owned(learning,'learning_task_material')
        return 'learning','material_version',identifier
    if kind in {'learning_analysis_run','learning_completion','learning_delayed_follow_up','learning_return_review','learning_usage_event'}:
        owned(learning,kind)
        return 'learning',kind,identifier
    if kind in {'learning_delayed_attempt','learning_delayed_view'}:
        row=owned(learning,kind)
        return 'learning','learning_delayed_follow_up',row['follow_up_id']
    if kind=='learning_completion_review':
        row=owned(learning,kind)
        return 'learning','learning_completion',row['completion_id']
    if kind=='learning_revisit_item':
        from .sync_evidence import stream_id
        row=owned(learning,kind)
        if row['source_kind']=='questioned_claim':identifier=stream_id('claim',row['source_id'])
        elif row['source_kind']=='insufficient_state':identifier=stream_id('state',row['criterion_id'],row['dimension_id'])
        elif row['source_kind']=='supplemental_verification':identifier=stream_id('follow_up',row['source_id'])
        else:fail('revisit_kind')
        return 'learning','learning_evidence_stream',identifier
    if kind in {'learning_review_action','learning_batch_review_action'}:
        from .sync_evidence import stream_id
        row=owned(learning,kind)
        return 'learning','learning_evidence_stream',stream_id('review',row['id'])
    if kind=='learning_evidence_event':
        from .sync_evidence import stream_id
        from .sync_canonical import parse
        row=owned(learning,kind)
        payload=parse(row['payload_json'].encode())
        identifier=stream_id('state',payload['criterion_id'],payload['dimension_id']) if row['aggregate_type']=='state' else stream_id(row['aggregate_type'],row['aggregate_id'])
        return 'learning','learning_evidence_stream',identifier
    if kind in {'learning_evidence_claim','learning_evidence_follow_up'}:
        owned(learning,kind)
        aggregate='claim' if kind=='learning_evidence_claim' else 'follow_up'
        return 'learning','learning_evidence_stream',encode([aggregate,identifier]).decode()
    from .sync_learning_stream import _resolve
    aggregate,object_id=_resolve(learning,owner,kind,identifier)
    return 'learning',aggregate,object_id


def artifact_pins(kind, body, *, connection=None, owner=None, runtime=None):
    """Exact artifact facts already recorded by the typed source aggregate."""
    source = body.get('source_body', body)
    rows = []
    if kind == 'learning_analysis_run':
        rows.append(source['state'])
    elif kind == 'learning_delayed_follow_up':
        state = source['state']
        return {state['source_artifact_id']: {state['source_fact_event_id']}}
    elif kind == 'learning_evidence_stream':
        rows.extend(body.get('claim_sources', []))
        if source.get('projection', {}).get('claim'):
            rows.append(source['projection']['claim'])
        rows.extend(parse(item.get('event', item)['payload_json'].encode()) for item in source['events'])
    elif kind == 'learning_stream':
        for record in source.get('private_content', []):
            if record.get('source_table') not in {'learning_graph_private', 'learning_coach_private'}:
                continue
            value = parse(record['row']['content_json'].encode())
            references = [row for row in value.get('source_refs', []) if row['kind'] == 'artifact']
            references.extend(value.get('inputs', {}).get('authorization', {}).get('artifacts', []))
            for reference in references:
                fact = reference.get('fact_event_id')
                if fact is None and connection is not None:
                    matches = connection.execute('SELECT fact_event_id,content_hash FROM learning_raw_artifact WHERE owner_id=? AND artifact_id=? AND content_version=?',
                        (owner, reference['id'], reference['version'])).fetchall()
                    if reference.get('content_hash'):
                        matches = [row for row in matches if row['content_hash'] == reference['content_hash']]
                    if len(matches)==1:
                        fact=matches[0]['fact_event_id']
                    elif runtime is not None:
                        from .sync_legacy_artifact_source import resolve
                        fact=resolve(runtime,connection,owner,record['source_table'],record['row']|{'owner_id':owner},reference)
                    if fact is None:fail('artifact_version_ambiguous')
                rows.append(dict(artifact_id=reference['id'],fact_event_id=fact))
    result = {}
    for row in rows:
        if row.get('artifact_id') and row.get('fact_event_id'):
            result.setdefault(row['artifact_id'], set()).add(row['fact_event_id'])
    return result


def contains_artifact_fact(pin, artifact, fact, lookup):
    from .sync_learning_resolution import chain
    for _, body in chain(pin, lookup):
        for item in body['events']:
            event = item.get('event', item)
            if event['event_id'] != fact:
                continue
            payload = parse(event['payload_json'].encode())
            key = 'artifact_id' if event['event_type'] == 'artifact.corrected' else 'id'
            return (event['event_type'] in {'artifact.created', 'artifact.corrected', 'verification.artifact_recorded'}
                    and payload.get(key) == artifact)
    return False


def reference(runtime,kind,identifier,role,owner,*,skip=None,fact_event_id=None):
    if role not in {'content','organization'}:fail('role')
    if kind=='material_root':
        # This ID is a root, not a fabricated version. The receiver recomputes
        # material-root lineage from the typed material/source payload.
        row=runtime.databases['learning'].fetchone('SELECT owner_id FROM learning_task_material WHERE material_id=? LIMIT 1',(identifier,))
        if row is None:fail()
        if row[0]!=owner:fail('owner_mismatch')
        return None,[dict(kind=kind,object_id=identifier)]
    lookup_kind='conversation_identity' if kind=='conversation' and role=='organization' else kind
    if kind in {'verification','learning_verification'} and role=='organization':lookup_kind='verification_identity'
    partition,aggregate,object_id=target(runtime,lookup_kind,identifier,owner)
    if skip==(aggregate,object_id):return None,[]
    if kind == 'learning_artifact':
        from .sync_history_store import base_revision, archive_lookup
        if fact_event_id is None:
            row = runtime.databases['learning'].fetchone(
                'SELECT fact_event_id FROM learning_artifact WHERE owner_id=? AND id=?', (owner,identifier))
            if row is None:fail()
            fact_event_id = row[0]
        pin = base_revision(runtime,'learning_stream',fact_event_id)
        if pin is None:fail()
        source,_,*_=archive_lookup(runtime,pin)
        if (source['kind'],source['object_id'])!=(aggregate,object_id):fail('artifact_fact')
        if not contains_artifact_fact(pin,identifier,fact_event_id,lambda rid:archive_lookup(runtime,rid)):
            fail('artifact_fact')
        runtime.check_revision(source,owner)
        ref=dict(kind=aggregate,object_id=object_id,revision_id=pin,role=role)
        lineage=[]
    else:
        if fact_event_id is not None:fail('artifact_fact')
        ref,lineage=runtime._reference(partition,aggregate,object_id,role,owner)
    # The aggregate's old head may predate this child (for example a new
    # submission or artifact). Pinning that head would falsely claim that the
    # dependency was already captured. Defer until the typed body contains it.
    if (kind,identifier) not in represented(runtime,ref['revision_id']):
        fail()
    if role=='content':
        from .sync_history_store import reference_lineage
        lineage=reference_lineage(runtime,kind,identifier,ref['revision_id'])
    return ref,lineage
