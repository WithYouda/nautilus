"""New typed safe views cross the real Rust transport after durable fences."""
import pytest

from app.core.commands import StartSession
from app.routers.conversation_state import CurrentStatePut
from app.sync_canonical import revision_id
from app.sync_reading import state_id
from app.sync_transport import frame
from test_learning_verifications import CHALLENGE, PASS, verification_service
from test_sync_capture import records
from test_sync_learning_stream import chain
from test_sync_transport_e2e import network, peer_id


def observe_safe_receive(monkeypatch, node, purge_id):
    runtime = node["runtime"]
    observed = dict(order=[], proofs=[])
    accept = runtime.purges.accept
    redaction = runtime.receiver.receive_redaction
    change = runtime.receiver.receive_change

    def accepted(fence):
        result = accept(fence)
        if fence["purge_id"] == purge_id:
            observed["order"].append("fence")
        return result

    def fenced():
        assert any(fence["purge_id"] == purge_id for fence in runtime.purges.all_fences())
        assert observed["order"][0] == "fence"

    def receive_redaction(peer, proof):
        fenced()
        if proof.get("replacement"):
            assert proof["proof_version"] == 2
            assert proof["replacement"]["revision"]["schema_version"] == 3
            assert "source_revision" in proof["replacement"]
            observed["order"].append("safe")
            observed["proofs"].append(proof)
        return redaction(peer, proof)

    def receive_change(peer, value):
        fenced()
        observed["order"].append("change")
        return change(peer, value)

    monkeypatch.setattr(runtime.purges, "accept", accepted)
    monkeypatch.setattr(runtime.receiver, "receive_redaction", receive_redaction)
    monkeypatch.setattr(runtime.receiver, "receive_change", receive_change)
    return observed


def assert_no_archived_text(nodes, canary):
    for node in nodes:
        for store in node["runtime"].stores.values():
            for encrypted, in store.db.fetchall("SELECT content_cipher FROM sync_payload"):
                assert canary not in store.cipher.open(encrypted)
            assert store.db.fetchone("SELECT count(*) FROM sync_receive_blob")[0] == 0


async def assert_original_payload_unavailable(receiver, source, sha):
    result = await receiver["transport"].exchange(peer_id(source), [frame("want_blob_manifest", dict(sha256=sha))])
    assert result["raw"] is None
    assert len(result["frames"]) == 1 and result["frames"][0]["type"] == "error"


@pytest.mark.asyncio
async def test_completed_verification_purge_reaches_empty_peer_over_real_sidecars_without_restoring_work(tmp_path, monkeypatch):
    async with network(tmp_path) as (a, b):
        source, identity = a["runtime"], a["identity"]
        created = chain(source.databases["learning"], identity["id"], "wire-verification")
        session = created["core"].execute(created["principal"], StartSession(
            delegation_id=created["delegation"], expected_version=2), "wire-verification-session")
        service = verification_service(source.databases["learning"], [CHALLENGE, PASS])
        current = await service.start(identity, dict(action_id=created["action"], delegation_id=created["delegation"],
            session_id=session["id"], mode="ai_challenge"), "wire-verification")
        canary = "SYNTHETIC PRIVATE VERIFICATION NETWORK ANSWER"
        current = await service.submit(identity, current["id"], dict(responses={"q1": canary},
            request_key="wire-answer", evidence_condition="independent"))
        current = await service.evaluate(identity, current["id"], current["latest_submission_id"], "wire-evaluation")
        current = service.confirm(identity, current["id"], current["latest_submission_id"], current["evaluation"]["id"])
        original = records(source, "learning", "verification")[-1]
        assert source.databases["learning"].fetchone("SELECT status FROM learning_action WHERE id=?", (created["action"],))[0] == "completed"
        assert b["runtime"].databases["learning"].fetchone("SELECT count(*) FROM learning_verification")[0] == 0

        preview = source.purges.preview_domain(identity, "verification", current["id"])
        cleared = source.purges.purge_domain(identity, "verification", current["id"],
            lambda: service.purge(identity, current["id"]), confirmed_digest=preview["digest"])
        observed = observe_safe_receive(monkeypatch, b, cleared["purge"]["purge_id"])
        # No local fence injection or direct receiver delivery: the control
        # page, redacted members and safe bodies all cross real sidecars.
        await b["exchange"].sync(peer_id(a))
        assert {proof["object"]["kind"] for proof in observed["proofs"]} >= {"verification", "verification_submission_source"}
        for node in (a, b):
            db = node["runtime"].databases["learning"]
            assert db.fetchone("SELECT status FROM learning_action WHERE id=?", (created["action"],))[0] == "completed"
            assert db.fetchone("SELECT count(*) FROM learning_event WHERE event_type='action.completed'")[0] == 1
            state = db.fetchone("SELECT owner_id,purged_at,challenge_json,answer_key_json,result_json FROM learning_verification WHERE id=?", (current["id"],))
            assert state["owner_id"] == node["identity"]["id"] and state["purged_at"]
            assert (state["challenge_json"], state["answer_key_json"], state["result_json"]) == ("{}", "{}", None)
            submission = db.fetchone("SELECT content_json,purged_at FROM learning_verification_submission WHERE id=?", (current["latest_submission_id"],))
            assert submission["content_json"] == "{}" and submission["purged_at"]
            assert db.fetchone("SELECT result_json FROM learning_verification_evaluation WHERE id=?", (current["evaluation"]["id"],))[0] is None
            assert db.fetchone("PRAGMA foreign_key_check") is None
        assert_no_archived_text((a, b), canary.encode())
        await assert_original_payload_unavailable(b, a, original["revision"]["payload"]["sha256"])
        before = dict(b["exchange"].metrics)
        await b["exchange"].sync(peer_id(a))
        assert b["exchange"].metrics == before
        assert b["runtime"].databases["learning"].fetchone("SELECT count(*) FROM learning_event WHERE event_type='action.completed'")[0] == 1
        assert_no_archived_text((a, b), canary.encode())


@pytest.mark.asyncio
async def test_cleared_reading_safe_view_allows_new_choice_and_old_control_reexchange_keeps_successor(tmp_path, monkeypatch):
    async with network(tmp_path) as (a, b):
        source, identity = a["runtime"], a["identity"]
        conversations = a["client"].app.state.conversations
        materials = a["client"].app.state.materials
        chat = conversations.create_conversation(identity["id"], title="Reading continuation")["conversation"]["id"]
        canary = b"SYNTHETIC PRIVATE READING NETWORK SOURCE"
        material = materials.create(identity, "conversation", chat, title="Old source", content=canary.decode())
        run = conversations.prepare_run(identity["id"], chat, content="Question", client_message_id="wire-reading",
            source_scope={"mode": "reference", "version_ids": [material["id"]]})["run"]
        conversations.finalize_run(run["id"], "succeeded", content="Old reading answer")
        choices = a["client"].app.state.conversation_state
        previous = choices.get(identity, "conversation", chat)
        choices.put(identity, "conversation", chat, CurrentStatePut(expected_revision=previous["revision"],
            leaf_id=run["response_message_id"], paths={}, source_scope={"mode": "reference", "version_ids": [material["id"]]}))
        original = records(source, "learning", "reading_state")[-1]
        preview = source.purges.preview_material(identity, material["material_id"])
        cleared = source.purges.purge_material(identity, material["material_id"], confirmed_digest=preview["digest"])
        observed = observe_safe_receive(monkeypatch, b, cleared["purge_id"])
        await b["exchange"].sync(peer_id(a))
        safe = next(proof["replacement"]["revision"] for proof in observed["proofs"]
            if proof["object"]["kind"] == "reading_state" and proof["replacement"]["source_revision_id"] == original["revision_id"])
        target, target_identity = b["runtime"], b["identity"]
        assert target.databases["learning"].fetchone("SELECT 1 FROM learning_conversation_current_state WHERE scope_id=?", (chat,)) is None
        assert_no_archived_text((a, b), canary)
        await assert_original_payload_unavailable(b, a, original["revision"]["payload"]["sha256"])

        fresh = b["client"].app.state.materials.create(target_identity, "conversation", chat,
            title="New source", content="SURVIVING FRESH READING SOURCE")
        new_choices = b["client"].app.state.conversation_state
        new_choices.put(target_identity, "conversation", chat, CurrentStatePut(expected_revision=0, leaf_id=None,
            paths={}, source_scope={"mode": "reference", "version_ids": [fresh["id"]]}))
        successor = records(target, "learning", "reading_state")[-1]
        assert successor["revision"]["schema_version"] == 1 and successor["revision"]["parents"] == [revision_id(safe)]
        await a["exchange"].sync(peer_id(b))
        await b["exchange"].sync(peer_id(a))
        for node in (a, b):
            selected = node["client"].app.state.conversation_state.get(node["identity"], "conversation", chat)
            assert selected["source_scope"]["version_ids"] == [fresh["id"]]
            assert node["runtime"].stores["learning"].heads("reading_state", state_id("conversation", chat)) == {successor["revision_id"]}
        assert_no_archived_text((a, b), canary)
