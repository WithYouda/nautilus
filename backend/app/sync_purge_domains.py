"""Apply the existing business erasers under an installed workspace fence."""
import os
import sqlite3
from contextlib import closing

from .sync_storage import SyncStorageError


KINDS={
    'ordinary_conversation':'ordinary_conversation', 'question_discussion':'question_discussion',
    'learning_artifact':'artifact', 'artifact':'artifact', 'verification':'verification',
    'targeted_practice':'practice', 'practice':'practice',
    'learning_completion':'completion', 'completion':'completion',
    'learning_delayed_follow_up':'delayed', 'delayed':'delayed',
    'plan_content':'plan_content', 'module_content':'module_content', 'path_content':'path_content',
    'graph_relation':'graph_relation', 'graph_run':'graph_run',
    'commitment_content':'commitment_content', 'commitment_run':'commitment_run',
    'session_feedback':'session_feedback', 'coach_run':'coach_run', 'coach_conversation':'coach_conversation',
}
ROOTS={'artifact':'learning_artifact','practice':'targeted_practice',
       'completion':'learning_completion','delayed':'learning_delayed_follow_up'}


def root(kind,identifier):
    if kind not in KINDS:raise SyncStorageError('sync_purge_domain_adapter_missing')
    return dict(kind=ROOTS.get(kind,kind),object_id=identifier)


def authorize_events(c,owner,envelopes,fences,*,private_dispositions=()):
    """A purge fact is admissible only after its exact durable root fence."""
    from .sync_canonical import parse
    fences=list(fences)
    targets={(item['kind'],item['object_id']) for fence in fences for item in fence['target_roots']}
    from .sync_purge_scope import load
    scopes=[item for fence in fences for item in load(c,fence['purge_id'],owner)['private']] if c.execute("SELECT 1 FROM sqlite_master WHERE name='sync_purge_scope'").fetchone() else []
    scopes.extend(private_dispositions)
    for envelope in envelopes:
        event=envelope['event'];kind=event['event_type']
        if not kind.endswith('purged'):continue
        payload=parse(event['payload_json'].encode())
        fields={
            'artifact.purged':('learning_artifact','artifact_id'),
            'commitment.content_purged':('commitment_content','draft_id'),
            'commitment.run_purged':('commitment_run','id'),
            'feedback.purged':('session_feedback','id'),
            'graph.relation_purged':('graph_relation','id'),
            'graph.run_purged':('graph_run','id'),
            'coach.run_purged':('coach_run','run_id'),
        }
        if kind in fields:
            root_kind,key=fields[kind];valid=(root_kind,payload[key]) in targets
            if not valid and kind=='artifact.purged':
                valid=any(root_kind=='verification' and c.execute(
                    'SELECT 1 FROM learning_verification_submission WHERE owner_id=? AND verification_id=? AND artifact_id=?',
                    (owner,identifier,payload['artifact_id'])).fetchone() for root_kind,identifier in targets)
        elif kind=='organization.content_purged':
            valid=(payload['kind']+'_content',payload['object_id']) in targets
        elif kind=='path.content_purged':
            allowed=set()
            for root_kind,identifier in targets:
                if root_kind=='path_content':
                    row=c.execute('SELECT private_object_id FROM learning_path_version WHERE owner_id=? AND id=?',(owner,identifier)).fetchone()
                    if row:allowed.add(row[0])
            for item in scopes:
                path=item.get('lineage_path',[])
                if (item.get('source_table')=='learning_path_private' and path and
                        path[0].get('kind')=='path_content' and (path[0]['kind'],path[0]['object_id']) in targets):
                    allowed.add(item['key']['object_id'])
            valid=bool(payload['object_ids']) and set(payload['object_ids'])<=allowed
        else:valid=False
        if not valid:raise SyncStorageError('sync_learning_stream_purge_requires_fence')


def erase_connection(coordinator,c,fence,owner):
    from .purge_content import erase,columns
    from .coach_conversation_purge import erase_ordinary
    learning=bool(columns(c,'learning_raw_artifact'))
    ordinary=bool(columns(c,'ai_run'))
    if not learning and not ordinary:raise SyncStorageError('sync_purge_unrecognized_backup')
    for item in fence['target_roots']:
        if item['kind']=='material_root':continue
        from .sync_legacy_scope_erase import erase as erase_legacy_scope
        if erase_legacy_scope(coordinator,c,fence,owner,item):continue
        kind=KINDS.get(item['kind'])
        if kind is None:raise SyncStorageError('sync_purge_domain_adapter_missing')
        with coordinator._record_scope(c,fence,owner,item):
            if kind in {'ordinary_conversation','question_discussion'}:
                from .conversation_hub_purge import erase as erase_chat
                erase_chat(c,owner,'conversation' if kind=='ordinary_conversation' else 'discussion',item['object_id'],fence['created_at'],enrolled=True)
            elif learning:
                rows=[]
                if kind in {'artifact','verification'} and columns(c,'learning_verification_submission'):
                    rows=c.execute('SELECT id,artifact_id FROM learning_verification_submission WHERE owner_id=? AND '+
                        ('artifact_id=?' if kind=='artifact' else 'verification_id=?'),(owner,item['object_id'])).fetchall()
                erase(c,owner,kind,item['object_id'],fence['created_at'],submission_ids=[row[0] for row in rows],
                      artifact_ids=[row[1] for row in rows if row[1]])
                if kind=='plan_content':
                    from .sync_inline_history import erase_inline_plan
                    from .core.plan_organization import CLEARED_TITLE
                    erase_inline_plan(coordinator.runtime,c,owner,item['object_id'],fence['created_at'])
                    c.execute("UPDATE learning_plan SET title=?,description='' WHERE owner_id=? AND id=?",
                              (CLEARED_TITLE,owner,item['object_id']))
            elif kind=='plan_content':
                erase_ordinary(c,owner,fence['created_at'],plan_id=item['object_id'])
            elif kind=='coach_conversation':
                erase_ordinary(c,owner,fence['created_at'],conversations=[item['object_id']])


def clean_current(coordinator,fence):
    runtime=coordinator.runtime
    # Record both stores' real erasures before deriving either store's safe
    # history: ordinary replies can depend on newly cleared learning content.
    for store in runtime.stores.values():
        with store.db.transaction(immediate=True) as c:
            c.execute('PRAGMA secure_delete=ON')
            for owner in runtime.owner_mapping:erase_connection(coordinator,c,fence,owner)
    callback=coordinator._erase_callback(fence)
    for store in runtime.stores.values():
        with store.db.transaction(immediate=True) as c:
            for owner in runtime.owner_mapping:callback(c,owner,[])


def clean_backups(coordinator,fence):
    from .purge_storage import backups,register_backup,storage_lock,write_json
    from .learning_production import file_sha256,validate_learning_path
    from .managed_purge import compact
    from .sync_canonical import parse
    runtime=coordinator.runtime
    live={db.database_path.resolve() for db in runtime.databases.values()}
    paths=set().union(*(set(backups(path)) for path in live))
    callback=coordinator._erase_callback(fence)
    for candidate in sorted(paths):
        if candidate.is_symlink():raise SyncStorageError('sync_purge_backup_alias')
        path=validate_learning_path(candidate)
        if path in live or path.exists() and any(os.path.samefile(path,p) for p in live):
            raise SyncStorageError('sync_purge_backup_alias')
        if not path.is_file() or not os.access(path,os.W_OK):raise OSError('backup_not_writable')
        for source in live:
            with storage_lock(source):register_backup(source,path)
        with closing(sqlite3.connect(path.as_uri()+'?mode=rw',uri=True,isolation_level=None)) as c:
            c.row_factory=sqlite3.Row
            c.execute('PRAGMA secure_delete=ON');c.execute('PRAGMA synchronous=FULL')
            c.execute('PRAGMA journal_mode=DELETE');c.execute('BEGIN IMMEDIATE')
            try:
                for owner in runtime.owner_mapping:erase_connection(coordinator,c,fence,owner)
                for owner in runtime.owner_mapping:callback(c,owner,[])
                c.commit()
            except BaseException:
                c.rollback();raise
            compact(c)
        manifest=path.with_suffix('.json')
        if manifest.exists():
            value=parse(manifest.read_bytes())
            value.update(sha256=file_sha256(path),content_erased_at=fence['created_at'])
            write_json(manifest,value)
    return paths
