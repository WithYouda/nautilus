"""SQL-only legacy authority; isolated source history and real SourceUnits."""
from contextlib import contextmanager
from copy import deepcopy
import hashlib

import pytest
from cryptography.fernet import Fernet

from app import sync_baseline_purges as legacy
from app.core.commands import (CompleteLearningAction, CreateOutcome, EndSession, PurgeArtifact,
                               SaveTextArtifact, StartSession)
from app.core.graph_commands import CreateRelation, FinishGraphRun, PurgeGraphRun, StartGraphRun
from app.core.learning import LearningCore
from app.core.organization_commands import CreatePlan
from app.core.path_commands import ConfirmPathDecision, PurgePathContent, SavePathDraft
from app.core.learning_paths import erase_path_private, review
from app.learning_domain import Principal
from app.purge_content import erase
from app.sync_canonical import encode, parse
from app.sync_capture import CaptureRuntime
from app.sync_purge_scope import load
from app.sync_storage import PayloadCipher, SyncStorageError, install_sync_schema
from app.sync_work_unit import WorkspaceGate
from test_ai_conversations import authorize, make_client, streaming_handler
from test_sync_baseline_inventory import OWNER, PORTABLE, world  # noqa: F401
from test_sync_learning_stream import chain
from test_sync_assessment import worlds  # noqa: F401


AT = "2026-10-01T00:00:00Z"


def old_artifacts(db, owner, *, purge=True):
    created = chain(db, owner, "legacy-authority")
    core, principal = created["core"], created["principal"]
    session = core.execute(principal, StartSession(delegation_id=created["delegation"], expected_version=2), "start")
    artifacts = [core.execute(principal, SaveTextArtifact(session_id=session["id"], content="SECRET_" + str(version), expected_version=version), "artifact-" + str(version))["id"] for version in (3, 4)]
    core.execute(principal, EndSession(session_id=session["id"], disposition="ended", expected_version=5), "end")
    core.execute(principal, CompleteLearningAction(action_id=created["action"], delegation_id=created["delegation"], expected_version=6), "complete")
    if purge:
        core.execute(principal, PurgeArtifact(artifact_id=artifacts[0], expected_version=7, confirmation="PURGE"), "purge")
    return created, artifacts


def route(db, core, principal, *, confirmed=True, suffix="route", **options):
    plan = core.execute(principal, CreatePlan(title="SECRET_PLAN_" + suffix), "plan-" + suffix)["plan_id"]
    draft = core.execute(principal, SavePathDraft(plan_id=plan, expected_revision=0, expected_organization_revision=1,
        title="SECRET_ROUTE", nodes=[dict(id="n", title="SECRET_NODE")], entry_node_id="n", current_node_id="n", **options), "draft-" + suffix)["draft_id"]
    if not confirmed:
        return plan, draft, None
    with db.transaction() as c:
        checked = review(c, principal.owner_id, plan, draft)
    version = core.execute(principal, ConfirmPathDecision(plan_id=plan, draft_id=draft, expected_draft_revision=checked["draft_revision"],
        expected_revision=checked["revision"], review_key=checked["review_key"]), "confirm-" + suffix)["version_id"]
    return plan, draft, version


@pytest.fixture
def source(world, tmp_path):
    _, runtime, main, learning = world
    runtime.databases = {"main": main, "learning": learning}
    runtime.gate = WorkspaceGate(tmp_path / "legacy.lock")
    try:
        yield runtime
    finally:
        runtime.gate.close()


def authority(plan, kind, identifier):
    return next(item for item in plan["authorities"] if item["target_roots"] == [dict(kind=kind, object_id=identifier)])


def test_actual_pre_sync_core_purges_prepare_exact_scopes_without_private_text_or_writes(source):
    db, main = source.databases["learning"], source.databases["main"]
    created, artifacts = old_artifacts(db, OWNER)
    core, principal = created["core"], created["principal"]
    plan, draft, version = route(db, core, principal)
    from app.core.commitment_commands import SaveCommitmentDraft
    promise = core.execute(principal, SaveCommitmentDraft(plan_id=plan, expected_revision=0, route_version_id=version,
        items=[], reason="SECRET_COMMITMENT"), "promise")["draft_id"]
    with db.transaction() as c:
        erase(c, OWNER, "path_content", version, AT)
    assert not db.fetchone("SELECT 1 FROM sqlite_master WHERE name LIKE 'sync_%'")
    before = [store.connection.total_changes for store in (main, db)]
    plan_value = legacy.prepare(source)
    assert plan_value["blocked"] == []
    assert legacy.prepare(source) == plan_value
    assert before == [store.connection.total_changes for store in (main, db)]
    assert "SECRET" not in encode(plan_value).decode()
    assert not db.fetchone("SELECT 1 FROM sqlite_master WHERE name LIKE 'sync_%'")
    artifact = authority(plan_value, "learning_artifact", artifacts[0])
    assert artifact["source_device_id"] == "device"
    raw = artifact["scopes"]["learning"]["private"]
    assert raw[0]["key"]["artifact_id"] == artifacts[0]
    assert raw[0]["key"]["fact_event_id"] == db.fetchone("SELECT fact_event_id FROM learning_raw_artifact WHERE artifact_id=?", (artifacts[0],))[0]
    assert all(item["key"].get("artifact_id") != artifacts[1] for value in plan_value["authorities"] for item in value["scopes"]["learning"]["private"])
    path = authority(plan_value, "path_content", version)
    assert path["created_at"] == AT
    from app.sync_history_redaction import private_key
    actual = dict(db.fetchone("SELECT * FROM learning_path_private WHERE object_id=?", (draft,)))
    assert path["scopes"]["learning"]["private"][0]["key"] == private_key("learning_path_private", actual)
    commitment = authority(plan_value, "commitment_content", promise)
    assert commitment["created_at"] == AT
    assert db.fetchone("SELECT content FROM learning_raw_artifact WHERE artifact_id=?", (artifacts[1],))[0] == "SECRET_4"


def test_same_old_sql_clone_has_same_authority_independent_of_new_network_actor(source, tmp_path):
    old_artifacts(source.databases["learning"], OWNER)
    original = legacy.prepare(source)
    from app.db import Database
    from app.learning_storage import open_learning_database
    from pathlib import Path
    from types import SimpleNamespace
    main = Database(tmp_path / "clone-main.db", Path(__file__).resolve().parents[1] / "app/migrations")
    learning = open_learning_database(tmp_path / "clone-learning.db")
    gate = WorkspaceGate(tmp_path / "clone.lock")
    try:
        source.databases["main"].connection.backup(main.connection)
        source.databases["learning"].connection.backup(learning.connection)
        clone = SimpleNamespace(databases=dict(main=main, learning=learning), gate=gate,
            workspace=source.workspace, owner_mapping=source.owner_mapping, device="OTHER_NETWORK_DEVICE", actor="OTHER_ACTOR")
        assert legacy.prepare(clone) == original
        with main.transaction() as c:
            c.execute("UPDATE local_identity SET device_id='different-original-device'")
        changed = legacy.prepare(clone)
        assert changed["digest"] != original["digest"]
        assert changed["authorities"][0]["purge_id"] != original["authorities"][0]["purge_id"]
    finally:
        gate.close(); main.close(); learning.close()


def test_unprovable_unadopted_path_stays_blocked_and_actual_material_tombstone_is_provable(source):
    db = source.databases["learning"]
    core, principal = LearningCore(db), Principal.user(OWNER)
    _, draft, _ = route(db, core, principal, confirmed=False)
    with db.transaction() as c:
        erase_path_private(c, OWNER, draft, AT)
    from test_sync_baseline_inventory import material
    material(db, "old-cleared-material", cleared=True)
    result = legacy.prepare(source)
    assert authority(result, "material_root", "root-old-cleared-material")["created_at"]
    assert dict(partition="learning", source_table="learning_path_private_tombstone",
        key=dict(owner_id=OWNER, object_id=draft), reason="path_version_authority_unavailable", root=None) in result["blocked"]
    assert not any(item["source_table"] == "learning_task_material" for item in result["blocked"])
    assert any(item["source_table"] == "learning_path_private" and item["key"]["object_id"] == draft and item["key"]["revision"] == 1 for item in result["blocked"])


def test_real_path_command_scope_includes_only_explicit_derived_unadopted_draft(source):
    db = source.databases["learning"]
    core, principal = LearningCore(db), Principal.user(OWNER)
    plan, original, version = route(db, core, principal)
    derived = core.execute(principal, SavePathDraft(plan_id=plan, expected_revision=2, expected_organization_revision=1,
        title="SECRET_DERIVED", nodes=[dict(id="n", title="SECRET_NODE")], entry_node_id="n", current_node_id="n",
        intent="change_scope", source_version_id=version), "derived")["draft_id"]
    _, unrelated, _ = route(db, core, principal, confirmed=False, suffix="unrelated")
    core.execute(principal, PurgePathContent(plan_id=plan, version_id=version, expected_revision=3, confirmation="PURGE"), "purge-path")
    result = legacy.prepare(source)
    assert result["blocked"] == []
    scope = authority(result, "path_content", version)["scopes"]["learning"]["private"]
    assert {item["key"]["object_id"] for item in scope} == {original, derived}
    assert db.fetchone("SELECT purged_at FROM learning_path_private WHERE object_id=?", (unrelated,))[0] is None
    event = db.fetchone("SELECT payload_json FROM learning_event WHERE event_type='path.content_purged'")
    assert set(parse(event[0].encode())["object_ids"]) == {original, derived}


def test_actual_graph_run_and_its_candidate_scope_do_not_include_other_run(source):
    db = source.databases["learning"]
    created = chain(db, OWNER, "graph-source")
    core, principal = created["core"], created["principal"]
    second = core.execute(principal, CreateOutcome(object_description="target", behavior="check", context_key="synthetic-context"), "second")["id"]
    from app.core.outcome_graph import outcome_input
    with db.transaction() as c:
        inputs = [outcome_input(c, OWNER, identifier) for identifier in (created["outcome"], second)]
    ids = []
    for index in range(2):
        run = core.execute(principal, StartGraphRun(outcome_ids=[created["outcome"], second], provider_snapshot={}, inputs=inputs), "run-" + str(index))["id"]
        core.execute(principal, FinishGraphRun(run_id=run, expected_revision=1, status="succeeded", candidates=[dict(
            source_outcome_id=created["outcome"], target_outcome_id=second, relation_type="prerequisite",
            context_key="synthetic-context", rationale="SECRET_RATIONALE")]), "finish-" + str(index))
        ids.append(run)
    core.execute(principal, PurgeGraphRun(run_id=ids[0], expected_revision=2, confirmation="PURGE"), "purge-run")
    value = legacy.prepare(source)
    assert value["blocked"] == []
    selected = authority(value, "graph_run", ids[0])
    keys = [item["key"] for item in selected["scopes"]["learning"]["private"]]
    candidate = db.fetchone("SELECT id FROM learning_graph_candidate WHERE run_id=?", (ids[0],))[0]
    assert {key["object_id"] for key in keys} == {ids[0], candidate}
    assert all(key["object_id"] != ids[1] for key in keys)
    assert db.fetchone("SELECT status FROM learning_graph_run WHERE id=?", (ids[1],))[0] == "succeeded"


def stream(db, runtime, owner, aggregate, identifier):
    """Use the actual portable envelope recipe, with no imagined old payload."""
    from app import sync_baseline_history as native
    from app.core.events import canonical, event_digest
    from app.sync_event_ext import SUPPORTED_TYPES, portable_payload
    from app.sync_learning_stream import _capture_private_v2, _private_requirements, portable_event_digest, stream_id
    events, commands, previous = [], {}, None
    for stored in db.fetchall("SELECT * FROM learning_event WHERE owner_id=? AND aggregate_type=? AND aggregate_id=? ORDER BY aggregate_version", (owner, aggregate, identifier)):
        row = dict(stored); row.pop("position")
        assert row["event_hash"] == event_digest(row)
        event = {key: value for key, value in row.items() if key != "event_hash"}
        if event["event_type"] in SUPPORTED_TYPES:
            event["payload_json"] = canonical(portable_payload(event["event_type"], parse(event["payload_json"].encode())))
        envelope = dict(event=event, source_event_hash=row["event_hash"], source_device_id="device", previous_event_id=previous)
        envelope["portable_event_digest"] = portable_event_digest(envelope)
        events.append(envelope); previous = event["event_id"]
        commands[event["command_id"]] = dict(db.fetchone("SELECT * FROM learning_command WHERE id=?", (event["command_id"],)))
    commands = [commands[key] for key in sorted(commands)]
    with db.transaction() as c:
        if any(native._private_row(c, owner, item)[1]["purged_at"] is not None for item in _private_requirements(events)):
            body = native.build(runtime, c, owner, None, events, commands, aggregate, identifier)
            schema = 5
        else:
            body = dict(owner_id=PORTABLE, history_schema=2, id=stream_id(aggregate, identifier),
                aggregate_type=aggregate, aggregate_id=identifier, through_version=events[-1]["event"]["aggregate_version"],
                base=None, events=events, commands=commands, private_content=_capture_private_v2(c, owner, events))
            schema = 2
    raw = encode(body)
    revision = dict(workspace_id=runtime.workspace, kind="learning_stream", object_id=body["id"], schema_version=schema,
        parents=[], operation="put", payload=dict(sha256=hashlib.sha256(raw).hexdigest(), byte_length=len(raw), codec="json"),
        refs=[], lineage=[], origin_device_id="device", created_at=events[-1]["event"]["occurred_at"])
    return revision, body


def test_actual_artifact_source_erasure_imports_only_its_graph_private_copy_and_preserves_formal_state(source, tmp_path, monkeypatch):
    from app import sync_baseline_history as native
    from app.learning_storage import open_learning_database
    from app.sync_learning_stream import project
    from app.sync_purge_scope import save
    from types import SimpleNamespace
    db = source.databases["learning"]
    created, artifacts = old_artifacts(db, OWNER, purge=False)
    core, principal = created["core"], created["principal"]
    second = core.execute(principal, CreateOutcome(object_description="second", behavior="check", context_key="synthetic-context"), "second")["id"]
    relations = []
    for index in range(2):
        value = core.execute(principal, CreateRelation(source_outcome_id=created["outcome"], target_outcome_id=second,
            relation_type="prerequisite" if index == 0 else "overlap", context_key="synthetic-context",
            rationale="SECRET_GRAPH_" + str(index), source_refs=[dict(kind="artifact", id=artifacts[index], version=1)]), "relation-" + str(index))
        relations.append(value["id"])
    core.execute(principal, PurgeArtifact(artifact_id=artifacts[0], expected_version=7, confirmation="PURGE"), "purge")
    assert not db.fetchone("SELECT 1 FROM sqlite_master WHERE name LIKE 'sync_%'")
    facts = db.fetchone("SELECT status,purged_at,created_at,updated_at FROM learning_outcome_relation WHERE id=?", (relations[0],))[:]
    assert facts[0:2] == ("active", None)
    plan = legacy.prepare(source)
    assert plan["blocked"] == []
    chosen = authority(plan, "learning_artifact", artifacts[0])
    assert {item["source_table"] for item in chosen["scopes"]["learning"]["private"]} == {"learning_raw_artifact", "learning_graph_private"}
    assert all(item["key"].get("object_id") != relations[1] for item in chosen["scopes"]["learning"]["private"])
    assert any(item["source_table"] == "learning_graph_source" for item in chosen["evidence"])
    # install_scope's actual atomic SourceUnit path is covered below. Bind the
    # independently verified descriptors for this isolated schema5 projection.
    install_sync_schema(db)
    known = [dict(purge_id=value["purge_id"], workspace_id=source.workspace, initiator_device_id=value["source_device_id"],
        legacy_origin=True, target_roots=value["target_roots"], closure_rule_version=1, confirmed_scope_digest=value["confirmed_scope_digest"],
        target_devices=["real-network-A"], created_at=value["created_at"]) for value in plan["authorities"]]
    with db.transaction() as c:
        for value in plan["authorities"]:
            save(c, value["purge_id"], OWNER, value["scopes"]["learning"])
    source.purges = SimpleNamespace(all_fences=lambda: known)
    source.history_private_scope = lambda fence: load(db.connection, fence["purge_id"], OWNER)["private"]
    packets = [stream(db, source, OWNER, aggregate, identifier) for aggregate, identifier in (
        ("outcome", created["outcome"]), ("outcome", second), ("action", created["action"]),
        ("outcome_relation", relations[0]), ("outcome_relation", relations[1]))]
    assert packets[3][0]["schema_version"] == 5 and packets[4][0]["schema_version"] == 2
    packed = encode([body for _, body in packets]).decode()
    assert "SECRET_GRAPH_0" not in packed and "SECRET_GRAPH_1" in packed
    target = open_learning_database(tmp_path / "receiver.db")
    try:
        with target.transaction() as c:
            c.execute("INSERT INTO local_identity VALUES (?,?,?,?,?,?)", ("target", "receiver-device", "Synthetic", "UTC", AT, AT))
        install_sync_schema(target)
        target.connection.execute("INSERT INTO sync_owner_map VALUES (?,?)", ("target", PORTABLE))
        monkeypatch.setattr(LearningCore, "execute", lambda *args, **kwargs: pytest.fail("No business/model reexecution"))
        with target.transaction() as c:
            for revision, body in packets:
                if revision["schema_version"] == 5:
                    native.project(c, revision, body, "target", lambda _: pytest.fail("No blob"), purge_fences=known)
                else:
                    project(c, revision, body, "target", lambda _: pytest.fail("No blob"))
        assert target.fetchone("SELECT status,purged_at,created_at,updated_at FROM learning_outcome_relation WHERE id=?", (relations[0],))[:] == facts
        assert target.fetchone("SELECT content_json,content_hash FROM learning_graph_private WHERE kind='relation' AND object_id=?", (relations[0],))[:] == (None, None)
        assert "SECRET_GRAPH_1" in target.fetchone("SELECT content_json FROM learning_graph_private WHERE kind='relation' AND object_id=?", (relations[1],))[0]
        assert target.fetchone("PRAGMA foreign_key_check") is None
    finally:
        target.close()


@contextmanager
def installed(tmp_path):
    with make_client(tmp_path, streaming_handler) as client:
        authorize(client)
        owner = client.app.state.auth.ensure_local_identity()["id"]
        runtime = CaptureRuntime(client.app.state.materials, workspace_id="legacy-workspace", actor_id="A", device_id="new-network-A",
            owner_mapping={owner: PORTABLE}, cipher=PayloadCipher(Fernet.generate_key()))
        try:
            # Produce actual old business erasures without creating an archive.
            # The prepare-only tests above exercise databases with no Sync at all.
            with runtime.internal():
                old_artifacts(runtime.databases["learning"], owner)
            yield runtime, owner
        finally:
            runtime.close()


def fences(runtime, plan):
    return [dict(purge_id=value["purge_id"], workspace_id=runtime.workspace, initiator_device_id=value["source_device_id"],
        legacy_origin=True, target_roots=value["target_roots"], closure_rule_version=1,
        confirmed_scope_digest=value["confirmed_scope_digest"], created_at=value["created_at"],
        target_devices=runtime.purges.ledger.members()["devices"]) for value in plan["authorities"]]


def test_sourceunit_rollback_then_closed_gate_crash_recovery_activation_has_no_erased_receipt(tmp_path):
    with installed(tmp_path) as (runtime, owner):
        value = legacy.prepare(runtime)
        assert not value["blocked"]
        supplied = fences(runtime, value)
        ledger = runtime.purges.ledger
        with runtime.gate.lock:
            runtime.local.baseline = True
            with pytest.raises(RuntimeError, match="before_commit"):
                with runtime.source_units.operation():
                    legacy.install_scope(runtime, value)
                    raise RuntimeError("before_commit")
            with runtime.internal():
                assert all(not db.fetchone("SELECT 1 FROM sync_purge_scope") for db in runtime.databases.values())
            assert ledger.fences()["fences"] == [] and ledger.receipts() == []
            with runtime.source_units.operation(before_capture=lambda: setattr(runtime.gate, "ready", False)):
                legacy.install_scope(runtime, value)
            runtime.local.baseline = False
        # A process stopping here has committed recoverable SQL and no ledger
        # authority. The host must retain its barrier through startup activation.
        assert not runtime.gate.ready
        with pytest.raises(SyncStorageError, match="recovery_required"):
            with runtime.gate.access():
                pytest.fail("No public export before activation")
        recovered = legacy.prepare(runtime)
        assert recovered == value
        assert ledger.fences()["fences"] == []
        wrong = deepcopy(supplied); wrong[0]["initiator_device_id"] = "invented-origin"
        with pytest.raises(SyncStorageError, match="fence_binding"):
            legacy.activate(runtime, recovered, wrong)
        assert ledger.fences()["fences"] == []
        accepted = legacy.activate(runtime, recovered, supplied)
        assert legacy.activate(runtime, recovered, supplied) == accepted
        assert ledger.receipts() == [] and not runtime.gate.ready
        assert supplied[0]["initiator_device_id"] not in ledger.members()["devices"]
        assert set(ledger.status(accepted[0])["devices"].values()) == {"pending"}
        with runtime.internal():
            for partition, db in runtime.databases.items():
                assert load(db.connection, accepted[0], owner) == value["authorities"][0]["scopes"][partition]
            assert all(not db.fetchone("SELECT 1 FROM sync_purge_applied") for db in runtime.databases.values())


def test_install_rejects_outside_sourceunit_stale_or_forged_scope_and_activate_requires_commit(tmp_path):
    with installed(tmp_path) as (runtime, _):
        value = legacy.prepare(runtime)
        with pytest.raises(SyncStorageError, match="source_unit_required"):
            legacy.install_scope(runtime, value)
        supplied = fences(runtime, value)
        runtime.gate.ready = False
        with pytest.raises(SyncStorageError, match="scope_not_committed"):
            legacy.activate(runtime, value, supplied)
        runtime.gate.ready = True
        changed = deepcopy(value)
        changed["authorities"][0]["scopes"]["learning"]["private"][0]["key"]["artifact_id"] = "unrelated-artifact"
        with runtime.gate.lock:
            runtime.local.baseline = True
            with pytest.raises(SyncStorageError, match="stale_plan"):
                with runtime.source_units.operation():
                    legacy.install_scope(runtime, changed)
            runtime.local.baseline = False
        assert runtime.purges.ledger.fences()["fences"] == []


@contextmanager
def native_source(worlds, tmp_path):
    """A real old SQL owner, separate from a future network identity."""
    from pathlib import Path
    from types import SimpleNamespace
    from app.db import Database
    from test_learning_verifications import IDENTITY
    source, _ = worlds
    main = Database(tmp_path / "native-main.db", Path(__file__).resolve().parents[1] / "app/migrations")
    gate = WorkspaceGate(tmp_path / "native-legacy.lock")
    owner = IDENTITY["id"]
    try:
        with main.transaction() as c:
            c.execute("INSERT INTO local_identity VALUES (?,?,?,?,?,?)", (owner, owner + "-device", "Synthetic", "UTC", AT, AT))
        yield SimpleNamespace(databases={"main": main, "learning": source}, gate=gate, workspace="synthetic-workspace",
            owner_mapping={owner: PORTABLE}, device="new-network-device")
    finally:
        gate.close(); main.close()


def bind_native_plan(runtime, plan):
    from types import SimpleNamespace
    from app.sync_purge_scope import save
    from test_learning_verifications import IDENTITY
    db = runtime.databases["learning"]
    known = [dict(purge_id=value["purge_id"], workspace_id=runtime.workspace, initiator_device_id=value["source_device_id"],
        legacy_origin=True, target_roots=value["target_roots"], closure_rule_version=1, confirmed_scope_digest=value["confirmed_scope_digest"],
        target_devices=["new-network-device"], created_at=value["created_at"]) for value in plan["authorities"]]
    with db.transaction() as c:
        for value in plan["authorities"]:
            save(c, value["purge_id"], value["owner_id"], value["scopes"]["learning"])
    runtime.purges = SimpleNamespace(all_fences=lambda: known)
    for category in ("assessment", "evidence", "outcome"):
        setattr(runtime, "history_" + category + "_scope", lambda fence, name=category: load(db.connection, fence["purge_id"], IDENTITY["id"])[name])
    return known


@pytest.mark.asyncio
@pytest.mark.parametrize("whole", [True, False])
async def test_actual_assessment_purge_scopes_are_accepted_by_each_native5_builder(worlds, tmp_path, whole):
    from app import sync_baseline_assessment as native
    from test_learning_verifications import IDENTITY
    from test_sync_baseline_assessment import history
    world = await history(worlds, whole=whole)
    db = world["source"]
    # Remove the component fixture's old scope: prepare must prove SQL itself.
    with db.transaction() as c:
        c.execute("DELETE FROM sync_purge_scope")
    with native_source(worlds, tmp_path) as runtime:
        before_changes = [db.connection.total_changes for db in runtime.databases.values()]
        plan = legacy.prepare(runtime)
        assert plan["blocked"] == []
        assert legacy.prepare(runtime) == plan
        assert before_changes == [db.connection.total_changes for db in runtime.databases.values()]
        assert b"NATIVE PRIVATE" not in encode(plan)
        bind_native_plan(runtime, plan)
        assert legacy.prepare(runtime) == plan
        for kind, key in (("verification", "verification"), ("verification_submission_source", "submission"),
                ("question_discussion", "discussion"), ("targeted_practice", "practice")):
            with db.transaction() as c:
                body = native.build(runtime, c, IDENTITY["id"], kind, world[key])
            assert body["private_dispositions"] and body["assessment_schema"] == 5
        assert all(value["source_device_id"] == IDENTITY["id"] + "-device" for value in plan["authorities"])
        if whole:
            value = authority(plan, "verification", world["verification"])
            assert {item["source_table"] for item in value["scopes"]["learning"]["assessment"]} == {
                "learning_verification", "learning_verification_submission", "learning_verification_evaluation"}
        else:
            assert not any(value["target_roots"] == [dict(kind="verification", object_id=world["verification"])] for value in plan["authorities"])
            with db.transaction() as c:
                c.execute("UPDATE learning_question_discussion SET purged_at=NULL WHERE id=?", (world["discussion"],))
            missing = legacy.prepare(runtime)
            assert any(item["reason"] == "partial_discussion_source_unavailable" for item in missing["blocked"])
            assert not any(value["target_roots"] == [dict(kind="question_discussion", object_id=world["discussion"])] for value in missing["authorities"])


@pytest.mark.asyncio
async def test_actual_evidence_a_erasure_and_shared_b_review_have_exact_native_scope(worlds, tmp_path):
    from app import sync_baseline_evidence as native
    from test_learning_verifications import IDENTITY
    from test_sync_baseline_evidence import evidence_history
    from test_sync_evidence import stream_keys
    db, _ = worlds
    world = await evidence_history(db)
    with db.transaction() as c:
        c.execute("DELETE FROM sync_purge_scope")
    with native_source(worlds, tmp_path) as runtime:
        plan = legacy.prepare(runtime)
        assert not plan["blocked"]
        value = authority(plan, "learning_artifact", world["created"]["artifact"])
        scope = value["scopes"]["learning"]["evidence"]
        assert world["claims"][0]["id"] in scope["claim_ids"]
        assert world["claims"][1]["id"] not in scope["claim_ids"]
        assert b"ERASE SHARED REASON" not in encode(plan)
        assert any(item["source_table"] == "learning_batch_review_action" for item in value["evidence"])
        bind_native_plan(runtime, plan)
        bodies = []
        for key in stream_keys(db):
            with db.transaction() as c:
                body = native.build(runtime, c, IDENTITY["id"], "learning_evidence_stream", key)
            if body is not None:
                bodies.append(body)
        assert bodies and any(body["batch_sources"] for body in bodies)
        assert all(item["claim_id"] != world["claims"][1]["id"] for body in bodies for item in body["claim_dispositions"])
        assert db.fetchone("SELECT status FROM learning_evidence_claim WHERE id=?", (world["claims"][1]["id"],))[0] == "adopted"


@pytest.mark.asyncio
async def test_actual_completion_and_delayed_tombstones_feed_native5_and_residual_invalidates_plan(worlds, tmp_path):
    import json
    from app import sync_baseline_evidence as native
    from app.completion import CompletionService
    from test_completion import OPINION, request
    from test_learning_verifications import IDENTITY, create_context, verification_service
    from test_sync_baseline_evidence import completed_follow_up
    db, _ = worlds
    _, follow_up = completed_follow_up(db)
    context = create_context(db, start=False)
    service = CompletionService(verification_service(db, [json.dumps(OPINION)]))
    completion = service.create(IDENTITY, context["delegation_id"], request("external_material"))
    completion = await service.review(IDENTITY, completion["id"], "review")
    with db.transaction() as c:
        erase(c, IDENTITY["id"], "completion", completion["id"], AT)
        erase(c, IDENTITY["id"], "delayed", follow_up, AT)
    with native_source(worlds, tmp_path) as runtime:
        plan = legacy.prepare(runtime)
        assert not plan["blocked"]
        bind_native_plan(runtime, plan)
        for kind, identifier in (("learning_completion", completion["id"]), ("learning_delayed_follow_up", follow_up)):
            value = authority(plan, kind, identifier)
            assert value["created_at"] == AT
            with db.transaction() as c:
                body = native.build(runtime, c, IDENTITY["id"], kind, identifier)
            assert body["baseline_fences"] == [value["purge_id"]]
        with db.transaction() as c:
            c.execute("UPDATE learning_delayed_follow_up SET status='completed' WHERE id=?", (follow_up,))
        altered = legacy.prepare(runtime)
        assert altered["digest"] != plan["digest"]
        assert any(item["key"] == {"id": follow_up} and item["reason"] == "incomplete_domain_erasure" for item in altered["blocked"])
