from contextlib import closing
import sqlite3

import pytest

from app.auth import AuthService
from app.credentials import CredentialStore
from app.db import Database
from app.initial_import_snapshot import create_initial_import_snapshot
from app.initial_import_stage import prepare_initial_import, InitialImportStageError
from app.initial_import_workspace import (review_empty_workspace, activate_initial_import, active_workspace,
    finish_initial_import_startup, rollback_initial_import_startup, selection)
from app.learning_service import LearningService
from app.learning_storage import open_learning_database
from app.purge_storage import directory
from app.sync_access import register_workspace, unregister_workspace
from app.sync_work_unit import WorkspaceGate
from app.sync_storage import SyncStorageError
from test_initial_import_snapshot import source_pair, MIGRATIONS


def empty_phone(base):
    root = base / 'business-workspace'
    with closing(Database(root / 'nautilus.sqlite3', MIGRATIONS)) as main, closing(open_learning_database(root / 'learning.sqlite3')) as learning:
        identity = AuthService(main, 300).ensure_local_identity()
        LearningService(learning).principal(identity)
    return root


def prepared(tmp_path):
    base = tmp_path / 'phone'; root = empty_phone(base)
    review = review_empty_workspace(root)
    with source_pair(tmp_path) as (main, learning):
        snapshot = tmp_path / 'snapshot'
        create_initial_import_snapshot(main.database_path, learning.database_path, snapshot,
            credentials=CredentialStore(tmp_path / 'empty-source-credentials'))
    stage = base / 'imported-workspaces' / ('a' * 32)
    report = prepare_initial_import(snapshot, stage, device_id=review['device_id'])
    return base, root, review, stage, report


def test_whole_workspace_switch_and_failed_first_start_can_return_to_untouched_root(tmp_path):
    base, root, review, stage, report = prepared(tmp_path)
    original = (root / 'nautilus.sqlite3').read_bytes()
    assert active_workspace(base) == root
    activate_initial_import(base, stage, stage_digest=report['digest'], target_review=review)
    assert active_workspace(base) == stage and selection(base)['phase'] == 'pending'
    assert (root / 'nautilus.sqlite3').read_bytes() == original
    assert rollback_initial_import_startup(base)
    assert active_workspace(base) == root
    # Retrying the same fully checked candidate is explicit and keeps old files.
    activate_initial_import(base, stage, stage_digest=report['digest'], target_review=review)
    finish_initial_import_startup(base)
    assert selection(base)['phase'] == 'active' and active_workspace(base) == stage
    assert not rollback_initial_import_startup(base)
    assert (root / 'nautilus.sqlite3').read_bytes() == original


@pytest.mark.parametrize('change', ['conversation', 'settings', 'standard', 'stage'])
def test_confirmation_rechecks_target_and_stage_without_replacing_any_data(tmp_path, change):
    base, root, review, stage, report = prepared(tmp_path)
    if change == 'settings': CredentialStore(root / 'runtime' / 'credentials').set('provider:changed', 'synthetic-new-setting')
    if change == 'conversation':
        with closing(sqlite3.connect(root / 'nautilus.sqlite3')) as db, db:
            owner = db.execute('SELECT id FROM local_identity').fetchone()[0]
            db.execute("INSERT INTO conversation(id,identity_id,title,created_at,updated_at) VALUES ('new',?,'New data','now','now')", (owner,))
    if change == 'standard':
        with closing(sqlite3.connect(root / 'learning.sqlite3')) as db, db:
            db.execute("UPDATE learning_outcome SET object_description='User changed standard'")
    if change == 'stage':
        with closing(sqlite3.connect(stage / 'nautilus.sqlite3')) as db, db:
            db.execute("UPDATE message SET content='Changed after preview'")
    with pytest.raises(InitialImportStageError):
        activate_initial_import(base, stage, stage_digest=report['digest'], target_review=review)
    assert active_workspace(base) == root and selection(base) is None
    assert (root / 'nautilus.sqlite3').exists() and (stage / 'nautilus.sqlite3').exists()


def test_active_host_must_stop_before_workspace_selection_changes(tmp_path):
    base, root, review, stage, report = prepared(tmp_path)
    gate = WorkspaceGate(directory(root / 'nautilus.sqlite3') / 'sync-v3-writer.lock')
    try:
        register_workspace(gate, [root / 'nautilus.sqlite3', root / 'learning.sqlite3'])
        with pytest.raises(SyncStorageError, match='already_open'):
            activate_initial_import(base, stage, stage_digest=report['digest'], target_review=review)
        assert active_workspace(base) == root
    finally:
        unregister_workspace(gate); gate.close()
