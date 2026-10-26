"""Real service-generated evidence facts transfer without executing work."""
import copy
import json

import pytest

from app.completion import CompletionService
from app.core.commands import CreateDelegation, CreateLearningAction, EndSession, SaveTextArtifact, StartSession
from app.core.learning import LearningCore
from app.delayed_follow_up import (CreateFollowUp, DelayedFollowUpService, DraftAnswer,
    ScheduleFollowUp, SubmitAnswer, approved_standard)
from app.evidence import EvidenceService, ModelObservationDraft
from app.evidence_events import EvidenceEventService, _event_hash
from app.learning_domain import Principal
from app.learning_service import LearningService
from app.review import ReviewService
from app.standards import load_approved_standard_package, seed_standard_package
from app.state_derivation import StateDerivationService
from app.sync_canonical import encode, parse, revision_id
from app.sync_evidence import (dependencies, portable_event_digest, project, represented_objects,
    required_blobs, snapshot, stream_id, validate_payload)
from app.sync_storage import SyncStorageError
from test_completion import OPINION, request
from test_learning_verifications import IDENTITY, create_context, response_transport, verification_service
from test_sync_assessment import NOW, PORTABLE, TARGET, packet, worlds  # noqa: F401


def base(source):
    owner = IDENTITY["id"]
    seed_standard_package(source, owner, load_approved_standard_package())
    criterion = source.fetchone("SELECT id,outcome_id FROM learning_criterion_version WHERE owner_id=?", (owner,))
    principal, core = Principal.user(owner), LearningCore(source)
    action = core.execute(principal, CreateLearningAction(title="合成正则", context_key="python-regex-basics"), "evidence-action")
    delegation = core.execute(principal, CreateDelegation(action_id=action["id"], outcome_id=criterion["outcome_id"], criterion_id=criterion["id"], boundaries="合成边界", stop_conditions="解释并演示", expected_version=1), "evidence-delegation")
    session = core.execute(principal, StartSession(delegation_id=delegation["id"], expected_version=2), "evidence-session")
    artifact = core.execute(principal, SaveTextArtifact(session_id=session["id"], content="regex: ^Nautilus[0-9]+$\nsample: Nautilus42", expected_version=3), "evidence-artifact")
    core.execute(principal, EndSession(session_id=session["id"], disposition="ended", expected_version=4), "evidence-end")
    return dict(artifact=artifact["id"], criterion=criterion["id"], outcome=criterion["outcome_id"], delegation=delegation["id"])


def seed_base(source, target):
    """Previously synchronized dependencies; keep every real FK enabled."""
    with target.transaction() as c:
        for table in ("learning_outcome", "learning_standard_package", "learning_criterion_version", "learning_action",
            "learning_delegation", "learning_contract_version", "learning_session", "learning_command", "learning_event",
            "learning_stream_head", "learning_projection_position", "learning_raw_artifact", "learning_artifact"):
            for row in source.fetchall(f"SELECT * FROM {table}"):
                values = dict(row)
                values.pop("position", None)
                values["owner_id"] = TARGET
                c.execute(f"INSERT INTO {table} ({','.join(values)}) VALUES ({','.join('?' for _ in values)})", tuple(values.values()))


def capture(db, kind, identifier, archive=None):
    with db.transaction() as c:
        body = snapshot(c, kind, identifier, PORTABLE, read_archive=archive)
    assert body is not None
    return packet(kind, body), body


def apply(db, revision, body):
    with db.transaction() as c:
        project(c, revision, body, TARGET, lambda _: pytest.fail("All typed content is inline"))


def stream_keys(db):
    keys = set()
    for row in db.fetchall("SELECT aggregate_type,aggregate_id,payload_json FROM learning_evidence_event"):
        payload = json.loads(row["payload_json"])
        keys.add(stream_id("state", payload["criterion_id"], payload["dimension_id"]) if row["aggregate_type"] == "state" else stream_id(row["aggregate_type"], row["aggregate_id"]))
    priority = {"claim": 0, "review": 1, "follow_up": 2, "state": 3}
    return sorted(keys, key=lambda value: (priority[parse(value.encode())[0]], value))


@pytest.mark.asyncio
async def test_real_analysis_review_private_streams_are_idempotent_and_preserve_original_hashes(worlds, monkeypatch):
    source, target = worlds
    created = base(source)
    learning, events = LearningService(source), EvidenceEventService(source)
    def semantic(req):
        req["provider_snapshot"] = dict(selection_source="explicit", provider_profile_id="LOCAL_PROVIDER", provider_model_id="LOCAL_MODEL", model="historical-model", provider_kind="openai_compatible", provider_config_version=7, timeout_seconds=90, analysis_prompt_schema_version=1)
        return [ModelObservationDraft(dimension_id="syntax_semantics", stance="supports", statement="合成私有主张正文", scope="artifact")]
    evidence = EvidenceService(learning, semantic_analyzer=semantic, evidence_events=events)
    analyzed = await evidence.analyze(IDENTITY, created["artifact"], "analysis")
    claim = next(row for row in analyzed["claims"] if row["dimension_id"] == "application")
    evidence.request_human_review(IDENTITY, claim["id"], "human-review", "合成私有复核说明")
    state = StateDerivationService(learning, events)
    ReviewService(learning, state, events).review(IDENTITY, claim["id"], "adopt", "合成私有采纳理由", "adopt")
    packets = [capture(source, "learning_analysis_run", analyzed["run"]["id"])]
    packets += [capture(source, "learning_evidence_stream", key) for key in stream_keys(source)]
    seed_base(source, target)
    before = target.fetchone("SELECT COUNT(*) FROM learning_event")[0]
    monkeypatch.setattr(LearningCore, "execute", lambda *_: pytest.fail("No Core commands on reception"))
    monkeypatch.setattr(EvidenceService, "analyze", lambda *_: pytest.fail("No analysis on reception"))
    monkeypatch.setattr(EvidenceEventService, "replay", lambda *_: pytest.fail("No replay on reception"))
    monkeypatch.setattr(StateDerivationService, "derive", lambda *_args, **_kwargs: pytest.fail("No re-derivation on reception"))
    archive = {revision_id(revision): body for revision, body in packets}
    for revision, body in packets:
        validate_payload(revision, body)
        assert required_blobs(revision, body) == []
        apply(target, revision, body)
        apply(target, revision, body)
        assert capture(target, revision["kind"], body["id"], archive.__getitem__)[1] == body
        # An already native fact may come back through another paired device.
        # It remains native and must not acquire an artificial import origin.
        with source.transaction() as c:
            project(c, revision, body, IDENTITY["id"], lambda _: pytest.fail("No blob"))
    assert source.fetchone("SELECT 1 FROM sync_event_origin") is None
    # Baseline envelopes keep their legacy device label when later captures
    # carry the current device. The host supplies the decrypted prior body.
    stream_packet = next(pair for pair in packets if pair[0]["kind"] == "learning_evidence_stream")
    stream_revision_id = revision_id(stream_packet[0])
    with source.transaction() as c:
        c.execute("INSERT INTO sync_revision VALUES (?,?,?,?)", (stream_revision_id, "learning_evidence_stream", stream_packet[1]["id"], b"synthetic encrypted archive fixture"))
        c.execute("INSERT INTO sync_head VALUES (?,?,?)", ("learning_evidence_stream", stream_packet[1]["id"], stream_revision_id))
        recaptured = snapshot(c, "learning_evidence_stream", stream_packet[1]["id"], PORTABLE, read_archive=archive.__getitem__, source_device_id="current-device")
    assert recaptured["events"] == stream_packet[1]["events"]
    assert target.fetchone("PRAGMA foreign_key_check") is None
    assert target.fetchone("SELECT COUNT(*) FROM learning_event")[0] == before
    assert target.fetchone("SELECT status FROM learning_evidence_claim WHERE id=?", (claim["id"],))[0] == "adopted"
    assert any("合成私有采纳理由" in json.loads(row[0]).values() for row in target.fetchall("SELECT content_json FROM learning_evidence_private_content"))
    raw = encode(packets[0][1])
    assert b"LOCAL_PROVIDER" not in raw and b"LOCAL_MODEL" not in raw and b"timeout_seconds" not in raw
    assert b"historical-model" in raw
    for row in target.fetchall("SELECT * FROM learning_evidence_event"):
        assert row["event_hash"] == _event_hash(dict(row))
        origin = target.fetchone("SELECT source_event_hash,local_event_hash FROM sync_event_origin WHERE event_id=?", (row["id"],))
        assert origin["source_event_hash"] != origin["local_event_hash"] == row["event_hash"]
    stream_packet = next(pair for pair in packets if pair[0]["kind"] == "learning_evidence_stream")
    with pytest.raises(SyncStorageError, match="archive_required"):
        capture(target, stream_packet[0]["kind"], stream_packet[1]["id"])
    wrong = copy.deepcopy(archive)
    wrong[revision_id(stream_packet[0])]["events"][0]["source_event_hash"] = "0" * 64
    with pytest.raises(SyncStorageError, match="archive_mismatch"):
        capture(target, stream_packet[0]["kind"], stream_packet[1]["id"], wrong.__getitem__)
    claim_packet = next(pair for pair in packets if pair[0]["kind"] == "learning_evidence_stream" and pair[1]["aggregate_type"] == "claim")
    assert ("learning_artifact", created["artifact"], "content") in dependencies("learning_evidence_stream", claim_packet[1])
    assert ("learning_evidence_claim", claim_packet[1]["aggregate_id"]) in represented_objects("learning_evidence_stream", claim_packet[1])


@pytest.mark.asyncio
async def test_completion_keeps_report_review_response_and_does_not_issue_completion_again(worlds, monkeypatch):
    source, target = worlds
    context = create_context(source, start=False)
    verification = verification_service(source, [json.dumps(OPINION)])
    service = CompletionService(verification)
    row = service.create(IDENTITY, context["delegation_id"], request("external_material"))
    row = await service.review(IDENTITY, row["id"], "review")
    row = service.respond(IDENTITY, row["id"], row["reviews"][0]["id"], "合成回应")
    revision, body = capture(source, "learning_completion", row["id"])
    seed_base(source, target)
    before = target.fetchone("SELECT COUNT(*) FROM learning_event")[0]
    monkeypatch.setattr(LearningCore, "execute", lambda *_: pytest.fail("No completion command"))
    monkeypatch.setattr("app.completion.build_provider", lambda *_args, **_kwargs: pytest.fail("No review execution"))
    apply(target, revision, body)
    apply(target, revision, body)
    assert capture(target, "learning_completion", row["id"])[1] == body
    assert target.fetchone("SELECT COUNT(*) FROM learning_event")[0] == before
    assert body["reviews"][0]["user_response"] == "合成回应"
    changed = copy.deepcopy(body)
    changed["reviews"][0]["result"]["summary"] = "rewrite"
    with pytest.raises(SyncStorageError, match="immutable_content"):
        apply(target, packet("learning_completion", changed), changed)
    service.purge(IDENTITY, row["id"])
    with pytest.raises(SyncStorageError):
        capture(source, "learning_completion", row["id"])


def delayed(source, created):
    now = ["2026-10-25T09:00:00Z"]
    service = DelayedFollowUpService(LearningService(source), clock=lambda: now[0])
    row = service.create(IDENTITY, created["outcome"], CreateFollowUp(source_artifact_id=created["artifact"], source_content_version=1, request_key="delayed"))
    return service, row, now


def submit_initial(service, row, revision=0):
    attempt = row["active_attempt_id"]
    values = {item["id"]: item["expected"] for item in approved_standard()["banks"]["initial"]}
    row = service.submit(IDENTITY, row["id"], attempt, SubmitAnswer(revision=revision, answers=values, user_report="none", request_key="submit"))
    return service.check(IDENTITY, row["id"], attempt)


def test_delayed_results_and_arrangements_do_not_repeat_fixed_item_checker(worlds, monkeypatch):
    source, target = worlds
    created = base(source)
    service, row, now = delayed(source, created)
    first = capture(source, "learning_delayed_follow_up", row["id"])
    row = submit_initial(service, row)
    reveal = service.reveal(IDENTITY, row["id"], first[1]["attempts"][0]["id"])
    service.display(IDENTITY, row["id"], reveal["view_id"])
    row = service.schedule(IDENTITY, row["id"], ScheduleFollowUp(due_at="2026-10-28T09:00:00Z", timezone="Asia/Shanghai", request_key="arrange"))
    final = capture(source, "learning_delayed_follow_up", row["id"])
    seed_base(source, target)
    monkeypatch.setattr("app.delayed_follow_up.check_answers", lambda *_: pytest.fail("Do not execute imported patterns"))
    for revision, body in (first, final):
        apply(target, revision, body)
        apply(target, revision, body)
    assert capture(target, "learning_delayed_follow_up", row["id"])[1] == final[1]
    assert final[1]["attempts"][0]["submission"]["result"]["correct"] == 8
    assert final[1]["views"][0]["displayed_at"]
    assert target.fetchone("PRAGMA foreign_key_check") is None


def test_omitted_remote_drafts_preserve_local_draft_and_remote_submission_stays_staged(worlds):
    source, target = worlds
    created = base(source)
    service, row, _ = delayed(source, created)
    attempt = row["active_attempt_id"]
    row = service.draft(IDENTITY, row["id"], attempt, DraftAnswer(revision=0, answers={"initial-1": True}, user_report="used"))
    revision, body = capture(source, "learning_delayed_follow_up", row["id"])
    assert body["attempts"][0]["draft_omitted"] and body["attempts"][0]["submission"] is None
    assert "answers" not in body["attempts"][0] and "revision" not in body["attempts"][0]
    seed_base(source, target)
    apply(target, revision, body)
    local = DelayedFollowUpService(LearningService(target), clock=lambda: NOW)
    local.draft({**IDENTITY, "id": TARGET}, row["id"], attempt, DraftAnswer(revision=0, answers={"initial-1": False}, user_report="unknown"))
    saved = dict(target.fetchone("SELECT * FROM learning_delayed_attempt WHERE id=?", (attempt,)))
    apply(target, revision, body)
    assert dict(target.fetchone("SELECT * FROM learning_delayed_attempt WHERE id=?", (attempt,))) == saved
    row = submit_initial(service, row, revision=1)
    remote = capture(source, "learning_delayed_follow_up", row["id"])
    with pytest.raises(SyncStorageError, match="local_draft_active"):
        apply(target, *remote)
    assert dict(target.fetchone("SELECT * FROM learning_delayed_attempt WHERE id=?", (attempt,))) == saved


@pytest.mark.asyncio
async def test_strict_fields_source_ownership_and_running_execution_are_rejected(worlds):
    source, target = worlds
    created = base(source)
    evidence = EvidenceService(LearningService(source), evidence_events=EvidenceEventService(source))
    analyzed = await evidence.analyze(IDENTITY, created["artifact"], "strict")
    revision, body = capture(source, "learning_analysis_run", analyzed["run"]["id"])
    seed_base(source, target)
    seed_standard_package(target, "unrelated-owner", load_approved_standard_package())
    foreign = target.fetchone("SELECT id FROM learning_criterion_version WHERE owner_id='unrelated-owner'")[0]
    altered = copy.deepcopy(body)
    altered["state"]["criterion_id"] = foreign
    with pytest.raises(SyncStorageError, match="owner_mismatch"):
        apply(target, packet("learning_analysis_run", altered), altered)
    altered = copy.deepcopy(body)
    altered["state"]["provider_profile_id"] = "PRIVATE_LOCAL_PROVIDER"
    with pytest.raises(SyncStorageError) as error:
        validate_payload(packet("learning_analysis_run", altered), altered)
    assert "PRIVATE_LOCAL_PROVIDER" not in str(error.value)
    stream_revision, stream_body = capture(source, "learning_evidence_stream", stream_keys(source)[0])
    altered = copy.deepcopy(stream_body)
    envelope = altered["events"][0]
    payload = json.loads(envelope["event"]["payload_json"])
    payload["unknown_private_field"] = "PRIVATE"
    envelope["event"]["payload_json"] = json.dumps(payload)
    envelope["source_event_hash"] = _event_hash(envelope["event"])
    envelope["portable_event_digest"] = portable_event_digest(envelope)
    with pytest.raises(SyncStorageError):
        validate_payload(packet("learning_evidence_stream", altered), altered)
    with source.transaction() as c:
        c.execute("UPDATE learning_analysis_run SET status='running' WHERE id=?", (body["id"],))
        assert snapshot(c, "learning_analysis_run", body["id"], PORTABLE) is None
