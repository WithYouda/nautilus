"""Real snapshot heads select immutable native/safe parents, then continue."""
import pytest

from app.routers.conversation_state import CurrentStatePut
from app.sync_canonical import parse
from app.sync_conflicts import preview, resolve
from app.sync_history_store import archive_lookup, selected_body
from app.sync_storage import SyncStorageError
from test_ai_conversations import authorize, configure_provider, make_client, streaming_handler
from test_sync_baseline_capture import attach, approved
from test_sync_capture import completed_source, records
from test_sync_native_redaction import transfer
from test_sync_receive import peer


def title(version):
    body = version["body"]
    return body.get("source_body", body)["title"]


def test_native_conversation_conflict_selects_metadata_and_keeps_real_parent_for_next_edit(tmp_path, monkeypatch):
    with make_client(tmp_path / "source", streaming_handler) as source:
        authorize(source)
        configure_provider(source)
        identity = source.app.state.auth.ensure_local_identity()
        chat, material, _ = completed_source(source, identity)
        source.app.state.materials.purge(identity, material["material_id"])
        authorization = approved(source.app.state.materials, identity["id"], "A")
        with attach(source, "A", authorization=authorization) as a, peer(tmp_path / "target", "B") as (target, b, other, _):
            for fence in a.purges.all_fences():
                b.purges.accept(fence)
            transfer(a, b)
            source.app.state.conversations.rename_conversation(identity["id"], chat, "A title")
            target.app.state.conversations.rename_conversation(other["id"], chat, "B title")
            transfer(a, b)
            transfer(b, a)
            before = preview(a, identity, "conversation", chat)
            assert len(before["heads"]) == 2
            assert {item["revision"]["schema_version"] for item in before["versions"]} == {5}
            chosen = next(item for item in before["versions"] if title(item) == "B title")
            old_archives = {item["revision_id"]: a.read_archive(item["revision_id"]) for item in before["versions"]}
            old_runs = [tuple(row) for row in source.app.state.database.fetchall("SELECT id,status,finished_at FROM ai_run ORDER BY id")]
            monkeypatch.setattr(source.app.state.conversations, "prepare_run", lambda *_a, **_kw: pytest.fail("No execution"))
            result = resolve(a, identity, "conversation", chat, before["heads"], chosen["revision_id"])
            selection = records(a, "main", "conversation")[-1]
            metadata = a.read_archive(result["revision_id"])
            assert metadata == dict(owner_id="workspace-owner", id=chat, selection_schema=6, selected_revision_id=chosen["revision_id"])
            assert selection["revision"]["schema_version"] == 6
            assert selection["revision"]["parents"] == before["heads"]
            assert selection["revision"]["refs"] == selection["revision"]["lineage"] == []
            assert title(result["preview"]["versions"][0]) == "B title"
            assert result["preview"]["versions"][0]["revision"]["schema_version"] == 6
            sequence = a.stores["main"].next_seq()
            with pytest.raises(SyncStorageError, match="heads_changed"):
                resolve(a, identity, "conversation", chat, before["heads"], chosen["revision_id"])
            assert a.stores["main"].next_seq() == sequence
            transfer(a, b)
            assert target.app.state.database.fetchone("SELECT title FROM conversation WHERE id=?", (chat,))[0] == "B title"
            source.app.state.conversations.rename_conversation(identity["id"], chat, "After selection")
            successor = records(a, "main", "conversation")[-1]
            assert successor["revision"]["parents"] == [result["revision_id"]]
            transfer(a, b)
            assert target.app.state.database.fetchone("SELECT title FROM conversation WHERE id=?", (chat,))[0] == "After selection"
            assert old_runs == [tuple(row) for row in source.app.state.database.fetchall("SELECT id,status,finished_at FROM ai_run ORDER BY id")]
            for rid, body in old_archives.items():
                assert a.read_archive(rid) == b.read_archive(rid) == body
            assert selected_body(a, result["revision_id"]) == chosen["body"]
            for runtime in (a, b):
                assert all(db.fetchone("PRAGMA foreign_key_check") is None for db in runtime.databases.values())


def test_real_safe_reading_choices_select_existing_proof_and_continue_after_clear(tmp_path):
    with peer(tmp_path / "a", "A") as (source, a, identity, _), peer(tmp_path / "b", "B") as (target, b, other, _):
        chat = source.app.state.conversations.create_conversation(identity["id"], title="Reading")["conversation"]["id"]
        material = source.app.state.materials.create(identity, "conversation", chat, title="Source", content="PRIVATE SOURCE")
        transfer(a, b)
        def choose(client, owner, mode):
            current = client.app.state.conversation_state.get(owner, "conversation", chat)
            client.app.state.conversation_state.put(owner, "conversation", chat, CurrentStatePut(
                expected_revision=current["revision"], leaf_id=None, paths={},
                source_scope={"mode": mode, "version_ids": [material["id"]]}))
        choose(source, identity, "reference")
        choose(target, other, "only")
        transfer(a, b)
        transfer(b, a)
        object_id = records(a, "learning", "reading_state")[-1]["revision"]["object_id"]
        assert len(a.stores["learning"].heads("reading_state", object_id)) == 2
        impact = a.purges.preview_material(identity, material["material_id"])
        a.purges.purge_material(identity, material["material_id"], confirmed_digest=impact["digest"])
        for fence in a.purges.all_fences():
            b.purges.accept(fence)
        transfer(a, b)
        before = preview(a, identity, "reading_state", object_id)
        assert len(before["heads"]) == 2
        assert {item["revision"]["schema_version"] for item in before["versions"]} == {3}
        chosen = before["versions"][0]
        proof_count = a.databases["learning"].fetchone("SELECT count(*) FROM sync_redaction")[0]
        result = resolve(a, identity, "reading_state", object_id, before["heads"], chosen["revision_id"])
        assert a.databases["learning"].fetchone("SELECT count(*) FROM sync_redaction")[0] == proof_count
        assert result["preview"]["versions"][0]["body"]["state"] is None
        transfer(a, b)
        assert target.app.state.conversation_state.get(other, "conversation", chat)["revision"] == 0
        fresh = source.app.state.materials.create(identity, "conversation", chat, title="Fresh", content="NEW SOURCE")
        source.app.state.conversation_state.put(identity, "conversation", chat, CurrentStatePut(expected_revision=0,
            leaf_id=None, paths={}, source_scope={"mode": "reference", "version_ids": [fresh["id"]]}))
        store = a.stores["learning"]
        row = store.db.fetchone("""SELECT j.change_cipher FROM sync_journal j JOIN sync_revision r USING(revision_id)
            WHERE j.actor_id=? AND r.kind='reading_state' ORDER BY j.seq DESC LIMIT 1""", (a.actor,))
        successor = parse(store.cipher.open(row[0]))
        assert successor["revision"]["parents"] == [result["revision_id"]]
        transfer(a, b)
        assert target.app.state.conversation_state.get(other, "conversation", chat)["source_scope"]["version_ids"] == [fresh["id"]]
        for runtime in (a, b):
            assert archive_lookup(runtime, chosen["revision_id"])[0]["schema_version"] == 3
            assert all(db.fetchone("PRAGMA foreign_key_check") is None for db in runtime.databases.values())
