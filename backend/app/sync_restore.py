"""Consistent V3 business-database snapshots and offline pair restoration.

The trusted host supplies target paths and public device/owner bindings. Neither
snapshots nor restore intents copy credentials, pairing authority or the external
purge ledger. An unfinished intent blocks ordinary opens. Only the explicit
thread-local recovery startup may construct a runtime before finish_restore.
"""
from __future__ import annotations

from contextlib import closing, contextmanager, ExitStack
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import threading
from uuid import uuid4

from .purge_storage import directory, register_backup, storage_lock, unregister_missing_backup
from .sync_access import database_access, register_workspace, unregister_workspace
from .sync_canonical import encode, parse
from .sync_storage import SyncStorageError, validate_sync_schema
from .sync_work_unit import WorkspaceGate


_PARTS = ("main", "learning")
_BINDING = {"main_path", "learning_path", "workspace_id", "device_id", "transport_device_id", "owner_mapping"}
_MANIFEST = {"format", "snapshot_id", "created_at", "workspace_id", "device_id", "transport_device_id", "owner_mapping", "actor_id", "databases"}
_INTENT = {"version", "restore_id", "binding", "actor_id", "snapshot_id", "stages", "phase"}
_PHASES = ("prepared", "installed", "complete")
_startup = threading.local()


def _fail(code):
    raise SyncStorageError("sync_restore_" + code)


def _identity(value):
    return type(value) is str and bool(value)


def _hash(value):
    return type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _path(value):
    path = Path(value).expanduser().absolute()
    for ancestor in (path, *path.parents):
        try:
            if stat.S_ISLNK(ancestor.lstat().st_mode):
                _fail("unsafe_path")
        except FileNotFoundError:
            pass
    if "diagnostic-backups" in path.parts:
        _fail("unsafe_path")
    return path.resolve()


def _private(path, *, directory=False, strict=True):
    info = path.lstat()
    kind = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
    if (not kind or info.st_uid != os.geteuid() or not directory and info.st_nlink != 1
            or strict and stat.S_IMODE(info.st_mode) != (0o700 if directory else 0o600)
            or not strict and info.st_mode & 0o022):
        _fail("unsafe_path")
    return info


def _fsync_dir(path):
    handle = os.open(path, os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0))
    try:
        os.fsync(handle)
    finally:
        os.close(handle)


def _mkdir(path):
    path = _path(path)
    if not path.exists():
        if not path.parent.exists():
            _mkdir(path.parent)
        path.mkdir(mode=0o700)
        _fsync_dir(path.parent)
    _private(path, directory=True)
    return path


def _write_json(path, value):
    _mkdir(path.parent)
    if path.exists():
        _private(path)
    temporary = path.with_name(path.name + ".tmp-" + uuid4().hex)
    handle = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        with os.fdopen(handle, "wb") as target:
            target.write(encode(value)); target.flush(); os.fsync(target.fileno())
        os.replace(temporary, path)
        _fsync_dir(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


def _read_json(path):
    _path(path); _private(path)
    handle = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(handle, "rb") as source:
        return parse(source.read())


def _file(path, *, strict=True):
    _path(path); _private(path, strict=strict)
    digest = hashlib.sha256(); length = 0
    handle = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(handle, "rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block); length += len(block)
    return dict(sha256=digest.hexdigest(), byte_length=length)


def _paths(value):
    return {part: Path(value[part + "_path"]) for part in _PARTS}


def _binding(value):
    if (type(value) is not dict or set(value) != _BINDING
            or any(not _identity(value[key]) for key in ("workspace_id", "device_id", "transport_device_id"))
            or type(value["owner_mapping"]) is not dict or not value["owner_mapping"]
            or any(not _identity(key) or not _identity(item) for key, item in value["owner_mapping"].items())
            or len(set(value["owner_mapping"].values())) != len(value["owner_mapping"])):
        _fail("binding")
    result = deepcopy(value)
    for part in _PARTS:
        result[part + "_path"] = str(_path(value[part + "_path"]))
    paths = list(_paths(result).values())
    if paths[0] == paths[1] or all(path.exists() for path in paths) and os.path.samefile(*paths):
        _fail("binding")
    return result


def binding(runtime):
    """Capture only trusted paths/public identity before stopping the host."""
    return _binding(dict(main_path=str(runtime.databases["main"].database_path),
                         learning_path=str(runtime.databases["learning"].database_path),
                         workspace_id=runtime.workspace, device_id=runtime.device,
                         transport_device_id=runtime.purges.ledger.device_id,
                         owner_mapping=runtime.owner_mapping))


def _root(path):
    return directory(path) / "sync-v3-restore"


def _intent_path(path):
    return _root(path) / "intent.json"


def assert_restore_ready(database_path):
    """Lead hook: call before ordinary SQLite inspection or workspace opening."""
    path = _path(database_path)
    if path in getattr(_startup, "paths", set()):
        return
    intent = _intent_path(path)
    if intent.exists() or intent.is_symlink():
        _fail("recovery_required")


@contextmanager
def _offline(value):
    paths = _paths(value)
    gate = WorkspaceGate(directory(paths["main"]) / "sync-v3-writer.lock")
    try:
        register_workspace(gate, paths.values())
        with gate.lock:
            yield gate
    finally:
        unregister_workspace(gate)
        gate.close()


def _inspect(path, part, current, *, actor=None, snapshot=False):
    _path(path); _private(path, strict=snapshot)
    if snapshot:
        for suffix in ("-wal", "-shm", "-journal"):
            sidecar = Path(str(path) + suffix)
            if sidecar.exists() and sidecar.stat().st_size:
                _fail("snapshot_sidecar")
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as c:
            if c.execute("PRAGMA integrity_check").fetchone() != ("ok",) or c.execute("PRAGMA foreign_key_check").fetchone() is not None:
                _fail("integrity")
            validate_sync_schema(c)
            rows = c.execute("SELECT workspace_id,actor_id,device_id,partition,next_seq FROM sync_identity").fetchall()
            if (len(rows) != 1 or rows[0][0] != current["workspace_id"] or rows[0][2] != current["device_id"]
                    or rows[0][3] != part or actor is not None and rows[0][1] != actor
                    or dict(c.execute("SELECT local_owner,workspace_owner FROM sync_owner_map")) != current["owner_mapping"]):
                _fail("identity")
            for table, state in (("sync_group", "planned"), ("sync_receive_group", "applying"), ("sync_local_group", "planned")):
                if c.execute("SELECT 1 FROM " + table + " WHERE state=? LIMIT 1", (state,)).fetchone():
                    _fail("source_recovery_required")
            if c.execute("SELECT 1 FROM sync_settings_file_plan LIMIT 1").fetchone():
                _fail("source_recovery_required")
            migrations = Path(__file__).with_name("migrations")
            expected = [path.stem for path in sorted(migrations.glob("*.sql")) if (int(path.name[:3]) <= 10) == (part == "main")]
            if [row[0] for row in c.execute("SELECT version FROM schema_migrations ORDER BY version")] != expected:
                _fail("schema")
            return dict(actor_id=rows[0][1], next_seq=rows[0][4], journal_entries=c.execute("SELECT count(*) FROM sync_journal").fetchone()[0])
    except sqlite3.DatabaseError as error:
        raise SyncStorageError("sync_restore_database") from error


def _closed_backup(source, target):
    target.touch(mode=0o600, exist_ok=False)
    with closing(sqlite3.connect(target)) as c:
        source.backup(c)
        c.execute("PRAGMA journal_mode=DELETE")
        c.execute("PRAGMA synchronous=FULL")
    handle = os.open(target, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    try:
        os.fsync(handle)
    finally:
        os.close(handle)
    _fsync_dir(target.parent)


def create_snapshot(runtime, destination):
    """Take both backups during one workspace barrier, registering each copy."""
    current = binding(runtime); destination = _path(destination)
    with runtime.access(), ExitStack() as stack:
        if destination.exists() or any(db.connection.in_transaction for db in runtime.databases.values()):
            _fail("destination_busy")
        destination = _mkdir(destination)
        files = {}
        for part, path in _paths(current).items():
            stack.enter_context(storage_lock(path))
            backup = destination / (part + ".sqlite3")
            register_backup(path, backup)
            _closed_backup(runtime.databases[part].connection, backup)
            _inspect(backup, part, current, actor=runtime.actor, snapshot=True)
            files[part] = dict(file=backup.name, **_file(backup))
        value = dict(format="nautilus-pair-snapshot/1", snapshot_id=uuid4().hex,
                     created_at=datetime.now(timezone.utc).isoformat(),
                     workspace_id=current["workspace_id"], device_id=current["device_id"],
                     transport_device_id=current["transport_device_id"], owner_mapping=current["owner_mapping"],
                     actor_id=runtime.actor, databases=files)
        path = destination / "manifest.json"
        _write_json(path, value)
        return dict(manifest_path=str(path), manifest=value)


def _pair_manifest(manifest_path, current):
    manifest_path = _path(manifest_path)
    _private(manifest_path.parent, directory=True)
    try:
        value = _read_json(manifest_path)
    except (ValueError, UnicodeError, sqlite3.DatabaseError):
        _fail("pair_manifest_required")
    if (type(value) is not dict or set(value) != _MANIFEST or value["format"] != "nautilus-pair-snapshot/1"
            or any(not _identity(value[key]) for key in ("snapshot_id", "created_at", "actor_id"))
            or type(value["databases"]) is not dict or set(value["databases"]) != set(_PARTS)):
        _fail("pair_manifest_required")
    for field in ("workspace_id", "device_id", "transport_device_id", "owner_mapping"):
        if value[field] != current[field]:
            _fail("foreign_backup")
    for part in _PARTS:
        item = value["databases"][part]
        if (type(item) is not dict or set(item) != {"file", "sha256", "byte_length"}
                or item["file"] != part + ".sqlite3" or not _hash(item["sha256"])
                or type(item["byte_length"]) is not int or item["byte_length"] <= 0):
            _fail("pair_manifest_required")
    return value


def refresh_managed_snapshot_manifests(current_binding, backup_paths):
    """Refresh pair hashes only after all supplied managed copies were scrubbed.

    Call outside individual purge storage locks. A pair must include both
    separately registered database files in backup_paths; unrelated legacy
    single-file backups and restore staging without a pair manifest are skipped.
    This updates integrity metadata, never certifies that erasure was performed.
    """
    current = _binding(current_binding)
    if not isinstance(backup_paths, (list, tuple, set, frozenset)):
        _fail("registered_backup_required")
    supplied = {_path(path) for path in backup_paths}
    targets = _paths(current)
    with ExitStack() as stack:
        for path in targets.values():
            stack.enter_context(storage_lock(path))
        registered = {}
        for part, target in targets.items():
            catalogue = directory(target) / 'backups.json'
            entries = _read_json(catalogue) if catalogue.exists() or catalogue.is_symlink() else []
            if type(entries) is not list or any(not _identity(path) for path in entries):
                _fail('registered_backup_required')
            registered[part] = {_path(path) for path in entries}
        if not supplied <= set().union(*registered.values()):
            _fail("registered_backup_required")
        for path in supplied:
            _private(path)
            if any(path == target or os.path.samefile(path, target) for target in targets.values()):
                _fail("backup_alias")
        refreshed = []
        for root in sorted({path.parent for path in supplied if path.name in {part + '.sqlite3' for part in _PARTS}}):
            manifest = root / 'manifest.json'
            if not manifest.exists() and not manifest.is_symlink():
                continue
            files = {part: _path(root / (part + '.sqlite3')) for part in _PARTS}
            if any(path not in supplied or path not in registered[part] for part, path in files.items()):
                _fail("incomplete_pair")
            value = _pair_manifest(manifest, current)
            for part, path in files.items():
                _inspect(path, part, current, actor=value['actor_id'], snapshot=True)
                value['databases'][part].update(_file(path))
            _write_json(manifest, value)
            refreshed.append(str(manifest))
        return refreshed


def _snapshot(manifest_path, current):
    manifest_path = _path(manifest_path)
    value = _pair_manifest(manifest_path, current)
    files, inspected = {}, {}
    targets = _paths(current)
    for part in _PARTS:
        item = value['databases'][part]
        path = _path(manifest_path.parent / item["file"])
        if any(path == target or target.exists() and os.path.samefile(path, target) for target in targets.values()):
            _fail("backup_alias")
        if _file(path) != {key: item[key] for key in ("sha256", "byte_length")}:
            _fail("backup_changed")
        inspected[part] = _inspect(path, part, current, actor=value["actor_id"], snapshot=True)
        files[part] = path
    return value, files, inspected


def _preview(manifest_path, current):
    value, files, inspected = _snapshot(manifest_path, current)
    live, impact = {}, {}
    for part, path in _paths(current).items():
        metadata = _inspect(path, part, current)
        live[part] = dict(database=_file(path, strict=False), metadata=metadata)
        wal = Path(str(path) + "-wal")
        live[part]["wal"] = _file(wal, strict=False) if wal.exists() else None
        impact[part] = dict(snapshot_bytes=value["databases"][part]["byte_length"],
                            current_journal_entries=metadata["journal_entries"], snapshot_journal_entries=inspected[part]["journal_entries"])
    if len({live[part]["metadata"]["actor_id"] for part in _PARTS}) != 1:
        _fail("identity")
    control = directory(_paths(current)["main"]) / "sync-v3-control" / "ledger.json"
    digest = hashlib.sha256(encode(dict(manifest=value, binding=current, current=live,
                                       control=_file(control) if control.exists() else None))).hexdigest()
    return dict(digest=digest, impact=dict(snapshot_id=value["snapshot_id"], workspace_id=current["workspace_id"],
                                         new_actor_required=True, partitions=impact)), value, files


def preview_restore(pair_manifest, current_binding):
    current = _binding(current_binding)
    with ExitStack() as stack:
        for path in _paths(current).values():
            assert_restore_ready(path)
            stack.enter_context(database_access(path))
        result, _, _ = _preview(pair_manifest, current)
        return result


def _stage_path(current, part, restore_id):
    return _root(_paths(current)[part]) / "staging" / restore_id / (part + ".sqlite3")


def _intent(current):
    copies = []
    for path in _paths(current).values():
        candidate = _intent_path(path)
        if candidate.exists() or candidate.is_symlink():
            value = _read_json(candidate)
            if (type(value) is not dict or set(value) != _INTENT or type(value["version"]) is not int or value["version"] != 1
                    or value["binding"] != current or value["phase"] not in _PHASES
                    or not _identity(value["actor_id"]) or not _identity(value["snapshot_id"])
                    or type(value["restore_id"]) is not str or re.fullmatch(r"[a-f0-9]{32}", value["restore_id"]) is None
                    or type(value["stages"]) is not dict or set(value["stages"]) != set(_PARTS)):
                _fail("intent")
            for part, item in value["stages"].items():
                if (type(item) is not dict or set(item) != {"sha256", "byte_length"} or not _hash(item["sha256"])
                        or type(item["byte_length"]) is not int or item["byte_length"] <= 0):
                    _fail("intent")
            copies.append(value)
    if not copies:
        return None
    core = {key: item for key, item in copies[0].items() if key != "phase"}
    if any({key: item for key, item in copy.items() if key != "phase"} != core for copy in copies):
        _fail("intent_collision")
    result = copies[0]
    result["phase"] = max((copy["phase"] for copy in copies), key=_PHASES.index)
    return result


def _save_intent(value):
    for path in _paths(value["binding"]).values():
        _write_json(_intent_path(path), value)


def _stage(source, target, part, current, actor, expected):
    _mkdir(target.parent)
    register_backup(_paths(current)[part], target)
    handle = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(handle, "wb") as output, os.fdopen(os.open(source, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)), "rb") as incoming:
        shutil.copyfileobj(incoming, output, length=1024 * 1024)
        output.flush(); os.fsync(output.fileno())
    if _file(target) != expected:
        _fail("backup_changed")
    _inspect(target, part, current, snapshot=True)
    with closing(sqlite3.connect(target)) as c:
        c.execute("PRAGMA journal_mode=DELETE"); c.execute("PRAGMA synchronous=FULL")
        if c.execute("SELECT 1 FROM sync_journal WHERE actor_id=? LIMIT 1", (actor,)).fetchone():
            _fail("actor_collision")
        c.execute("UPDATE sync_identity SET actor_id=?,next_seq=1", (actor,)); c.commit()
    _inspect(target, part, current, actor=actor, snapshot=True)
    handle = os.open(target, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    try:
        os.fsync(handle)
    finally:
        os.close(handle)
    _fsync_dir(target.parent)
    return _file(target)


def _prune_staging(current):
    """No intent exists: only abandoned host-generated staging jobs can remain."""
    for part, path in _paths(current).items():
        root = _root(path) / "staging"
        if not root.exists():
            continue
        _path(root); _private(root, directory=True)
        for job in root.iterdir():
            _private(job, directory=True)
            if re.fullmatch(r"[0-9a-f]{32}", job.name) is None:
                _fail("unsafe_path")
            stage = job / (part + ".sqlite3")
            allowed = {stage.name + suffix for suffix in ("", "-wal", "-shm", "-journal")}
            for file in job.iterdir():
                if file.name not in allowed:
                    _fail("unsafe_path")
                _private(file); file.unlink()
            _fsync_dir(job)
            unregister_missing_backup(path, stage)
            job.rmdir(); _fsync_dir(root)


def _clear_wal(path):
    _private(path, strict=False)
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True)) as c:
        if c.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] != 0:
            _fail("database_busy")
    for suffix in ("-wal", "-shm", "-journal"):
        candidate = Path(str(path) + suffix)
        if candidate.exists():
            _private(candidate, strict=False)
            if suffix != "-shm" and candidate.stat().st_size:
                _fail("database_busy")
            candidate.unlink()
    _fsync_dir(path.parent)


def _roll_forward(value, fault):
    current = value["binding"]
    if value["phase"] == "prepared":
        # Validate BOTH available staging/installed files before replacing either.
        for part, path in _paths(current).items():
            stage = _stage_path(current, part, value["restore_id"])
            candidate = stage if stage.exists() else path
            if _file(candidate) != value["stages"][part]:
                _fail("staging_changed")
            _inspect(candidate, part, current, actor=value["actor_id"], snapshot=True)
        _save_intent(value)
        for part, path in _paths(current).items():
            stage = _stage_path(current, part, value["restore_id"])
            if stage.exists():
                _clear_wal(path)
                os.replace(stage, path); _fsync_dir(path.parent); _fsync_dir(stage.parent)
            fault("replaced_" + part)
        value["phase"] = "installed"
        _save_intent(value)
    # Replacement consumed these copies. Retire their missing catalogue entries
    # before purge recovery, which correctly refuses any missing managed copy.
    # Purging may have catalogued a copy in either partition, so check both.
    for path in _paths(current).values():
        for part in _PARTS:
            unregister_missing_backup(path, _stage_path(current, part, value["restore_id"]))
    for part, path in _paths(current).items():
        _inspect(path, part, current, actor=value["actor_id"])
    return dict(actor_id=value["actor_id"], recovery_required=value["phase"] != "complete")


def restore(pair_manifest, current_binding, *, expected_digest, fault=None):
    """Offline replacement only; finish_restore is required before serving reads."""
    current = _binding(current_binding); fault = fault or (lambda _: None)
    if not _hash(expected_digest):
        _fail("digest")
    with _offline(current), ExitStack() as stack:
        for path in _paths(current).values():
            if _intent_path(path).exists() or _intent_path(path).is_symlink():
                _fail("recovery_required")
            stack.enter_context(storage_lock(path))
        _prune_staging(current)
        preview, manifest, files = _preview(pair_manifest, current)
        if preview["digest"] != expected_digest:
            _fail("preview_changed")
        value = dict(version=1, restore_id=uuid4().hex, binding=current, actor_id="restore-" + uuid4().hex,
                     snapshot_id=manifest["snapshot_id"], stages={}, phase="prepared")
        for part in _PARTS:
            expected = {key: manifest["databases"][part][key] for key in ("sha256", "byte_length")}
            value["stages"][part] = _stage(files[part], _stage_path(current, part, value["restore_id"]), part, current, value["actor_id"], expected)
        _save_intent(value)
        fault("intent_durable")
        return _roll_forward(value, fault)


def recover_restore(current_binding, *, fault=None):
    """Roll forward an already confirmed restore after process interruption."""
    current = _binding(current_binding)
    with _offline(current), ExitStack() as stack:
        for path in _paths(current).values():
            stack.enter_context(storage_lock(path))
        value = _intent(current)
        if value is None:
            _fail("intent_required")
        result = _roll_forward(value, fault or (lambda _: None))
        if value["phase"] == "complete":
            _cleanup(value)
        return result


@contextmanager
def recovery_startup(current_binding):
    """Explicit pair-scoped, current-thread readiness exception; no lock bypass."""
    current = _binding(current_binding); value = _intent(current)
    if value is None or value["phase"] == "prepared":
        _fail("offline_recovery_required")
    for part, path in _paths(current).items():
        _inspect(path, part, current, actor=value["actor_id"])
    previous = getattr(_startup, "paths", set())
    _startup.paths = previous | set(_paths(current).values())
    try:
        yield value["actor_id"]
    finally:
        _startup.paths = previous


def _cleanup(value):
    current = value["binding"]
    for part, path in _paths(current).items():
        stage = _stage_path(current, part, value["restore_id"])
        if stage.exists():
            _private(stage); stage.unlink(); _fsync_dir(stage.parent)
        unregister_missing_backup(path, stage)
        if stage.parent.exists() and not list(stage.parent.iterdir()):
            stage.parent.rmdir(); _fsync_dir(stage.parent.parent)
    for path in _paths(current).values():
        marker = _intent_path(path)
        marker.unlink(missing_ok=True); _fsync_dir(marker.parent)


def finish_restore(runtime):
    """Call in the runtime factory before exposing its services or gate."""
    current = binding(runtime)
    with runtime.internal(), ExitStack() as stack:
        runtime.gate.ready = False
        value = _intent(current)
        if value is None or value["phase"] == "prepared" or runtime.actor != value["actor_id"]:
            _fail("offline_recovery_required")
        try:
            runtime.purges.recover()
        finally:
            runtime.gate.ready = False
        for part, path in _paths(current).items():
            info = _inspect(path, part, current, actor=value["actor_id"])
            if info["next_seq"] != 1:
                _fail("actor_used_before_ready")
        for fence in runtime.purges.all_fences():
            if not any(row["device_id"] == current["transport_device_id"] and row["status"] == "erased" for row in runtime.purges.ledger.receipts(fence["purge_id"])):
                _fail("purge_recovery_required")
            for store in runtime.stores.values():
                if not store.db.fetchone("SELECT 1 FROM sync_purge_applied WHERE purge_id=? AND scope_digest=?", (fence["purge_id"], fence["confirmed_scope_digest"])):
                    _fail("purge_recovery_required")
        value["phase"] = "complete"
        for path in _paths(current).values():
            stack.enter_context(storage_lock(path))
        _save_intent(value)
        _cleanup(value)
        runtime.gate.ready = True
        return dict(actor_id=value["actor_id"], recovery_required=False)
