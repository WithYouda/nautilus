"""First-import snapshots use only synthetic, isolated pre-Sync workspaces."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import sqlite3

import pytest

from app.db import Database
from app.initial_import_snapshot import (
    InitialImportSnapshotError, create_initial_import_snapshot, inspect_initial_import_snapshot,
)
from app.purge_storage import directory, write_json
from app.sync_access import register_workspace, unregister_workspace
from app.sync_storage import SyncStorageError
from app.sync_work_unit import WorkspaceGate


MIGRATIONS = Path(__file__).parents[1] / "app" / "migrations"
STAMP = "2026-10-31T00:00:00Z"


@contextmanager
def source_pair(tmp_path, learning_version=50):
    root = tmp_path / "source"
    main = Database(root / "nautilus.sqlite3", MIGRATIONS)
    learning = Database(root / "learning.sqlite3", MIGRATIONS, migration_floor=11,
                        migration_ceiling=learning_version)
    try:
        for db in (main, learning):
            with db.transaction() as c:
                c.execute("INSERT INTO local_identity VALUES (?,?,?,?,?,?)",
                          ("owner", "old-device", "Synthetic learner", "UTC", STAMP, STAMP))
        with main.transaction() as c:
            c.execute("""INSERT INTO conversation (id,identity_id,title,created_at,updated_at)
                VALUES ('chat','owner','Synthetic WAL conversation',?,?)""", (STAMP, STAMP))
            c.execute("""INSERT INTO message (id,conversation_id,role,content,sequence,created_at,updated_at)
                VALUES ('message','chat','user','Synthetic WAL text',0,?,?)""", (STAMP, STAMP))
        original = b"synthetic-original-bytes"
        with learning.transaction() as c:
            c.execute("""INSERT INTO learning_task_material
                (id,material_id,owner_id,scope_kind,scope_id,version,title,content,content_kind,created_at)
                VALUES ('version','material','owner','conversation','chat',1,'Synthetic original','Text','text',?)""",
                (STAMP,))
            c.execute("INSERT INTO learning_material_original VALUES ('version','sample.txt','text/plain',?,?,NULL)",
                      (original, hashlib.sha256(original).hexdigest()))
        yield main, learning
    finally:
        main.close()
        learning.close()


def receipt(path, name="unknown-receipt.json", status="complete"):
    target = directory(path) / name
    # Unknown kinds and extension fields must survive byte for byte.
    raw = json.dumps(dict(status=status, kind="future_kind", owner="owner", object_id="synthetic",
                          unknown={"retained": [1, "原样"]}), ensure_ascii=False, indent=3).encode()
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    target.write_bytes(raw)
    return target, raw


@pytest.mark.parametrize("learning_version", [50, 56])
def test_snapshot_preserves_wal_databases_receipts_and_only_value_free_inventory(tmp_path, learning_version):
    with source_pair(tmp_path, learning_version) as (main, learning):
        assert Path(str(main.database_path) + "-wal").stat().st_size > 0
        assert Path(str(learning.database_path) + "-wal").stat().st_size > 0
        completed, raw = receipt(learning.database_path)
        main_receipt, main_raw = receipt(main.database_path, "main-unknown.json")
        old_backup = "/synthetic-computer/backups/private-old.sqlite3"
        write_json(directory(learning.database_path) / "backups.json", [old_backup])
        credentials = main.database_path.parent / "runtime" / "credentials"
        credentials.mkdir()
        (credentials / "master.key").write_text("must-not-copy-key")
        (credentials / "secrets.enc").write_text("must-not-copy-credentials")
        before = {db.database_path: db.database_path.read_bytes() for db in (main, learning)}
        destination = tmp_path / "snapshot"
        created = create_initial_import_snapshot(main.database_path, learning.database_path, destination)
        manifest = created["manifest"]
        assert inspect_initial_import_snapshot(destination) == created
        assert manifest["format"] == "nautilus-initial-import/1"
        assert manifest["databases"]["main"]["counts"]["conversation"] == 1
        assert manifest["databases"]["main"]["counts"]["message"] == 1
        assert manifest["databases"]["learning"]["counts"]["learning_material_original"] == 1
        assert manifest["databases"]["learning"]["counts"]["learning_plan"] == 0
        assert len(manifest["databases"]["learning"]["migrations"]) == learning_version - 10
        for entry in manifest["databases"].values():
            assert entry["owner_ids"] == ["owner"]
        saved_receipts = {entry["path"]: (destination / entry["path"]).read_bytes() for entry in manifest["receipts"]}
        assert saved_receipts == {
            f"runtime/purge-learning.sqlite3/{completed.name}": raw,
            f"runtime/purge-nautilus.sqlite3/{main_receipt.name}": main_raw,
        }
        serialized = json.dumps(manifest)
        for forbidden in (str(tmp_path), old_backup, "Synthetic WAL text", "must-not-copy", "secrets.enc", "master.key"):
            assert forbidden not in serialized
        assert not list(destination.rglob("backups.json"))
        with sqlite3.connect(destination / "nautilus.sqlite3") as c:
            assert c.execute("SELECT content FROM message").fetchone() == ("Synthetic WAL text",)
        with sqlite3.connect(destination / "learning.sqlite3") as c:
            assert c.execute("SELECT content FROM learning_material_original").fetchone() == (b"synthetic-original-bytes",)
        for db in (main, learning):
            assert db.database_path.read_bytes() == before[db.database_path]
            catalogue = json.loads((directory(db.database_path) / "backups.json").read_text())
            assert str(destination / db.database_path.name) in catalogue
        fingerprints = {p.relative_to(destination): (p.read_bytes(), p.stat().st_mtime_ns)
                        for p in destination.rglob("*") if p.is_file()}
        inspect_initial_import_snapshot(destination)
        assert fingerprints == {p.relative_to(destination): (p.read_bytes(), p.stat().st_mtime_ns)
                                for p in destination.rglob("*") if p.is_file()}


def test_running_workspace_is_refused_without_creating_snapshot(tmp_path):
    with source_pair(tmp_path) as (main, learning):
        gate = WorkspaceGate(directory(main.database_path) / "sync-v3-writer.lock")
        try:
            register_workspace(gate, [main.database_path, learning.database_path])
            gate.ready = True
            with pytest.raises(SyncStorageError, match="already_open"):
                create_initial_import_snapshot(main.database_path, learning.database_path, tmp_path / "snapshot")
            assert not (tmp_path / "snapshot").exists()
        finally:
            unregister_workspace(gate)
            gate.close()


@pytest.mark.parametrize("status", ["pending", "partial", "failed"])
def test_incomplete_erasure_receipt_refuses_snapshot(tmp_path, status):
    with source_pair(tmp_path) as (main, learning):
        receipt(learning.database_path, status=status)
        with pytest.raises(InitialImportSnapshotError, match="receipt_incomplete"):
            create_initial_import_snapshot(main.database_path, learning.database_path, tmp_path / "snapshot")
        assert not (tmp_path / "snapshot").exists()


@pytest.mark.parametrize("changed", ["database", "receipt", "manifest_path", "extra_file"])
def test_inspection_refuses_tampered_files_or_manifest_paths(tmp_path, changed):
    with source_pair(tmp_path) as (main, learning):
        receipt(learning.database_path)
        destination = tmp_path / "snapshot"
        result = create_initial_import_snapshot(main.database_path, learning.database_path, destination)
    if changed == "database":
        with sqlite3.connect(destination / "nautilus.sqlite3") as c:
            c.execute("UPDATE message SET content='tampered'")
    elif changed == "receipt":
        (destination / result["manifest"]["receipts"][0]["path"]).write_text('{"status":"complete"}')
    elif changed == "manifest_path":
        result["manifest"]["receipts"][0]["path"] = "../outside.json"
        (destination / "manifest.json").write_text(json.dumps(result["manifest"]))
    else:
        (destination / "secrets.enc").write_text("unexpected")
    with pytest.raises(InitialImportSnapshotError):
        inspect_initial_import_snapshot(destination)


@pytest.mark.parametrize("partition", ["main", "learning"])
def test_sync_metadata_is_refused_in_either_source(tmp_path, partition):
    with source_pair(tmp_path) as (main, learning):
        db = main if partition == "main" else learning
        db.connection.execute("CREATE TABLE sync_unknown (id TEXT)")
        with pytest.raises(InitialImportSnapshotError, match="sync_source_unsupported"):
            create_initial_import_snapshot(main.database_path, learning.database_path, tmp_path / "snapshot")


def test_pre_050_learning_source_is_refused(tmp_path):
    with source_pair(tmp_path, 49) as (main, learning):
        with pytest.raises(InitialImportSnapshotError, match="migration_history"):
            create_initial_import_snapshot(main.database_path, learning.database_path, tmp_path / "snapshot")


def test_source_change_after_preview_requires_new_confirmation(tmp_path):
    from app.credentials import CredentialStore
    from app.initial_import_snapshot import preview_initial_import_snapshot
    with source_pair(tmp_path) as (main, learning):
        credentials = CredentialStore(tmp_path / 'empty-credentials')
        review = preview_initial_import_snapshot(main.database_path, learning.database_path, credentials=credentials)
        assert not credentials.key_path.exists()
        with main.transaction() as c: c.execute("UPDATE message SET content='Changed after source review'")
        with pytest.raises(InitialImportSnapshotError, match='source_changed'):
            create_initial_import_snapshot(main.database_path, learning.database_path, tmp_path / 'snapshot',
                credentials=credentials, confirmed_digest=review['digest'])
        assert not (tmp_path / 'snapshot').exists()
        assert main.fetchone('SELECT content FROM message')[0] == 'Changed after source review'
