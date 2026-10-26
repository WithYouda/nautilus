"""Real capture, receive and purge preserve independent children of one stream."""
from contextlib import ExitStack

import pytest

from app.core.commands import EndSession, PurgeArtifact, SaveTextArtifact, StartSession
from app.evidence import EvidenceService
from app.evidence_events import EvidenceEventService
from app.learning_service import LearningService
from app.standards import load_approved_standard_package, seed_standard_package
from app.sync_canonical import parse
from test_sync_capture import body, records
from test_sync_learning_stream import chain
from test_sync_purge_domains import transfer
from test_sync_receive import peer


@pytest.mark.asyncio
async def test_independent_artifact_content_pin_receives_and_survives_sibling_purge_and_forward(tmp_path):
    with ExitStack() as stack:
        _, source, identity, _ = stack.enter_context(peer(tmp_path / "source", "A"))
        _, received, receiver_identity, _ = stack.enter_context(peer(tmp_path / "received", "B"))
        _, forwarded, forward_identity, _ = stack.enter_context(peer(tmp_path / "forwarded", "C"))
        db = source.databases["learning"]
        package = load_approved_standard_package()
        seed_standard_package(db, identity["id"], package)
        criterion = dict(db.fetchone(
            "SELECT id,outcome_id,context_key FROM learning_criterion_version WHERE owner_id=?",
            (identity["id"],)))
        created = chain(db, identity["id"], "logical-host", standard=criterion)
        core, principal = created["core"], created["principal"]
        # Both independent originals occupy the same captured action suffix.
        with source.source_units.operation():
            session = core.execute(principal, StartSession(
                delegation_id=created["delegation"], expected_version=2), "logical-start")
            first = core.execute(principal, SaveTextArtifact(session_id=session["id"],
                expected_version=3, content="SIBLING A PRIVATE ORIGINAL"), "logical-a")
            selected = core.execute(principal, SaveTextArtifact(session_id=session["id"],
                expected_version=4, content="regex: ^Nautilus[0-9]+$\nsample: Nautilus42"), "logical-b")
            core.execute(principal, EndSession(session_id=session["id"], disposition="ended",
                expected_version=5), "logical-end")
        action = next(change for change in reversed(records(source, "learning", "learning_stream"))
            if parse(change["revision"]["object_id"].encode())[-1] == created["action"])
        action_body = body(source, "learning", action)
        action_events = [entry.get("event", entry) for entry in action_body["events"]]
        assert {parse(event["payload_json"].encode())["id"] for event in action_events
            if event["event_type"] == "artifact.created"} == {first["id"], selected["id"]}
        first_root = dict(kind="learning_artifact", object_id=first["id"])
        selected_root = dict(kind="learning_artifact", object_id=selected["id"])
        assert first_root in action["revision"]["lineage"] and selected_root in action["revision"]["lineage"]

        # The application analyzer consumes only B. Its persisted claim is a
        # real typed content dependency on the child, not the whole action.
        evidence = EvidenceService(LearningService(db), evidence_events=EvidenceEventService(db))
        analyzed = await evidence.analyze(identity, selected["id"], "logical-analysis")
        assert analyzed["run"]["status"] == "succeeded" and len(analyzed["claims"]) == 1
        claim = analyzed["claims"][0]
        claim_change = next(change for change in records(source, "learning", "learning_evidence_stream")
            if parse(change["revision"]["object_id"].encode()) == ["claim", claim["id"]])
        assert selected_root in claim_change["revision"]["lineage"]
        assert first_root not in claim_change["revision"]["lineage"]
        assert any(ref["kind"] == "learning_stream" and ref["role"] == "content"
            and ref["revision_id"] == action["revision_id"] for ref in claim_change["revision"]["refs"])

        assert received.databases["learning"].fetchone("SELECT count(*) FROM learning_artifact")[0] == 0
        transfer(source, received)
        assert received.databases["learning"].fetchone(
            "SELECT owner_id,artifact_id,statement FROM learning_evidence_claim WHERE id=?", (claim["id"],))[:] == (
                receiver_identity["id"], selected["id"], claim["statement"])

        preview = source.purges.preview_domain(identity, "artifact", first["id"])
        result = source.purges.purge_domain(identity, "artifact", first["id"], lambda: core.execute(
            principal, PurgeArtifact(artifact_id=first["id"], expected_version=6, confirmation="PURGE"),
            "logical-purge-a"), confirmed_digest=preview["digest"])
        assert result["purge"]["complete"]
        fence = source.purges.all_fences()[0]
        received.purges.accept(fence)
        transfer(source, received)
        # The third peer first sees the already-cleared safe action history.
        # Its surviving claim still pins the immutable original action ID.
        forwarded.purges.accept(fence)
        transfer(received, forwarded)
        for runtime, owner in ((source, identity["id"]), (received, receiver_identity["id"]),
                               (forwarded, forward_identity["id"])):
            current = runtime.databases["learning"]
            assert current.fetchone("SELECT content,purged_at FROM learning_raw_artifact WHERE artifact_id=?",
                (first["id"],))[0] is None
            assert current.fetchone("SELECT content,purged_at FROM learning_raw_artifact WHERE artifact_id=?",
                (selected["id"],))[:] == ("regex: ^Nautilus[0-9]+$\nsample: Nautilus42", None)
            assert current.fetchone("SELECT owner_id,artifact_id,statement,status FROM learning_evidence_claim WHERE id=?",
                (claim["id"],))[:] == (owner, selected["id"], claim["statement"], claim["status"])
            assert current.fetchone("SELECT status FROM learning_analysis_run WHERE id=?", (analyzed["run"]["id"],))[0] == "succeeded"
            assert current.fetchone("SELECT 1 FROM sync_redaction WHERE actor_id=? AND seq=?",
                (claim_change["actor_id"], claim_change["seq"])) is None
            assert current.fetchone("PRAGMA foreign_key_check") is None
