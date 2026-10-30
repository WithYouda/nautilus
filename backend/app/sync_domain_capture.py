"""Explicit SQL change keys and typed capture for additional business domains."""
from .sync_canonical import encode,parse
from .sync_storage import SyncStorageError


def adapter(kind):
    from . import sync_assessment,sync_legacy,sync_evidence,sync_material,sync_reading,sync_submission,sync_activity_history,sync_conversation,sync_coach_identity,sync_standard_availability,sync_verification_identity
    for module in (sync_assessment,sync_legacy,sync_evidence,sync_material,sync_reading,sync_submission,sync_activity_history,sync_conversation,sync_coach_identity,sync_standard_availability,sync_verification_identity):
        if kind in module.KINDS:
            from .sync_snapshot_selection import wrap
            return wrap(kind,module)
    raise SyncStorageError('sync_domain_kind_unavailable')


def definitions(partition):
    """Every identifier is an explicit domain key, never a remote SQL name."""
    if partition=='main':
        return {
            'conversation_title_run':('typed',"json_array({row}.identity_id,'conversation_title_run',{row}.id)"),
            'conversation_link':('conversation',"{row}.conversation_id"),
            'learning_goal':('typed',"json_array({row}.identity_id,'legacy_plan',{row}.id)"),
            'subject':('typed',"(SELECT json_array(identity_id,'legacy_plan',id) FROM learning_goal WHERE id={row}.goal_id)"),
            'topic':('typed',"(SELECT json_array(g.identity_id,'legacy_plan',g.id) FROM learning_goal g JOIN subject s ON s.goal_id=g.id WHERE s.id={row}.subject_id)"),
            'task':('typed',"(SELECT json_array(g.identity_id,'legacy_plan',g.id) FROM learning_goal g JOIN subject s ON s.goal_id=g.id JOIN topic t ON t.subject_id=s.id WHERE t.id={row}.topic_id)"),
            'study_session':('typed',"json_array({row}.identity_id,'legacy_study_session',{row}.id)"),
            'local_identity':('typed',"json_array({row}.id,'display_profile',{row}.id)"),
            'layout_config':('typed',"json_array({row}.identity_id,'dashboard_layout',{row}.identity_id)"),
            'layout_template':('typed',"CASE WHEN {row}.identity_id IS NOT NULL THEN json_array({row}.identity_id,'dashboard_layout',{row}.identity_id) ELSE 'null' END"),
        }
    return {
        'learning_criterion_availability':('typed',"json_array({row}.owner_id,'criterion_availability',{row}.criterion_id)"),
        'learning_revisit_item':('typed',"json_array({row}.owner_id,'evidence_projection',CASE {row}.source_kind "
            "WHEN 'questioned_claim' THEN json_array('claim',{row}.source_id) "
            "WHEN 'supplemental_verification' THEN json_array('follow_up',{row}.source_id) "
            "WHEN 'insufficient_state' THEN json_array('state',{row}.criterion_id,{row}.dimension_id) END)"),
        'learning_coach_conversation':('typed',"json_array({row}.owner_id,'coach_conversation_role',{row}.conversation_id)"),
        'learning_coach_reminder':('typed',"json_array({row}.owner_id,'coach_reminder',{row}.id)"),
        'learning_return_review':('typed',"json_array({row}.owner_id,'learning_return_review',{row}.id)"),
        'learning_usage_event':('typed',"json_array({row}.owner_id,'learning_usage_event',{row}.id)"),
        'learning_conversation_current_state':('typed',"json_array({row}.owner_id,'reading_state',json_array({row}.kind,{row}.scope_id))"),
        'learning_room_conversation':('typed',"json_array({row}.owner_id,'learning_room_link',{row}.conversation_id)"),
        'learning_material_library':('typed',"json_array({row}.owner_id,'material_membership',{row}.material_id)"),
        'learning_material_link':('typed',"(SELECT json_array({row}.owner_id,'material_membership',material_id) FROM learning_task_material WHERE id={row}.version_id)"),
        'learning_material_ocr':('typed',"json_array({row}.owner_id,'material_ocr',{row}.id)"),
        'learning_verification':('typed',"json_array({row}.owner_id,'verification',{row}.id)"),
        'learning_verification_submission':('typed',"json_array({row}.owner_id,'verification',{row}.verification_id)"),
        'learning_verification_evaluation':('typed',"(SELECT json_array(owner_id,'verification',verification_id) FROM learning_verification_submission WHERE id={row}.submission_id)"),
        'learning_question_discussion':('typed',"json_array({row}.owner_id,'question_discussion',{row}.id)"),
        'learning_discussion_turn':('typed',"(SELECT json_array(owner_id,'question_discussion',id) FROM learning_question_discussion WHERE id={row}.discussion_id)"),
        'learning_discussion_dependency':('typed',"(SELECT json_array(owner_id,'question_discussion',id) FROM learning_question_discussion WHERE id={row}.discussion_id)"),
        'learning_practice':('typed',"json_array({row}.owner_id,'targeted_practice',{row}.id)"),
        'learning_practice_attempt':('typed',"json_array({row}.owner_id,'targeted_practice',{row}.practice_id)"),
        'learning_practice_run':('typed',"json_array({row}.owner_id,'targeted_practice',{row}.practice_id)"),
        'learning_analysis_run':('typed',"json_array({row}.owner_id,'learning_analysis_run',{row}.id)"),
        'learning_completion':('typed',"json_array({row}.owner_id,'learning_completion',{row}.id)"),
        'learning_completion_review':('typed',"json_array({row}.owner_id,'learning_completion',{row}.completion_id)"),
        'learning_delayed_follow_up':('typed',"json_array({row}.owner_id,'learning_delayed_follow_up',{row}.id)"),
        'learning_delayed_attempt':('typed',"(SELECT json_array(owner_id,'learning_delayed_follow_up',id) FROM learning_delayed_follow_up WHERE id={row}.follow_up_id)"),
        'learning_delayed_view':('typed',"(SELECT json_array(owner_id,'learning_delayed_follow_up',id) FROM learning_delayed_follow_up WHERE id={row}.follow_up_id)"),
        'learning_evidence_event':('typed',"json_array({row}.owner_id,'learning_evidence_stream',{row}.id)"),
    }


def capture(runtime,c,group,key):
    value=parse(key.encode())
    if value is None:return None
    if type(value) is not list or len(value)!=3:raise SyncStorageError('sync_domain_key')
    owner,kind,identifier=value
    projection_only=kind=='evidence_projection'
    if projection_only:
        from .sync_evidence import stream_id
        if (type(identifier) is not list or not identifier or
                not (len(identifier)==2 and identifier[0] in {'claim','follow_up'} or len(identifier)==3 and identifier[0]=='state')
                or any(type(item) is not str or not item.strip() for item in identifier)):
            raise SyncStorageError('sync_domain_key')
        kind='learning_evidence_stream'
        identifier=stream_id(*identifier)
    if kind=="reading_state" and type(identifier) is list:identifier=encode(identifier).decode()
    if owner not in runtime.owner_mapping:raise SyncStorageError('sync_owner_unmapped')
    module=adapter(kind)
    source_device=runtime.source_device(owner) if hasattr(runtime,'source_device') else runtime.device
    if kind in {'display_profile','dashboard_layout'}:identifier=runtime.owner_mapping[owner]
    options={}
    if kind in {'learning_analysis_run','learning_completion','learning_delayed_follow_up','learning_evidence_stream'}:
        options=dict(read_archive=runtime.read_archive,source_device_id=source_device)
        if kind=='learning_evidence_stream' and not projection_only:
            from .sync_evidence import stream_id
            row=c.execute('SELECT aggregate_type,aggregate_id,payload_json FROM learning_evidence_event WHERE id=? AND owner_id=?',(identifier,owner)).fetchone()
            if row is None:return None
            payload=parse(row[2].encode())
            identifier=stream_id('state',payload['criterion_id'],payload['dimension_id']) if row[0]=='state' else stream_id(row[0],row[1])
    if kind in {'conversation','ordinary_answer','conversation_title_run','conversation_identity'}:
        from .sync_history_store import selected_body
        options['read_archive']=lambda rid:selected_body(runtime,rid)
    if kind=='legacy_study_session':options.update(source_device_id=source_device,read_archive=runtime.read_archive)
    if kind=='coach_reminder':options['source_device_id']=source_device
    from .sync_native_history import source as native_source, UNCHANGED
    body=native_source(runtime,c,owner,kind,identifier)
    if body is UNCHANGED:return None
    if body is None:
        body=module.snapshot(c,kind,identifier,runtime.owner_mapping[owner],**options)
    if body is None:return None
    # The fallback title cites the first question, whose portable answer does
    # not exist until generation ends. Keep the already-published metadata
    # while that source is active, just as for a pending reading position.
    if kind=='conversation' or kind=='reading_state' and body['state']:
        for logical,node,role in module.dependencies(kind,body):
            if logical=='message':
                active=runtime.databases['main'].connection.execute("SELECT 1 FROM ai_run WHERE identity_id=? AND status IN ('queued','running') AND (request_message_id=? OR response_message_id=?)",(owner,node,node)).fetchone()
            elif logical=='learning_discussion_turn':
                active=c.execute("SELECT 1 FROM learning_discussion_turn WHERE id=? AND status='running'",(node,)).fetchone()
            else:active=None
            if active:
                if kind=='conversation' and not runtime.stores['main'].heads('conversation',identifier):
                    # A baseline cannot publish an identity without its metadata.
                    raise SyncStorageError('sync_domain_dependency_unavailable')
                return None
    refs={};lineage={}
    if hasattr(module,'lineage'):
        for logical,root_id in module.lineage(kind,body):
            lineage[logical,root_id]=dict(kind=logical,object_id=root_id)
    from .sync_domain_links import artifact_pins
    pins=artifact_pins(kind,body)
    for logical,object_id,role in module.dependencies(kind,body):
        facts=sorted(pins.get(object_id,())) if logical=='learning_artifact' else []
        for fact in facts or [None]:
            options=dict(fact_event_id=fact) if fact else {}
            ref,ancestors=runtime.logical_reference(logical,object_id,role,owner,skip=(kind,identifier),**options)
            if ref is not None:
                refs[encode(ref)]=ref
                if role=='content':lineage[ref['kind'],ref['object_id']]=dict(kind=ref['kind'],object_id=ref['object_id'])
            if role=='content':
                for root in ancestors:lineage[root['kind'],root['object_id']]=root
    blobs=list(module.source_blobs(c,kind,identifier).values()) if hasattr(module,'source_blobs') and body.get('material_schema')!=5 else []
    return runtime._record(module.PARTITION,c,group,owner,kind,identifier,body,
                           refs=list(refs.values()),lineage=list(lineage.values()),blobs=blobs,at=None,schema_version=module.payload_schema(body) if hasattr(module,'payload_schema') else getattr(module,'SCHEMA_VERSION',1))
