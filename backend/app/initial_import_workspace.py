"""Offline, whole-directory selection for a first import; prior stores stay intact."""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory

from .credentials import CredentialStore
from .db import Database
from .initial_import_stage import validate_initial_import_pair, InitialImportStageError
from .learning_service import LearningService
from .learning_storage import open_learning_database
from .purge_storage import directory, write_json
from .sync_access import register_workspace, unregister_workspace
from .sync_restore import _path
from .sync_work_unit import WorkspaceGate

POINTER = 'active-workspace.json'
SEAL = 'initial-import-seal.json'


def fail(reason):
    raise InitialImportStageError('initial_import_' + reason)


def _name(value):
    if type(value) is not str or not re.fullmatch(r'business-workspace|imported-workspaces/[a-f0-9]{32}', value):
        fail('workspace_name')
    return value


def selection(base):
    path = _path(base) / POINTER
    if not path.exists(): return None
    value = json.loads(path.read_bytes())
    if (type(value) is not dict or set(value) != {'version', 'workspace', 'previous', 'phase'}
            or value['version'] != 1 or value['phase'] not in {'pending', 'active'}): fail('workspace_pointer')
    _name(value['workspace']); _name(value['previous'])
    return value


def active_workspace(base):
    base = _path(base); value = selection(base)
    return _path(base / (value['workspace'] if value else 'business-workspace'))


def fingerprint_stage(root):
    root = _path(root); digest = hashlib.sha256()
    for path in sorted(root.rglob('*')):
        _path(path)
        if path.is_dir(): continue
        if not path.is_file(): fail('stage_file_type')
        name = path.relative_to(root).as_posix()
        if name == SEAL: continue
        digest.update(name.encode()); digest.update(b'\0')
        with path.open('rb') as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b''): digest.update(block)
        digest.update(b'\0')
    return digest.hexdigest()


def seal_initial_import_stage(root):
    digest = fingerprint_stage(root)
    write_json(Path(root) / SEAL, {'digest': digest})
    return digest


def _rows(db, table):
    if table == 'sessions': return []
    columns = [row[1] for row in db.execute(f'PRAGMA table_info("{table}")')]
    if table == 'schema_migrations': columns = ['version']
    if table == 'layout_template': columns = [name for name in columns if name not in {'created_at', 'updated_at'}]
    return sorted([tuple(row) for row in db.execute('SELECT '+','.join('"'+c+'"' for c in columns)+' FROM "'+table+'"')], key=repr)


def review_empty_workspace(root, *, credential_store_factory=CredentialStore):
    """Allow only generated identity/session rows and the built-in standards."""
    root = _path(root)
    with closing(sqlite3.connect((root / 'nautilus.sqlite3').as_uri()+'?mode=ro', uri=True)) as main:
        main.row_factory = sqlite3.Row
        identities = main.execute('SELECT * FROM local_identity').fetchall()
        if len(identities) != 1: fail('target_not_empty')
        identity = dict(identities[0])
        if identity['display_name'] != '本地学习者' or identity['timezone'] != 'Asia/Shanghai': fail('target_not_empty')
    if credential_store_factory(root / 'runtime' / 'credentials').names(): fail('target_not_empty')
    for part in ('nautilus.sqlite3', 'learning.sqlite3'):
        if list(directory(root / part).glob('*.json')): fail('target_not_empty')
    digest = hashlib.sha256()
    # Build the same shipped defaults, instead of maintaining another list of
    # all domain tables or assuming that an empty chat list means an empty app.
    with TemporaryDirectory(prefix='.import-empty-', dir=root.parent) as temporary:
        expected_main = Database(Path(temporary) / 'main.sqlite3', Path(__file__).with_name('migrations'))
        expected_learning = open_learning_database(Path(temporary) / 'learning.sqlite3')
        try:
            with expected_main.transaction() as db:
                db.execute('INSERT INTO local_identity VALUES (?,?,?,?,?,?)', tuple(identity.values()))
            LearningService(expected_learning).principal(identity)
            for filename, expected in (('nautilus.sqlite3', expected_main), ('learning.sqlite3', expected_learning)):
                with closing(sqlite3.connect((root / filename).as_uri()+'?mode=ro', uri=True)) as actual:
                    tables = {r[0] for r in actual.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
                    expected_tables = {r[0] for r in expected.connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
                    if tables != expected_tables: fail('target_not_empty')
                    for table in sorted(tables):
                        rows, defaults = _rows(actual, table), _rows(expected.connection, table)
                        if rows != defaults and (rows or table in {'schema_migrations', 'layout_template'}): fail('target_not_empty')
                        digest.update(json.dumps([filename, table, rows], ensure_ascii=False).encode())
        finally:
            expected_main.close(); expected_learning.close()
    return {'owner_id': identity['id'], 'device_id': identity['device_id'], 'digest': digest.hexdigest()}


def activate_initial_import(base, stage, *, stage_digest, target_review, credential_store_factory=CredentialStore):
    """Called after stopping the old host; publish one fsynced directory pointer."""
    base, stage = _path(base), _path(stage)
    name = _name(stage.relative_to(base).as_posix())
    if name == 'business-workspace': fail('stage_location')
    old = active_workspace(base)
    if old == stage: fail('already_active')
    gate = WorkspaceGate(directory(old / 'nautilus.sqlite3') / 'sync-v3-writer.lock')
    try:
        register_workspace(gate, [old / 'nautilus.sqlite3', old / 'learning.sqlite3'])
        with gate.lock:
            current = review_empty_workspace(old, credential_store_factory=credential_store_factory)
            if current != target_review: fail('target_changed')
            seal = json.loads((stage / SEAL).read_bytes())
            if seal != {'digest': stage_digest} or fingerprint_stage(stage) != stage_digest: fail('stage_changed')
            report = json.loads((stage / 'initial-import.json').read_bytes())
            if not report.get('settings_included') or report['device_id'] != current['device_id']: fail('stage_not_ready')
            validate_initial_import_pair(stage)
            # Validation must be observational: a changed stage needs a new review.
            if fingerprint_stage(stage) != stage_digest: fail('stage_changed')
            write_json(base / POINTER, {'version': 1, 'workspace': name,
                       'previous': old.relative_to(base).as_posix(), 'phase': 'pending'})
    finally:
        unregister_workspace(gate); gate.close()
    return stage


def finish_initial_import_startup(base):
    value = selection(base)
    if value and value['phase'] == 'pending':
        write_json(_path(base) / POINTER, {**value, 'phase': 'active'})


def rollback_initial_import_startup(base):
    """Only a not-yet-exposed initial startup may return to the untouched root."""
    value = selection(base)
    if value and value['phase'] == 'pending':
        write_json(_path(base) / POINTER, {'version': 1, 'workspace': value['previous'],
                   'previous': value['previous'], 'phase': 'active'})
        return True
    return False
