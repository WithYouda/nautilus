"""Local recovery deltas on temporary copies of the verified dual schema."""
import os
import sqlite3
import subprocess
import sys
import threading
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet

from app.db import Database
from app.learning_storage import open_learning_database
from app.sync_canonical import encode, parse
from app.sync_source_unit import SourceUnits
from app.sync_storage import PayloadCipher, SyncStorageError, SyncStore
from app.sync_work_unit import WorkspaceGate


MIGRATIONS = Path(__file__).parents[1] / "app/migrations"


class Crash(BaseException):
    pass


class Runtime:
    def __init__(self, root, key, *, existing=False):
        self.gate = WorkspaceGate(root / "writer.lock")
        self.local = threading.local()
        self.fault = lambda boundary: None
        self.databases = {
            "main": Database(root / "main.sqlite3", MIGRATIONS, migrate=not existing),
            "learning": open_learning_database(root / "learning.sqlite3", migrate=not existing),
        }
        if not existing:
            for db in self.databases.values():
                with db.transaction() as c:
                    c.execute("INSERT INTO local_identity(id,device_id,display_name,created_at,updated_at) VALUES ('owner','device','Synthetic','now','now')")
        self.stores = {partition: SyncStore(db, PayloadCipher(key), workspace_id="workspace", actor_id="actor", device_id="device", partition=partition)
                       for partition, db in self.databases.items()}
        for partition, db in self.databases.items():
            db.sync_capture = SimpleNamespace(runtime=self, partition=partition,
                before_begin=lambda: None, after_begin=lambda: None,
                before_commit=lambda c: None, after_end=lambda: None)
        self.source_units = SourceUnits(self)
        self.source_units.install()
        self.source_units.recover()
        self.capture_calls = 0

    @property
    def internal_active(self):
        return bool(getattr(self.local, "depth", 0))

    @contextmanager
    def internal(self):
        with self.gate.lock:
            self.local.depth = getattr(self.local, "depth", 0) + 1
            try:
                yield
            finally:
                self.local.depth -= 1

    def capture_work_unit(self, group):
        self.capture_calls += 1
        manifest = encode({"group_id": group, "members": ["main", "learning"]})
        for partition, db in self.databases.items():
            c = db.connection
            seq = c.execute("SELECT next_seq FROM sync_identity").fetchone()[0]
            cipher = self.stores[partition].cipher.seal(manifest)
            c.execute("INSERT INTO sync_group VALUES (?,?,?,'published')", (group, "known-manifest", cipher))
            c.execute("INSERT INTO sync_journal VALUES (?,?,?,?,?,?,?,1)",
                      ("actor", partition, seq, group, "revision-" + partition + "-" + str(seq), "digest", cipher))
            c.execute("UPDATE sync_identity SET next_seq=next_seq+1")

    def business(self, identifier):
        with self.source_units.operation():
            with self.databases["main"].transaction() as c:
                c.execute("INSERT INTO conversation(id,identity_id,title,created_at,updated_at) VALUES (?,'owner','SYNTHETIC PRIVATE','now','now')", (identifier,))
            with self.databases["learning"].transaction() as c:
                c.execute("INSERT INTO learning_material_library VALUES ('owner',?,'now',NULL)", (identifier,))

    def close(self):
        self.source_units.close()
        self.gate.close()
        for db in self.databases.values():
            db.close()


@pytest.fixture
def runtime(tmp_path):
    key = Fernet.generate_key()
    instance = Runtime(tmp_path, key)
    yield instance, key
    instance.close()


def assert_complete(runtime, identifier):
    main, learning = runtime.databases["main"], runtime.databases["learning"]
    assert main.fetchone("SELECT title FROM conversation WHERE id=?", (identifier,))[0] == "SYNTHETIC PRIVATE"
    assert learning.fetchone("SELECT COUNT(*) FROM learning_material_library WHERE material_id=?", (identifier,))[0] == 1
    groups = []
    for partition, db in runtime.databases.items():
        row = db.fetchone("SELECT group_id,seq,change_cipher FROM sync_journal")
        groups.append(row[0])
        assert row[1] == 1
        assert parse(runtime.stores[partition].cipher.open(row[2]))["group_id"] == row[0]
        assert db.fetchone("SELECT next_seq FROM sync_identity")[0] == 2
        assert db.fetchone("SELECT COUNT(*) FROM sync_local_apply_marker")[0] == 1
        assert db.fetchone("SELECT state FROM sync_local_group")[0] == "published"
        assert db.fetchone("PRAGMA foreign_key_check") is None
    assert len(set(groups)) == 1
    assert bytes(main.fetchone("SELECT plan_cipher FROM sync_local_group")[0]) == b""
    with runtime.gate.access():
        pass


def test_one_operation_freezes_one_manifest_and_original_ids_and_seq(runtime):
    instance, _ = runtime
    identifier = str(uuid4())
    instance.business(identifier)
    assert instance.capture_calls == 1
    assert_complete(instance, identifier)


@pytest.mark.parametrize("boundary", ["source_plan_committed", "source_partition_main", "source_partition_learning", "source_published_learning"])
def test_reopen_recovers_each_commit_boundary_without_reexecuting_business(tmp_path, boundary):
    key = Fernet.generate_key()
    instance = Runtime(tmp_path, key)
    identifier = str(uuid4())
    def fault(at):
        if at == boundary:
            raise Crash()
    instance.fault = fault
    with pytest.raises(Crash):
        instance.business(identifier)
    assert instance.capture_calls == 1
    with pytest.raises(SyncStorageError, match="sync_recovery_required"):
        with instance.gate.access():
            pytest.fail("partial source operation became readable")
    plan_row = instance.databases["main"].fetchone("SELECT plan_cipher FROM sync_local_group")
    assert b"SYNTHETIC PRIVATE" not in bytes(plan_row[0])
    plan = parse(instance.stores["main"].cipher.open(plan_row[0]))
    journal = {event["partition"]: event for event in plan["entries"] if event["table"] == "sync_journal"}
    instance.close()
    restarted = Runtime(tmp_path, key, existing=True)
    try:
        assert restarted.capture_calls == 0
        assert_complete(restarted, identifier)
        for partition, event in journal.items():
            assert [list(row) for row in restarted.databases[partition].connection.execute("SELECT group_id,seq FROM sync_journal")] == [[plan["group_id"], 1]]
            from app.sync_source_unit import _unpack
            wanted = list(map(_unpack, event["new"]))
            assert list(restarted.databases[partition].fetchone("SELECT * FROM sync_journal")) == wanted
    finally:
        restarted.close()


def test_nested_transaction_failure_and_failed_statement_discard_their_udf_records(runtime):
    instance, _ = runtime
    main = instance.databases["main"]
    with instance.source_units.operation():
        with main.transaction() as c:
            c.execute("INSERT INTO conversation(id,identity_id,title,created_at,updated_at) VALUES ('kept','owner','kept','now','now')")
            with pytest.raises(RuntimeError):
                with main.transaction() as inner:
                    inner.execute("UPDATE conversation SET title='discarded' WHERE id='kept'")
                    raise RuntimeError("rollback inner")
            # SQLite rolls back the first row too when this second row conflicts.
            with pytest.raises(sqlite3.IntegrityError):
                c.execute("INSERT INTO conversation(id,identity_id,title,created_at,updated_at) VALUES ('discarded','owner','discarded','now','now'),('kept','owner','bad','now','now')")
    assert main.fetchone("SELECT title FROM conversation WHERE id='kept'")[0] == "kept"
    assert main.fetchone("SELECT 1 FROM conversation WHERE id='discarded'") is None


def test_outer_failure_rolls_back_both_stores_and_leaves_no_plan(runtime):
    instance, _ = runtime
    with pytest.raises(RuntimeError, match="outer failure"):
        with instance.source_units.operation():
            with instance.databases["main"].transaction() as c:
                c.execute("INSERT INTO conversation(id,identity_id,title,created_at,updated_at) VALUES ('retry','owner','old','now','now')")
            with instance.databases["learning"].transaction() as c:
                c.execute("INSERT INTO learning_material_library VALUES ('owner','retry','now',NULL)")
            raise RuntimeError("outer failure")
    assert not instance.source_units.active and instance.gate.ready
    for db in instance.databases.values():
        assert not db.connection.in_transaction
        assert db.fetchone("SELECT 1 FROM sync_local_group") is None
    assert instance.capture_calls == 0
    instance.business("retry")
    assert_complete(instance, "retry")


def test_upsert_do_nothing_and_replace_with_different_primary_key(runtime):
    instance, _ = runtime
    main = instance.databases["main"]
    with instance.source_units.operation():
        with main.transaction() as c:
            c.execute("INSERT INTO conversation(id,identity_id,title,created_at,updated_at) VALUES ('chat','owner','old','now','now')")
            c.execute("INSERT INTO conversation(id,identity_id,title,created_at,updated_at) VALUES ('chat','owner','new','now','now') ON CONFLICT(id) DO UPDATE SET title=excluded.title")
            c.execute("INSERT INTO conversation(id,identity_id,title,created_at,updated_at) VALUES ('chat','owner','ignored','now','now') ON CONFLICT DO NOTHING")
            c.execute("INSERT INTO conversation_link VALUES ('old','chat','primary','task','task','now')")
            c.execute("INSERT OR REPLACE INTO conversation_link VALUES ('new','chat','primary','task','new-task','now')")
    assert main.fetchone("SELECT title FROM conversation WHERE id='chat'")[0] == "new"
    assert [tuple(row) for row in main.fetchall("SELECT id,target_id FROM conversation_link")] == [("new", "new-task")]


def test_replace_with_recursive_delete_capture_and_fk_cascade(runtime):
    instance, _ = runtime
    main = instance.databases["main"]
    with instance.internal(), main.transaction() as c:
        c.execute("PRAGMA recursive_triggers=ON")
        c.execute("INSERT INTO conversation(id,identity_id,title,created_at,updated_at) VALUES ('replaced','owner','old','now','now')")
        c.execute("INSERT INTO message(id,conversation_id,role,sequence,created_at,updated_at) VALUES ('old-child','replaced','user',0,'now','now')")
    with instance.source_units.operation():
        with main.transaction() as c:
            c.execute("INSERT OR REPLACE INTO conversation(id,identity_id,title,created_at,updated_at) VALUES ('replaced','owner','new','now','now')")
    assert main.fetchone("SELECT title FROM conversation WHERE id='replaced'")[0] == "new"
    assert main.fetchone("SELECT 1 FROM message WHERE id='old-child'") is None


def test_original_immutable_update_columns_and_fk_cascade_are_replayed_safely(runtime):
    instance, _ = runtime
    main, learning = instance.databases["main"], instance.databases["learning"]
    with instance.internal():
        with main.transaction() as c:
            c.execute("INSERT INTO conversation(id,identity_id,title,created_at,updated_at) VALUES ('deleted','owner','old','now','now')")
            c.execute("INSERT INTO message(id,conversation_id,role,sequence,created_at,updated_at) VALUES ('child','deleted','user',0,'now','now')")
        with learning.transaction() as c:
            c.execute("INSERT INTO learning_task_material(id,material_id,owner_id,scope_kind,scope_id,version,title,content,content_kind,created_at) VALUES ('version','root','owner','conversation','chat',1,'private','private','text','now')")
            c.execute("INSERT INTO learning_material_original(version_id,filename,media_type,content,sha256) VALUES ('version','private.txt','text/plain',?,'hash')", (b"PRIVATE ORIGINAL",))
    with instance.source_units.operation():
        with main.transaction() as c:
            c.execute("DELETE FROM conversation WHERE id='deleted'")
        with learning.transaction() as c:
            c.execute("UPDATE learning_task_material SET title=NULL,content=NULL,purged_at='now' WHERE id='version'")
    assert main.fetchone("SELECT 1 FROM message WHERE id='child'") is None
    row = learning.fetchone("SELECT filename,content,purged_at FROM learning_material_original WHERE version_id='version'")
    assert tuple(row) == (None, None, "now")
    assert learning.fetchone("SELECT 1 FROM sqlite_master WHERE type='trigger' AND name='learning_material_purge_original'")


def test_changed_precondition_keeps_recovery_gate_closed(runtime):
    instance, _ = runtime
    main = instance.databases["main"]
    with instance.internal(), main.transaction() as c:
        c.execute("INSERT INTO conversation(id,identity_id,title,created_at,updated_at) VALUES ('chat','owner','old','now','now')")
    instance.fault = lambda at: (_ for _ in ()).throw(Crash()) if at == "source_plan_committed" else None
    with pytest.raises(Crash):
        with instance.source_units.operation():
            with main.transaction() as c:
                c.execute("UPDATE conversation SET title='prepared' WHERE id='chat'")
    with instance.internal(), main.transaction() as c:
        c.execute("UPDATE conversation SET title='later' WHERE id='chat'")
    with pytest.raises(SyncStorageError, match="precondition_changed"):
        instance.source_units.recover()
    assert not instance.gate.ready
    assert main.fetchone("SELECT title FROM conversation WHERE id='chat'")[0] == "later"


def test_changed_persistent_trigger_keeps_plan_blocked(runtime):
    instance, _ = runtime
    instance.fault = lambda at: (_ for _ in ()).throw(Crash()) if at == "source_plan_committed" else None
    with pytest.raises(Crash):
        instance.business("schema")
    with instance.internal():
        instance.databases["learning"].connection.execute("DROP TRIGGER learning_material_purge_original")
    with pytest.raises(SyncStorageError, match="schema_changed"):
        instance.source_units.recover()
    assert not instance.gate.ready


def test_process_exit_after_main_commit_recovers_from_actual_wal(tmp_path):
    key = Fernet.generate_key()
    instance = Runtime(tmp_path, key)
    instance.close()
    script = """
import os,sys
from pathlib import Path
from test_sync_source_unit import Runtime
runtime=Runtime(Path(sys.argv[1]),sys.argv[2].encode(),existing=True)
runtime.fault=lambda at: os._exit(73) if at=='source_partition_main' else None
runtime.business('process-operation')
"""
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(Path(__file__).parents[1]), str(Path(__file__).parent)])}
    result = subprocess.run([sys.executable, "-c", script, str(tmp_path), key.decode()], env=env, capture_output=True, text=True, timeout=20)
    assert result.returncode == 73, result.stderr
    restarted = Runtime(tmp_path, key, existing=True)
    try:
        assert_complete(restarted, "process-operation")
        assert restarted.capture_calls == 0
    finally:
        restarted.close()
