"""Portable event provenance, inert remote execution, and typed private originals."""
import copy
import hashlib
import json
from types import SimpleNamespace

import pytest

from app.core.coach_commands import ClaimCoachRun, FinishCoachRun, CancelCoachRun, SaveCoachSettings
from app.core.commands import CompleteLearningAction, EndSession, StartSession
from app.core.learning import LearningCore
from app.core.organization_commands import CreatePlan
from app.core.background_coach import budget
from app.coach_sources import input_state
from app.learning_domain import DomainError, Principal
from app.sync_canonical import encode, parse, revision_id
from app.sync_learning_stream import project, validate_payload, portable_event_digest
from app.sync_storage import SyncStorageError
from test_sync_learning_stream import worlds, SOURCE, TARGET, NOW, capture, chain  # noqa: F401


def receive(database, runtime, packet, owner=TARGET):
    """Model the receiver's durable archive preceding SQL projection."""
    revision, body = packet
    store = runtime.stores["learning"]
    raw = encode(body)
    with database.transaction() as connection:
        connection.execute("INSERT OR IGNORE INTO sync_revision VALUES (?,?,?,?)", (
            revision_id(revision), revision["kind"], revision["object_id"], store.cipher.seal(encode(revision))))
        connection.execute("INSERT OR IGNORE INTO sync_payload VALUES (?,?,?,?)", (
            revision["payload"]["sha256"], len(raw), "json", store.cipher.seal(raw)))
        project(connection, revision, body, owner, lambda _: pytest.fail("No blobs needed"))
        connection.execute("DELETE FROM sync_head WHERE kind=? AND object_id=?", (revision["kind"], revision["object_id"]))
        connection.execute("INSERT OR IGNORE INTO sync_head VALUES (?,?,?)", (revision["kind"], revision["object_id"], revision_id(revision)))


def rehash(packet, body):
    revision = copy.deepcopy(packet[0])
    raw = encode(body)
    revision["payload"] = dict(sha256=hashlib.sha256(raw).hexdigest(), byte_length=len(raw), codec="json")
    return revision, body


def test_new_organization_is_private_typed_and_source_hash_is_distinct_from_portable_digest(worlds):
    (source, source_runtime), (target, target_runtime) = worlds
    result = LearningCore(source).execute(Principal.user(SOURCE), CreatePlan(title="合成计划", description="合成正文"), "plan")
    # The receiver has an unrelated earlier position; source cutoff is not local
    # SQL identity, and cannot dictate local projection order.
    LearningCore(target).execute(Principal.user(TARGET), CreatePlan(title="本机计划"), "local-plan")
    packet = capture(source, source_runtime, "plan_organization", result["plan_id"])
    revision, body = packet
    assert revision["schema_version"] == body["history_schema"] == 2
    envelope = body["events"][0]
    row = source.fetchone("SELECT * FROM learning_event WHERE event_id=?", (envelope["event"]["event_id"],))
    assert envelope["source_event_hash"] == row["event_hash"]
    assert "event_hash" not in envelope["event"]
    assert envelope["portable_event_digest"] == portable_event_digest(envelope)
    assert body["private_content"][0]["source_table"] == "learning_plan_private"
    receive(target, target_runtime, packet)
    local = target.fetchone("SELECT * FROM learning_event WHERE event_id=?", (row["event_id"],))
    assert local["event_hash"] != row["event_hash"]
    assert json.loads(local["payload_json"])["cutoff_position"] == 1
    assert json.loads(envelope["event"]["payload_json"])["cutoff_position"] == 0
    assert target.fetchone("SELECT title FROM learning_plan WHERE id=?", (result["plan_id"],))[0] == "合成计划"
    receive(target, target_runtime, packet)
    bad = copy.deepcopy(body)
    bad["private_content"][0]["row"]["content_json"] = '{"title":"x","api_key":"synthetic-canary"}'
    with pytest.raises(SyncStorageError):
        validate_payload(*rehash(packet, bad))


def claim(core, database, owner, run_id, automatic=False):
    principal = Principal.user(owner)
    created = chain(database, owner, run_id)
    session = core.execute(principal, StartSession(delegation_id=created["delegation"], expected_version=2), run_id + "-start")
    ended = core.execute(principal, EndSession(session_id=session["id"], disposition="ended", expected_version=3), run_id + "-end")
    if automatic:
        core.execute(principal, SaveCoachSettings(enabled=True, timezone="UTC", max_calls_per_session=1,
            max_calls_per_day=3, cooldown_minutes=30, expected_revision=0), run_id + "-settings")
    ref = dict(kind="event", id=ended["event_id"], revision=4, action_id=created["action"],
        session_id=session["id"], delegation_id=created["delegation"], plan_id=None)
    with database.transaction() as connection:
        inputs = input_state(connection, owner, "global", None, [ref])
    core.execute(principal, ClaimCoachRun(run_id=run_id, scope="global", trigger="return" if automatic else "manual",
        inputs=inputs, provider_snapshot={}), run_id + "-claim")
    return created


def test_remote_queued_history_does_not_take_local_slot_budget_recovery_or_cancel_ownership(worlds):
    from app.background_coach import BackgroundCoach
    (source, source_runtime), (target, target_runtime) = worlds
    source_core, target_core = LearningCore(source), LearningCore(target)
    remote = claim(source_core, source, SOURCE, "remote-run", automatic=True)
    for aggregate, identifier in (("outcome", remote["outcome"]), ("action", remote["action"])):
        receive(target, target_runtime, capture(source, source_runtime, aggregate, identifier))
    packet = capture(source, source_runtime, "coach_run", "remote-run")
    receive(target, target_runtime, packet)
    assert target.fetchone("SELECT status,execution_device_id FROM learning_coach_run WHERE id='remote-run'")[:] == ("queued", "source-device")
    assert budget(target.connection, TARGET, NOW)["remaining_today"] == 3
    claim(target_core, target, TARGET, "local-run", automatic=True)
    assert target.fetchone("SELECT COUNT(*) FROM learning_coach_run WHERE status='queued'")[0] == 2
    for command in (CancelCoachRun(run_id="remote-run", expected_revision=1),
                    FinishCoachRun(run_id="remote-run", expected_revision=1, status="failed", reason="synthetic")):
        with pytest.raises(DomainError, match="coach_run_remote"):
            target_core.execute(Principal.user(TARGET), command, type(command).__name__)
    service = BackgroundCoach.__new__(BackgroundCoach)
    service.db, service.learning = target, SimpleNamespace(core=target_core)
    service.recover()
    assert target.fetchone("SELECT status FROM learning_coach_run WHERE id='local-run'")[0] == "failed"
    assert target.fetchone("SELECT status FROM learning_coach_run WHERE id='remote-run'")[0] == "queued"
    # Replay reads the original encrypted archive, including its source device.
    before = dict(target.fetchone("SELECT * FROM learning_coach_run WHERE id='remote-run'"))
    rebuilt = target_core.replay(Principal.user(TARGET), sync_runtime=target_runtime)
    assert rebuilt["comparison"]["matched"] is True
    assert dict(target.fetchone("SELECT * FROM learning_coach_run WHERE id='remote-run'")) == before


def test_forwarding_reuses_initial_envelope_and_local_suffix_uses_stable_previous_event_id(worlds):
    (source, source_runtime), (target, target_runtime) = worlds
    source_core = LearningCore(source)
    result = source_core.execute(Principal.user(SOURCE), CreatePlan(title="合成计划"), "plan")
    packet = capture(source, source_runtime, "plan_organization", result["plan_id"])
    receive(target, target_runtime, packet)
    # Make the transferred history a published baseline on the forwarding
    # device, then add an ordinary local edit to the same aggregate.
    from app.core.organization_commands import CreateModule
    LearningCore(target).execute(Principal.user(TARGET), CreateModule(plan_id=result["plan_id"], expected_revision=1,
        title="本机新增模块"), "new-module")
    suffix = capture(target, target_runtime, "plan_organization", result["plan_id"])
    envelope = suffix[1]["events"][0]
    assert envelope["previous_event_id"] == packet[1]["events"][-1]["event"]["event_id"]
    assert suffix[1]["base"]["source_event_hash"] == packet[1]["events"][-1]["source_event_hash"]
    assert envelope["source_device_id"] == "target-device"
    assert envelope["event"]["previous_hash"] != suffix[1]["base"]["source_event_hash"]
    # With no new local facts, capture never manufactures a forwarding event.
    assert capture(target, target_runtime, "plan_organization", result["plan_id"]) is None
    bad = copy.deepcopy(packet[1])
    bad["events"][0]["source_device_id"] = "forged-device"
    with pytest.raises(SyncStorageError, match="portable_digest"):
        validate_payload(*rehash(packet, bad))


def test_two_devices_can_keep_same_action_running_and_end_only_their_own_session(worlds):
    (source, source_runtime), (target, target_runtime) = worlds
    source_runtime.learning_history_version = target_runtime.learning_history_version = 2
    original = chain(source, SOURCE, 'shared-action')
    for aggregate, identifier in (('outcome',original['outcome']),('action',original['action'])):
        receive(target,target_runtime,capture(source,source_runtime,aggregate,identifier))
    source_session = original['core'].execute(original['principal'],StartSession(delegation_id=original['delegation'],expected_version=2),'source-start')
    receive(target,target_runtime,capture(source,source_runtime,'action',original['action']))
    remote = dict(target.fetchone('SELECT * FROM learning_session WHERE id=?',(source_session['id'],)))
    assert remote['status'] == 'running' and remote['execution_device_id'] == 'source-device'
    target_core = LearningCore(target)
    local_session = target_core.execute(Principal.user(TARGET),StartSession(delegation_id=original['delegation'],expected_version=3),'target-start')
    assert local_session['id'] != source_session['id']
    assert target.fetchone("SELECT COUNT(*) FROM learning_session WHERE status='running'")[0] == 2
    with pytest.raises(DomainError,match='session_remote'):
        target_core.execute(Principal.user(TARGET),EndSession(session_id=source_session['id'],expected_version=4,disposition='ended'),'forbidden-end')
    receive(source,source_runtime,capture(target,target_runtime,'action',original['action']),owner=SOURCE)
    original['core'].execute(original['principal'],EndSession(session_id=source_session['id'],expected_version=4,disposition='ended'),'source-end')
    receive(target,target_runtime,capture(source,source_runtime,'action',original['action']))
    assert target.fetchone('SELECT status FROM learning_session WHERE id=?',(source_session['id'],))[0] == 'ended'
    assert target.fetchone('SELECT status,execution_device_id FROM learning_session WHERE id=?',(local_session['id'],))[:] == ('running','')
    original['core'].execute(original['principal'],CompleteLearningAction(action_id=original['action'],
        delegation_id=original['delegation'],expected_version=5),'source-complete')
    receive(target,target_runtime,capture(source,source_runtime,'action',original['action']))
    assert target.fetchone('SELECT status FROM learning_action WHERE id=?',(original['action'],))[0] == 'completed'
    assert target.fetchone('SELECT status FROM learning_session WHERE id=?',(local_session['id'],))[0] == 'running'
    for database,runtime,owner in ((source,source_runtime,SOURCE),(target,target_runtime,TARGET)):
        replay = LearningCore(database).replay(Principal.user(owner),sync_runtime=runtime)
        assert replay['comparison']['matched'] is True
        assert database.fetchone('SELECT status FROM learning_session WHERE id=?',(local_session['id'],))[0] == 'running'
