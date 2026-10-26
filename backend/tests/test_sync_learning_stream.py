"""Synthetic Core history transfer between isolated stores; no model calls."""
import copy
import hashlib
from contextlib import contextmanager
from types import MethodType, SimpleNamespace

import pytest
from cryptography.fernet import Fernet

from app.core.commands import (CorrectArtifact, CreateDelegation, CreateLearningAction, CreateOutcome,
                               ChangeGoalStatus, EndSession, SaveTextArtifact, StartSession)
from app.core.events import event_digest
from app.core.learning import LearningCore
from app.learning_domain import Principal
from app.goal_lifecycle import goal_review
from app.learning_storage import open_learning_database
from app.standards import load_approved_standard_package, seed_standard_package
from app.sync_canonical import encode, parse, revision_id
from app.sync_capture import CaptureRuntime
from app.sync_learning_stream import (
    capture_standard, capture_stream, historical_sessions, logical_dependencies, project,
    represented_objects, required_blobs, stream_id, validate_payload,
)
from app.sync_storage import PayloadCipher, SyncStorageError, SyncStore
from test_learning_setup import setup_command


SOURCE = "source-owner"
TARGET = "target-owner"
PORTABLE = "workspace-owner"
NOW = "2026-10-25T08:00:00Z"
CONTENT = "合成原始依据😀\n字节与顺序保持"


def recorder(db, owner, device):
    store = SyncStore(db, PayloadCipher(Fernet.generate_key()), workspace_id="synthetic-workspace",
                      actor_id=device + "-actor", device_id=device, partition="learning")
    result = SimpleNamespace(stores={"learning": store}, owner_mapping={owner: PORTABLE},
                             workspace="synthetic-workspace", device=device, local=SimpleNamespace(),
                             source_device=lambda _: device, check_revision=lambda *_: None)
    result._record = MethodType(CaptureRuntime._record, result)
    result._reference = MethodType(CaptureRuntime._reference, result)
    db.connection.execute("INSERT INTO sync_owner_map VALUES (?,?)", (owner, PORTABLE))
    return result


@pytest.fixture
def worlds(tmp_path):
    databases = []
    result = []
    for name, owner in (("source", SOURCE), ("target", TARGET)):
        db = open_learning_database(tmp_path / (name + ".sqlite3"))
        databases.append(db)
        for identity in (owner, "foreign-owner"):
            db.connection.execute("INSERT INTO local_identity VALUES (?,?,?,?,?,?)",
                                  (identity, identity + "-device", "Synthetic", "UTC", NOW, NOW))
        result.append((db, recorder(db, owner, name + "-device")))
    try:
        yield result
    finally:
        for db in databases:
            db.close()


def chain(db, owner, key="source", standard=None):
    core, principal = LearningCore(db), Principal.user(owner)
    context = standard["context_key"] if standard else "synthetic-context"
    action = core.execute(principal, CreateLearningAction(title="合成行动", context_key=context), key + "-action")
    if standard:
        outcome_id, criterion_id = standard["outcome_id"], standard["id"]
    else:
        outcome = core.execute(principal, CreateOutcome(object_description="合成成果", behavior="能解释",
                               context_key=context), key + "-outcome")
        outcome_id, criterion_id = outcome["id"], None
    delegation = core.execute(principal, CreateDelegation(action_id=action["id"], outcome_id=outcome_id,
        criterion_id=criterion_id, boundaries="合成边界", stop_conditions="完成后停止", expected_version=1), key + "-delegation")
    return dict(core=core, principal=principal, action=action["id"], outcome=outcome_id,
                delegation=delegation["id"], version=delegation["version"])


def capture(db, runtime, aggregate_type, identifier, group="synthetic-group"):
    owner = next(iter(runtime.owner_mapping))
    sql_id = db.fetchone("SELECT json_array(?,?,?)", (owner, aggregate_type, identifier))[0]
    with db.transaction() as c:
        saved = capture_stream(runtime, c, group, sql_id)
    if saved is None:
        return None
    change = saved[0]
    row = db.fetchone("SELECT content_cipher FROM sync_payload WHERE sha256=?", (change["revision"]["payload"]["sha256"],))
    body = parse(runtime.stores["learning"].cipher.open(row[0]))
    return change["revision"], body


def no_blob(_):
    pytest.fail("These adapters contain their required typed content inline")


def apply(db, packet, owner=TARGET):
    with db.transaction() as c:
        project(c, packet[0], packet[1], owner, no_blob)


def prepare(worlds):
    (source, runtime), (target, _) = worlds
    created = chain(source, SOURCE)
    outcome = capture(source, runtime, "outcome", created["outcome"])
    action = capture(source, runtime, "action", created["action"])
    return created, outcome, action


def finished_suffix(source, runtime, created):
    core, principal = created["core"], created["principal"]
    session = core.execute(principal, StartSession(delegation_id=created["delegation"], expected_version=2), "start")
    artifact = core.execute(principal, SaveTextArtifact(session_id=session["id"], content=CONTENT, expected_version=3), "artifact")
    core.execute(principal, CorrectArtifact(artifact_id=artifact["id"], content=CONTENT + "\n修订", expected_version=4), "correct")
    assert capture(source, runtime, "action", created["action"], "active-group") is None
    core.execute(principal, EndSession(session_id=session["id"], disposition="ended", expected_version=5), "end")
    return capture(source, runtime, "action", created["action"], "suffix-group"), session["id"], artifact["id"]


def test_source_suffix_is_captured_only_after_session_end_and_original_hashes_stay_intact(worlds):
    (source, runtime), _ = worlds
    created, outcome, first = prepare(worlds)
    suffix, session_id, artifact_id = finished_suffix(source, runtime, created)
    revision, body = suffix
    assert body["base"] == {"event_id": first[1]["events"][-1]["event_id"], "event_hash": first[1]["events"][-1]["event_hash"]}
    assert revision["parents"] and body["through_version"] == 6
    assert [event["aggregate_version"] for event in body["events"]] == [3, 4, 5, 6]
    for event in body["events"]:
        local = dict(source.fetchone("SELECT * FROM learning_event WHERE event_id=?", (event["event_id"],)))
        local.pop("position")
        assert event == local and event["event_hash"] == event_digest(event)
    assert [row["content"] for row in body["private_content"]] == [CONTENT, CONTENT + "\n修订"]
    assert {"kind": "learning_artifact", "object_id": artifact_id} in revision["lineage"]
    assert ("learning_action", created["action"]) in represented_objects(body)
    assert required_blobs(revision, body) == []
    assert capture(source, runtime, "action", created["action"], "unchanged") is None


def test_import_maps_identity_and_builds_verifiable_local_hashes_without_rewriting_source(worlds, monkeypatch):
    (source, runtime), (target, _) = worlds
    created, outcome, first = prepare(worlds)
    suffix, session_id, artifact_id = finished_suffix(source, runtime, created)
    original = copy.deepcopy([outcome, first, suffix])
    # Any accidental command execution or model generation after source setup
    # would fail. apply_event itself performs only its established SQL effects.
    monkeypatch.setattr(LearningCore, "execute", lambda *_: pytest.fail("Reception must not execute commands"))
    for packet in (outcome, first, suffix):
        validate_payload(*packet)
        apply(target, packet)
    assert [outcome, first, suffix] == original
    local_events = [dict(row) for row in target.fetchall("SELECT * FROM learning_event WHERE owner_id=? ORDER BY position", (TARGET,))]
    assert LearningCore(target)._validate_event_stream(local_events)
    for row in local_events:
        origin = target.fetchone("SELECT * FROM sync_event_origin WHERE event_id=?", (row["event_id"],))
        source_row = source.fetchone("SELECT * FROM learning_event WHERE event_id=?", (row["event_id"],))
        assert row["actor_id"] == "sync:source-device:" + SOURCE
        assert origin["source_event_hash"] == source_row["event_hash"]
        assert origin["local_event_hash"] == row["event_hash"] != source_row["event_hash"]
        assert row["payload_json"] == source_row["payload_json"]
    assert target.fetchone("SELECT status FROM learning_session WHERE id=?", (session_id,))[0] == "ended"
    assert [row[0] for row in target.fetchall("SELECT content FROM learning_raw_artifact WHERE artifact_id=? ORDER BY content_version", (artifact_id,))] == [CONTENT, CONTENT + "\n修订"]
    before = target.connection.total_changes
    apply(target, suffix)
    assert target.connection.total_changes == before


def test_historical_remote_sessions_preserve_another_local_active_session_and_replay(worlds, monkeypatch):
    (source, runtime), (target, _) = worlds
    created, outcome, first = prepare(worlds)
    suffix, _, _ = finished_suffix(source, runtime, created)
    local = chain(target, TARGET, "source")  # Same request keys, different actor namespace.
    active = local["core"].execute(local["principal"], StartSession(delegation_id=local["delegation"], expected_version=2), "start")
    before = dict(target.fetchone("SELECT * FROM learning_session WHERE id=?", (active["id"],)))
    for packet in (outcome, first, suffix):
        apply(target, packet)
    assert dict(target.fetchone("SELECT * FROM learning_session WHERE id=?", (active["id"],))) == before
    assert target.fetchone("SELECT COUNT(*) FROM learning_session WHERE status='running'")[0] == 1
    assert target.fetchone("SELECT sql FROM sqlite_master WHERE name='learning_one_running_session'")
    # The host's replay integration wraps its existing transaction with this
    # helper; exercise that contract without changing the shared Core module.
    transaction = target.transaction
    @contextmanager
    def replay_transaction(**kwargs):
        with transaction(**kwargs) as c, historical_sessions(c):
            yield c
    monkeypatch.setattr(target, "transaction", replay_transaction)
    replay = LearningCore(target).replay(Principal.user(TARGET))
    assert replay["comparison"]["matched"] is True
    assert dict(target.fetchone("SELECT * FROM learning_session WHERE id=?", (active["id"],))) == before


def test_missing_dependency_and_owner_mapping_reject_without_partial_writes(worlds):
    _, (target, _) = worlds
    _, outcome, action = prepare(worlds)
    with pytest.raises(SyncStorageError):
        apply(target, action)
    assert target.fetchone("SELECT COUNT(*) FROM learning_action")[0] == 0
    assert target.fetchone("SELECT COUNT(*) FROM learning_command")[0] == 0
    assert target.fetchone("SELECT COUNT(*) FROM learning_event")[0] == 0
    assert target.fetchone("SELECT sql FROM sqlite_master WHERE name='learning_one_running_session'")
    changed = copy.deepcopy(outcome[1]) | {"owner_id": "unmapped-workspace-owner"}
    with pytest.raises(SyncStorageError, match="owner_mismatch"):
        apply(target, (make_revision(changed, outcome[0]), changed))
    with pytest.raises(SyncStorageError, match="local_owner_missing"):
        apply(target, outcome, owner="missing-owner")
    apply(target, outcome)
    apply(target, action)


def test_capture_requires_real_published_dependencies(worlds):
    (source, runtime), _ = worlds
    created = chain(source, SOURCE)
    with pytest.raises(SyncStorageError, match="dependency_unavailable"):
        capture(source, runtime, "action", created["action"])
    assert source.fetchone("SELECT COUNT(*) FROM sync_journal")[0] == 0


def test_remote_end_event_cannot_stop_another_local_action_session(worlds):
    (source, runtime), (target, _) = worlds
    created, outcome, first = prepare(worlds)
    suffix, _, _ = finished_suffix(source, runtime, created)
    for packet in (outcome, first, suffix):
        apply(target, packet)
    local = chain(target, TARGET, "local")
    active = local["core"].execute(local["principal"], StartSession(delegation_id=local["delegation"], expected_version=2), "local-start")
    before = dict(target.fetchone("SELECT * FROM learning_session WHERE id=?", (active["id"],)))
    body = copy.deepcopy(suffix[1])
    previous = body["events"][-1]
    forged = copy.deepcopy(previous)
    payload = parse(forged["payload_json"].encode()) | dict(session_id=active["id"])
    forged.update(event_id="forged-event", aggregate_version=7, previous_hash=previous["event_hash"],
                  command_id="forged-command", idempotency_key="forged-key", payload_json=encode(payload).decode())
    forged["event_hash"] = event_digest(forged)
    command = copy.deepcopy(next(row for row in body["commands"] if row["id"] == previous["command_id"]))
    command.update(id=forged["command_id"], idempotency_key=forged["idempotency_key"], result_json=encode(dict(
        id=payload["id"], aggregate_id=forged["aggregate_id"], version=7, event_id=forged["event_id"])).decode())
    body.update(through_version=7, base={key: previous[key] for key in ("event_id", "event_hash")},
                events=[forged], commands=[command], private_content=[])
    revision = make_revision(body, suffix[0] | dict(parents=[revision_id(suffix[0])]))
    validate_payload(revision, body)
    with pytest.raises(SyncStorageError, match="event_scope"):
        apply(target, (revision, body))
    assert dict(target.fetchone("SELECT * FROM learning_session WHERE id=?", (active["id"],))) == before
    assert target.fetchone("SELECT 1 FROM learning_event WHERE event_id='forged-event'") is None
    assert target.fetchone("SELECT 1 FROM learning_command WHERE id='forged-command'") is None
    assert target.fetchone("SELECT sql FROM sqlite_master WHERE name='learning_one_running_session'")


def test_existing_local_aggregate_history_cannot_be_overwritten(worlds, monkeypatch):
    _, (target, _) = worlds
    created, outcome, action = prepare(worlds)
    identifiers = iter(("local-command", created["action"], "local-audit"))
    monkeypatch.setattr("app.core.learning.uuid4", lambda: next(identifiers))
    LearningCore(target).execute(Principal.user(TARGET), CreateLearningAction(
        title="本机已有行动", context_key="synthetic-context"), "local-key")
    existing = dict(target.fetchone("SELECT * FROM learning_action WHERE id=?", (created["action"],)))
    apply(target, outcome)
    with pytest.raises(SyncStorageError, match="local_history_conflict"):
        apply(target, action)
    assert dict(target.fetchone("SELECT * FROM learning_action WHERE id=?", (created["action"],))) == existing
    assert target.fetchone("SELECT COUNT(*) FROM learning_event WHERE aggregate_type='action'")[0] == 1


def test_setup_creation_and_first_goal_status_keep_the_explicit_creation_anchor(worlds):
    (source, runtime), (target, _) = worlds
    core, principal = LearningCore(source), Principal.user(SOURCE)
    setup = core.execute(principal, setup_command(), "setup")
    packets = [capture(source, runtime, kind, setup[key]) for kind, key in (
        ("outcome", "outcome_id"), ("action", "action_id"), ("setup", "setup_id"))]
    for packet in packets:
        apply(target, packet)
    with source.transaction() as c:
        review = goal_review(c, SOURCE, setup["goal_id"])
    core.execute(principal, ChangeGoalStatus(goal_id=setup["goal_id"], status="paused",
        expected_version=review["goal"]["version"], review_key=review["review_key"]), "pause")
    goal = capture(source, runtime, "goal", setup["goal_id"])
    assert ("learning_goal", setup["goal_id"]) in represented_objects(goal[1])
    assert any(ref["object_id"] == stream_id("setup", setup["setup_id"]) and ref["role"] == "organization"
               for ref in goal[0]["refs"])
    apply(target, goal)
    assert target.fetchone("SELECT status FROM learning_goal WHERE id=?", (setup["goal_id"],))[0] == "paused"


def make_revision(body, previous):
    raw = encode(body)
    return previous | dict(payload=dict(sha256=hashlib.sha256(raw).hexdigest(), byte_length=len(raw), codec="json"))


@pytest.mark.parametrize("change", ["unknown", "command_result", "missing_private", "private_hash", "private_event", "source_hash", "base", "active"])
def test_strict_stream_payload_relationships(worlds, change):
    (source, runtime), _ = worlds
    created, _, _ = prepare(worlds)
    packet, _, _ = finished_suffix(source, runtime, created)
    revision, body = copy.deepcopy(packet)
    if change == "unknown":
        body["events"][0]["api_key"] = "secret-canary"
    elif change == "command_result":
        body["commands"][0]["result_json"] = '{"api_key":"secret-canary"}'
    elif change == "missing_private":
        body["private_content"].pop()
    elif change == "private_hash":
        body["private_content"][0]["content"] += "changed"
    elif change == "private_event":
        body["private_content"][0]["fact_event_id"] = "unrelated-event"
    elif change == "source_hash":
        body["events"][0]["event_hash"] = "0" * 64
    elif change == "base":
        body["base"]["event_hash"] = "0" * 64
    else:
        body["events"].pop()
        body["through_version"] -= 1
        used = {event["command_id"] for event in body["events"]}
        body["commands"] = [row for row in body["commands"] if row["id"] in used]
    with pytest.raises(SyncStorageError) as caught:
        validate_payload(make_revision(body, revision), body)
    assert "secret-canary" not in str(caught.value)


def test_static_standard_package_captures_and_projects_typed_immutable_content(worlds):
    (source, runtime), (target, _) = worlds
    seed_standard_package(source, SOURCE, load_approved_standard_package())
    package_id = source.fetchone("SELECT id FROM learning_standard_package")[0]
    with source.transaction() as c:
        change, _ = capture_standard(runtime, c, "standard-group", package_id)
    encrypted = source.fetchone("SELECT content_cipher FROM sync_payload WHERE sha256=?", (change["revision"]["payload"]["sha256"],))[0]
    body = parse(runtime.stores["learning"].cipher.open(encrypted))
    packet = change["revision"], body
    assert logical_dependencies(body) == []
    assert ("learning_criterion_version", body["criteria"][0]["id"]) in represented_objects(body)
    apply(target, packet)
    criterion = target.fetchone("SELECT * FROM learning_criterion_version WHERE id=?", (body["criteria"][0]["id"],))
    assert criterion["owner_id"] == TARGET and parse(criterion["recipe_json"].encode()) == body["criteria"][0]["recipe"]
    before = target.connection.total_changes
    apply(target, packet)
    assert target.connection.total_changes == before
    standard = dict(source.fetchone("SELECT * FROM learning_criterion_version LIMIT 1"))
    created = chain(source, SOURCE, standard=standard)
    action = capture(source, runtime, "action", created["action"])
    assert any(ref["kind"] == "standard_package" and ref["object_id"] == package_id for ref in action[0]["refs"])
    apply(target, action)
    changed = copy.deepcopy(body)
    changed["package"]["title"] += "changed"
    with pytest.raises(SyncStorageError, match="immutable_standard"):
        apply(target, (make_revision(changed, packet[0]), changed))


def test_standard_recipe_rejects_unknown_nested_fields(worlds):
    (source, runtime), _ = worlds
    seed_standard_package(source, SOURCE, load_approved_standard_package())
    package_id = source.fetchone("SELECT id FROM learning_standard_package")[0]
    with source.transaction() as c:
        change, _ = capture_standard(runtime, c, "standard-group", package_id)
    raw = source.fetchone("SELECT content_cipher FROM sync_payload WHERE sha256=?", (change["revision"]["payload"]["sha256"],))[0]
    body = parse(runtime.stores["learning"].cipher.open(raw))
    body["criteria"][0]["recipe"]["dimensions"][0]["api_key"] = "secret-canary"
    with pytest.raises(SyncStorageError) as caught:
        validate_payload(make_revision(body, change["revision"]), body)
    assert "secret-canary" not in str(caught.value)
