"""Synthetic file/process checks for online and offline workspace access."""
import os
import sqlite3
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from app.learning_production import (
    ProductionLearningDatabaseError,
    create_learning_backup,
    inspect_learning_database,
    restore_learning_backup,
    upgrade_learning_database,
)
from app.learning_storage import open_learning_database
from app.purge_storage import directory
from app.sync_access import database_access, register_workspace, unregister_workspace
from app.sync_storage import SyncStorageError
from app.sync_work_unit import WorkspaceGate


def lock_path(path):
    return directory(path) / "sync-v3-writer.lock"


@pytest.fixture
def learning_path(tmp_path):
    path = tmp_path / "learning.sqlite3"
    open_learning_database(path).close()
    return path


@pytest.fixture
def live_workspace(learning_path):
    gate = WorkspaceGate(lock_path(learning_path.with_name("main.sqlite3")))
    register_workspace(gate, [learning_path.with_name("main.sqlite3"), learning_path])
    try:
        yield gate, learning_path
    finally:
        unregister_workspace(gate)
        gate.close()


def test_online_inspection_and_backup_share_recovery_gate(live_workspace, tmp_path):
    gate, path = live_workspace
    for read in (
        lambda: inspect_learning_database(path),
        lambda: create_learning_backup(path, tmp_path / "backups", label="online"),
    ):
        with pytest.raises(SyncStorageError, match="sync_recovery_required"):
            read()
    assert not (tmp_path / "backups").exists()
    gate.ready = True
    assert inspect_learning_database(path)["up_to_date"]
    backup, _, inspection = create_learning_backup(path, tmp_path / "backups", label="online")
    assert backup.is_file() and inspection["integrity_check"] == "ok"


def test_online_read_waits_for_workspace_operation(live_workspace):
    gate, path = live_workspace
    gate.ready = True
    attempted = threading.Event()
    entered = threading.Event()

    def read():
        attempted.set()
        with database_access(path):
            entered.set()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with gate.lock:
            task = pool.submit(read)
            assert attempted.wait(2)
            assert not entered.wait(0.05)
        task.result(timeout=2)
    assert entered.is_set()


@pytest.mark.parametrize("operation", ["restore", "upgrade"])
def test_online_maintenance_write_requires_stopped_workspace(live_workspace, tmp_path, operation):
    gate, path = live_workspace
    gate.ready = True
    backup, _, _ = create_learning_backup(path, tmp_path / "backups", label="before")
    before = path.read_bytes()
    with pytest.raises(SyncStorageError, match="sync_offline_write_requires_stopped_workspace"):
        if operation == "restore":
            restore_learning_backup(backup, path)
        else:
            upgrade_learning_database(path, tmp_path / "backups", authorized=True)
    assert path.read_bytes() == before
    assert not list(tmp_path.glob(".learning.sqlite3.restore-*"))


def test_restore_reads_online_source_through_its_gate(live_workspace, tmp_path):
    gate, source = live_workspace
    target = tmp_path / "restored.sqlite3"
    with pytest.raises(SyncStorageError, match="sync_recovery_required"):
        restore_learning_backup(source, target, allow_missing_current=True)
    assert not target.exists()
    gate.ready = True
    restored = restore_learning_backup(source, target, allow_missing_current=True)
    assert restored["integrity_check"] == "ok"
    assert inspect_learning_database(target)["up_to_date"]


def test_second_process_cannot_read_registered_learning_file(live_workspace):
    gate, path = live_workspace
    gate.ready = True
    script = """
import sys
from pathlib import Path
from app.sync_access import database_access
from app.sync_storage import SyncStorageError
try:
    with database_access(Path(sys.argv[1])):
        raise AssertionError('opened a live database')
except SyncStorageError as error:
    assert str(error) == 'sync_workspace_already_open'
"""
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).parents[1])}
    result = subprocess.run([sys.executable, "-c", script, str(path)], env=env,
                            capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("table,state", [("sync_group", "planned"), ("sync_receive_group", "applying"),
                                       ("sync_local_group", "planned")])
def test_pending_metadata_blocks_offline_read_and_releases_lock(learning_path, table, state):
    with sqlite3.connect(learning_path) as connection:
        connection.execute(f"CREATE TABLE {table}(state TEXT, plan_cipher BLOB)")
        connection.execute(f"INSERT INTO {table} VALUES (?,?)", (state, b"unreadable private plan"))
    with pytest.raises(SyncStorageError, match="sync_recovery_required"):
        inspect_learning_database(learning_path)
    probe = WorkspaceGate(lock_path(learning_path))
    probe.close()


def test_pending_settings_file_plan_blocks_offline_access(learning_path):
    with sqlite3.connect(learning_path) as connection:
        connection.execute("CREATE TABLE sync_settings_file_plan(token TEXT, previous_sha256 TEXT, next_sha256 TEXT)")
        connection.execute("INSERT INTO sync_settings_file_plan VALUES (?,?,?)", ("pending", "0" * 64, "1" * 64))
    with pytest.raises(SyncStorageError, match="sync_recovery_required"):
        inspect_learning_database(learning_path)
    with sqlite3.connect(learning_path) as connection:
        connection.execute("DELETE FROM sync_settings_file_plan")
    assert inspect_learning_database(learning_path)["integrity_check"] == "ok"


def test_invalid_coordinator_metadata_fails_closed_and_releases_lock(learning_path):
    with sqlite3.connect(learning_path) as connection:
        connection.execute("CREATE TABLE sync_group(plan_cipher BLOB)")
    with pytest.raises(sqlite3.OperationalError):
        inspect_learning_database(learning_path)
    probe = WorkspaceGate(lock_path(learning_path))
    probe.close()


def test_offline_maintenance_reuses_gate_for_nested_backup_and_inspection(learning_path, tmp_path):
    with database_access(learning_path, write=True):
        assert inspect_learning_database(learning_path)["up_to_date"]
        with database_access(learning_path, write=True):
            backup, _, inspected = create_learning_backup(learning_path, tmp_path / "backups", label="nested")
        assert inspected["integrity_check"] == "ok"
        restored = restore_learning_backup(backup, learning_path)
        assert restored["integrity_check"] == "ok"
        assert upgrade_learning_database(learning_path, tmp_path / "backups", authorized=True)["status"] == "already_up_to_date"
    with database_access(learning_path, write=True):
        pass


def test_other_thread_cannot_claim_offline_owner_write_privilege(learning_path):
    with database_access(learning_path, write=True):
        with ThreadPoolExecutor(max_workers=1) as pool:
            def write():
                with database_access(learning_path, write=True):
                    pytest.fail("inherited another thread's offline ownership")
            task = pool.submit(write)
            with pytest.raises(SyncStorageError, match="sync_offline_write_requires_stopped_workspace"):
                task.result(timeout=2)


def test_offline_failure_unregisters_and_releases_writer_lock(learning_path):
    with pytest.raises(RuntimeError, match="synthetic failure"):
        with database_access(learning_path):
            raise RuntimeError("synthetic failure")
    probe = WorkspaceGate(lock_path(learning_path))
    probe.close()
    # A leaked live registry entry would reject the following write.
    with database_access(learning_path, write=True):
        pass


def test_workspace_gate_deduplicates_and_releases_both_database_locks(tmp_path):
    first, second = tmp_path / "first.lock", tmp_path / "second.lock"
    gate = WorkspaceGate(first)
    gate.add_path(first.parent / "." / first.name)
    gate.add_path(second)
    for path in (first, second):
        with pytest.raises(SyncStorageError, match="sync_workspace_already_open"):
            WorkspaceGate(path)
    gate.close()
    for path in (first, second):
        probe = WorkspaceGate(path)
        probe.close()
    with pytest.raises(SyncStorageError, match="sync_workspace_closed"):
        gate.add_path(first)


def test_failed_add_path_closes_new_handle_and_preserves_old_lock(tmp_path, monkeypatch):
    import app.sync_work_unit as module

    first, second = tmp_path / "first.lock", tmp_path / "second.lock"
    gate = WorkspaceGate(first)
    captured = []
    original = module.fcntl.flock

    def fail(handle, operation):
        captured.append(handle)
        raise BlockingIOError("synthetic lock failure")

    monkeypatch.setattr(module.fcntl, "flock", fail)
    try:
        with pytest.raises(SyncStorageError, match="sync_workspace_already_open"):
            gate.add_path(second)
        assert captured[0].closed
        monkeypatch.setattr(module.fcntl, "flock", original)
        with pytest.raises(SyncStorageError, match="sync_workspace_already_open"):
            WorkspaceGate(first)
        gate.add_path(second)
    finally:
        gate.close()
    probe = WorkspaceGate(second)
    probe.close()


def test_missing_inspection_keeps_existing_error_and_does_not_create_database(tmp_path):
    path = tmp_path / "missing" / "learning.sqlite3"
    with pytest.raises(ProductionLearningDatabaseError, match="learning database does not exist"):
        inspect_learning_database(path)
    assert not path.parent.exists()
