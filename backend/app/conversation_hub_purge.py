"""Irreversible removal scoped to the selected chat, with durable recovery."""
import json
import os
import sqlite3
from contextlib import closing

from .coach_conversation_purge import has
from .conversations import ConversationConflict, _now
from .harness_journal import erase_sources
from .learning_production import file_sha256, validate_learning_path
from .managed_purge import compact
from .purge_storage import backups, receipt_path, receipts, storage_lock, write_json

KINDS = {'conversation':'ordinary_conversation','discussion':'question_discussion'}


def check_dependencies(hub, source, identifier):
    if source == 'discussion':
        dependent = hub.db.fetchone("""SELECT 1 FROM learning_discussion_dependency d
            JOIN learning_question_discussion q ON q.id=d.discussion_id
            WHERE d.source_discussion_id=? AND q.owner_id=? AND q.purged_at IS NULL""", (identifier,hub.owner))
    else:
        dependent = hub.chats.database.fetchone("""SELECT 1 FROM ai_run r WHERE r.identity_id=? AND r.conversation_id!=?
            AND (json_extract(r.config_snapshot_json,'$.branch_origin.conversation_id')=?
                OR EXISTS (SELECT 1 FROM json_each(r.config_snapshot_json,'$.branch_merge.parents') p WHERE json_extract(p.value,'$.id')=?)
                OR EXISTS (SELECT 1 FROM json_each(r.config_snapshot_json,'$.source_history_message_ids') h
                    JOIN message m ON m.id=h.value WHERE m.conversation_id=?)) LIMIT 1""",
            (hub.owner,identifier,identifier,identifier,identifier))
    if dependent:
        raise ConversationConflict('另一段对话仍引用这段原文，请先处理引用对话。')


def erase(c, owner, source, identifier, now, *, enrolled=False):
    """Return whether this store had live content to clear."""
    if has(c,'conversation'):
        if source!='conversation':
            return False
        if not c.execute('SELECT 1 FROM conversation WHERE identity_id=? AND id=?',(owner,identifier)).fetchone():
            return False
        from .context_compaction import forget_for_purge
        forget_for_purge(c, owner, [identifier])
        if enrolled:
            # Sync proofs need the original row identities. The eraser masks every
            # owned row. The independent trash tombstone prevents later restore.
            from .coach_conversation_purge import erase_ordinary
            erase_ordinary(c,owner,now,conversations=[identifier])
            c.execute("UPDATE conversation SET title='新的学习对话' WHERE identity_id=? AND id=?", (owner,identifier))
        else:
            # Managed backups may originally have been opened without FK enforcement.
            for table in ('conversation_title_run','conversation_config','ai_run','message','context_snapshot','conversation_link'):
                if has(c,table):
                    c.execute('DELETE FROM '+table+' WHERE conversation_id=?',(identifier,))
            c.execute('DELETE FROM conversation WHERE identity_id=? AND id=?',(owner,identifier))
        return True
    if not has(c,'learning_raw_artifact'):
        raise ValueError('unrecognized_backup')
    if source=='discussion' and has(c,'learning_question_discussion'):
        c.execute('UPDATE learning_question_discussion SET purged_at=? WHERE owner_id=? AND id=? AND purged_at IS NULL',
                  (now,owner,identifier))
    erase_sources(c,owner,[(source,identifier)])
    for table,kind in [('learning_conversation_current_state','kind'),('learning_model_config','scope_kind'),('learning_material_link','scope_kind')]:
        if has(c,table):
            c.execute(f'DELETE FROM {table} WHERE owner_id=? AND {kind}=? AND scope_id=?',(owner,source,identifier))
    # Shared library materials have their own lifecycle; remove only the filing
    # association. The discussion domain's existing private-material triggers run above.
    if has(c,'learning_hub_item') and c.execute('SELECT 1 FROM local_identity WHERE id=?',(owner,)).fetchone():
        c.execute("""INSERT INTO learning_hub_item(owner_id,source,item_id,trashed,purged_at) VALUES (?,?,?,1,?)
            ON CONFLICT(owner_id,source,item_id) DO UPDATE SET category_id=NULL,pinned=0,rank=NULL,trashed=1,purged_at=excluded.purged_at""",
            (owner,source,identifier,now))
    return True


def clear_backup(path, live, owner, source, identifier, now):
    if path.is_symlink():
        raise ValueError('backup_is_symlink')
    path=validate_learning_path(path)
    if not path.is_file() or not os.access(path,os.W_OK) or any(os.path.samefile(path,p) for p in live):
        raise OSError('backup_not_writable')
    with closing(sqlite3.connect(path.as_uri()+'?mode=rw',uri=True,isolation_level=None)) as c:
        c.row_factory=sqlite3.Row
        c.execute('PRAGMA foreign_keys=ON')
        c.execute('PRAGMA secure_delete=ON')
        c.execute('PRAGMA journal_mode=DELETE')
        with c:
            c.execute('BEGIN IMMEDIATE')
            changed=erase(c,owner,source,identifier,now)
        if changed:
            compact(c)
    manifest=path.with_suffix('.json')
    if changed and manifest.exists():
        record=json.loads(manifest.read_text())
        record.update(sha256=file_sha256(path),content_erased_at=now)
        write_json(manifest,record)


def apply_local(chats, learning, owner, source, identifier, now, report_path):
    live=[chats.database_path,learning.database_path]
    for path in sorted(set(backups(live[0]))|set(backups(live[1]))):
        clear_backup(path,live,owner,source,identifier,now)
    for db in (learning,chats):
        with db._lock:
            db.connection.execute('PRAGMA secure_delete=ON')
            with db.transaction(immediate=True) as c:
                changed=erase(c,owner,source,identifier,now)
            if changed:
                compact(db.connection)
    info={'kind':KINDS[source],'object_id':identifier,'owner':owner,'updated_at':now,'status':'complete'}
    write_json(report_path,info)


def recover(chats,learning):
    # Receipt outside both DBs survives restoring either partition independently.
    for report in receipts(learning.database_path):
        if report.get('kind') not in KINDS.values():
            continue
        source='discussion' if report['kind']=='question_discussion' else 'conversation'
        owner,identifier=report['owner'],report['object_id']
        if report['status']=='complete':
            marker=learning.fetchone('SELECT purged_at FROM learning_hub_item WHERE owner_id=? AND source=? AND item_id=?',(owner,source,identifier))
            live=chats.fetchone('SELECT 1 FROM conversation WHERE identity_id=? AND id=?',(owner,identifier)) if source=='conversation' else None
            if marker and marker[0] and not live:
                continue
        path=receipt_path(learning.database_path,owner,report['kind'],identifier)
        with storage_lock(learning.database_path),storage_lock(chats.database_path):
            apply_local(chats,learning,owner,source,identifier,report['updated_at'],path)


async def purge_trashed(hub,source,identifier):
    from .sync_purge_confirmation import confirmed_digest
    with hub.chats.materials.lock:
        main,learning=hub.chats.database,hub.db
        runtime=getattr(hub.app,'sync_capture',None)
        coach=source=='conversation' and hub.app.coach_conversations.mapping(hub.owner,identifier)
        kind='coach_conversation' if coach else KINDS[source]
        path=receipt_path(learning.database_path,hub.owner,kind,identifier)
        prior=json.loads(path.read_text()) if path.is_file() else None
        if prior is not None and prior['status']=='complete':
            return {'status':'complete'}
        if prior is None:
            row=hub.require(source,identifier)
            if not row['trashed']:
                raise ConversationConflict('只能永久删除垃圾桶里的对话')
            check_dependencies(hub,source,identifier)
        if coach:
            result=await hub.app.coach_conversation_purge.purge(hub.identity,identifier,'trash:'+identifier)
            if result['purge_report']['status']=='partial':
                raise ConversationConflict('部分受管理副本尚未清除，请重试。')
            return {'status':result['purge_report']['status']}
        if runtime is not None:
            runtime.purges.purge_domain(hub.identity,KINDS[source],identifier,lambda:{},confirmed_digest=confirmed_digest())
            return {'status':runtime.purges.report(hub.identity,KINDS[source],identifier)['status']}
        now=prior['updated_at'] if prior else _now()
        with storage_lock(learning.database_path),storage_lock(main.database_path):
            report={'kind':KINDS[source],'owner':hub.owner,'object_id':identifier,'updated_at':now,'status':'pending'}
            write_json(path,report)
            ids=[r[0] for r in main.fetchall('SELECT id FROM ai_run WHERE conversation_id=? AND identity_id=?',(identifier,hub.owner))] if source=='conversation' else []
            try:
                apply_local(main,learning,hub.owner,source,identifier,now,path)
            except (OSError,ValueError,sqlite3.Error) as error:
                raise ConversationConflict('受管理副本尚未全部清除，请重试。') from error
            hub.app.coach_conversations.manager.forget_material_runs(ids)
        return {'status':'complete'}
