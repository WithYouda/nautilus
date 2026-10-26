"""Actual pre-sync assessment erasure becomes a native first safe archive."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from app import sync_baseline_assessment as native
from app.core.learning import LearningCore
from app.practice import PracticeAnswer, PracticeCreate, PracticeRun, PracticeService
from app.purge_content import erase
from app.question_discussion import QuestionDiscussionService
from app.sync_canonical import encode
from app.sync_purge_scope import before, changed, load, save
from app.sync_storage import SyncStorageError
from test_learning_verifications import IDENTITY, PASS, response_transport
from test_practice import proposal
from test_sync_assessment import NOW, PORTABLE, TARGET, packet, seed_dependencies, verification, worlds  # noqa: F401


def envelope(kind, body):
    return packet(kind, body) | dict(schema_version=5, origin_device_id="legacy-import")


def runtime(db, fences):
    return SimpleNamespace(workspace="synthetic-workspace", owner_mapping={IDENTITY["id"]: PORTABLE},
        purges=SimpleNamespace(all_fences=lambda: fences), history_assessment_scope=lambda f: load(db.connection, f["purge_id"], IDENTITY["id"])["assessment"])


async def history(worlds, *, whole=True):
    source, target = worlds
    service, current = await verification(source, linked=True)
    discussion_service = QuestionDiscussionService(service)
    discussion = discussion_service.create(IDENTITY, current["id"], current["latest_submission_id"], "q1", "native-discussion")
    service.transport = response_transport(['{"history_query":null}', "NATIVE PRIVATE DISCUSSION"])
    discussion = await discussion_service.send(IDENTITY, discussion["id"], "NATIVE PRIVATE QUESTION", "native-turn")
    practice_service = PracticeService(service)
    service.transport = response_transport([proposal("", "合成原始作答")])
    practice = await practice_service.create(IDENTITY, current["id"], PracticeCreate(submission_id=current["latest_submission_id"],
        evaluation_id=current["evaluation"]["id"], question_id="q1", request_key="native-practice"))
    practice_service.choose(IDENTITY, practice["id"], "start")
    practice = practice_service.submit(IDENTITY, practice["id"], PracticeAnswer(answer="NATIVE PRIVATE PRACTICE", request_key="native-attempt", evidence_condition="independent"))
    service.transport = response_transport([json.dumps(dict(assessment="meets", feedback="NATIVE PRIVATE FEEDBACK", answer_quote="NATIVE PRIVATE PRACTICE", remaining=[], next_step="Synthetic"))])
    practice = await practice_service.run(IDENTITY, practice["id"], PracticeRun(kind="evaluation", attempt_id=practice["attempts"][0]["id"], request_key="native-opinion"))
    if whole:
        service.confirm(IDENTITY, current["id"], current["latest_submission_id"], current["evaluation"]["id"])
    root = dict(kind="verification" if whole else "learning_artifact", object_id=current["id"] if whole else source.fetchone("SELECT artifact_id FROM learning_verification_submission")[0])
    fence = dict(purge_id="legacy-assessment", workspace_id="synthetic-workspace", initiator_device_id=IDENTITY["id"] + "-device",
        legacy_origin=True, target_roots=[root], closure_rule_version=1, confirmed_scope_digest="a" * 64,
        target_devices=[IDENTITY["id"] + "-device", TARGET + "-device"], created_at=NOW)
    with source.transaction() as c:
        previous = before(c, IDENTITY["id"])
        erase(c, IDENTITY["id"], "verification" if whole else "artifact", root["object_id"], NOW)
        scope = changed(c, IDENTITY["id"], root, previous)
        save(c, fence["purge_id"], IDENTITY["id"], scope)
    assert source.fetchone("SELECT count(*) FROM sync_revision")[0] == 0
    return dict(source=source, target=target, service=service, verification=current["id"],
                submission=current["latest_submission_id"], discussion=discussion["id"], practice=practice["id"],
                fence=fence, runtime=runtime(source, [fence]))


def build(world, kind, identifier):
    with world["source"].transaction() as c:
        return native.build(world["runtime"], c, IDENTITY["id"], kind, identifier)


def apply(world, kind, body, *, fences=None, owner=TARGET):
    with world["target"].transaction() as c:
        native.project(c, envelope(kind, body), body, owner, lambda _: pytest.fail("No body blobs"), purge_fences=[world["fence"]] if fences is None else fences)


@pytest.mark.asyncio
async def test_real_pre_sync_purge_preserves_retained_completion_and_projects_all_assessment_kinds(worlds, monkeypatch):
    world = await history(worlds)
    pairs = [(kind, build(world, kind, world[key])) for kind, key in (
        ("verification", "verification"), ("verification_submission_source", "submission"),
        ("question_discussion", "discussion"), ("targeted_practice", "practice"))]
    expected = dict(world["source"].fetchone("SELECT status,created_at,submitted_at,purged_at FROM learning_verification"))
    assert expected["status"] == "passed"
    for kind, body in pairs:
        native.validate_payload(envelope(kind, body), body)
        assert native.required_blobs(envelope(kind, body), body) == []
        assert all(item["body_missing"] is True for item in body["private_dispositions"])
        assert "replaces" not in body and "original_revision" not in body
        assert b"NATIVE PRIVATE" not in encode(body)
        assert (kind, body["id"]) in native.represented_objects(kind, body)
    seed_dependencies(world["source"], world["target"])
    assert world["target"].fetchone("SELECT count(*) FROM learning_verification")[0] == 0
    monkeypatch.setattr(LearningCore, "execute", lambda *_: pytest.fail("No Core commands during projection"))
    monkeypatch.setattr("app.verification.build_provider", lambda *_args, **_kwargs: pytest.fail("No model during projection"))
    for kind, body in pairs:
        apply(world, kind, body)
    assert dict(world["target"].fetchone("SELECT status,created_at,submitted_at,purged_at FROM learning_verification")) == expected
    assert world["target"].fetchone("SELECT status FROM learning_discussion_turn")[0] == "purged"
    assert world["target"].fetchone("SELECT status FROM learning_practice")[0] == "purged"
    assert world["target"].fetchone("SELECT status FROM learning_practice_run")[0] == "failed"
    assert world["target"].fetchone("PRAGMA foreign_key_check") is None
    old = world["target"].connection.total_changes
    for kind, body in pairs:
        apply(world, kind, body)
    assert world["target"].connection.total_changes == old
    scope = load(world["target"].connection, world["fence"]["purge_id"], TARGET)
    assert scope["assessment"]
    assert world["target"].fetchone("SELECT count(*) FROM sync_revision")[0] == 0


@pytest.mark.asyncio
async def test_new_uncleared_submission_after_selective_erasure_keeps_old_tombstone_and_new_facts(worlds):
    world = await history(worlds, whole=False)
    first = build(world, "verification", world["verification"])
    world["service"].transport = response_transport([PASS])
    current = await world["service"].submit(IDENTITY, world["verification"], dict(responses={"q1": "SURVIVING SECOND ANSWER"}, request_key="second-answer", evidence_condition="independent"))
    current = await world["service"].evaluate(IDENTITY, world["verification"], current["latest_submission_id"], "second-evaluation")
    world["service"].confirm(IDENTITY, world["verification"], current["latest_submission_id"], current["evaluation"]["id"])
    second = build(world, "verification", world["verification"])
    assert first["source_body"]["state"]["latest_submission_id"] == world["submission"]
    assert second["source_body"]["state"]["latest_submission_id"] == current["latest_submission_id"]
    old = next(row for row in second["source_body"]["submissions"] if row["id"] == world["submission"])
    new = next(row for row in second["source_body"]["submissions"] if row["id"] == current["latest_submission_id"])
    assert old["content"] is None and old["purged_at"] == NOW
    assert new["content"]["responses"]["q1"] == "SURVIVING SECOND ANSWER" and new["purged_at"] is None
    assert second["source_body"]["state"]["challenge"] == first["source_body"]["state"]["challenge"]
    assert ("learning_artifact", old["artifact_id"], "organization") in native.dependencies("verification", second)
    assert ("learning_artifact", new["artifact_id"], "content") in native.dependencies("verification", second)
    seed_dependencies(world["source"], world["target"])
    apply(world, "verification", first)
    apply(world, "verification", second)
    assert world["target"].fetchone("SELECT status,latest_submission_id FROM learning_verification")[:] == ("passed", current["latest_submission_id"])
    assert world["target"].fetchone("SELECT purged_at FROM learning_verification_submission WHERE id=?", (world["submission"],))[0] == NOW
    assert world["target"].fetchone("SELECT purged_at FROM learning_verification_submission WHERE id=?", (new["id"],))[0] is None
    assert world["target"].fetchone("SELECT count(*) FROM learning_verification_submission")[0] == 2


@pytest.mark.asyncio
async def test_missing_authority_foreign_unknown_or_private_residual_is_rejected_before_any_projection(worlds):
    world = await history(worlds)
    body = build(world, "verification", world["verification"])
    seed_dependencies(world["source"], world["target"])
    invalid = []
    altered = deepcopy(body); altered["private_dispositions"][0]["body_missing"] = False; invalid.append(altered)
    altered = deepcopy(body); altered["source_body"]["state"]["challenge"] = {"PRIVATE": "residual"}; invalid.append(altered)
    altered = deepcopy(body); altered["source_body"]["state"]["unknown"] = "PRIVATE"; invalid.append(altered)
    altered = deepcopy(body); altered["private_dispositions"][0]["lineage_path"][0]["object_id"] = "foreign-root"; invalid.append(altered)
    for altered in invalid:
        with pytest.raises(SyncStorageError):
            apply(world, "verification", altered)
        assert world["target"].fetchone("SELECT count(*) FROM learning_verification")[0] == 0
        assert world["target"].fetchone("SELECT count(*) FROM sync_purge_scope")[0] == 0
    with pytest.raises(SyncStorageError):
        apply(world, "verification", body, fences=[])
    with pytest.raises(SyncStorageError):
        apply(world, "verification", body, owner="unrelated-owner")
    runtime = world["runtime"]
    runtime.history_assessment_scope = lambda _: []
    with pytest.raises(SyncStorageError):
        build(world, "verification", world["verification"])
    runtime.history_assessment_scope = lambda f: load(world["source"].connection, f["purge_id"], IDENTITY["id"])["assessment"]
    runtime.purges.all_fences = lambda: [world["fence"] | dict(initiator_device_id="foreign-sql-device")]
    with pytest.raises(SyncStorageError, match="legacy_source_device"):
        build(world, "verification", world["verification"])
    runtime.purges.all_fences = lambda: [world["fence"]]
    with world["source"].transaction() as c:
        c.execute("UPDATE learning_verification_evaluation SET result_json='{}'")
    with pytest.raises(SyncStorageError, match="residual_private_body"):
        build(world, "verification", world["verification"])
    with world["source"].transaction() as c:
        c.execute("UPDATE learning_verification_evaluation SET result_json=NULL")
        c.execute("ALTER TABLE learning_verification ADD COLUMN future_private_field TEXT")
    with pytest.raises(SyncStorageError, match="unclassified_columns"):
        build(world, "verification", world["verification"])
    with world["target"].transaction() as c:
        c.execute("ALTER TABLE learning_verification ADD COLUMN future_private_field TEXT")
    with pytest.raises(SyncStorageError, match="unclassified_columns"):
        apply(world, "verification", body)
    assert world["target"].fetchone("SELECT count(*) FROM learning_verification")[0] == 0
    assert world["target"].fetchone("SELECT count(*) FROM sync_purge_scope")[0] == 0


@pytest.mark.asyncio
async def test_another_installed_artifact_fence_cannot_authorize_this_practice(worlds):
    world = await history(worlds)
    verification_body = build(world, "verification", world["verification"])
    practice_body = build(world, "targeted_practice", world["practice"])
    seed_dependencies(world["source"], world["target"])
    apply(world, "verification", verification_body)
    foreign = world["fence"] | dict(purge_id="another-installed-fence", target_roots=[dict(kind="learning_artifact", object_id="another-artifact")])
    forged = deepcopy(practice_body)
    forged["baseline_fences"] = [foreign["purge_id"]]
    for item in forged["private_dispositions"]:
        item["purge_id"] = foreign["purge_id"]
        item["lineage_path"] = [foreign["target_roots"][0], dict(kind="learning_verification_submission", object_id=world["submission"]), item["lineage_path"][-1]]
    old = world["target"].connection.total_changes
    with pytest.raises(SyncStorageError, match="artifact_scope"):
        apply(world, "targeted_practice", forged, fences=[foreign])
    assert world["target"].connection.total_changes == old
    assert world["target"].fetchone("SELECT count(*) FROM learning_practice")[0] == 0
