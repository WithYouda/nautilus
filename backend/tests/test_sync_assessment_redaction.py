"""Real assessment services, exact eraser scope, and first-holder safe views."""
from copy import deepcopy
import hashlib
import json
import threading
from types import MethodType, SimpleNamespace

import pytest
from cryptography.fernet import Fernet

from app import sync_assessment as assessment, sync_assessment_redaction as safe, sync_submission
from app.core.learning import LearningCore
from app.practice import PracticeAnswer, PracticeCreate, PracticeRun, PracticeService
from app.question_discussion import QuestionDiscussionService
from app.purge_content import erase
from app.sync_canonical import encode, parse, revision_id
from app.sync_capture import CaptureRuntime
from app.sync_learning_stream import capture_stream, represented_objects as core_objects
from app.sync_purge_scope import before, changed
from app.sync_storage import PayloadCipher, SyncStorageError, SyncStore
from test_learning_verifications import CHALLENGE, IDENTITY, PASS, create_context, response_transport, verification_service
from test_practice import proposal
from test_sync_assessment import NOW, PORTABLE, TARGET, packet, seed_dependencies, worlds  # noqa: F401


def host(db, owner, device):
    runtime = SimpleNamespace(workspace="synthetic-workspace", device=device, local=threading.local(),
        owner_mapping={owner: PORTABLE}, history_fences=[], assessment_scopes={}, archives={},
        learning_history_version=2, check_revision=lambda *_: None)
    runtime.stores = {"learning": SyncStore(db, PayloadCipher(Fernet.generate_key()),
        workspace_id=runtime.workspace, actor_id=device + "-actor", device_id=device, partition="learning")}
    runtime.source_device = MethodType(CaptureRuntime.source_device, runtime)
    runtime._record = MethodType(CaptureRuntime._record, runtime)
    runtime.history_assessment_scope = lambda fence: runtime.assessment_scopes.get(fence["purge_id"], [])
    runtime.history_private_scope = lambda _: []
    runtime.read_archive = lambda identifier: runtime.archives[identifier][1]
    def reference(kind, identifier, role, owner, *, skip=None):
        assert owner in runtime.owner_mapping
        for revision, body in reversed(list(runtime.archives.values())):
            if skip == (revision["kind"], revision["object_id"]):
                continue
            component = sync_submission if revision["kind"] in sync_submission.KINDS else assessment
            represented = core_objects(body) if revision["kind"] == "learning_stream" else component.represented_objects(revision["kind"], body)
            if (kind, identifier) in represented:
                return dict(kind=revision["kind"], object_id=revision["object_id"], revision_id=revision_id(revision), role=role), revision["lineage"]
        return None, []
    runtime.logical_reference = reference
    return runtime


def store(db, runtime, pair):
    revision, body = pair
    cipher = runtime.stores["learning"].cipher
    db.connection.execute("INSERT OR IGNORE INTO sync_revision VALUES (?,?,?,?)",
        (revision_id(revision), revision["kind"], revision["object_id"], cipher.seal(encode(revision))))
    db.connection.execute("INSERT OR IGNORE INTO sync_payload VALUES (?,?,?,?)",
        (revision["payload"]["sha256"], len(encode(body)), "json", cipher.seal(encode(body))))
    runtime.archives[revision_id(revision)] = deepcopy(pair)


def capture_core(db, runtime, aggregate, identifier):
    with db.transaction() as c:
        value = capture_stream(runtime, c, "core-" + str(len(runtime.archives)),
            encode([IDENTITY["id"], aggregate, identifier]).decode())
    assert value is not None
    revision = value[0]["revision"]
    raw = db.fetchone("SELECT content_cipher FROM sync_payload WHERE sha256=?", (revision["payload"]["sha256"],))[0]
    pair = revision, parse(runtime.stores["learning"].cipher.open(raw))
    runtime.archives[revision_id(revision)] = deepcopy(pair)
    return pair


def capture(db, runtime, kind, identifier):
    component = sync_submission if kind in sync_submission.KINDS else assessment
    with db.transaction() as c:
        body = component.snapshot(c, kind, identifier, PORTABLE)
    assert body is not None
    revision = packet(kind, body)
    refs, roots = {}, set()
    for logical, object_id, role in component.dependencies(kind, body):
        ref, lineage = runtime.logical_reference(logical, object_id, role, IDENTITY["id"])
        assert ref is not None, (logical, object_id)
        refs[ref["kind"], ref["object_id"], ref["revision_id"], role] = ref
        if role == "content":
            roots.add((ref["kind"], ref["object_id"]))
            roots.update((item["kind"], item["object_id"]) for item in lineage)
    if kind == "verification":
        roots.update(("learning_artifact", row["artifact_id"]) for row in body["submissions"] if row["artifact_id"])
    if kind in sync_submission.KINDS and body["artifact_id"]:
        roots.add(("learning_artifact", body["artifact_id"]))
    revision.update(refs=list(refs.values()), lineage=[dict(kind=kind, object_id=identifier) for kind, identifier in sorted(roots)])
    pair = revision, body
    store(db, runtime, pair)
    return pair


def proof(original, fence, replacement):
    revision = original[0]
    return dict(workspace_id=revision["workspace_id"],
        position=dict(stream=dict(actor_id="source-actor", partition="learning"), seq=1),
        group_id="assessment-group", revision_id=revision_id(revision),
        object=dict(kind=revision["kind"], object_id=revision["object_id"]), purge_id=fence["purge_id"],
        lineage_path=[fence["target_roots"][0], dict(kind=revision["kind"], object_id=revision["object_id"])],
        group_member_index=0, proof_version=2,
        replacement=dict(source_revision_id=revision_id(revision), source_revision=deepcopy(revision), revision=replacement))


def rehash(pair, body):
    revision = deepcopy(pair[0])
    raw = encode(body)
    revision["payload"] = dict(sha256=hashlib.sha256(raw).hexdigest(), byte_length=len(raw), codec="json")
    return revision, body


async def histories(worlds, *, finish=False):
    source, target = worlds
    sr, tr = host(source, IDENTITY["id"], "source"), host(target, TARGET, "target")
    context = create_context(source)
    core_prefix = [capture_core(source, sr, "outcome", source.fetchone("SELECT id FROM learning_outcome")[0]),
        capture_core(source, sr, "action", context["action_id"])]
    service = verification_service(source, [CHALLENGE, PASS, PASS])
    current = await service.start(IDENTITY, {**context, "mode": "ai_challenge"}, "assessment-start")
    pre = capture(source, sr, "verification", current["id"])
    saved, inputs, cores, evaluations, old = [], [], [], [], []
    for number in (0, 1):
        current = await service.submit(IDENTITY, current["id"], dict(responses={"q1": "answer-canary-" + str(number)},
            request_key="answer-" + str(number), evidence_condition="independent"))
        saved.append(current["latest_submission_id"])
        inputs.append(capture(source, sr, "verification_submission_source", saved[-1]))
        cores.append(capture_core(source, sr, "action", context["action_id"]))
        current = await service.evaluate(IDENTITY, current["id"], saved[-1], "evaluate-" + str(number))
        evaluations.append(current["evaluation"]["id"])
        old.append(capture(source, sr, "verification", current["id"]))
    discussions, practices = [], []
    for number, submission_id in enumerate(saved):
        discussion_service = QuestionDiscussionService(service)
        discussion = discussion_service.create(IDENTITY, current["id"], submission_id, "q1", "discussion-" + str(number))
        service.transport = response_transport(['{"history_query":null}', "discussion-canary-" + str(number)])
        discussion = await discussion_service.send(IDENTITY, discussion["id"], "question-canary-" + str(number), "turn-" + str(number))
        discussions.append(capture(source, sr, "question_discussion", discussion["id"]))
        practice = PracticeService(service)
        service.transport = response_transport([proposal("", "answer-canary-" + str(number))])
        row = await practice.create(IDENTITY, current["id"], PracticeCreate(submission_id=submission_id,
            evaluation_id=evaluations[number], question_id="q1", request_key="practice-" + str(number)))
        practice.choose(IDENTITY, row["id"], "start")
        row = practice.submit(IDENTITY, row["id"], PracticeAnswer(answer="practice-answer-" + str(number),
            request_key="attempt-" + str(number), evidence_condition="independent"))
        service.transport = response_transport([json.dumps(dict(text="hint-canary-" + str(number)))])
        row = await practice.run(IDENTITY, row["id"], PracticeRun(kind="hint", request_key="hint-" + str(number)))
        practices.append(capture(source, sr, "targeted_practice", row["id"]))
    if finish:
        service.confirm(IDENTITY, current["id"], saved[-1], evaluations[-1])
        final_core = capture_core(source, sr, "action", context["action_id"])
    else:
        final_core = None
    final = capture(source, sr, "verification", current["id"])
    return dict(source=source, target=target, sr=sr, tr=tr, service=service, context=context,
        core_prefix=core_prefix, pre=pre, inputs=inputs, cores=cores, final_core=final_core,
        submissions=saved, evaluations=evaluations, old=old, final=final, discussions=discussions, practices=practices)


def purge(world, number=0, *, whole=False):
    source, runtime = world["source"], world["sr"]
    identifier = world["final"][1]["id"] if whole else world["final"][1]["submissions"][number]["artifact_id"]
    root = dict(kind="verification" if whole else "learning_artifact", object_id=identifier)
    fence = dict(purge_id="purge-all" if whole else "purge-" + str(number), workspace_id=runtime.workspace,
        initiator_device_id="source", target_roots=[root], closure_rule_version=1,
        confirmed_scope_digest="a" * 64, target_devices=["source", "target"], created_at=NOW)
    with source.transaction() as c:
        previous = before(c, IDENTITY["id"])
        erase(c, IDENTITY["id"], "verification" if whole else "artifact", identifier, NOW)
        scope = changed(c, IDENTITY["id"], root, previous)
    runtime.history_fences.append(fence)
    runtime.assessment_scopes[fence["purge_id"]] = scope["assessment"]
    world["tr"].history_fences.append(fence)
    return fence


def receive(world, original, replacement, fence):
    authority = proof(original, fence, replacement[0])
    with world["target"].transaction() as c:
        store(world["target"], world["tr"], replacement)
        safe.project(world["tr"], c, *replacement, TARGET, authority, world["tr"].history_fences)
        safe.index_replacement(world["tr"], c, *replacement, authority, world["tr"].history_fences)
    return authority


@pytest.mark.asyncio
async def test_one_artifact_preserves_other_submission_challenge_and_historical_cache(worlds):
    world = await histories(worlds, finish=True)
    fence = purge(world)
    first = safe.prepare(world["sr"], fence, *world["old"][0])
    final = safe.prepare(world["sr"], fence, *world["final"])
    for original, replacement in ((world["old"][0], first), (world["final"], final)):
        safe.validate_replacement(*replacement, proof(original, fence, replacement[0]), [fence],
            original_revision=original[0], original_body=original[1])
        assert replacement[1]["source_body"]["state"]["status"] == original[1]["state"]["status"]
    assert first[1]["source_body"]["state"]["legacy_submission"] is None
    assert final[1]["source_body"]["state"] == world["final"][1]["state"]
    assert final[1]["source_body"]["submissions"][0]["content"] is None
    assert final[1]["source_body"]["submissions"][1] == world["final"][1]["submissions"][1]
    assert final[1]["source_body"]["state"]["challenge"] == world["final"][1]["state"]["challenge"]
    assert "answer-canary-0" not in encode([first[1], final[1]]).decode()
    assert "answer-canary-1" in encode(final[1]).decode()
    seed_dependencies(world["source"], world["target"])
    receive(world, world["final"], final, fence)
    db = world["target"]
    assert db.fetchone("SELECT status FROM learning_action")[0] == "completed"
    assert db.fetchone("SELECT status FROM learning_session")[0] == "ended"
    assert db.fetchone("SELECT status FROM learning_verification")[0] == "passed"
    assert db.fetchone("SELECT result_json,provider_snapshot_json,reason,status FROM learning_verification_evaluation WHERE id=?",
        (world["evaluations"][0],))[:] == (None, None, "content_purged", "succeeded")
    assert db.fetchone("SELECT purged_at FROM learning_verification_submission WHERE id=?", (world["submissions"][1],))[0] is None
    # Each original member has its own safe archive pointer. An older member
    # can be retained as history without being projected over the selected one.
    with db.transaction() as c:
        store(db, world["tr"], first)
        safe.index_replacement(world["tr"], c, *first, proof(world["old"][0], fence, first[0]), [fence])
    assert db.fetchone("SELECT count(*) FROM sync_object_replacement")[0] == 2
    for original in (world["discussions"][0], world["practices"][0]):
        replacement = safe.prepare(world["sr"], fence, *original)
        assert "canary-0" not in encode(replacement[1]).decode()
        receive(world, original, replacement, fence)
    with db.transaction() as c:
        assessment.project(c, *world["discussions"][1], TARGET, lambda _: None)
        assessment.project(c, *world["practices"][1], TARGET, lambda _: None)
    assert db.fetchone("PRAGMA foreign_key_check") is None


@pytest.mark.asyncio
async def test_cumulative_replacements_are_per_original_and_refuse_stale_or_forged_views(worlds):
    world = await histories(worlds)
    first_fence = purge(world)
    original = world["final"]
    first = safe.prepare(world["sr"], first_fence, *original)
    with world["source"].transaction() as c:
        store(world["source"], world["sr"], first)
        safe.index_replacement(world["sr"], c, *first, proof(original, first_fence, first[0]), [first_fence])
    second_fence = purge(world, 1)
    final = safe.prepare(world["sr"], second_fence, *first)
    assert final == safe.prepare(world["sr"], second_fence, *final)
    assert final[0]["parents"] == [revision_id(original[0])]
    assert final[1]["replaces"]["purge_ids"] == ["purge-0", "purge-1"]
    assert all(row["content"] is None for row in final[1]["source_body"]["submissions"])
    assert final[1]["source_body"]["state"]["challenge"] == original[1]["state"]["challenge"]
    seed_dependencies(world["source"], world["target"])
    authority = receive(world, original, final, second_fence)
    with world["target"].transaction() as c:
        safe.project(world["tr"], c, *final, TARGET, authority, world["tr"].history_fences)
        with pytest.raises(SyncStorageError, match="source_facts_changed|nonmonotonic|residual"):
            safe.project(world["tr"], c, *first, TARGET, proof(original, first_fence, first[0]), world["tr"].history_fences)
    with pytest.raises(SyncStorageError, match="purged_content|immutable|private_content_missing"):
        with world["target"].transaction() as c:
            assessment.project(c, *original, TARGET, lambda _: None)
    assert world["target"].fetchone("SELECT result_json,submission_json FROM learning_verification")[:] == (None, None)
    altered = deepcopy(final[1])
    altered["source_body"]["state"]["status"] = "failed"
    pair = rehash(final, altered)
    with pytest.raises(SyncStorageError, match="source_facts_changed"):
        safe.validate_replacement(*pair, proof(original, second_fence, pair[0]), world["tr"].history_fences,
            original_revision=original[0], original_body=original[1])
    altered = deepcopy(first[1])
    item = next(item for item in altered["private_dispositions"] if item["source_table"] == "learning_verification_submission")
    item["key"]["id"] = world["submissions"][1]
    pair = rehash(first, altered)
    with pytest.raises(SyncStorageError):
        safe.validate_replacement(*pair, proof(original, first_fence, pair[0]), [first_fence])
    forged = deepcopy(first[1])
    evaluation = next(item for item in forged["private_dispositions"] if item["source_table"] == "learning_verification_evaluation")
    evaluation = deepcopy(evaluation)
    evaluation["key"]["id"] = world["evaluations"][1]
    evaluation["lineage_path"][-1] = safe.endpoint("learning_verification_evaluation", world["evaluations"][1])
    forged["private_dispositions"].append(evaluation)
    forged["source_body"] = safe._apply_masks("verification", original[1], forged["private_dispositions"])
    pair = rehash(first, forged)
    with pytest.raises(SyncStorageError, match="artifact_scope"):
        safe.validate_replacement(*pair, proof(original, first_fence, pair[0]), [first_fence])
    for mutate in (
        lambda value: value.update(workspace_id="wrong-workspace"),
        lambda value: value["replacement"].update(source_revision_id="f" * 64),
        lambda value: value["replacement"]["source_revision"].update(object_id="other-verification"),
    ):
        broken = proof(original, second_fence, final[0])
        mutate(broken)
        with pytest.raises(SyncStorageError):
            safe.validate_replacement(*final, broken, world["tr"].history_fences)


@pytest.mark.asyncio
async def test_whole_verification_requires_complete_scope_and_preserves_finished_facts(worlds):
    world = await histories(worlds, finish=True)
    fence = purge(world, whole=True)
    replacement = safe.prepare(world["sr"], fence, *world["final"])
    pre_view = safe.prepare(world["sr"], fence, *world["pre"])
    with world["source"].transaction() as c:
        store(world["source"], world["sr"], pre_view)
        safe.index_replacement(world["sr"], c, *pre_view, proof(world["pre"], fence, pre_view[0]), [fence])
    world["sr"].archives.pop(revision_id(world["pre"][0]))
    assert safe.prepare(world["sr"], fence, *world["inputs"][0])[1]["source_body"]["verification_id"] == world["pre"][1]["id"]
    assert replacement[1]["source_body"]["state"]["status"] == "passed"
    assert replacement[1]["source_body"]["state"]["created_at"] == world["final"][1]["state"]["created_at"]
    seed_dependencies(world["source"], world["target"])
    receive(world, world["final"], replacement, fence)
    assert world["target"].fetchone("SELECT challenge_json,purged_at,status FROM learning_verification")[:] == ("{}", NOW, "passed")
    for original in (world["discussions"][0], world["practices"][0]):
        pair = safe.prepare(world["sr"], fence, *original)
        receive(world, original, pair, fence)
        assert pair[1]["source_body"]["state"]["created_at"] == original[1]["state"]["created_at"]
    world["sr"].assessment_scopes[fence["purge_id"]] = [item for item in world["sr"].assessment_scopes[fence["purge_id"]]
        if item["source_table"] != "learning_discussion_turn"]
    with pytest.raises(SyncStorageError, match="incomplete_closure"):
        safe.prepare(world["sr"], fence, *world["discussions"][0])


@pytest.mark.asyncio
async def test_safe_submission_source_requires_existing_presubmit_structure_and_owner(worlds):
    world = await histories(worlds)
    fence = purge(world)
    original = world["inputs"][0]
    replacement = safe.prepare(world["sr"], fence, *original)
    assert replacement[1]["source_body"]["created_at"] == original[1]["created_at"]
    assert replacement[1]["source_body"]["content"] is None
    authority = proof(original, fence, replacement[0])
    with world["target"].transaction() as c:
        with pytest.raises(SyncStorageError, match="dependency_missing"):
            safe.project(world["tr"], c, *replacement, TARGET, authority, [fence])
    seed_dependencies(world["source"], world["target"])
    with world["target"].transaction() as c:
        assessment.project(c, *world["pre"], TARGET, lambda _: None)
        with pytest.raises(SyncStorageError, match="owner_mismatch"):
            safe.project(world["tr"], c, *replacement, "unrelated-owner", authority, [fence])
    receive(world, original, replacement, fence)
    assert world["target"].fetchone("SELECT content_json,artifact_id,purged_at FROM learning_verification_submission WHERE id=?",
        (original[1]["id"],))[:] == ("{}", None, NOW)


@pytest.mark.asyncio
async def test_first_receiver_orders_presubmit_safe_input_core_artifact_and_final_facts(worlds, monkeypatch):
    from app import sync_history_redaction as core_safe
    from test_sync_learning_stream_ext import receive as receive_core
    world = await histories(worlds, finish=True)
    fence = purge(world)
    db, runtime = world["target"], world["tr"]
    input_view = safe.prepare(world["sr"], fence, *world["inputs"][0])
    verification_view = safe.prepare(world["sr"], fence, *world["final"])
    original_core = world["cores"][0]
    # The host uses only refs pinned in this original archive. No current
    # final-verification head is allowed to replace its immutable input ref.
    pinned = dict(world["sr"].__dict__)
    def reference(kind, identifier, role, owner, *, skip=None):
        for ref in original_core[0]["refs"]:
            revision, body = world["sr"].archives[ref["revision_id"]]
            component = sync_submission if revision["kind"] in sync_submission.KINDS else assessment
            represented = core_objects(body) if revision["kind"] == "learning_stream" else component.represented_objects(revision["kind"], body)
            if (kind, identifier) in represented:
                return ref | dict(role=role), []
        for revision, body in world["core_prefix"]:
            if skip == (revision["kind"], revision["object_id"]) and (kind, identifier) in core_objects(body):
                return None, []
        pytest.fail("Unpinned Core dependency")
    pinned["logical_reference"] = reference
    core_view = core_safe.prepare(SimpleNamespace(**pinned), fence, *original_core)
    monkeypatch.setattr(LearningCore, "execute", lambda *_: pytest.fail("No commands during reception"))
    for module in ("app.providers", "app.verification", "app.question_discussion", "app.practice"):
        monkeypatch.setattr(module + ".build_provider", lambda *_args, **_kwargs: pytest.fail("No model during reception"))
    for pair in world["core_prefix"]:
        receive_core(db, runtime, pair, TARGET)
    with db.transaction() as c:
        assessment.project(c, *world["pre"], TARGET, lambda _: None)
    receive(world, world["inputs"][0], input_view, fence)
    with db.transaction() as c:
        store(db, runtime, core_view)
        authority = proof(original_core, fence, core_view[0])
        core_safe.project(runtime, c, *core_view, TARGET, authority, [fence])
        core_safe.index_replacement(runtime, c, *core_view, authority, [fence])
    with db.transaction() as c:
        sync_submission.project(c, *world["inputs"][1], TARGET, lambda _: None)
    receive_core(db, runtime, world["cores"][1], TARGET)
    receive_core(db, runtime, world["final_core"], TARGET)
    receive(world, world["final"], verification_view, fence)
    assert db.fetchone("SELECT status FROM learning_action")[0] == "completed"
    assert db.fetchone("SELECT status FROM learning_session")[0] == "ended"
    assert db.fetchone("SELECT status,latest_submission_id FROM learning_verification")[:] == ("passed", world["submissions"][1])
    assert db.fetchone("SELECT content,content_hash,purged_at FROM learning_raw_artifact WHERE artifact_id=?",
        (world["final"][1]["submissions"][0]["artifact_id"],))[:] == (None, None, NOW)
    assert db.fetchone("PRAGMA foreign_key_check") is None


@pytest.mark.asyncio
async def test_material_erasure_masks_only_affected_turn_and_title_without_purging_discussion(worlds):
    from app.material_purge import erase_learning
    world = await histories(worlds)
    source, sr = world["source"], world["sr"]
    discussion_id = world["discussions"][0][1]["id"]
    service = QuestionDiscussionService(world["service"])
    world["service"].transport = response_transport(['{"history_query":null}', "affected-last-answer"])
    discussion = await service.send(IDENTITY, discussion_id, "affected-last-question", "last-turn")
    with source.transaction() as c:
        c.execute("UPDATE learning_question_discussion SET title='derived-title',title_source='manual' WHERE id=?", (discussion_id,))
    original = capture(source, sr, "question_discussion", discussion_id)
    turn_id = discussion["turns"][-1]["id"]
    root = dict(kind="material_root", object_id="synthetic-material-root")
    fence = dict(purge_id="material-purge", workspace_id=sr.workspace, initiator_device_id="source",
        target_roots=[root], closure_rule_version=1, confirmed_scope_digest="a" * 64,
        target_devices=["source", "target"], created_at=NOW)
    with source.transaction() as c:
        previous = before(c, IDENTITY["id"])
        erase_learning(c, IDENTITY["id"], root["object_id"], NOW, source_turn_ids=[turn_id])
        scope = changed(c, IDENTITY["id"], root, previous)
    sr.history_fences.append(fence)
    sr.assessment_scopes[fence["purge_id"]] = scope["assessment"]
    world["tr"].history_fences.append(fence)
    replacement = safe.prepare(sr, fence, *original)
    assert replacement[1]["source_body"]["turns"][0] == original[1]["turns"][0]
    assert replacement[1]["source_body"]["turns"][-1]["assistant_content"] is None
    assert replacement[1]["source_body"]["state"]["purged_at"] is None
    historical = safe.prepare(sr, fence, *world["discussions"][0])
    assert {item["source_table"] for item in historical[1]["private_dispositions"]} == {"learning_question_discussion"}
    assert historical[1]["source_body"]["turns"] == world["discussions"][0][1]["turns"]
    seed_dependencies(source, world["target"])
    with world["target"].transaction() as c:
        assessment.project(c, *world["final"], TARGET, lambda _: None)
    receive(world, original, replacement, fence)
    assert world["target"].fetchone("SELECT title,purged_at FROM learning_question_discussion WHERE id=?", (discussion_id,))[:] == (None, None)
    assert world["target"].fetchone("SELECT status FROM learning_discussion_turn WHERE id=?", (turn_id,))[0] == "purged"
    sr.assessment_scopes[fence["purge_id"]] = []
    with pytest.raises(SyncStorageError, match="scope_unrelated"):
        safe.prepare(sr, fence, *original)
    sr.assessment_scopes[fence["purge_id"]] = [dict(source_table="unregistered_table", key={"id": "forged"}, lineage_path=[root, dict(kind="unregistered_table", object_id="forged")])]
    with pytest.raises(SyncStorageError, match="path|table"):
        safe.prepare(sr, fence, *original)


@pytest.mark.asyncio
async def test_recursive_practice_erase_uses_exact_original_lineage_and_rejects_forged_metadata(worlds):
    world = await histories(worlds)
    source, runtime = world["source"], world["sr"]
    practice = PracticeService(world["service"])
    parent = world["practices"][0]
    descendants = []
    previous_id = parent[1]["id"]
    for number in (1, 2):
        response = json.loads(proposal("", "answer-canary-0"))
        response["exercise"]["prompt"] += "-" + str(number)
        world["service"].transport = response_transport([json.dumps(response)])
        row = await practice.create(IDENTITY, world["final"][1]["id"], PracticeCreate(
            submission_id=world["submissions"][0], evaluation_id=world["evaluations"][0],
            question_id="q1", previous_id=previous_id, request_key="derived-practice-" + str(number)))
        assert row["status"] == "ready"
        descendants.append(capture(source, runtime, "targeted_practice", row["id"]))
        previous_id = row["id"]
    root = dict(kind="targeted_practice", object_id=parent[1]["id"])
    fence = dict(purge_id="recursive-practice-purge", workspace_id=runtime.workspace, initiator_device_id="source",
        target_roots=[root], closure_rule_version=1, confirmed_scope_digest="a" * 64,
        target_devices=["source", "target"], created_at=NOW)
    with source.transaction() as c:
        previous = before(c, IDENTITY["id"])
        erase(c, IDENTITY["id"], "practice", parent[1]["id"], NOW)
        scope = changed(c, IDENTITY["id"], root, previous)
    assert {pair[1]["id"] for pair in descendants} <= {item["key"]["id"] for item in scope["assessment"]}
    runtime.history_fences.append(fence)
    runtime.assessment_scopes[fence["purge_id"]] = scope["assessment"]
    world["tr"].history_fences.append(fence)
    seed_dependencies(source, world["target"])
    with world["target"].transaction() as c:
        assessment.project(c, *world["final"], TARGET, lambda _: None)
    for original in descendants:
        assert root in original[0]["lineage"]
        replacement = safe.prepare(runtime, fence, *original)
        authority = receive(world, original, replacement, fence)
        assert replacement[1]["source_body"]["state"]["request"] is None
        assert world["target"].fetchone("SELECT status,purged_at FROM learning_practice WHERE id=?", (original[1]["id"],))[:] == ("purged", NOW)
        with source.transaction() as c:
            store(source, runtime, replacement)
            safe.index_replacement(runtime, c, *replacement, authority, [fence])
        assert safe.prepare(runtime, fence, *replacement) == replacement
        missing = deepcopy(authority)
        missing["replacement"].pop("source_revision")
        with pytest.raises(SyncStorageError, match="descendant_metadata_required"):
            safe.validate_replacement(*replacement, missing, [fence])
        forged = deepcopy(authority)
        forged["replacement"]["source_revision"]["lineage"] = []
        with pytest.raises(SyncStorageError, match="source_revision"):
            safe.validate_replacement(*replacement, forged, [fence])
        detached_revision = original[0] | dict(lineage=[])
        with pytest.raises(SyncStorageError, match="descendant_lineage_missing"):
            safe.prepare(runtime, fence, detached_revision, original[1])
    runtime.assessment_scopes[fence["purge_id"]] = []
    with pytest.raises(SyncStorageError, match="scope_unrelated"):
        safe.prepare(runtime, fence, *descendants[-1])


@pytest.mark.asyncio
async def test_pinned_core_suffix_reads_fixed_parents_but_early_pin_cannot_claim_later_delegation(worlds):
    from app.sync_learning_stream import validate_payload
    world = await histories(worlds)
    fence = purge(world, whole=True)
    suffix = world["cores"][0]
    original = deepcopy(world["old"][0])
    pin = dict(kind="learning_stream", object_id=suffix[0]["object_id"], revision_id=revision_id(suffix[0]), role="content")
    original[0]["refs"] = [pin]
    replacement = safe.prepare(world["sr"], fence, *original)
    assert len(replacement[0]["refs"]) == 1
    assert replacement[0]["refs"][0] == pin | dict(role="organization")
    prefix = deepcopy(world["core_prefix"][1][1])
    first = prefix["events"][0]
    assert first["event"]["event_type"] == "action.created"
    prefix.update(events=[first], through_version=1,
        commands=[row for row in prefix["commands"] if row["id"] == first["event"]["command_id"]])
    early = packet("learning_stream", prefix) | dict(schema_version=2)
    validate_payload(early, prefix)
    store(world["source"], world["sr"], (early, prefix))
    original[0]["refs"] = [pin | dict(revision_id=revision_id(early))]
    # Current SQL really has the delegation; it is absent from this immutable
    # pin's own history, so it must not be used to manufacture the dependency.
    assert world["source"].fetchone("SELECT 1 FROM learning_delegation WHERE id=?", (original[1]["state"]["delegation_id"],))
    with pytest.raises(SyncStorageError, match="pinned_reference_missing"):
        safe.prepare(world["sr"], fence, *original)
