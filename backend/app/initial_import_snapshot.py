"""Offline snapshots for the first import of a pre-Sync dual-store workspace.

This preserves the source databases and completed erasure receipts verbatim.
It does not migrate, filter database rows, copy credentials, or activate data.
File hashes and SQLite checks are not a cross-database business validation.
"""
from __future__ import annotations

from contextlib import ExitStack, closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
from uuid import uuid4

from .purge_storage import directory, register_backup, storage_lock, unregister_missing_backup, write_json
from .sync_access import register_workspace, unregister_workspace
from .sync_restore import _closed_backup, _fsync_dir, _path
from .sync_work_unit import WorkspaceGate


class InitialImportSnapshotError(RuntimeError):
    pass


FORMAT = "nautilus-initial-import/1"
FILES = {"main": "nautilus.sqlite3", "learning": "learning.sqlite3"}
COUNT_TABLES = {
    "main": ("conversation", "message", "learning_goal", "subject", "topic", "task"),
    "learning": ("learning_task_material", "learning_material_original", "learning_goal",
                 "learning_plan", "learning_action", "learning_outcome", "learning_artifact"),
}


def _fail(reason):
    raise InitialImportSnapshotError("initial_import_snapshot_" + reason)


def _file(path):
    _path(path)
    if not path.is_file():
        _fail("file_missing")
    digest = hashlib.sha256()
    length = 0
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
            length += len(block)
    return dict(byte_length=length, sha256=digest.hexdigest())


def _connect(path):
    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)


def _database(connection, partition):
    tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if any(name.startswith("sync_") for name in tables):
        _fail("sync_source_unsupported")
    if connection.execute("PRAGMA integrity_check").fetchone() != ("ok",):
        _fail("integrity")
    if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
        _fail("foreign_key")
    paths = sorted(Path(__file__).with_name("migrations").glob("*.sql"))
    expected = [path.stem for path in paths if (int(path.name[:3]) <= 10) == (partition == "main")]
    applied = [row[0] for row in connection.execute("SELECT version FROM schema_migrations ORDER BY version")]
    if (partition == "main" and applied != expected or partition == "learning" and
            (len(applied) < 40 or applied != expected[:len(applied)])):
        _fail("migration_history")
    owners = [row[0] for row in connection.execute("SELECT id FROM local_identity ORDER BY id")]
    counts = {table: connection.execute('SELECT COUNT(*) FROM "' + table + '"').fetchone()[0]
              for table in COUNT_TABLES[partition] if table in tables}
    return dict(migrations=applied, owner_ids=owners, counts=counts)


def _receipt(path):
    _path(path)
    raw = path.read_bytes()
    try:
        value = json.loads(raw)
    except (UnicodeError, ValueError) as error:
        raise InitialImportSnapshotError("initial_import_snapshot_receipt_invalid") from error
    if type(value) is not dict or value.get("status") != "complete":
        _fail("receipt_incomplete")
    return raw


def _receipt_files(database_path):
    root = directory(database_path)
    _path(root)
    return sorted(path for path in root.glob("*.json") if path.name != "backups.json")


def _source_review(sources, metadata, saved_receipts, settings):
    files = {}
    for part, path in sources.items():
        files[part] = _file(path)
        wal = Path(str(path) + '-wal')
        if wal.exists(): files[part + '_wal'] = _file(wal)
    receipt_hashes = [[part, path.name, hashlib.sha256(raw).hexdigest()] for part, path, raw in saved_receipts]
    canonical = json.dumps([metadata, files, receipt_hashes, settings], ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
    return {'digest': hashlib.sha256(canonical).hexdigest(), 'databases': metadata,
            'settings_count': len(settings['entries']) if settings else 0, 'receipt_count': len(saved_receipts)}


def preview_initial_import_snapshot(main_path: Path, learning_path: Path, *, credentials) -> dict:
    """Read counts and an approval fingerprint; create no data snapshot or bundle."""
    sources = {'main': _path(main_path), 'learning': _path(learning_path)}
    if not all(path.is_file() for path in sources.values()): _fail('source_missing')
    if sources['main'].samefile(sources['learning']): _fail('source_alias')
    gate = WorkspaceGate(directory(sources['main']) / 'sync-v3-writer.lock')
    try:
        register_workspace(gate, sources.values())
        with gate.lock, ExitStack() as stack:
            for path in sources.values(): stack.enter_context(storage_lock(path))
            stack.enter_context(credentials._lock)
            connections = {part: stack.enter_context(closing(_connect(path))) for part, path in sources.items()}
            metadata = {part: _database(connection, part) for part, connection in connections.items()}
            owners = metadata['main']['owner_ids']
            if len(owners) != 1: _fail('settings_owner')
            from .initial_import_settings import export_initial_import_settings
            settings = export_initial_import_settings(credentials, owners[0])
            saved_receipts = [(part, path, _receipt(path)) for part, source in sources.items() for path in _receipt_files(source)]
            return _source_review(sources, metadata, saved_receipts, settings)
    finally:
        unregister_workspace(gate); gate.close()


def create_initial_import_snapshot(main_path: Path, learning_path: Path, destination: Path, *, credentials=None, confirmed_digest=None) -> dict:
    """Own both stopped source stores until both copies and receipts are durable."""
    sources = {"main": _path(main_path), "learning": _path(learning_path)}
    destination = _path(destination)
    if destination.exists():
        _fail("destination_exists")
    if not all(path.is_file() for path in sources.values()):
        _fail("source_missing")
    if sources["main"].samefile(sources["learning"]):
        _fail("source_alias")
    gate = WorkspaceGate(directory(sources["main"]) / "sync-v3-writer.lock")
    created = False
    try:
        register_workspace(gate, sources.values())
        with gate.lock, ExitStack() as stack:
            for path in sources.values():
                stack.enter_context(storage_lock(path))
            connections = {part: stack.enter_context(closing(_connect(path))) for part, path in sources.items()}
            metadata = {part: _database(connection, part) for part, connection in connections.items()}
            settings = None
            if credentials is not None:
                from .initial_import_settings import export_initial_import_settings
                owners = metadata['main']['owner_ids']
                if len(owners) != 1: _fail('settings_owner')
                # Hold the source credential lock until the SQL pair is copied.
                stack.enter_context(credentials._lock)
                settings = export_initial_import_settings(credentials, owners[0])
            receipts = [(part, path, _receipt(path)) for part, source in sources.items()
                        for path in _receipt_files(source)]
            if confirmed_digest is not None and _source_review(sources, metadata, receipts, settings)['digest'] != confirmed_digest:
                _fail('source_changed')
            destination.mkdir(mode=0o700, parents=True, exist_ok=False)
            created = True
            _fsync_dir(destination.parent)
            databases = {}
            for part, source in sources.items():
                target = destination / FILES[part]
                register_backup(source, target)
                _closed_backup(connections[part], target)
                if part == 'learning':
                    from .harness_journal import discard_imported_execution
                    with closing(sqlite3.connect(target)) as copied:
                        copied.execute('PRAGMA secure_delete=ON')
                        with copied:
                            discard_imported_execution(copied)
                    with target.open('rb') as handle:
                        os.fsync(handle.fileno())
                databases[part] = dict(path=FILES[part], **_file(target), **metadata[part])
            copied_receipts = []
            for part, source, raw in receipts:
                relative = Path("runtime") / ("purge-" + FILES[part]) / source.name
                target = destination / relative
                target.parent.parent.mkdir(mode=0o700, exist_ok=True)
                target.parent.mkdir(mode=0o700, exist_ok=True)
                with target.open("xb") as output:
                    os.fchmod(output.fileno(), 0o600)
                    output.write(raw)
                    output.flush()
                    os.fsync(output.fileno())
                _fsync_dir(target.parent)
                _fsync_dir(target.parent.parent)
                copied_receipts.append(dict(partition=part, path=relative.as_posix(), **_file(target)))
            manifest = dict(format=FORMAT, snapshot_id=uuid4().hex,
                created_at=datetime.now(timezone.utc).isoformat(), databases=databases, receipts=copied_receipts)
            if settings is not None:
                write_json(destination / 'settings.json', settings)
                manifest['settings'] = dict(path='settings.json', **_file(destination / 'settings.json'))
            write_json(destination / "manifest.json", manifest)
            return dict(manifest_path=str(destination / "manifest.json"), manifest=manifest)
    except BaseException:
        if created:
            shutil.rmtree(destination)
            for part, source in sources.items():
                with storage_lock(source):
                    unregister_missing_backup(source, destination / FILES[part])
        raise
    finally:
        unregister_workspace(gate)
        gate.close()


def inspect_initial_import_snapshot(destination: Path) -> dict:
    """Recheck a saved snapshot without migration or opening a writable DB."""
    destination = _path(destination)
    manifest_path = destination / "manifest.json"
    _path(manifest_path)
    try:
        manifest = json.loads(manifest_path.read_bytes())
        if (type(manifest) is not dict or set(manifest) not in ({"format", "snapshot_id", "created_at", "databases", "receipts"}, {"format", "snapshot_id", "created_at", "databases", "receipts", "settings"})
                or manifest["format"] != FORMAT or type(manifest["snapshot_id"]) is not str
                or re.fullmatch(r"[0-9a-f]{32}", manifest["snapshot_id"]) is None
                or type(manifest["created_at"]) is not str or not manifest["created_at"]
                or type(manifest["databases"]) is not dict or set(manifest["databases"]) != set(FILES)
                or type(manifest["receipts"]) is not list):
            _fail("manifest_invalid")
        expected_files = {"manifest.json", *FILES.values()}
        for part, filename in FILES.items():
            entry = manifest["databases"][part]
            path = destination / filename
            file_metadata = _file(path)
            with closing(_connect(path)) as connection:
                expected = dict(path=filename, **file_metadata, **_database(connection, part))
            if json.dumps(entry, sort_keys=True) != json.dumps(expected, sort_keys=True):
                _fail("database_changed")
        for entry in manifest["receipts"]:
            if type(entry) is not dict or set(entry) != {"partition", "path", "byte_length", "sha256"}:
                _fail("manifest_invalid")
            part, relative = entry["partition"], entry["path"]
            if part not in FILES or type(relative) is not str:
                _fail("manifest_invalid")
            name = Path(relative).name
            if ("\\" in name or not name.endswith(".json") or name == "backups.json"
                    or relative != (Path("runtime") / ("purge-" + FILES[part]) / name).as_posix()
                    or relative in expected_files):
                _fail("manifest_invalid")
            expected_files.add(relative)
            path = destination / relative
            expected = dict(partition=part, path=relative, **_file(path))
            if json.dumps(entry, sort_keys=True) != json.dumps(expected, sort_keys=True):
                _fail("receipt_changed")
            _receipt(path)
        if 'settings' in manifest:
            from .initial_import_settings import validate_initial_import_settings
            entry = manifest['settings']
            if entry != dict(path='settings.json', **_file(destination / 'settings.json')):
                _fail('settings_changed')
            owners = manifest['databases']['main']['owner_ids']
            if len(owners) != 1: _fail('settings_owner')
            validate_initial_import_settings(json.loads((destination / 'settings.json').read_bytes()), owners[0])
            expected_files.add('settings.json')
        actual_files = set()
        for path in destination.rglob("*"):
            _path(path)
            if path.is_file():
                actual_files.add(path.relative_to(destination).as_posix())
        if actual_files != expected_files:
            _fail("unexpected_files")
    except (ValueError, UnicodeError, KeyError, TypeError, sqlite3.DatabaseError, OSError) as error:
        raise InitialImportSnapshotError("initial_import_snapshot_invalid") from error
    return dict(manifest_path=str(manifest_path), manifest=manifest)
