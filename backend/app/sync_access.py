"""Share the workspace recovery gate with raw, offline database operations.

Lock addresses come only from the supplied database paths. A database's stored
paths or payloads never grant access to another file or workspace.
"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import closing, contextmanager
from pathlib import Path

from .purge_storage import directory
from .sync_storage import SyncStorageError
from .sync_work_unit import WorkspaceGate


_registry_lock = threading.RLock()
_workspaces: dict[Path, WorkspaceGate] = {}
_local = threading.local()


def _path(path: Path) -> Path:
    return path.expanduser().resolve()


def _lock_path(path: Path) -> Path:
    return directory(path) / "sync-v3-writer.lock"


def register_workspace(gate: WorkspaceGate, database_paths) -> None:
    """Acquire all supplied database locks before making the gate discoverable."""
    paths = {_path(path) for path in database_paths}
    # Always acquire gate before registry; readers release registry before
    # entering gate.access(), including nested reads inside an offline owner.
    with gate.lock, _registry_lock:
        if gate.closed:
            raise SyncStorageError("sync_workspace_closed")
        for path in paths:
            previous = _workspaces.get(path)
            if previous is not None and previous is not gate and not previous.closed:
                raise SyncStorageError("sync_workspace_already_open")
        for path in sorted(paths):
            gate.add_path(_lock_path(path))
        for path in paths:
            _workspaces[path] = gate


def unregister_workspace(gate: WorkspaceGate) -> None:
    """Remove lookup entries; the owner separately closes its lifetime gate."""
    with _registry_lock:
        for path in [path for path, current in _workspaces.items() if current is gate]:
            del _workspaces[path]


def _pending_recovery(path: Path) -> None:
    from .sync_restore import assert_restore_ready
    assert_restore_ready(path)
    # Missing files retain the calling operation's existing missing-file rules.
    # mode=ro never creates a database while inspecting only coordinator state.
    if not path.exists():
        return
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as connection:
        tables = {row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name IN ('sync_group','sync_receive_group','sync_local_group','sync_settings_file_plan')"
        )}
        for table, state in (("sync_group", "planned"), ("sync_receive_group", "applying"),
                             ("sync_local_group", "planned")):
            if table in tables and connection.execute(
                f"SELECT 1 FROM {table} WHERE state=? LIMIT 1", (state,)
            ).fetchone():
                raise SyncStorageError("sync_recovery_required")
        if "sync_settings_file_plan" in tables and connection.execute(
            "SELECT 1 FROM sync_settings_file_plan LIMIT 1"
        ).fetchone():
            raise SyncStorageError("sync_recovery_required")


@contextmanager
def database_access(path: Path, *, write: bool = False):
    """Read through an online gate or exclusively own an offline database.

    Only this thread's temporary offline ownership permits nested maintenance
    writes. A registered service must be stopped before offline writes proceed.
    """
    path = _path(path)
    with _registry_lock:
        gate = _workspaces.get(path)
        if gate is not None and gate.closed:
            del _workspaces[path]
            gate = None
    owned = getattr(_local, "offline_gates", set())
    if gate is not None:
        if write and gate not in owned:
            raise SyncStorageError("sync_offline_write_requires_stopped_workspace")
        with gate.access():
            yield
        return

    gate = WorkspaceGate(_lock_path(path))
    try:
        _pending_recovery(path)
        gate.ready = True
        register_workspace(gate, [path])
        owned.add(gate)
        _local.offline_gates = owned
        with gate.access():
            yield
    finally:
        owned.discard(gate)
        unregister_workspace(gate)
        gate.close()
