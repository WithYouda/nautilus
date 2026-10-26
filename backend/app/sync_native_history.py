"""Host dispatch for retained SQL history with no pre-erasure Sync archive."""
from .sync_storage import SyncStorageError

ASSESSMENT = {'verification','verification_submission_source','question_discussion','targeted_practice'}
EVIDENCE = {'learning_evidence_stream','learning_completion','learning_delayed_follow_up'}
CONVERSATION = {'conversation','ordinary_answer','conversation_title_run','reading_state'}
MATERIAL = {'material_version','material_ocr'}
KINDS = ASSESSMENT | EVIDENCE | CONVERSATION | MATERIAL
UNCHANGED = object()


def archived(runtime,c,kind,identifier):
    from .sync_history_store import archive_lookup
    heads = [row[0] for row in c.execute('SELECT revision_id FROM sync_head WHERE kind=? AND object_id=?',(kind,identifier))]
    if len(heads)!=1:return None
    return archive_lookup(runtime,heads[0])[:2]


def component(kind):
    if kind in ASSESSMENT:
        from . import sync_baseline_assessment
        return sync_baseline_assessment
    if kind in EVIDENCE:
        from . import sync_baseline_evidence
        return sync_baseline_evidence
    if kind in CONVERSATION:
        from . import sync_baseline_conversation
        return sync_baseline_conversation
    if kind in MATERIAL:
        from . import sync_baseline_material
        return sync_baseline_material
    raise SyncStorageError('sync_native_history_kind')


def assessment_needed(c, kind, identifier):
    table = {'verification':'learning_verification','verification_submission_source':'learning_verification_submission',
             'question_discussion':'learning_question_discussion','targeted_practice':'learning_practice'}[kind]
    row = c.execute('SELECT purged_at FROM ' + table + ' WHERE id=?',(identifier,)).fetchone()
    if row is None:return False
    if row[0] is not None:return True
    if kind=='verification':
        return bool(c.execute('SELECT 1 FROM learning_verification_submission WHERE verification_id=? AND purged_at IS NOT NULL',(identifier,)).fetchone())
    if kind=='question_discussion':
        return bool(c.execute("SELECT 1 FROM learning_discussion_turn WHERE discussion_id=? AND status='purged'",(identifier,)).fetchone())
    return False


def source(runtime,c,owner,kind,identifier):
    if kind not in KINDS:return None
    baseline = getattr(getattr(runtime,'local',None),'baseline',False)
    if kind in EVIDENCE:
        previous = archived(runtime,c,kind,identifier)
        if previous:
            revision,body=previous
            if revision['schema_version']!=5 and not body.get('native_history'):return None
            from . import sync_native_evidence_continuation as continuation
            snapshot=continuation.snapshot if kind=='learning_evidence_stream' else continuation.outcome_snapshot
            result=snapshot(runtime,c,owner,identifier,revision,body) if kind=='learning_evidence_stream' else snapshot(runtime,c,owner,kind,identifier,revision,body)
            return UNCHANGED if result is None else result
    if kind in ASSESSMENT:
        if not assessment_needed(c,kind,identifier):return None
    elif kind in EVIDENCE and not baseline:
        # The ordinary successor path must preserve a pinned native ancestor;
        # it must not relabel a changed local hash as an original source hash.
        return None
    if kind=='reading_state':
        from .sync_canonical import parse
        scope,node=parse(identifier.encode())
        row=c.execute('SELECT search_override_json,source_scope_json,leaf_id,paths_json FROM learning_conversation_current_state WHERE owner_id=? AND kind=? AND scope_id=?',
            (owner,scope,node)).fetchone()
        if row and row[0] and parse(row[0].encode()).get('parameters_purged'):
            from . import sync_reading
            ordinary=sync_reading.snapshot(c,kind,identifier,runtime.owner_mapping[owner])
            # The ordinary portable selection contains only search mode.
            # Parameter-only erasure therefore needs no new body disposition.
            refs=sync_reading.dependencies(kind,ordinary)
            if not any(logical in {'message','material_version','learning_discussion_turn'} for logical,_,_ in refs):return None
    return component(kind).build(runtime,c,owner,kind,identifier)


def project(runtime,c,revision,body,owner,read_blob):
    module=component(revision['kind'])
    options=dict(purge_fences=runtime.purges.all_fences())
    if revision['kind'] in CONVERSATION:
        if revision['kind']!='reading_state' and (revision['parents'] or body.get('native_history')):
            from .sync_conversation_redaction import project_authorized
            from .sync_history_redaction import _fences
            from .sync_native_redaction import inner
            module.validate_fences(revision,body,options['purge_fences'])
            project_authorized(runtime,c,revision,body,owner,_fences(options['purge_fences'],runtime.workspace),module._disposed(inner(body),view=True))
        else:
            module.project(runtime,c,revision,body,owner,read_blob,**options)
        if revision['kind']!='reading_state':
            from .sync_purge_scope import empty,load,merge,save
            for identifier in body['baseline_fences']:
                scope=empty()
                scope['conversation']=[{key:item[key] for key in ('source_table','key','lineage_path')}
                    for item in body['private_dispositions'] if item['purge_id']==identifier]
                if merge(load(c,identifier,owner),scope)!=load(c,identifier,owner):save(c,identifier,owner,scope)
        return
    if revision['kind'] in EVIDENCE:options['runtime']=runtime
    return module.project(c,revision,body,owner,read_blob,**options)
