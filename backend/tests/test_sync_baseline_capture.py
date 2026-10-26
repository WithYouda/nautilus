"""Approved first capture from actual isolated pre-sync business history."""
import asyncio
from contextlib import contextmanager
import sqlite3

import pytest
from cryptography.fernet import Fernet

from app.core.commands import StartSession
from app.sync_baseline import preview
from app.sync_baseline_capture import check, enroll
from app.sync_capture import CaptureRuntime
from app.sync_storage import PayloadCipher, SyncStorageError
from app.sync_work_unit import WorkspaceGate
from test_ai_conversations import authorize, configure_provider, make_client, streaming_handler
from test_learning_verifications import CHALLENGE, PASS, verification_service
from test_sync_baseline_inventory import current, material, world  # noqa: F401
from test_sync_capture import body, completed_source, records
from test_sync_learning_stream import chain
from test_sync_receive import deliver, groups, peer


WORKSPACE, PORTABLE = "synthetic-workspace", "workspace-owner"


def approved(materials, owner, actor):
    return preview(materials, WORKSPACE, "device-" + actor, {owner: PORTABLE})


@contextmanager
def attach(client, actor, *, authorization=None):
    materials = client.app.state.materials
    owner = client.app.state.auth.ensure_local_identity()["id"]
    authorization = authorization or approved(materials, owner, actor)
    runtime = CaptureRuntime(materials, workspace_id=WORKSPACE, actor_id=actor, device_id="device-" + actor,
        owner_mapping={owner: PORTABLE}, cipher=PayloadCipher(Fernet.generate_key()),
        receive_authorizer=lambda workspace, device: {PORTABLE} if workspace == WORKSPACE and device in {"A", "B", "C"} else set(),
        baseline_preview=authorization, baseline_digest=authorization["digest"])
    try:
        yield runtime
    finally:
        runtime.close()


def test_confirmation_stale_and_cleared_history_refuse_before_writes(world, tmp_path):
    materials, _, main, learning = world
    gate = WorkspaceGate(tmp_path / "approval.lock")
    try:
        authorization = current(materials)
        options = dict(workspace_id="workspace", device_id="device", owner_mapping={"baseline-owner": "portable-owner"}, gate=gate)
        with pytest.raises(SyncStorageError, match="approval_required"):
            with check(materials, authorization, "f" * 64, **options):
                pytest.fail("Unconfirmed summary was accepted")
        with main.transaction() as c:
            c.execute("UPDATE local_identity SET display_name='changed-after-preview'")
        with pytest.raises(SyncStorageError, match="stale"):
            with check(materials, authorization, authorization["digest"], **options):
                pytest.fail("Stale summary was accepted")
        material(learning, "purged", cleared=True)
        authorization = current(materials)
        with pytest.raises(SyncStorageError, match="cleared_history_unsupported"):
            with check(materials, authorization, authorization["digest"], **options):
                pytest.fail("Cleared source facts need their own migration")
        assert not main.fetchone("SELECT 1 FROM sqlite_master WHERE name='sync_identity'")
        assert not learning.fetchone("SELECT 1 FROM sqlite_master WHERE name='sync_identity'")
    finally:
        gate.close()


def test_check_retains_startup_locks_without_claiming_the_gate_is_ready(world, tmp_path):
    materials, _, main, learning = world
    authorization = current(materials)
    gate = WorkspaceGate(tmp_path / "approval.lock")
    materials.workspace_gate = gate
    try:
        before = [db.connection.total_changes for db in (main, learning)]
        with check(materials, authorization, authorization["digest"], workspace_id="workspace", device_id="device",
                   owner_mapping={"baseline-owner": "portable-owner"}, gate=gate) as ticket:
            assert ticket.active and gate.lock._is_owned() and materials.lock._is_owned()
            assert main._lock._is_owned() and learning._lock._is_owned()
            assert not gate.ready
        assert not ticket.active and not gate.ready
        assert before == [db.connection.total_changes for db in (main, learning)]
    finally:
        gate.close()


def test_ordinary_baseline_is_atomic_and_rechecks_current_source(tmp_path):
    with make_client(tmp_path, streaming_handler) as client:
        authorize(client); configure_provider(client)
        identity = client.app.state.auth.ensure_local_identity()
        chat, material, run = completed_source(client, identity)
        authorization = approved(client.app.state.materials, identity["id"], "A")
        with attach(client, "A", authorization=authorization) as runtime:
            assert records(runtime, "main", "ordinary_answer")[-1]["revision"]["object_id"] == run["id"]
            assert body(runtime, "main", records(runtime, "main", "ordinary_answer")[-1])["messages"][-1]["content"] == "ERASABLE ANSWER"
            local = runtime.databases["main"].fetchall("SELECT state FROM sync_local_group")
            assert [row[0] for row in local] == ["published"]
            with runtime.internal():
                assert runtime.databases["main"].fetchone("SELECT 1 FROM sync_capture_scope WHERE kind='ordinary_answer'")
            refreshed = approved(client.app.state.materials, identity["id"], "A")
            count = sum(store.db.fetchone("SELECT COUNT(*) FROM sync_journal")[0] for store in runtime.stores.values())
            result = enroll(runtime, refreshed, refreshed["digest"])
            assert result["captured_revisions"] == {"main": 0, "learning": 0}
            assert sum(store.db.fetchone("SELECT COUNT(*) FROM sync_journal")[0] for store in runtime.stores.values()) == count
            client.app.state.conversations.rename_conversation(identity["id"], chat, "changed-after-preview")
            with pytest.raises(SyncStorageError, match="stale"):
                enroll(runtime, refreshed, refreshed["digest"])


def test_constructor_identity_bootstrap_uses_only_the_live_check_ticket(tmp_path):
    with make_client(tmp_path, streaming_handler) as client:
        authorize(client)
        identity = client.app.state.auth.ensure_local_identity()
        materials = client.app.state.materials
        assert materials.db.fetchone("SELECT 1 FROM local_identity WHERE id=?", (identity["id"],)) is None
        authorization = approved(materials, identity["id"], "A")
        with attach(client, "A", authorization=authorization) as runtime:
            assert runtime.baseline_result["approved_digest"] == authorization["digest"]
            assert runtime.baseline_result["source_digest"] != authorization["digest"]
            refreshed = approved(materials, identity["id"], "A")
            with check(materials, refreshed, refreshed["digest"], workspace_id=WORKSPACE, device_id="device-A",
                       owner_mapping={identity["id"]: PORTABLE}, gate=runtime.gate) as ticket:
                assert ticket.active
            with pytest.raises(SyncStorageError, match="check_scope"):
                enroll(runtime, refreshed, refreshed["digest"], already_checked=ticket)
            with pytest.raises(SyncStorageError, match="check_scope"):
                enroll(runtime, refreshed, refreshed["digest"], already_checked=True)


def test_failed_first_capture_rolls_back_scope_enrollment_and_journal_together(tmp_path, monkeypatch):
    client = make_client(tmp_path, streaming_handler)
    client.__enter__()
    try:
        authorize(client); configure_provider(client)
        identity = client.app.state.auth.ensure_local_identity()
        _, _, run = completed_source(client, identity)
        ordinary, learning = client.app.state.database, client.app.state.learning.database
        paths = [db.database_path for db in (ordinary, learning)]
        authorization = approved(client.app.state.materials, identity["id"], "A")
        original = CaptureRuntime._capture_pending
        def fail_baseline(runtime, group, dirty):
            if getattr(runtime.local, "baseline", False):
                assert runtime.source_units.active
                assert all(db.connection.in_transaction for db in runtime.databases.values())
                raise RuntimeError("synthetic-baseline-capture-failure")
            return original(runtime, group, dirty)
        monkeypatch.setattr(CaptureRuntime, "_capture_pending", fail_baseline)
        with pytest.raises(RuntimeError, match="synthetic-baseline-capture-failure"):
            with attach(client, "A", authorization=authorization):
                pytest.fail("Failed baseline became public")
        for path in paths:
            with sqlite3.connect(path) as c:
                for table in ("sync_capture_scope", "sync_journal", "sync_local_group"):
                    assert c.execute("SELECT COUNT(*) FROM " + table).fetchone()[0] == 0
        with sqlite3.connect(paths[0]) as c:
            assert c.execute("SELECT content FROM message WHERE id=?", (run["response_message_id"],)).fetchone()[0] == "ERASABLE ANSWER"
    finally:
        # Constructor failure intentionally retains blocked guarded handles.
        # A background shutdown read must not reopen those failed handles.
        with pytest.raises(SyncStorageError, match="sync_recovery_required"):
            client.__exit__(None, None, None)


def history(client):
    identity = client.app.state.auth.ensure_local_identity()
    ordinary = completed_source(client, identity)
    database = client.app.state.learning.database
    created = chain(database, identity["id"], "baseline-history")
    session = created["core"].execute(created["principal"], StartSession(
        delegation_id=created["delegation"], expected_version=2), "session")
    async def verify():
        service = verification_service(database, [CHALLENGE, PASS])
        current = await service.start(identity, dict(action_id=created["action"], delegation_id=created["delegation"],
            session_id=session["id"], mode="ai_challenge"), "verification")
        current = await service.submit(identity, current["id"], dict(responses={"q1": "PRE-SYNC PRIVATE ANSWER"},
            request_key="answer", evidence_condition="independent"))
        current = await service.evaluate(identity, current["id"], current["latest_submission_id"], "evaluation")
        return service.confirm(identity, current["id"], current["latest_submission_id"], current["evaluation"]["id"])
    current = asyncio.run(verify())
    return dict(identity=identity, ordinary=ordinary, created=created, session=session["id"], verification=current["id"])


def test_real_ordinary_core_submission_verification_baseline_projects_into_empty_receiver(tmp_path, monkeypatch):
    with make_client(tmp_path / "source", streaming_handler) as source:
        authorize(source); configure_provider(source)
        source_history = history(source)
        db = source.app.state.learning.database
        expected_events = [dict(row) for row in db.fetchall("SELECT * FROM learning_event ORDER BY position")]
        expected = {table: [dict(row) for row in db.fetchall("SELECT * FROM " + table + " ORDER BY id")]
            for table in ("learning_action", "learning_session", "learning_artifact", "learning_verification", "learning_verification_submission", "learning_verification_evaluation")}
        with attach(source, "A") as runtime, peer(tmp_path / "target", "B") as (target, receiver, identity, _):
            baseline_groups = groups(runtime)
            assert len(baseline_groups) == 1
            from app.core.learning import LearningCore
            monkeypatch.setattr(LearningCore, "execute", lambda *args, **kwargs: pytest.fail("Receive cannot rerun Core commands"))
            monkeypatch.setattr("app.ai_runtime.build_provider", lambda *args, **kwargs: pytest.fail("Receive cannot execute a model"))
            for group in baseline_groups:
                deliver(receiver, runtime.receiver.export_group("B", group))
            destination = target.app.state.learning.database
            ordinary = source_history["ordinary"][2]
            assert target.app.state.database.fetchone("SELECT content FROM message WHERE id=?", (ordinary["response_message_id"],))[0] == "ERASABLE ANSWER"
            for table, rows in expected.items():
                actual = [dict(row) for row in destination.fetchall("SELECT * FROM " + table + " ORDER BY id")]
                assert len(actual) == len(rows)
                for old, new in zip(rows, actual):
                    assert old["id"] == new["id"]
                    for field in old.keys() & {"status", "created_at", "finished_at", "submitted_at", "started_at", "ended_at", "content_version", "content_hash"}:
                        assert old[field] == new[field], (table, field)
            assert [row[0] for row in destination.fetchall("SELECT event_id FROM learning_event ORDER BY position")] == [row["event_id"] for row in expected_events]
            assert destination.fetchone("SELECT status FROM learning_action WHERE id=?", (source_history["created"]["action"],))[0] == "completed"
            assert destination.fetchone("SELECT status FROM learning_session WHERE id=?", (source_history["session"],))[0] == "ended"
            assert destination.fetchone("SELECT status FROM learning_verification WHERE id=?", (source_history["verification"],))[0] == "passed"
            assert destination.fetchone("PRAGMA foreign_key_check") is None


def test_same_source_clones_share_baseline_revisions_but_keep_separate_actor_journals(tmp_path):
    with make_client(tmp_path / "source", streaming_handler) as source:
        authorize(source); configure_provider(source)
        history(source)
        clone_path = tmp_path / "clone"; clone_path.mkdir()
        for partition, filename in (("main", "nautilus.sqlite3"), ("learning", "learning.sqlite3")):
            db = source.app.state.database if partition == "main" else source.app.state.learning.database
            with sqlite3.connect(clone_path / filename) as clone:
                db.connection.backup(clone)
        with make_client(clone_path, streaming_handler) as clone:
            with attach(source, "A") as left, attach(clone, "C") as right:
                left_changes = [ch for partition in ("main", "learning") for ch in left.export_range(partition, 1, 99999)]
                right_changes = [ch for partition in ("main", "learning") for ch in right.export_range(partition, 1, 99999)]
                assert {ch["revision_id"] for ch in left_changes} == {ch["revision_id"] for ch in right_changes}
                assert {ch["actor_id"] for ch in left_changes} == {"A"}
                assert {ch["actor_id"] for ch in right_changes} == {"C"}
                assert {ch["group_id"] for ch in left_changes}.isdisjoint({ch["group_id"] for ch in right_changes})


def test_native_cleared_core_baseline_reaches_empty_receiver_and_same_source_clone(tmp_path):
    from test_sync_baseline_purges import old_artifacts
    from app.core.commands import CreateLearningAction
    from app.learning_domain import Principal
    with make_client(tmp_path / 'source', streaming_handler) as source:
        authorize(source)
        identity=source.app.state.auth.ensure_local_identity()
        source.app.state.learning.principal(identity)
        created, artifacts=old_artifacts(source.app.state.learning.database,identity['id'])
        before=[dict(row) for row in source.app.state.learning.database.fetchall('SELECT * FROM learning_event ORDER BY position')]
        authorization=approved(source.app.state.materials,identity['id'],'A')
        assert authorization['legacy_purge_count']==1 and not authorization['legacy_purge_blocked']
        clone_path=tmp_path/'clone';clone_path.mkdir()
        for db,filename in ((source.app.state.database,'nautilus.sqlite3'),(source.app.state.learning.database,'learning.sqlite3')):
            with sqlite3.connect(clone_path/filename) as clone:db.connection.backup(clone)
        with make_client(clone_path,streaming_handler) as clone, attach(source,'A',authorization=authorization) as left, attach(clone,'C') as right:
            assert {row['revision_id'] for partition in ('main','learning') for row in left.export_range(partition,1,99999)}=={row['revision_id'] for partition in ('main','learning') for row in right.export_range(partition,1,99999)}
            fences=left.purges.all_fences()
            assert fences[0]['purge_id']==right.purges.all_fences()[0]['purge_id']
            assert fences[0]['legacy_origin']
            assert fences[0]['initiator_device_id'] not in left.purges.ledger.members()['devices']
            assert [dict(row) for row in left.databases['learning'].fetchall('SELECT * FROM learning_event ORDER BY position')]==before
            assert any(row['revision']['schema_version']==5 for row in left.export_range('learning',1,99999))
            with peer(tmp_path/'target','B') as (target,receiver,target_identity,_):
                for fence in fences:receiver.purges.accept(fence)
                for group in groups(left):deliver(receiver,left.receiver.export_group('B',group))
                db=receiver.databases['learning']
                assert db.fetchone('SELECT content FROM learning_raw_artifact WHERE artifact_id=?',(artifacts[0],))[0] is None
                assert db.fetchone('SELECT content FROM learning_raw_artifact WHERE artifact_id=?',(artifacts[1],))[0]=='SECRET_4'
                assert db.fetchone('SELECT status FROM learning_action WHERE id=?',(created['action'],))[0]=='completed'
                assert db.fetchone('SELECT status FROM learning_session')[0]=='ended'
                assert db.fetchone('PRAGMA foreign_key_check') is None
                target.app.state.learning.core.execute(Principal.user(target_identity['id']),CreateLearningAction(title='继续学习',context_key='continued'),'continue-after-native-baseline')


def test_native_cleared_verification_baseline_keeps_real_completion_on_empty_receiver(tmp_path):
    with make_client(tmp_path/'source',streaming_handler) as source:
        authorize(source);configure_provider(source)
        saved=history(source)
        service=verification_service(source.app.state.learning.database,[])
        service.purge(saved['identity'],saved['verification'])
        original=dict(source.app.state.learning.database.fetchone('SELECT status,created_at,submitted_at,purged_at FROM learning_verification WHERE id=?',(saved['verification'],)))
        with attach(source,'A') as runtime,peer(tmp_path/'target','B') as (_,receiver,_,__):
            kinds={row['revision']['kind'] for row in runtime.export_range('learning',1,99999) if row['revision']['schema_version']==5}
            assert {'verification','verification_submission_source','learning_stream'}<=kinds
            for fence in runtime.purges.all_fences():receiver.purges.accept(fence)
            for group in groups(runtime):deliver(receiver,runtime.receiver.export_group('B',group))
            db=receiver.databases['learning']
            assert dict(db.fetchone('SELECT status,created_at,submitted_at,purged_at FROM learning_verification WHERE id=?',(saved['verification'],)))==original
            assert db.fetchone('SELECT status FROM learning_action WHERE id=?',(saved['created']['action'],))[0]=='completed'
            assert db.fetchone('SELECT status FROM learning_session WHERE id=?',(saved['session'],))[0]=='ended'
            assert db.fetchone('PRAGMA foreign_key_check') is None


def test_native_cleared_path_baseline_preserves_derived_draft_and_decision_facts(tmp_path):
    from app.core.path_commands import SavePathDraft, PurgePathContent
    from test_sync_baseline_purges import route
    with make_client(tmp_path/'source',streaming_handler) as source:
        authorize(source);identity=source.app.state.auth.ensure_local_identity()
        learning=source.app.state.learning;principal=learning.principal(identity);core=learning.core
        plan,draft,version=route(learning.database,core,principal)
        derived=core.execute(principal,SavePathDraft(plan_id=plan,expected_revision=2,expected_organization_revision=1,
            title='DERIVED_SECRET',nodes=[dict(id='n',title='PRIVATE_NODE')],entry_node_id='n',current_node_id='n',
            intent='change_scope',source_version_id=version),'derived')['draft_id']
        core.execute(principal,PurgePathContent(plan_id=plan,version_id=version,expected_revision=3,confirmation='PURGE'),'purge-path')
        with attach(source,'A') as runtime,peer(tmp_path/'target','B') as (target,receiver,_,__):
            for fence in runtime.purges.all_fences():receiver.purges.accept(fence)
            for group in groups(runtime):deliver(receiver,runtime.receiver.export_group('B',group))
            db=receiver.databases['learning']
            assert db.fetchone('SELECT purged_at FROM learning_path_version WHERE id=?',(version,))[0]
            assert db.fetchone('SELECT purged_at FROM learning_path_draft WHERE id=?',(derived,))[0]
            assert db.fetchone('SELECT COUNT(*) FROM learning_path_private WHERE content_json IS NOT NULL')[0]==0
            assert db.fetchone('SELECT COUNT(*) FROM learning_path_decision')[0]==1
            assert db.fetchone('PRAGMA foreign_key_check') is None


def test_native_baseline_recovers_committed_scope_before_publishing_after_restart(tmp_path,monkeypatch):
    from app import sync_baseline_purges
    from app.sync_keys import load_payload_cipher
    from test_sync_baseline_purges import old_artifacts
    client=make_client(tmp_path/'source',streaming_handler);client.__enter__()
    try:
        authorize(client);identity=client.app.state.auth.ensure_local_identity()
        client.app.state.learning.principal(identity)
        created,artifacts=old_artifacts(client.app.state.learning.database,identity['id'])
        materials=client.app.state.materials
        authorization=approved(materials,identity['id'],'A')
        activate=sync_baseline_purges.activate
        def crash_after_sql(*args):
            monkeypatch.setattr(sync_baseline_purges,'activate',activate)
            raise RuntimeError('synthetic crash before legacy ledger activation')
        monkeypatch.setattr(sync_baseline_purges,'activate',crash_after_sql)
        with pytest.raises(RuntimeError,match='synthetic crash'):
            CaptureRuntime(materials,workspace_id=WORKSPACE,actor_id='A',device_id='device-A',
                owner_mapping={identity['id']:PORTABLE},cipher=load_payload_cipher(materials.conversations.credentials),
                baseline_preview=authorization,baseline_digest=authorization['digest'])
    finally:
        with pytest.raises(SyncStorageError,match='sync_recovery_required'):
            client.__exit__(None,None,None)
    with peer(tmp_path/'source','A') as (restored,runtime,_,__):
        assert runtime.gate.ready
        fences=runtime.purges.all_fences()
        assert len(fences)==1 and fences[0]['legacy_origin']
        assert runtime.purges.ledger.status(fences[0]['purge_id'])['complete']
        assert runtime.databases['learning'].fetchone('SELECT content FROM learning_raw_artifact WHERE artifact_id=?',(artifacts[0],))[0] is None
        assert runtime.databases['learning'].fetchone('SELECT content FROM learning_raw_artifact WHERE artifact_id=?',(artifacts[1],))[0]=='SECRET_4'
        assert runtime.databases['learning'].fetchone('SELECT status FROM learning_action WHERE id=?',(created['action'],))[0]=='completed'
        assert any(change['revision']['schema_version']==5 for change in runtime.export_range('learning',1,99999))
