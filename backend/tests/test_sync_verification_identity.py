"""Identity anchors seed only an actual, same-group verification state."""
from copy import deepcopy

import pytest

from app import sync_assessment as assessment, sync_assessment_redaction as safe
from app import sync_verification_identity as identity_adapter
from app.core.learning import LearningCore
from app.sync_canonical import encode
from app.sync_storage import SyncStorageError
from test_sync_assessment import (PORTABLE, TARGET, apply, capture, packet, seed_dependencies,
    verification, worlds)  # noqa: F401
from test_sync_assessment_redaction import histories, proof, purge


async def normal(worlds, linked=True):
    source, target = worlds
    service, current = await verification(source, linked=linked)
    service.confirm({"id": "owner-a"}, current["id"], current["latest_submission_id"], current["evaluation"]["id"])
    full = capture(source, "verification", current["id"])
    with source.transaction() as c:
        body = identity_adapter.snapshot(c, "verification_identity", current["id"], PORTABLE)
    return source, target, (packet("verification_identity", body), body), dict(revision=full[0], body=full[1])


@pytest.mark.asyncio
@pytest.mark.parametrize("linked", [True, False])
async def test_actual_final_state_seeds_without_private_anchor_payload_or_child_projection(worlds, linked, monkeypatch):
    source, target, anchor, companion = await normal(worlds, linked)
    revision, body = anchor
    assert set(body) == {"id", "owner_id", "action_id", "delegation_id", "session_id", "mode", "created_at"}
    assert (body["session_id"] is not None) == linked
    assert b'"challenge":' not in encode(body) and b'"request_fingerprint":' not in encode(body)
    assert identity_adapter.required_blobs(*anchor) == []
    assert ("learning_verification", body["id"]) in identity_adapter.represented_objects("verification_identity", body)
    seed_dependencies(source, target)
    monkeypatch.setattr(LearningCore, "execute", lambda *_: pytest.fail("No commands during projection"))
    monkeypatch.setattr("app.verification.build_provider", lambda *_args, **_kwargs: pytest.fail("No model"))
    with target.transaction() as c:
        identity_adapter.project(c, *anchor, TARGET, lambda _: pytest.fail("No blobs"), companion=companion)
    row = dict(target.fetchone("SELECT * FROM learning_verification WHERE id=?", (body["id"],)))
    assert row["status"] == "passed"
    assert row["created_at"] == companion["body"]["state"]["created_at"]
    assert row["submitted_at"] == companion["body"]["state"]["submitted_at"]
    assert target.fetchone("SELECT count(*) FROM learning_verification_submission")[0] == 0
    assert target.fetchone("SELECT count(*) FROM learning_verification_evaluation")[0] == 0
    with target.transaction() as c:
        identity_adapter.project(c, *anchor, TARGET, lambda _: None)
    assert dict(target.fetchone("SELECT * FROM learning_verification WHERE id=?", (body["id"],))) == row
    apply(target, companion["revision"], companion["body"])
    assert target.fetchone("SELECT count(*) FROM learning_verification_submission")[0] == 1
    assert target.fetchone("SELECT count(*) FROM learning_verification_evaluation")[0] == 1
    changed = body | dict(created_at="different-creation-time")
    with pytest.raises(SyncStorageError, match="immutable_structure"):
        with target.transaction() as c:
            identity_adapter.project(c, packet("verification_identity", changed), changed, TARGET, lambda _: None, companion=companion)
    assert target.fetchone("PRAGMA foreign_key_check") is None


@pytest.mark.asyncio
async def test_safe_companion_seeds_real_completion_and_exact_tombstone_without_children(worlds):
    world = await histories(worlds, finish=True)
    fence = purge(world, whole=True)
    original = world["final"]
    replacement = safe.prepare(world["sr"], fence, *original)
    with world["source"].transaction() as c:
        body = identity_adapter.snapshot(c, "verification_identity", original[1]["id"], PORTABLE)
    assert world["source"].fetchone("SELECT purged_at FROM learning_verification")[0]
    anchor = packet("verification_identity", body), body
    authority = proof(original, fence, replacement[0])
    companion = dict(revision=replacement[0], body=replacement[1], proof=authority, fences=[fence])
    seed_dependencies(world["source"], world["target"])
    with pytest.raises(SyncStorageError, match="companion_fields"):
        with world["target"].transaction() as c:
            identity_adapter.project(c, *anchor, TARGET, lambda _: None,
                companion={"revision": replacement[0], "body": replacement[1]})
    forged = deepcopy(companion)
    forged["proof"]["revision_id"] = "f" * 64
    with pytest.raises(SyncStorageError):
        with world["target"].transaction() as c:
            identity_adapter.project(c, *anchor, TARGET, lambda _: None, companion=forged)
    with world["target"].transaction() as c:
        identity_adapter.project(c, *anchor, TARGET, lambda _: None, companion=companion)
    saved = world["target"].fetchone("SELECT status,created_at,challenge_json,answer_key_json,purged_at FROM learning_verification")
    assert saved[:] == ("passed", original[1]["state"]["created_at"], "{}", "{}", fence["created_at"])
    assert world["target"].fetchone("SELECT count(*) FROM learning_verification_submission")[0] == 0
    with world["target"].transaction() as c:
        safe.project(world["tr"], c, *replacement, TARGET, authority, [fence])
    assert world["target"].fetchone("SELECT count(*) FROM learning_verification_submission")[0] == 2
    assert world["target"].fetchone("PRAGMA foreign_key_check") is None


@pytest.mark.asyncio
async def test_missing_companion_dependencies_mismatch_owner_and_unknown_fields_reject(worlds):
    source, target, anchor, companion = await normal(worlds)
    with pytest.raises(SyncStorageError, match="dependency_missing"):
        with target.transaction() as c:
            identity_adapter.project(c, *anchor, TARGET, lambda _: None, companion=companion)
    seed_dependencies(source, target)
    for missing in (None, {}, {"body": companion["body"]}):
        with pytest.raises(SyncStorageError, match="companion"):
            with target.transaction() as c:
                identity_adapter.project(c, *anchor, TARGET, lambda _: None, companion=missing)
    changed = anchor[1] | dict(id="different-verification")
    with pytest.raises(SyncStorageError, match="companion_identity"):
        with target.transaction() as c:
            identity_adapter.project(c, packet("verification_identity", changed), changed, TARGET, lambda _: None, companion=companion)
    foreign = anchor[1] | dict(owner_id="foreign-owner")
    with pytest.raises(SyncStorageError, match="owner_mismatch"):
        with target.transaction() as c:
            identity_adapter.project(c, packet("verification_identity", foreign), foreign, TARGET, lambda _: None, companion=companion)
    with pytest.raises(SyncStorageError, match="owner_mismatch"):
        with target.transaction() as c:
            identity_adapter.project(c, *anchor, "unrelated-owner", lambda _: None, companion=companion)
    wrong_workspace = deepcopy(companion)
    wrong_workspace["revision"]["workspace_id"] = "other-workspace"
    with pytest.raises(SyncStorageError, match="companion_revision"):
        with target.transaction() as c:
            identity_adapter.project(c, *anchor, TARGET, lambda _: None, companion=wrong_workspace)
    unknown = anchor[1] | dict(status="ready")
    with pytest.raises(SyncStorageError):
        identity_adapter.validate_payload(packet("verification_identity", unknown), unknown)
    assert target.fetchone("SELECT count(*) FROM learning_verification")[0] == 0
    with source.transaction() as c:
        assert identity_adapter.snapshot(c, "verification_identity", "missing", PORTABLE) is None
        c.execute("ALTER TABLE learning_verification ADD COLUMN unknown TEXT")
        with pytest.raises(SyncStorageError, match="unclassified_columns"):
            identity_adapter.snapshot(c, "verification_identity", anchor[1]["id"], PORTABLE)
