"""A real evidence replay refresh publishes its changed revisit projection."""
import pytest

from app.core.commands import EndSession, SaveTextArtifact, StartSession
from app.evidence import EvidenceService, ModelObservationDraft
from app.sync_canonical import encode
from app.state_derivation import StateDerivationService
from test_sync_capture import records
from test_sync_learning_stream import chain
from test_sync_receive import peer
from test_sync_receive_redaction import transfer_groups


def queue(db):
    return [{key: value for key, value in dict(row).items() if key != "owner_id"}
        for row in db.fetchall("SELECT * FROM learning_revisit_item ORDER BY id")]


@pytest.mark.asyncio
async def test_real_replay_refresh_is_captured_without_new_events_and_projects_without_rederiving(tmp_path, monkeypatch):
    with peer(tmp_path / "a", "A") as (a, source, identity, _), peer(tmp_path / "b", "B") as (_, target, _, _):
        learning = a.app.state.learning
        learning.principal(identity)
        db = learning.database
        criterion = dict(db.fetchone("SELECT id,outcome_id,context_key FROM learning_criterion_version LIMIT 1"))
        created = chain(db, identity["id"], "revisit", standard=criterion)
        core, principal = created["core"], created["principal"]
        session = core.execute(principal, StartSession(delegation_id=created["delegation"], expected_version=2), "revisit-start")
        artifact = core.execute(principal, SaveTextArtifact(session_id=session["id"],
            content="regex: ^Nautilus[0-9]+$\nsample: Nautilus42", expected_version=3), "revisit-artifact")
        core.execute(principal, EndSession(session_id=session["id"], disposition="ended", expected_version=4), "revisit-end")
        evidence = EvidenceService(learning, semantic_analyzer=lambda _: [ModelObservationDraft(dimension_id="syntax_semantics",
            stance="supports", statement="Synthetic observation", scope="artifact")], evidence_events=a.app.state.evidence_events)
        analysis = await evidence.analyze(identity, artifact["id"], "revisit-analysis")
        claim = next(row for row in analysis["claims"] if row["dimension_id"] == "application")
        a.app.state.review.review(identity, claim["id"], "question", "Synthetic question", "revisit-question")
        before_queue = queue(db)
        assert before_queue
        transfer_groups(source, target)
        assert queue(target.databases["learning"]) == before_queue
        before_events = db.fetchone("SELECT count(*) FROM learning_evidence_event")[0]
        before_seq = db.fetchone("SELECT max(seq) FROM sync_journal")[0]
        response = a.post("/api/learning/evidence-replay")
        assert response.status_code == 200, response.text
        assert db.fetchone("SELECT count(*) FROM learning_evidence_event")[0] == before_events
        after_queue = queue(db)
        assert after_queue != before_queue
        updates = [change for change in source.export_range("learning", before_seq + 1, 99999)
            if change["revision"]["kind"] == "learning_evidence_stream"]
        assert updates
        assert not records(source, "learning", "evidence_projection")
        expected_streams = {encode(["claim", row["source_id"]]).decode() if row["source_kind"] == "questioned_claim"
            else encode(["follow_up", row["source_id"]]).decode() if row["source_kind"] == "supplemental_verification"
            else encode(["state", row["criterion_id"], row["dimension_id"]]).decode() for row in after_queue}
        assert expected_streams <= {change["revision"]["object_id"] for change in updates}
        monkeypatch.setattr(StateDerivationService, "derive", lambda *_args, **_kwargs: pytest.fail("No receiving derivation"))
        monkeypatch.setattr(StateDerivationService, "refresh_revisit_queues", lambda *_args, **_kwargs: pytest.fail("No receiving queue refresh"))
        transfer_groups(source, target)
        assert queue(target.databases["learning"]) == after_queue
        assert target.databases["learning"].fetchone("PRAGMA foreign_key_check") is None
