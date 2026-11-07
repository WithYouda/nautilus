"""Prepare a verified legacy workspace in a separate directory, never in place."""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3

from .initial_import_snapshot import FILES, inspect_initial_import_snapshot
from .learning_production import upgrade_learning_database, _check_purge_receipts
from .purge_storage import receipts, write_json
from .sync_restore import _path, _fsync_dir
from .credentials import CredentialStore


class InitialImportStageError(RuntimeError):
    pass


def fail(reason):
    raise InitialImportStageError('initial_import_' + reason)


def connect(path):
    connection = sqlite3.connect(path.as_uri() + '?mode=rw', uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def _private_main(connection):
    fields = {
        'conversation': 'id,title,title_source,title_generation_status,title_generated_at,deleted_at',
        'message': 'id,content,reasoning_content,status',
        'ai_run': 'id,status,config_snapshot_json,error_kind,error_message',
        'context_snapshot': 'id,summary,payload',
        'conversation_title_run': 'id,status,generated_title,input_message_ids_json,config_snapshot_json,error_kind,error_message',
    }
    value = hashlib.sha256()
    for table, columns in fields.items():
        value.update(table.encode())
        for row in connection.execute(f'SELECT {columns} FROM {table} ORDER BY id'):
            value.update(json.dumps(tuple(row), ensure_ascii=False).encode())
    return value.digest()


def _purges(root, main, learning):
    from .coach_conversation_purge import erase_ordinary as erase_coach, erase_learning as erase_coach_learning
    from .material_purge import erase_ordinary as erase_material
    from .managed_purge import TABLES
    records = list(receipts(root / FILES['main'])) + list(receipts(root / FILES['learning']))
    known = set(TABLES) | {'material', 'coach_conversation'}
    for record in records:
        if record.get('status') != 'complete' or record.get('kind') not in known:
            fail('purge_receipt_unsupported')
        if any(not isinstance(record.get(key), str) or not record[key] for key in ('owner', 'object_id', 'updated_at')):
            fail('purge_receipt_invalid')
    _check_purge_receipts(root / FILES['learning'], root / FILES['learning'],
                         receipt_records=[r for r in records if r['kind'] != 'coach_conversation'])
    # Existing erasure implementations act as read-only checks: if they would
    # erase additional private content, the candidate must not be activated.
    main.execute('BEGIN'); learning.execute('BEGIN')
    try:
        before = _private_main(main)
        for record in records:
            owner, identifier, stamp = record['owner'], record['object_id'], record['updated_at']
            if record['kind'] == 'material':
                for material in record.get('material_ids', [identifier]):
                    erase_material(main, owner, material, stamp, record.get('source_run_ids', []))
            elif record['kind'] == 'plan_content':
                erase_coach(main, owner, stamp, plan_id=identifier)
            elif record['kind'] == 'coach_conversation':
                row = learning.execute('SELECT purged_at FROM learning_coach_conversation WHERE owner_id=? AND conversation_id=?', (owner, identifier)).fetchone()
                chat = main.execute('SELECT deleted_at FROM conversation WHERE identity_id=? AND id=?', (owner, identifier)).fetchone()
                if not row or not row[0] or not chat or not chat[0]:
                    fail('purge_barrier_missing')
                if learning.execute("SELECT 1 FROM learning_conversation_current_state WHERE owner_id=? AND kind='conversation' AND scope_id=?", (owner, identifier)).fetchone():
                    fail('purged_reading_state')
                erase_coach(main, owner, stamp, conversations=[identifier])
                erase_coach_learning(learning, owner, identifier, stamp)
        if _private_main(main) != before:
            fail('purged_content_present')
    finally:
        main.rollback(); learning.rollback()


def validate_initial_import_pair(root: Path) -> dict:
    """Check SQL/FK, cross-store scope links, original bytes and purge receipts."""
    root = _path(root)
    with closing(connect(root / FILES['main'])) as main, closing(connect(root / FILES['learning'])) as learning:
        for db in (main, learning):
            if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok' or db.execute('PRAGMA foreign_key_check').fetchone():
                fail('database_integrity')
        owners = {row[0] for row in main.execute('SELECT id FROM local_identity')}
        if len(owners) != 1 or not {row[0] for row in learning.execute('SELECT id FROM local_identity')} <= owners:
            fail('owner_mapping')
        chats = dict(main.execute('SELECT id,identity_id FROM conversation'))
        discussions = dict(learning.execute('SELECT id,owner_id FROM learning_question_discussion'))
        def scope(kind, identifier, owner):
            if (chats if kind == 'conversation' else discussions).get(identifier) != owner:
                fail('scope_reference')
        for row in learning.execute('SELECT scope_kind,scope_id,owner_id FROM learning_task_material'):
            scope(*row)
        for table in ('learning_room_conversation', 'learning_coach_conversation'):
            for identifier, owner in learning.execute(f'SELECT conversation_id,owner_id FROM {table}'):
                scope('conversation', identifier, owner)
        for row in learning.execute('SELECT kind,scope_id,owner_id,leaf_id FROM learning_conversation_current_state'):
            kind, identifier, owner, leaf = row
            scope(kind, identifier, owner)
            if leaf is not None:
                found = (main.execute('SELECT 1 FROM message WHERE id=? AND conversation_id=?', (leaf, identifier)).fetchone()
                         if kind == 'conversation' else learning.execute('SELECT 1 FROM learning_discussion_turn WHERE id=? AND discussion_id=?', (leaf, identifier)).fetchone())
                if not found: fail('reading_reference')
        count = 0
        for row in learning.execute('''SELECT o.content,o.sha256,o.purged_at,m.purged_at FROM learning_material_original o
                                      JOIN learning_task_material m ON m.id=o.version_id'''):
            content, digest, erased, material_erased = row
            if erased or material_erased:
                if content is not None or digest is not None: fail('purged_original_present')
            elif content is None or hashlib.sha256(content).hexdigest() != digest:
                fail('original_hash')
            else: count += 1
        _purges(root, main, learning)
        return {'owner_id': next(iter(owners)), 'originals': count}


def prepare_initial_import(snapshot: Path, destination: Path, *, device_id: str, credential_store_factory=CredentialStore) -> dict:
    """Upgrade only a copied stage; old stores and the supplied snapshot stay intact.

    Service configuration filtering and activation are separate host actions.
    The returned stage is not an authorization to replace a current workspace.
    """
    if not isinstance(device_id, str) or not device_id.strip(): fail('device_required')
    snapshot, destination = _path(snapshot), _path(destination)
    source = inspect_initial_import_snapshot(snapshot)['manifest']
    if destination.exists(): fail('destination_exists')
    destination.mkdir(parents=True, mode=0o700); _fsync_dir(destination.parent)
    try:
        entries = [*source['databases'].values(), *source['receipts']]
        for entry in entries:
            target = destination / entry['path']; target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            digest = hashlib.sha256(); length = 0
            with (snapshot / entry['path']).open('rb') as origin, target.open('xb') as output:
                os.fchmod(output.fileno(), 0o600)
                for block in iter(lambda: origin.read(1024 * 1024), b''):
                    digest.update(block); length += len(block); output.write(block)
                output.flush(); os.fsync(output.fileno())
            if digest.hexdigest() != entry['sha256'] or length != entry['byte_length']: fail('source_changed')
            _fsync_dir(target.parent)
        info = validate_initial_import_pair(destination)
        with closing(connect(destination / FILES['main'])) as main:
            source_device = main.execute('SELECT device_id FROM local_identity WHERE id=?', (info['owner_id'],)).fetchone()[0]
            if main.execute("SELECT 1 FROM study_session WHERE status IN ('running','paused')").fetchone():
                fail('legacy_timer_active')
        if source_device == device_id: fail('device_reused')
        # Remove old authentication before the migration tool creates backups.
        for filename in FILES.values():
            with closing(connect(destination / filename)) as db:
                db.execute('PRAGMA secure_delete=ON')
                with db:
                    db.execute('DELETE FROM sessions')
                    db.execute('UPDATE local_identity SET device_id=?', (device_id,))
                    if filename == FILES['learning']:
                        from .harness_journal import discard_imported_execution
                        discard_imported_execution(db)
        upgrade = upgrade_learning_database(destination / FILES['learning'], destination / 'backups' / 'initial-import', authorized=True)
        with closing(connect(destination / FILES['learning'])) as db, db:
            for table in ('learning_coach_run', 'learning_commitment_run', 'learning_graph_run', 'learning_session',
                          'learning_coach_reminder', 'study_clock_period'):
                db.execute(f"UPDATE {table} SET execution_device_id=? WHERE execution_device_id=''", (source_device,))
            db.execute('DELETE FROM study_countdown')
            db.execute('UPDATE learning_coach_settings SET enabled=0')
            for row in db.execute('SELECT owner_id,settings_json FROM learning_coach_reminder_settings').fetchall():
                settings = json.loads(row['settings_json']); settings.update(enabled=False, browser_enabled=False)
                db.execute('UPDATE learning_coach_reminder_settings SET settings_json=? WHERE owner_id=?',
                           (json.dumps(settings, ensure_ascii=False), row['owner_id']))
        info = validate_initial_import_pair(destination)
        settings_count = 0
        if 'settings' in source:
            from .initial_import_settings import install_initial_import_settings
            settings_count = install_initial_import_settings(json.loads((snapshot / 'settings.json').read_bytes()),
                info['owner_id'], credential_store_factory(destination / 'runtime' / 'credentials'))
        # A source-side managed erasure during preparation invalidates this review.
        if inspect_initial_import_snapshot(snapshot)['manifest'] != source: fail('source_changed')
        for filename in FILES.values():
            with closing(connect(destination / filename)) as db:
                db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
            with (destination / filename).open('rb') as handle: os.fsync(handle.fileno())
        report = {'format': 'nautilus-initial-import-stage/1', 'source_snapshot_id': source['snapshot_id'],
                  'owner_id': info['owner_id'], 'source_device_id': source_device, 'device_id': device_id,
                  'originals': info['originals'], 'upgrade_status': upgrade['status'],
                  'settings_included': 'settings' in source, 'settings_count': settings_count}
        write_json(destination / 'initial-import.json', report)
        from .initial_import_workspace import seal_initial_import_stage
        return {**report, 'digest': seal_initial_import_stage(destination)}
    except BaseException:
        shutil.rmtree(destination)
        raise
