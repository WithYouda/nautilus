"""Real pre-Sync erasures retain honest evidence and outcome SQL facts."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from app import sync_baseline_evidence as native
from app.completion import CompletionService
from app.core.commands import EndSession, SaveTextArtifact, StartSession
from app.core.learning import LearningCore
from app.delayed_follow_up import ChooseFollowUp, DraftAnswer, ScheduleFollowUp, SubmitAnswer, approved_standard
from app.evidence import EvidenceService, ModelObservationDraft
from app.evidence_events import EvidenceEventService, _event_hash
from app.learning_domain import Principal
from app.learning_service import LearningService
from app.purge_content import erase
from app.review import ReviewService
from app.state_derivation import StateDerivationService
from app.sync_canonical import encode
from app.sync_purge_scope import before, changed, load, save
from app.sync_storage import SyncStorageError
from test_completion import OPINION, request
from test_learning_verifications import IDENTITY, create_context, verification_service
from test_sync_assessment import PORTABLE, TARGET, packet, worlds  # noqa: F401
from test_sync_evidence import apply as ordinary_apply, base, capture, delayed, seed_base, stream_keys, submit_initial


NOW = "2026-10-29T09:00:00Z"


def host(db, fences):
    return SimpleNamespace(workspace="synthetic-workspace", owner_mapping={IDENTITY["id"]: PORTABLE},
        purges=SimpleNamespace(all_fences=lambda: fences),
        history_outcome_scope=lambda fence: load(db.connection, fence["purge_id"], IDENTITY["id"])["outcome"],
        history_evidence_scope=lambda fence: load(db.connection, fence["purge_id"], IDENTITY["id"])["evidence"])


def purge(db, kind, identifier, *, suffix="a"):
    root = dict(kind=kind, object_id=identifier)
    fence = dict(purge_id="native-" + suffix, workspace_id="synthetic-workspace", initiator_device_id=IDENTITY["id"] + "-device",
        legacy_origin=True, target_roots=[root], closure_rule_version=1, confirmed_scope_digest="a" * 64,
        target_devices=[IDENTITY["id"] + "-device", TARGET + "-device"], created_at=NOW)
    with db.transaction() as c:
        prior = before(c, IDENTITY["id"])
        erase(c, IDENTITY["id"], {"learning_completion": "completion", "learning_delayed_follow_up": "delayed", "learning_artifact": "artifact"}[kind], identifier, NOW)
        save(c, fence["purge_id"], IDENTITY["id"], changed(c, IDENTITY["id"], root, prior))
    assert db.fetchone("SELECT count(*) FROM sync_revision")[0] == 0
    return fence


def build(db, fences, kind, identifier, *, runtime=None):
    with db.transaction() as c:
        return native.build(runtime or host(db, fences), c, IDENTITY["id"], kind, identifier)


def receive(db, body, fences, *, owner=TARGET):
    revision = packet(body["source_kind"], body) | dict(schema_version=5)
    with db.transaction() as c:
        native.project(c, revision, body, owner, lambda _: pytest.fail("Native bodies are inline"), purge_fences=fences)


@pytest.mark.asyncio
async def test_completed_delegation_and_actual_review_tombstone_survive_first_baseline(worlds, monkeypatch):
    source, target = worlds
    context = create_context(source, start=False)
    service = CompletionService(verification_service(source, [json.dumps(OPINION)]))
    row = service.create(IDENTITY, context["delegation_id"], request("external_material"))
    row = await service.review(IDENTITY, row["id"], "review")
    service.respond(IDENTITY, row["id"], row["reviews"][0]["id"], "ERASE THIS RESPONSE")
    other = create_context(source, key="surviving-completion", start=False)
    survivor = service.create(IDENTITY, other["delegation_id"], request(key="other").model_copy(update={"note": "SURVIVING NOTE"}))
    fence = purge(source, "learning_completion", row["id"])
    body = build(source, [fence], "learning_completion", row["id"])
    assert body["source_body"]["reviews"][0]["status"] == "failed"
    assert body["source_body"]["reviews"][0]["reason"] == "completion_content_deleted"
    assert body["source_body"]["reviews"][0]["finished_at"] == NOW
    assert {"status", "finished_at", "reason"} <= set(next(item for item in body["private_dispositions"] if item["source_table"] == "learning_completion_review")["unavailable_fields"])
    assert b"ERASE THIS RESPONSE" not in encode(body) and "replaces" not in body
    assert build(source, [fence], "learning_completion", survivor["id"]) is None
    surviving_packet = capture(source, "learning_completion", survivor["id"])
    seed_base(source, target)
    count = target.fetchone("SELECT count(*) FROM learning_event")[0]
    monkeypatch.setattr(LearningCore, "execute", lambda *_: pytest.fail("No Core command on receive"))
    monkeypatch.setattr("app.completion.build_provider", lambda *_args, **_kwargs: pytest.fail("No review on receive"))
    receive(target, body, [fence]); ordinary_apply(target, *surviving_packet)
    before_changes = target.connection.total_changes
    receive(target, body, [fence])
    assert target.connection.total_changes == before_changes
    assert target.fetchone("SELECT status FROM learning_delegation WHERE id=?", (context["delegation_id"],))[0] == "completed"
    assert target.fetchone("SELECT content_json,purged_at FROM learning_completion WHERE id=?", (row["id"],))[:] == (None, NOW)
    assert "SURVIVING NOTE" in target.fetchone("SELECT content_json FROM learning_completion WHERE id=?", (survivor["id"],))[0]
    assert target.fetchone("SELECT count(*) FROM learning_event")[0] == count
    assert load(target.connection, fence["purge_id"], TARGET)["outcome"]
    assert target.fetchone("PRAGMA foreign_key_check") is None


def completed_follow_up(source):
    created = base(source)
    service, row, clock = delayed(source, created)
    initial = row["active_attempt_id"]
    row = submit_initial(service, row)
    view = service.reveal(IDENTITY, row["id"], initial)
    service.display(IDENTITY, row["id"], view["view_id"])
    row = service.schedule(IDENTITY, row["id"], ScheduleFollowUp(due_at="2026-10-28T09:00:00Z", timezone="Asia/Shanghai", request_key="arrange"))
    clock[0] = "2026-10-28T09:00:00Z"
    row = service.choose(IDENTITY, row["id"], ChooseFollowUp(choice="start", request_key="start"))
    attempt = row["active_attempt_id"]
    row = service.submit(IDENTITY, row["id"], attempt, SubmitAnswer(revision=0, answers={item["id"]: item["expected"] for item in approved_standard()["banks"]["followup"]}, user_report="unknown", request_key="followup-submit"))
    service.check(IDENTITY, row["id"], attempt)
    return created, row["id"]


def test_completed_delayed_actual_lost_history_and_exact_source_fact_survive(worlds, monkeypatch):
    source, target = worlds
    created, identifier = completed_follow_up(source)
    facts = [dict(row) for row in source.fetchall("SELECT id,revision,submitted_at,submit_key,checked_at,created_at FROM learning_delayed_attempt ORDER BY id")]
    fence = purge(source, "learning_artifact", created["artifact"])
    body = build(source, [fence], "learning_delayed_follow_up", identifier)
    state = body["source_body"]["state"]
    assert state["status"] == "purged" and state["history"] is None and state["started_at"] is None
    assert state["source_fact_event_id"] == source.fetchone("SELECT fact_event_id FROM learning_raw_artifact WHERE artifact_id=?", (created["artifact"],))[0]
    assert all(row["after_arranging"] is None and row["displayed_at"] is None for row in body["source_body"]["views"])
    assert all(row["submission"]["answers"] is None and row["submission"]["check_status"] == "not_checked" for row in body["source_body"]["attempts"])
    seed_base(source, target)
    monkeypatch.setattr("app.delayed_follow_up.check_answers", lambda *_: pytest.fail("No checker on reception"))
    receive(target, body, [fence])
    before_changes = target.connection.total_changes
    receive(target, body, [fence])
    assert target.connection.total_changes == before_changes
    assert [dict(row) for row in target.fetchall("SELECT id,revision,submitted_at,submit_key,checked_at,created_at FROM learning_delayed_attempt ORDER BY id")] == facts
    assert target.fetchone("SELECT status FROM learning_session WHERE id=(SELECT session_id FROM learning_raw_artifact WHERE artifact_id=?)", (created["artifact"],))[0] == "ended"
    assert target.fetchone("PRAGMA foreign_key_check") is None
    bad = deepcopy(body); bad["source_body"]["state"]["source_fact_event_id"] = "different-real-fact"
    with pytest.raises(SyncStorageError, match="source_unavailable"):
        receive(target, bad, [fence])


async def evidence_history(source):
    created = base(source)
    core, owner = LearningCore(source), IDENTITY["id"]
    session = core.execute(Principal.user(owner), StartSession(delegation_id=created["delegation"], expected_version=5), "second-start")
    artifact = core.execute(Principal.user(owner), SaveTextArtifact(session_id=session["id"], expected_version=6, content="regex: ^Nautilus[0-9]+$\nsample: Nautilus43"), "second-artifact")
    core.execute(Principal.user(owner), EndSession(session_id=session["id"], expected_version=7, disposition="ended"), "second-end")
    learning, events = LearningService(source), EvidenceEventService(source)
    service = EvidenceService(learning, evidence_events=events, semantic_analyzer=lambda _: [ModelObservationDraft(dimension_id="syntax_semantics", stance="supports", statement="SURVIVING SEMANTIC TEXT", scope="artifact")])
    analyses = [await service.analyze(IDENTITY, identifier, "analysis-" + str(i)) for i, identifier in enumerate((created["artifact"], artifact["id"]))]
    claims = [next(item for item in result["claims"] if item["dimension_id"] == "application") for result in analyses]
    service.request_human_review(IDENTITY, claims[0]["id"], "follow-a", "ERASE FOLLOW NOTE")
    reviews = ReviewService(learning, StateDerivationService(learning, events), events)
    batch = reviews.batch_review(IDENTITY, [item["id"] for item in claims], "adopt", "ERASE SHARED REASON", "shared-review")
    fence = purge(source, "learning_artifact", created["artifact"])
    return dict(created=created, artifact_b=artifact["id"], analyses=analyses, claims=claims, reviews=reviews, batch=batch, fence=fence)


@pytest.mark.asyncio
async def test_precise_a_clear_b_survivor_shared_batch_and_later_review_preserve_facts(worlds, monkeypatch):
    source, target = worlds
    world = await evidence_history(source); fence = world["fence"]
    bodies, ordinary = [], []
    for key in stream_keys(source):
        body = build(source, [fence], "learning_evidence_stream", key)
        if body is None:
            ordinary.append(capture(source, "learning_evidence_stream", key))
        else:
            bodies.append(body)
            assert set(native.event_index(body)) == {item["event"]["id"] for item in body["source_body"]["events"]}
            assert all(item["original_metadata_missing"] is True for item in body["source_body"]["events"])
            assert all("source_event_hash" not in item for item in body["source_body"]["events"])
    assert bodies and ordinary
    assert b"ERASE FOLLOW NOTE" not in encode(bodies) and b"ERASE SHARED REASON" not in encode(bodies)
    runs = [capture(source, "learning_analysis_run", result["run"]["id"]) for result in world["analyses"]]
    seed_base(source, target)
    for pair in runs:
        ordinary_apply(target, *pair)
    core_count = target.fetchone("SELECT count(*) FROM learning_event")[0]
    monkeypatch.setattr(EvidenceService, "analyze", lambda *_args, **_kwargs: pytest.fail("No analysis on projection"))
    monkeypatch.setattr(EvidenceEventService, "replay", lambda *_args, **_kwargs: pytest.fail("No replay on projection"))
    monkeypatch.setattr(StateDerivationService, "derive", lambda *_args, **_kwargs: pytest.fail("No derivation on projection"))
    # Stream enumeration already puts claims before their dependent histories.
    by_id = {body["id"]: body for body in bodies}
    ordinary_by_id = {body["id"]: (revision, body) for revision, body in ordinary}
    for key in stream_keys(source):
        receive(target, by_id[key], [fence]) if key in by_id else ordinary_apply(target, *ordinary_by_id[key])
    first, second = [row["id"] for row in world["claims"]]
    assert target.fetchone("SELECT statement,status FROM learning_evidence_claim WHERE id=?", (first,))[:] == ("内容已彻底删除", "invalidated")
    assert target.fetchone("SELECT status FROM learning_evidence_claim WHERE id=?", (second,))[0] == "adopted"
    assert target.fetchone("SELECT reason FROM learning_batch_review_action WHERE id=?", (world["batch"]["id"],))[0] is None
    assert all(row[0] is None for row in target.fetchall("SELECT reason FROM learning_review_action WHERE request_key LIKE 'shared-review:%'"))
    assert target.fetchone("SELECT note,status FROM learning_evidence_follow_up WHERE claim_id=?", (first,))[:] == (None, "cancelled")
    assert target.fetchone("SELECT count(*) FROM learning_derived_state_history")[0] == source.fetchone("SELECT count(*) FROM learning_derived_state_history")[0]
    for row in target.fetchall("SELECT * FROM learning_evidence_event"):
        assert row["event_hash"] == _event_hash(dict(row))
    native_ids = [entry["event"]["id"] for body in bodies for entry in body["source_body"]["events"]]
    assert not any(target.fetchone("SELECT 1 FROM sync_event_origin WHERE event_id=?", (identifier,)) for identifier in native_ids)
    old = target.connection.total_changes
    for body in bodies:
        receive(target, body, [fence])
    assert target.connection.total_changes == old
    assert target.fetchone("SELECT count(*) FROM learning_event")[0] == core_count
    assert target.fetchone("PRAGMA foreign_key_check") is None
    # New review is a genuine business event on the surviving B. Native5 does
    # not execute it, erase it or turn it into a pre-erasure fact.
    monkeypatch.undo()
    review = world["reviews"].review(IDENTITY, second, "question", "SURVIVING NEW REASON", "later-review")
    key = evidence_stream_id("review", review["id"])
    assert build(source, [fence], "learning_evidence_stream", key) is None
    ordinary_apply(target, *capture(source, "learning_evidence_stream", key))
    assert target.fetchone("SELECT reason FROM learning_review_action WHERE id=?", (review["id"],))[0] == "SURVIVING NEW REASON"
    assert target.fetchone("SELECT statement FROM learning_evidence_claim WHERE id=?", (first,))[0] == "内容已彻底删除"


def evidence_stream_id(kind, identifier):
    from app.sync_evidence import stream_id
    return stream_id(kind, identifier)


@pytest.mark.asyncio
async def test_authority_owner_unknown_residual_and_missing_provenance_reject_atomically(worlds):
    source, target = worlds
    world = await evidence_history(source); fence = world["fence"]
    body = build(source, [fence], "learning_evidence_stream", evidence_stream_id("claim", world["claims"][0]["id"]))
    seed_base(source, target)
    for result in world["analyses"]:
        ordinary_apply(target, *capture(source, "learning_analysis_run", result["run"]["id"]))
    batch_review = source.fetchone("SELECT id FROM learning_review_action WHERE request_key=?", ("shared-review:" + world["claims"][1]["id"],))[0]
    batch_body = build(source, [fence], "learning_evidence_stream", evidence_stream_id("review", batch_review))
    assert batch_body["batch_sources"]
    forged = deepcopy(batch_body); forged["batch_sources"] = []
    with pytest.raises(SyncStorageError, match="private_claim_relationship"):
        receive(target, forged, [fence])
    alterations = []
    bad = deepcopy(body); bad["private_dispositions"][0]["body_missing"] = False; alterations.append(bad)
    bad = deepcopy(body); bad["claim_sources"][0]["fact_event_id"] = "another-fact"; alterations.append(bad)
    bad = deepcopy(body); bad["claim_sources"][0]["unknown"] = "not-allowed"; alterations.append(bad)
    bad = deepcopy(body); bad["claim_dispositions"][0]["lineage_path"][0]["object_id"] = world["artifact_b"]; alterations.append(bad)
    bad = deepcopy(body); bad["source_body"]["projection"]["claim"]["statement"] = "PRIVATE RESIDUAL"; alterations.append(bad)
    bad = deepcopy(body); bad["source_body"]["events"][0]["retained_event_hash"] = "0" * 64; alterations.append(bad)
    bad = deepcopy(body); bad["private_dispositions"][0]["claim_ids"].append("unrelated-claim"); bad["private_dispositions"][0]["claim_ids"].sort(); alterations.append(bad)
    for bad in alterations:
        with pytest.raises(SyncStorageError):
            receive(target, bad, [fence])
        assert target.fetchone("SELECT count(*) FROM learning_evidence_claim")[0] == 0
        assert target.fetchone("SELECT count(*) FROM sync_purge_scope")[0] == 0
    with pytest.raises(SyncStorageError):
        receive(target, body, [])
    with pytest.raises(SyncStorageError):
        receive(target, body, [fence], owner="unrelated-owner")
    runtime = host(source, [fence]); runtime.history_evidence_scope = lambda _: dict(claim_ids=[], event_ids=[], private_event_ids=[], paths=[])
    with pytest.raises(SyncStorageError, match="scope_required"):
        build(source, [fence], "learning_evidence_stream", body["id"], runtime=runtime)
    wrong = dict(fence, initiator_device_id="wrong-sql-device")
    with pytest.raises(SyncStorageError, match="legacy_source_device"):
        build(source, [wrong], "learning_evidence_stream", body["id"])
    state_key = next(key for key in stream_keys(source) if json.loads(key)[0] == "state")
    with source.transaction() as c:
        c.execute("DROP TRIGGER learning_evidence_event_no_delete")
        c.execute("DELETE FROM learning_evidence_event WHERE aggregate_type='state'")
    with pytest.raises(SyncStorageError, match="events_missing"):
        build(source, [fence], "learning_evidence_stream", state_key)
    with source.transaction() as c:
        c.execute("ALTER TABLE learning_evidence_event ADD COLUMN unclassified TEXT")
    with pytest.raises(SyncStorageError, match="unclassified_columns"):
        build(source, [fence], "learning_evidence_stream", body["id"])
    with target.transaction() as c:
        c.execute("ALTER TABLE learning_evidence_claim ADD COLUMN unclassified TEXT")
    with pytest.raises(SyncStorageError, match="unclassified_columns"):
        receive(target, body, [fence])


def test_outcome_residual_and_missing_scope_are_not_fabricated(worlds):
    source, target = worlds
    created, identifier = completed_follow_up(source)
    fence = purge(source, "learning_delayed_follow_up", identifier)
    body = build(source, [fence], "learning_delayed_follow_up", identifier)
    seed_base(source, target)
    bad = deepcopy(body); bad["source_body"]["state"]["history"] = []
    with pytest.raises(SyncStorageError):
        receive(target, bad, [fence])
    assert target.fetchone("SELECT count(*) FROM learning_delayed_follow_up")[0] == 0
    runtime = host(source, [fence]); runtime.history_outcome_scope = lambda _: []
    with pytest.raises(SyncStorageError, match="scope_required"):
        build(source, [fence], "learning_delayed_follow_up", identifier, runtime=runtime)
    # The real SQL eraser lost the prior completed status. Setting it back is
    # neither accepted as a retained tombstone nor guessed from child dates.
    with source.transaction() as c:
        c.execute("UPDATE learning_delayed_follow_up SET status='completed' WHERE id=?", (identifier,))
    with pytest.raises(SyncStorageError):
        build(source, [fence], "learning_delayed_follow_up", identifier)


def test_cleared_draft_revision_is_retained_without_inventing_a_submission(worlds):
    source, target = worlds
    created = base(source)
    service, row, _ = delayed(source, created)
    attempt = row["active_attempt_id"]
    service.draft(IDENTITY, row["id"], attempt, DraftAnswer(revision=0, answers={"initial-1": True}, user_report="used"))
    revision = source.fetchone("SELECT revision FROM learning_delayed_attempt WHERE id=?", (attempt,))[0]
    assert revision > 0
    fence = purge(source, "learning_delayed_follow_up", row["id"])
    body = build(source, [fence], "learning_delayed_follow_up", row["id"])
    saved = body["source_body"]["attempts"][0]
    assert saved["retained_revision"] == revision and saved["submission"] is None and saved["draft_omitted"] is True
    seed_base(source, target)
    receive(target, body, [fence])
    assert target.fetchone("SELECT revision,submitted_at,answers_json,purged_at FROM learning_delayed_attempt WHERE id=?", (attempt,))[:] == (revision, None, None, NOW)
    with source.transaction() as c:
        c.execute("INSERT INTO sync_revision VALUES (?,?,?,?)", ("a" * 64, body["source_kind"], body["id"], b"existing archive"))
    with pytest.raises(SyncStorageError, match="archive_required"):
        build(source, [fence], body["source_kind"], body["id"])
