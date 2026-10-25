"""Crash-injection checks on synthetic copies of the current dual schema.

The adapter is deliberately test-only: it exercises the transaction boundary on
real table constraints without claiming the production domain registry is wired.
"""
import hashlib
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from app.db import Database
from app.learning_storage import open_learning_database
from app.sync_canonical import encode, parse
from app.sync_storage import PayloadCipher, Projection, SyncStorageError, SyncStore
from app.sync_work_unit import WorkspaceGate, WorkUnits

MIGRATIONS = Path(__file__).parents[1] / "app/migrations"


class Crash(BaseException):
    pass


class FixtureAdapter:
    def __init__(self):
        self.calls = 0

    def validate(self, p):
        body = parse(p.payload)
        expected = {"text"} if p.partition == "learning" else {"text", "sources", "observation"}
        if set(body) != expected or set(p.data) != {"owner"}:
            raise SyncStorageError("fixture_unknown_field")

    def apply(self, c, p):
        self.calls += 1
        body = parse(p.payload)
        if p.partition == "learning":
            c.execute("""INSERT INTO learning_task_material
                (id,material_id,owner_id,scope_kind,scope_id,version,title,content,content_kind,created_at)
                VALUES ('material-version','material-root',?,'conversation','conversation',1,'Synthetic',?,'text','2026-01-01')""",
                      (p.data["owner"], body["text"]))
        else:
            c.execute("""INSERT OR IGNORE INTO conversation
                (id,identity_id,title,created_at,updated_at) VALUES ('conversation',?,'Synthetic','2026-01-01','2026-01-01')""", (p.data["owner"],))
            c.execute("""INSERT INTO ai_run
                (id,identity_id,conversation_id,status,created_at,updated_at,config_snapshot_json)
                VALUES ('answer',?,'conversation','succeeded','2026-01-01','2026-01-01',?)
                ON CONFLICT(id) DO UPDATE SET config_snapshot_json=excluded.config_snapshot_json""",
                      (p.data["owner"], encode(body).decode()))


def projection(partition, text, *, parents=(), observation=None):
    body = {"text":text} if partition == "learning" else {"text":text,"sources":["material-root"],"observation":observation}
    payload = encode(body)
    r = dict(workspace_id="synthetic-workspace", kind="material" if partition=="learning" else "answer", object_id="material-version" if partition=="learning" else "answer",
             schema_version=1, parents=list(parents), operation="put",
             payload=dict(sha256=hashlib.sha256(payload).hexdigest(), byte_length=len(payload), codec="json"),
             refs=[], lineage=[dict(kind="material",object_id="material-root")],origin_device_id="synthetic-device",created_at=None)
    return Projection("fixture", partition, r, payload, {"owner":"local-owner"})


@pytest.fixture
def runtime(tmp_path):
    main = Database(tmp_path / "main.sqlite3", MIGRATIONS)
    learning = open_learning_database(tmp_path / "learning.sqlite3")
    for db in [main, learning]:
        with db.transaction() as c:
            c.execute("INSERT INTO local_identity (id,device_id,display_name,timezone,created_at,updated_at) VALUES ('local-owner','local-device','Synthetic','Asia/Shanghai','2026-01-01','2026-01-01')")
    key = Fernet.generate_key()
    stores = {name:SyncStore(db, PayloadCipher(key),workspace_id="synthetic-workspace",actor_id="actor",device_id="synthetic-device",partition=name) for name,db in [("main",main),("learning",learning)]}
    lock = tmp_path / "workspace.lock"
    gate = WorkspaceGate(lock)
    adapter = FixtureAdapter()
    purged = set()
    def fence_check(revision):
        if any(ref["object_id"] in purged for ref in revision["lineage"]):
            raise SyncStorageError("purged")
    units = WorkUnits(stores,gate,{"fixture":adapter},fence_check=fence_check)
    units.recover()
    yield units, stores, adapter, purged, lock
    units.gate.close()
    main.close()
    learning.close()


def test_separate_schema_history_and_no_implicit_identity_replacement(runtime):
    units, stores, _, _, _ = runtime
    assert len(stores["main"].db.fetchall("SELECT * FROM schema_migrations")) == 10
    assert len(stores["learning"].db.fetchall("SELECT * FROM schema_migrations")) == 40
    assert stores["main"].db.fetchone("PRAGMA synchronous")[0] == 2
    assert stores["main"].db.fetchone("SELECT version FROM sync_schema_version")[0] == 1
    with pytest.raises(SyncStorageError, match="identity_mismatch"):
        SyncStore(stores["main"].db,stores["main"].cipher,workspace_id="other",actor_id="actor",device_id="synthetic-device",partition="main")


@pytest.mark.parametrize("boundary", ["plan_committed", "inside_learning_transaction", "after_learning_commit", "inside_main_transaction", "after_main_commit", "published_learning", "published_main", "group_published"])
def test_crash_boundaries_recover_before_reads_and_no_duplicate_fact(runtime, boundary):
    units, stores, adapter, _, lock = runtime
    projections = [projection("learning","SYNTHETIC MATERIAL"),projection("main","SYNTHETIC ANSWER")]
    def crash(at):
        if at == boundary:
            raise Crash(at)
    units.fault = crash
    with pytest.raises(Crash):
        units.commit("group-1",projections)
    with pytest.raises(SyncStorageError,match="recovery_required"):
        with units.gate.access():
            pytest.fail("half state visible")
    with pytest.raises(SyncStorageError,match="recovery_required"):
        units.export_range("main","actor",1,99)
    if boundary in {"plan_committed","inside_learning_transaction"}:
        assert stores["learning"].next_seq() == 1
        assert stores["learning"].db.fetchone("SELECT count(*) FROM learning_task_material")[0] == 0
        assert stores["learning"].db.fetchone("SELECT count(*) FROM sync_journal")[0] == 0
    # Simulate restart by replacing the coordinator and its process lock. SQLite
    # transactions have rolled back; committed WAL and the encrypted plan remain.
    units.gate.close()
    gate = WorkspaceGate(lock)
    restarted = WorkUnits(stores,gate,{"fixture":adapter},fence_check=units.fence_check)
    with pytest.raises(SyncStorageError):
        with gate.access():
            pass
    restarted.recover()
    units.gate = gate
    for name, store in stores.items():
        assert store.next_seq() == 2
        assert store.db.fetchone("SELECT count(*) FROM sync_journal")[0] == 1
        assert store.db.fetchone("SELECT count(*) FROM sync_apply_marker")[0] == 1
        assert len(restarted.export_range(name,"actor",1,99)) == 1
    assert stores["learning"].db.fetchone("SELECT count(*) FROM learning_task_material")[0] == 1
    assert stores["main"].db.fetchone("SELECT count(*) FROM ai_run")[0] == 1
    calls = adapter.calls
    restarted.commit("group-1",projections)
    assert adapter.calls == calls
    assert stores["main"].db.fetchone("PRAGMA integrity_check")[0] == "ok"
    assert stores["learning"].db.fetchone("PRAGMA integrity_check")[0] == "ok"


def test_terminal_answer_postprocessing_is_another_revision_and_payloads_are_encrypted(runtime):
    units, stores, _, _, _ = runtime
    units.commit("first",[projection("learning","SYNTHETIC PRIVATE"),projection("main","SYNTHETIC ANSWER")])
    first = stores["main"].heads("answer","answer")
    units.commit("postprocess",[projection("main","SYNTHETIC ANSWER",parents=first,observation="SYNTHETIC OBSERVATION")])
    changes = units.export_range("main","actor",1,2)
    assert len(changes)==2
    assert changes[1]["revision"]["parents"]==list(first)
    assert stores["main"].heads("answer","answer")=={changes[1]["revision_id"]}
    assert len(stores["main"].db.fetchall("SELECT * FROM sync_revision"))==2
    for store in stores.values():
        for table, column in [("sync_payload","content_cipher"),("sync_journal","change_cipher"),("sync_group","plan_cipher"),("sync_revision","revision_cipher")]:
            for row in store.db.fetchall(f"SELECT {column} FROM {table}"):
                assert b"SYNTHETIC" not in row[0]
                assert b"workspace_id" not in row[0]


def test_invalid_unknown_fields_never_enter_staging_or_business(runtime):
    units,stores,_,_,_=runtime
    p=projection("main","answer")
    body=encode({"text":"answer","sources":[],"observation":None,"api_key":"SYNTHETIC SECRET"})
    p=Projection(p.adapter,p.partition,{**p.revision,"payload":dict(sha256=hashlib.sha256(body).hexdigest(),byte_length=len(body),codec="json")},body,p.data)
    with pytest.raises(SyncStorageError,match="unknown_field"):
        units.commit("invalid",[p])
    assert stores["main"].db.fetchone("SELECT count(*) FROM sync_payload")[0]==0
    assert stores["main"].db.fetchone("SELECT count(*) FROM ai_run")[0]==0
    with pytest.raises(SyncStorageError,match="requires_business_transaction"):
        stores["main"].capture(stores["main"].db.connection,{},b"")


def test_fence_arriving_during_crash_blocks_recovery_and_reading(runtime):
    units,stores,_,purged,_=runtime
    def crash(at):
        if at=="after_learning_commit":
            raise Crash()
    units.fault=crash
    with pytest.raises(Crash):
        units.commit("half",[projection("learning","private"),projection("main","derived")])
    purged.add("material-root")
    units.fault=lambda _:None
    with pytest.raises(SyncStorageError,match="purged"):
        units.recover()
    assert not units.gate.ready
    assert stores["main"].db.fetchone("SELECT count(*) FROM ai_run")[0]==0
    # S4 must dispose/redact the plan and erase all replicas; this lower-level
    # test asserts safe blocking, not successful full-copy deletion.


def test_second_writer_and_different_command_with_same_group_are_rejected(runtime):
    units,_,_,_,lock=runtime
    with pytest.raises(SyncStorageError,match="already_open"):
        WorkspaceGate(lock)
    units.commit("same",[projection("learning","first")])
    with pytest.raises(SyncStorageError,match="group_collision"):
        units.commit("same",[projection("learning","changed")])


def test_process_exit_after_first_database_commit_recovers_from_reopened_wal(tmp_path):
    import os
    import subprocess
    import sys
    import textwrap

    # Entirely synthetic workspace/key. The subprocess exits without Python
    # cleanup, so this also exercises OS lock release and SQLite WAL reopening.
    key = Fernet.generate_key()
    child = textwrap.dedent('''
        import os, sys
        from pathlib import Path
        from app.db import Database
        from app.learning_storage import open_learning_database
        from app.sync_storage import SyncStore, PayloadCipher
        from app.sync_work_unit import WorkspaceGate, WorkUnits
        from test_sync_work_unit import FixtureAdapter, projection, MIGRATIONS
        root=Path(sys.argv[1]); key=sys.argv[2].encode()
        gate=WorkspaceGate(root/'workspace.lock')
        main=Database(root/'main.sqlite3',MIGRATIONS)
        learning=open_learning_database(root/'learning.sqlite3')
        for db in [main,learning]:
            with db.transaction() as c:
                c.execute("INSERT INTO local_identity (id,device_id,display_name,timezone,created_at,updated_at) VALUES ('local-owner','local-device','Synthetic','Asia/Shanghai','2026-01-01','2026-01-01')")
        stores={name:SyncStore(db,PayloadCipher(key),workspace_id='synthetic-workspace',actor_id='actor',device_id='synthetic-device',partition=name) for name,db in [('main',main),('learning',learning)]}
        def fault(at):
            if at=='after_learning_commit': os._exit(73)
        units=WorkUnits(stores,gate,{'fixture':FixtureAdapter()},fence_check=lambda _:None,fault=fault)
        units.recover()
        units.commit('crashed',[projection('learning','SYNTHETIC MATERIAL'),projection('main','SYNTHETIC ANSWER')])
    ''')
    env = {**os.environ, "PYTHONPATH":str(Path(__file__).parents[1])+os.pathsep+str(Path(__file__).parent)}
    result = subprocess.run([sys.executable,"-c",child,str(tmp_path),key.decode()],env=env,capture_output=True,text=True,timeout=20)
    assert result.returncode==73,result.stderr
    gate = WorkspaceGate(tmp_path / "workspace.lock")
    main = Database(tmp_path / "main.sqlite3",MIGRATIONS,migrate=False)
    learning = open_learning_database(tmp_path / "learning.sqlite3",migrate=False)
    stores = {name:SyncStore(db,PayloadCipher(key),workspace_id="synthetic-workspace",actor_id="actor",device_id="synthetic-device",partition=name) for name,db in [("main",main),("learning",learning)]}
    try:
        units=WorkUnits(stores,gate,{"fixture":FixtureAdapter()},fence_check=lambda _:None)
        assert main.fetchone("SELECT count(*) FROM ai_run")[0]==0
        assert learning.fetchone("SELECT count(*) FROM learning_task_material")[0]==1
        units.recover()
        assert len(units.export_range("main","actor",1,99))==1
        assert main.fetchone("SELECT count(*) FROM ai_run")[0]==1
        assert learning.fetchone("SELECT count(*) FROM learning_task_material")[0]==1
    finally:
        gate.close();main.close();learning.close()


def test_crash_before_plan_retains_provenance_then_cleans_unreferenced_staging(runtime):
    units, stores, _, _, _ = runtime
    def crash(at):
        if at == "payloads_staged":
            raise Crash()
    units.fault = crash
    with pytest.raises(Crash):
        units.commit("unplanned",[projection("learning","orphan synthetic bytes")])
    store = stores["learning"]
    staged = store.db.fetchone("SELECT revision_cipher FROM sync_payload_use")
    assert parse(store.cipher.open(staged[0]))["lineage"] == [{"kind":"material","object_id":"material-root"}]
    assert store.db.fetchone("SELECT count(*) FROM learning_task_material")[0] == 0
    units.fault = lambda _:None
    units.recover()
    assert store.db.fetchone("SELECT count(*) FROM sync_payload")[0] == 0
    assert store.db.fetchone("SELECT count(*) FROM sync_payload_use")[0] == 0
    assert store.next_seq() == 1


def test_cross_database_source_revision_and_lineage_are_required_before_plan_commit(runtime):
    from app.sync_canonical import revision_id
    units, stores, _, _, _ = runtime
    material = projection("learning","source")
    answer = projection("main","answer")
    reference = dict(kind="material",object_id="material-version",revision_id=revision_id(material.revision),role="content")
    answer = Projection(answer.adapter,answer.partition,{**answer.revision,"refs":[reference]},answer.payload,answer.data)
    with pytest.raises(SyncStorageError,match="dependency_missing"):
        units.commit("missing",[answer])
    with pytest.raises(SyncStorageError,match="lineage_incomplete"):
        units.commit("incomplete",[material,answer])
    assert stores["main"].db.fetchone("SELECT count(*) FROM sync_group")[0]==0
    answer = Projection(answer.adapter,answer.partition,{**answer.revision,"lineage":[*answer.revision["lineage"],dict(kind="material",object_id="material-version")]},answer.payload,answer.data)
    units.commit("linked",[material,answer])
    result = units.export_range("main","actor",1,1)
    assert result[0]["revision"]["refs"] == [reference]


def test_sync_metadata_has_its_own_exact_schema_gate_not_a_prefix_exception(runtime):
    from app.sync_registry import validate_schema_coverage, SyncRegistryError
    from app.sync_storage import validate_sync_schema, SYNC_METADATA_TABLES
    _, stores, _, _, _ = runtime
    for partition, store in stores.items():
        assert validate_sync_schema(store.db.connection) == SYNC_METADATA_TABLES
        with pytest.raises(SyncRegistryError,match="unclassified_table"):
            validate_schema_coverage(store.db.connection,partition)
        assert validate_schema_coverage(store.db.connection,partition,with_sync_metadata=True).tables in {19,112}
    stores["main"].db.connection.execute("CREATE TABLE sync_unclassified_secret (value TEXT)")
    with pytest.raises(SyncStorageError,match="metadata_schema_changed"):
        validate_schema_coverage(stores["main"].db.connection,"main",with_sync_metadata=True)


def test_new_fence_blocks_previously_published_content_and_idempotent_retry(runtime):
    units, _, _, purged, _ = runtime
    p = projection("learning","previously published")
    units.commit("first",[p])
    purged.add("material-root")
    with pytest.raises(SyncStorageError,match="purged"):
        units.export_range("learning","actor",1,1)
    with pytest.raises(SyncStorageError,match="purged"):
        units.commit("first",[p])


def test_recovery_revalidates_payload_even_for_already_applied_partition(runtime):
    units, stores, _, _, _ = runtime
    def crash(at):
        if at == "after_learning_commit":
            raise Crash()
    units.fault=crash
    with pytest.raises(Crash):
        units.commit("tampered",[projection("learning","original"),projection("main","answer")])
    store=stores["learning"]
    # A valid ciphertext copied under the wrong digest must still fail validation.
    with store.db.transaction() as c:
        c.execute("UPDATE sync_payload SET content_cipher=?",(store.cipher.seal(encode({"text":"other"})),))
    units.fault=lambda _:None
    with pytest.raises(SyncStorageError,match="payload_mismatch"):
        units.recover()
    assert not units.gate.ready
    assert stores["main"].db.fetchone("SELECT count(*) FROM ai_run")[0]==0
