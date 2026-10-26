"""Fixed-archive child selection through real Core and discussion adapters."""
import asyncio
from copy import deepcopy

import pytest

from app import sync_assessment, sync_assessment_redaction, sync_material, sync_submission
from app.core.commands import EndSession, SaveTextArtifact, StartSession
from app.discussion_branches import create_branch
from app.material_purge import erase_learning
from app.purge_content import erase
from app.sync_canonical import encode, parse, revision_id
from app.sync_history_redaction import prepare
from app.sync_logical_lineage import scoped_roots
from app.sync_purge_scope import before, changed
from app.sync_storage import SyncStorageError, install_sync_schema
from app.verification_help import record_solution_display
from test_ai_conversations import make_client
from test_learning_verifications import CHALLENGE, IDENTITY, PASS, create_context, verification_service
from test_project_runtime import ready_discussion
from test_sync_assessment import PORTABLE, packet, worlds as assessment_worlds  # noqa: F401
from test_sync_assessment_redaction import capture as capture_assessment, capture_core, host, store
from test_sync_history_redaction import erased_view, fence, history
from test_sync_learning_stream import NOW, SOURCE, capture, worlds  # noqa: F401
from test_teaching_output_runtime import StructuredTeachingProvider, proposal


def lookup(pairs):
    saved = {revision_id(pair[0]): pair for pair in pairs}
    return saved, saved.__getitem__


def ref(pair):
    revision = pair[0]
    return dict(kind=revision["kind"], object_id=revision["object_id"],
                revision_id=revision_id(revision), role="content")


def archive_pairs(db, runtime):
    cipher = runtime.stores["learning"].cipher
    result = []
    for row in db.fetchall("SELECT revision_cipher FROM sync_revision"):
        revision = parse(cipher.open(row[0]))
        body = db.fetchone("SELECT content_cipher FROM sync_payload WHERE sha256=?", (revision["payload"]["sha256"],))
        if body:
            result.append((revision, parse(cipher.open(body[0]))))
    return result


@pytest.mark.parametrize("version", [1, 2])
def test_real_same_action_artifacts_do_not_inherit_each_other(worlds, version):
    _, original, _, artifacts = history(worlds, version=version)
    assert {("learning_artifact", item) for item in artifacts} <= {
        (item["kind"], item["object_id"]) for item in original[0]["lineage"]}
    for selected, sibling in (artifacts, artifacts[::-1]):
        roots = scoped_roots("learning_artifact", selected, *original, lambda _: pytest.fail("Creation is in this suffix"))
        assert roots == {("learning_artifact", selected)}
        assert ("learning_artifact", sibling) not in roots
    assert scoped_roots("learning_action", "unimplemented", *original, lambda _: None) is None


@pytest.mark.parametrize("version", [1, 2])
def test_safe_mixed_artifact_is_readable_only_for_the_uncleared_child(worlds, version):
    _, original, safe, _, _, artifacts = erased_view(worlds, version=version)
    assert scoped_roots("learning_artifact", artifacts[1], *safe, lambda _: None) == {("learning_artifact", artifacts[1])}
    with pytest.raises(SyncStorageError, match="logical_content_purged"):
        scoped_roots("learning_artifact", artifacts[0], *safe, lambda _: None)


@pytest.mark.asyncio
async def test_real_submission_help_retains_artifact_A_without_backing_artifact_B_cycle(assessment_worlds):
    source, _ = assessment_worlds
    runtime = host(source, IDENTITY["id"], "help-source")
    context = create_context(source)
    capture_core(source, runtime, "outcome", source.fetchone("SELECT id FROM learning_outcome")[0])
    capture_core(source, runtime, "action", context["action_id"])
    service = verification_service(source, [CHALLENGE, PASS])
    current = await service.start(IDENTITY, {**context, "mode": "ai_challenge"}, "help-verification")
    capture_assessment(source, runtime, "verification", current["id"])
    current = await service.submit(IDENTITY, current["id"], dict(responses={"q1": "artifact-A"},
        request_key="answer-A", evidence_condition="independent"))
    capture_assessment(source, runtime, "verification_submission_source", current["latest_submission_id"])
    first_core = capture_core(source, runtime, "action", context["action_id"])
    artifact_a = first_core[1]["private_content"][0]["row"]["artifact_id"]
    current = await service.evaluate(IDENTITY, current["id"], current["latest_submission_id"], "evaluate-A")
    capture_assessment(source, runtime, "verification", current["id"])
    record_solution_display(service, IDENTITY, current["id"], current["evaluation"]["id"], "q1")
    current = await service.submit(IDENTITY, current["id"], dict(responses={"q1": "artifact-B-after-help-A"},
        request_key="answer-B", evidence_condition="with_hints"))
    source_b = capture_assessment(source, runtime, "verification_submission_source", current["latest_submission_id"])
    assert source_b[1]["content"]["help_context"]["records"][0]["kind"] == "reference_answer"
    artifact_b = source_b[1]["artifact_id"]
    final_core = capture_core(source, runtime, "action", context["action_id"])
    roots = scoped_roots("learning_artifact", artifact_b, *final_core, runtime.archives.__getitem__)
    assert {("learning_artifact", artifact_a), ("learning_artifact", artifact_b),
            ("verification_submission_source", source_b[1]["id"])} <= roots


def test_safe_suffix_uses_verified_original_parent_metadata_and_trusted_alias(worlds):
    created, original, _, artifacts = history(worlds)
    source, runtime = worlds[0]
    core, principal = created["core"], created["principal"]
    session = core.execute(principal, StartSession(delegation_id=created["delegation"], expected_version=6), "later-start")
    artifact = core.execute(principal, SaveTextArtifact(session_id=session["id"], content="later-child", expected_version=7), "later-artifact")
    core.execute(principal, EndSession(session_id=session["id"], disposition="ended", expected_version=8), "later-end")
    later = capture(source, runtime, "action", created["action"], "later-group")
    purge = fence(runtime, artifact["id"], "later")
    runtime.history_fences.append(purge)
    with source.transaction() as c:
        erase(c, SOURCE, "artifact", artifact["id"], NOW)
    safe = prepare(runtime, purge, *later)
    saved, read = lookup(archive_pairs(source, runtime))
    saved[revision_id(safe[0])] = (*safe, None, later[0])
    assert scoped_roots("learning_artifact", artifacts[1], *safe, read) == {("learning_artifact", artifacts[1])}
    wrong_metadata = deepcopy(later[0]); wrong_metadata["workspace_id"] = "foreign-workspace"
    saved[revision_id(safe[0])] = (*safe, None, wrong_metadata)
    with pytest.raises(SyncStorageError, match="original_revision"):
        scoped_roots("learning_artifact", artifacts[1], *safe, read)
    saved[revision_id(safe[0])] = safe
    with pytest.raises(SyncStorageError, match="history_unavailable"):
        scoped_roots("learning_artifact", artifacts[1], *safe, read)
    # The parent pin may name a superseded safe view only if the host verified
    # that old-safe -> original alias. A plain wrong pin is rejected.
    old_safe_id = "e" * 64
    forged_pin = deepcopy(later[0]); forged_pin["parents"] = [old_safe_id]
    saved[old_safe_id] = original
    with pytest.raises(SyncStorageError, match="pin"):
        scoped_roots("learning_artifact", artifacts[1], forged_pin, later[1], read)
    original_safe = prepare(runtime, fence(runtime, artifacts[0], "original"), *original)
    saved[old_safe_id] = (*original_safe, original_safe[1]["replaces"]["revision_id"], original[0])
    assert scoped_roots("learning_artifact", artifacts[1], forged_pin, later[1], read) == {("learning_artifact", artifacts[1])}
    saved[old_safe_id] = (*original_safe, "f" * 64, original[0])
    with pytest.raises(SyncStorageError, match="pin"):
        scoped_roots("learning_artifact", artifacts[1], forged_pin, later[1], read)


def captured(db, component, kind, identifier):
    with db.transaction() as c:
        body = component.snapshot(c, kind, identifier, PORTABLE)
    assert body is not None
    return packet(kind, body), body


def discussion_world(tmp_path):
    provider = StructuredTeachingProvider()
    client = make_client(tmp_path, provider)
    client.__enter__()
    try:
        async def create():
            service, did, _, current = await ready_discussion(client, provider)
            db = service.db
            install_sync_schema(db)
            db.connection.execute("INSERT INTO sync_owner_map VALUES (?,?)", (IDENTITY["id"], PORTABLE))
            materials = [client.app.state.materials.create(IDENTITY, "discussion", did,
                title="material-" + suffix, content="private-material-" + suffix) for suffix in ("A", "B")]
            turns = []
            for index, material in enumerate(materials):
                provider.next = {"body": "private-reply-" + str(index), "proposal": proposal()}
                row = await service.send(IDENTITY, did, "private-question-" + str(index), "turn-" + str(index),
                    source_scope={"mode": "only", "version_ids": [material["id"]]})
                turns.append(row["turns"][-1])
            dependencies = [captured(db, sync_assessment, "verification", current["id"]),
                captured(db, sync_submission, "verification_submission_source", current["latest_submission_id"])]
            dependencies.extend(captured(db, sync_material, "material_version", row["id"]) for row in materials)
            runtime = host(db, IDENTITY["id"], "discussion-source")
            for pair in dependencies:
                if pair[0]["kind"] != "material_version":
                    store(db, runtime, pair)
            outcome_id = db.fetchone("SELECT outcome_id FROM learning_delegation WHERE id=?", (current["delegation_id"],))[0]
            dependencies.append(capture_core(db, runtime, "outcome", outcome_id))
            dependencies.append(capture_core(db, runtime, "action", current["action_id"]))
            original = captured(db, sync_assessment, "question_discussion", did)
            original[0]["refs"] = [ref(pair) for pair in dependencies]
            original[0]["lineage"] = [dict(kind="material_root", object_id=row["material_id"]) for row in materials]
            return dict(client=client, provider=provider, service=service, db=db, runtime=runtime, original=original,
                        dependencies=dependencies, turns=turns, materials=materials)
        return asyncio.run(create())
    except BaseException:
        client.__exit__(None, None, None)
        raise


def test_real_independent_material_turns_and_a_read_history_turn(tmp_path):
    world = discussion_world(tmp_path)
    try:
        original, turns, materials = world["original"], world["turns"], world["materials"]
        saved, read = lookup(world["dependencies"])
        assert original[1]["turns"][1]["provider_snapshot"]["reply"]["parent_turn_id"] == turns[0]["id"]
        assert original[1]["turns"][1]["provider_snapshot"]["reply"]["history_turn_ids"] == []
        for selected, sibling, material, other in ((turns[0], turns[1], materials[0], materials[1]),
                                                   (turns[1], turns[0], materials[1], materials[0])):
            roots = scoped_roots("learning_discussion_turn", selected["id"], *original, read)
            assert {("question_discussion", original[1]["id"]), ("learning_discussion_turn", selected["id"]),
                    ("material_root", material["material_id"])} <= roots
            assert ("material_root", other["material_id"]) not in roots
            assert ("learning_discussion_turn", sibling["id"]) not in roots
        material_a = next(pair for pair in world["dependencies"]
            if pair[0]["kind"] == "material_version" and pair[1]["id"] == materials[0]["id"])
        del saved[revision_id(material_a[0])]
        # The unrelated A archive may already have been permanently removed.
        # Selecting B must not even require that older private payload.
        assert ("material_root", materials[1]["material_id"]) in scoped_roots(
            "learning_discussion_turn", turns[1]["id"], *original, read)
        async def continue_b():
            world["provider"].next = {"body": "uses-B-history", "proposal": proposal()}
            return await world["service"].send(IDENTITY, original[1]["id"], "continue-B", "third",
                source_scope={"mode": "only", "version_ids": [materials[1]["id"]]})
        later_turn = asyncio.run(continue_b())["turns"][-1]
        later = captured(world["db"], sync_assessment, "question_discussion", original[1]["id"])
        later[0]["refs"] = deepcopy(original[0]["refs"])
        roots = scoped_roots("learning_discussion_turn", later_turn["id"], *later, read)
        assert ("learning_discussion_turn", turns[1]["id"]) in roots
        assert ("material_root", materials[0]["material_id"]) not in roots
        branch = create_branch(world["service"], IDENTITY, original[1]["id"], turns[1]["id"], "fork-B")
        copied = captured(world["db"], sync_assessment, "question_discussion", branch["id"])
        copied[0]["refs"] = [*deepcopy(original[0]["refs"]), ref(original)]
        saved, branch_read = lookup([*world["dependencies"], original])
        first_copy = copied[1]["turns"][0]
        assert first_copy["provider_snapshot"]["branch_origin"]["turn_id"] == turns[1]["id"]
        assert first_copy["provider_snapshot"]["branch_origin"]["source_turn_id"] == turns[0]["id"]
        roots = scoped_roots("learning_discussion_turn", first_copy["id"], *copied, branch_read)
        assert ("material_root", materials[0]["material_id"]) in roots
        assert ("material_root", materials[1]["material_id"]) not in roots
        wrong = deepcopy(copied[1])
        wrong["turns"][0]["provider_snapshot"]["branch_origin"]["discussion_id"] = "wrong-container"
        wrong_revision = packet("question_discussion", wrong)
        wrong_revision["refs"] = deepcopy(copied[0]["refs"])
        with pytest.raises(SyncStorageError, match="selector_relationship"):
            scoped_roots("learning_discussion_turn", first_copy["id"], wrong_revision, wrong, branch_read)
    finally:
        world["client"].__exit__(None, None, None)


def test_real_discussion_safe_child_and_bad_pin_owner_hash_and_cycle(tmp_path):
    world = discussion_world(tmp_path)
    try:
        original, db, materials, turns = world["original"], world["db"], world["materials"], world["turns"]
        saved, read = lookup(world["dependencies"])
        root = dict(kind="material_root", object_id=materials[0]["material_id"])
        purge = dict(purge_id="purge-first-material", workspace_id=original[0]["workspace_id"], initiator_device_id="source",
            target_roots=[root], closure_rule_version=1, confirmed_scope_digest="a" * 64,
            target_devices=["source", "target"], created_at=NOW)
        with db.transaction() as c:
            previous = before(c, IDENTITY["id"])
            erase_learning(c, IDENTITY["id"], materials[0]["material_id"], NOW)
            scope = changed(c, IDENTITY["id"], root, previous)
        runtime = world["runtime"]
        runtime.history_fences = [purge]
        runtime.history_assessment_scope = lambda _: scope["assessment"]
        for pair in world["dependencies"]:
            store(db, runtime, pair)
        safe = sync_assessment_redaction.prepare(runtime, purge, *original)
        roots = scoped_roots("learning_discussion_turn", turns[1]["id"], *safe, read)
        assert ("material_root", materials[1]["material_id"]) in roots
        with pytest.raises(SyncStorageError, match="logical_content_purged"):
            scoped_roots("learning_discussion_turn", turns[0]["id"], *safe, read)
        selected = turns[1]["id"]
        material_pair = next(pair for pair in world["dependencies"]
            if pair[0]["kind"] == "material_version" and pair[1]["id"] == materials[1]["id"])
        material_id = revision_id(material_pair[0])
        for mutation, expected in (("wrong-pin", "pin"), ("owner", "owner_or_workspace"),
                                   ("workspace", "owner_or_workspace"), ("hash", "payload_digest")):
            forged = deepcopy(material_pair)
            if mutation == "wrong-pin":
                forged[0]["created_at"] = "other-time"
            elif mutation == "owner":
                forged[1]["owner_id"] = "foreign-owner"
                forged = packet("material_version", forged[1]), forged[1]
            elif mutation == "workspace":
                forged[0]["workspace_id"] = "foreign-workspace"
            else:
                forged[1]["content"] = "forged-body"
            saved[material_id] = forged
            with pytest.raises(SyncStorageError, match=expected):
                scoped_roots("learning_discussion_turn", selected, *original, read)
        saved[material_id] = material_pair
        cyclic_body = deepcopy(original[1])
        # These are structurally valid frozen reply lists, but their directed
        # content graph is impossible. It must not silently drop the cycle.
        for index, row in enumerate(cyclic_body["turns"]):
            row["provider_snapshot"]["reply"]["history_turn_ids"] = [turns[1-index]["id"]]
        cyclic = packet("question_discussion", cyclic_body), cyclic_body
        cyclic[0]["refs"] = deepcopy(original[0]["refs"])
        with pytest.raises(SyncStorageError, match="cycle"):
            scoped_roots("learning_discussion_turn", selected, *cyclic, read)
    finally:
        world["client"].__exit__(None, None, None)
