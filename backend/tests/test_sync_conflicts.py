"""Explicit snapshot resolution keeps both original archives and publishes once."""
from contextlib import contextmanager, ExitStack
from copy import deepcopy

import pytest

from app.sync_canonical import encode, parse
from app.sync_conflicts import KINDS, preview, resolve
from app.sync_storage import SyncStorageError
from test_sync_capture import records
from test_sync_receive import bundle_for, deliver, peer, synthetic_bundle
from test_sync_receive_redaction import transfer_groups


@contextmanager
def conflict(path):
    with peer(path, "B") as (client, runtime, identity, _):
        first = synthetic_bundle()
        deliver(runtime, first)
        parent = first[1][0]["revision_id"]
        left = synthetic_bundle("Local selected choice", seq=2, parents=[parent])
        right = synthetic_bundle("Other choice", actor="C", parents=[parent])
        deliver(runtime, left)
        deliver(runtime, right)
        yield client, runtime, identity, left, right


def test_real_three_peer_settings_selection_uses_sql_only_and_preserves_all_archives(tmp_path, monkeypatch):
    with ExitStack() as stack:
        a, ar, ai, _ = stack.enter_context(peer(tmp_path / "a", "A"))
        b, br, bi, _ = stack.enter_context(peer(tmp_path / "b", "B"))
        c, cr, ci, _ = stack.enter_context(peer(tmp_path / "c", "C"))
        settings = dict(conflict_policy="ask", search={"mode": "off"}, teacher_display_name="Shared")
        a.app.state.preferences.save(ai["id"], settings)
        transfer_groups(ar, br)
        a.app.state.preferences.save(ai["id"], settings | dict(teacher_display_name="A choice"))
        b.app.state.preferences.save(bi["id"], settings | dict(teacher_display_name="B choice"))
        transfer_groups(ar, br)
        transfer_groups(br, ar)
        object_id = records(ar, "main", "business_setting")[-1]["revision"]["object_id"]
        before = preview(ar, ai, "business_setting", object_id)
        assert len(before["heads"]) == 2
        chosen = next(item for item in before["versions"] if item["body"]["value"]["teacher_display_name"] == "B choice")
        originals = {item["revision_id"]: encode(item) for item in before["versions"]}
        sequence = ar.stores["main"].next_seq()
        credential_bytes = a.app.state.credentials.store_path.read_bytes()
        with monkeypatch.context() as patch:
            patch.setattr(a.app.state.credentials, "_load", lambda: pytest.fail("Resolution cannot read credentials"))
            patch.setattr(ar.settings_store, "set", lambda *_: pytest.fail("No service save during resolution"))
            assert preview(ar, ai, "business_setting", object_id) == before
            result = resolve(ar, ai, "business_setting", object_id, before["heads"], chosen["revision_id"])
        assert a.app.state.credentials.store_path.read_bytes() == credential_bytes
        assert a.app.state.preferences.get(ai["id"])["teacher_display_name"] == "B choice"
        saved = records(ar, "main", "business_setting")[-1]
        assert ar.stores["main"].next_seq() == sequence + 1
        assert saved["revision_id"] == result["revision_id"]
        assert saved["revision"]["operation"] == "resolve"
        assert saved["revision"]["parents"] == before["heads"]
        assert saved["revision"]["schema_version"] == 6
        assert saved["revision"]["refs"] == saved["revision"]["lineage"] == []
        assert ar.read_archive(saved["revision_id"]) == dict(owner_id="workspace-owner", id=object_id,
            selection_schema=6, selected_revision_id=chosen["revision_id"])
        assert result["preview"]["heads"] == [result["revision_id"]]
        assert result["preview"]["selected"] == result["revision_id"]
        assert not hasattr(ar.local, "capture_override")
        for rid, original in originals.items():
            stored = ar.stores["main"].db.fetchone("SELECT revision_cipher FROM sync_revision WHERE revision_id=?", (rid,))[0]
            assert encode(dict(revision_id=rid, revision=parse(ar.stores["main"].cipher.open(stored)), body=ar.read_archive(rid))) == original
        bundle = ar.receiver.export_group("B", saved["group_id"])
        deliver(br, bundle)
        deliver(br, bundle)
        # Forward both original actor streams through B, in dependency order.
        # transfer_groups enumerates only its source's locally authored stream.
        for change in [*records(ar, "main", "business_setting")[:-1],
                       *records(br, "main", "business_setting"), saved]:
            deliver(cr, br.receiver.export_group("C", change["group_id"]))
        for client, runtime, identity in ((b, br, bi), (c, cr, ci)):
            assert runtime.stores["main"].heads("business_setting", object_id) == {result["revision_id"]}
            assert client.app.state.preferences.get(identity["id"])["teacher_display_name"] == "B choice"
            for rid in originals:
                assert runtime.read_archive(rid) == ar.read_archive(rid)


def test_real_conversation_resolution_preserves_fixed_identity_refs_without_rerunning_work(tmp_path, monkeypatch):
    with peer(tmp_path / "a", "A") as (a, ar, ai, _), peer(tmp_path / "b", "B") as (b, br, bi, _):
        chat = a.app.state.conversations.create_conversation(ai["id"], title="Shared")["conversation"]["id"]
        transfer_groups(ar, br)
        a.app.state.conversations.rename_conversation(ai["id"], chat, "A choice")
        b.app.state.conversations.rename_conversation(bi["id"], chat, "B choice")
        transfer_groups(ar, br)
        transfer_groups(br, ar)
        before = preview(ar, ai, "conversation", chat)
        chosen = next(item for item in before["versions"] if item["body"]["title"] == "B choice")
        assert chosen["revision"]["refs"]
        monkeypatch.setattr(a.app.state.conversations, "prepare_run", lambda *_args, **_kw: pytest.fail("No execution"))
        result = resolve(ar, ai, "conversation", chat, before["heads"], chosen["revision_id"])
        saved = records(ar, "main", "conversation")[-1]
        assert saved["revision"]["schema_version"] == 6
        assert saved["revision"]["parents"] == before["heads"]
        assert saved["revision"]["refs"] == saved["revision"]["lineage"] == []
        assert ar.read_archive(saved["revision_id"]) == dict(owner_id="workspace-owner", id=chat,
            selection_schema=6, selected_revision_id=chosen["revision_id"])
        assert a.app.state.database.fetchone("SELECT title FROM conversation WHERE id=?", (chat,))[0] == "B choice"
        deliver(br, ar.receiver.export_group("B", saved["group_id"]))
        assert preview(br, bi, "conversation", chat)["selected"] == result["revision_id"]
        assert b.app.state.database.fetchone("SELECT count(*) FROM ai_run")[0] == 0


def test_authorized_preview_has_all_fixed_heads_and_no_clock_winner(tmp_path):
    with conflict(tmp_path) as (_, runtime, identity, left, right):
        result = preview(runtime, identity, "conversation", "chat")
        assert result["heads"] == sorted([left[1][0]["revision_id"], right[1][0]["revision_id"]])
        assert result["selected"] == left[1][0]["revision_id"]
        assert {item["body"]["title"] for item in result["versions"]} == {"Local selected choice", "Other choice"}
        with pytest.raises(SyncStorageError, match="owner_unmapped"):
            preview(runtime, {"id": "another-owner"}, "conversation", "chat")
        with pytest.raises(SyncStorageError, match="unsupported_kind"):
            preview(runtime, identity, "learning_stream", "chat")
        assert "learning_stream" not in KINDS


def test_stale_duplicate_or_nonhead_confirmation_never_writes(tmp_path):
    with conflict(tmp_path) as (client, runtime, identity, _, _):
        before = preview(runtime, identity, "conversation", "chat")
        sequence = runtime.stores["main"].next_seq()
        for expected, chosen, reason in ((before["heads"], "f" * 64, "selection"),
                                         ([before["heads"][0]] * 2, before["heads"][0], "expected_heads"),
                                         ([before["heads"][0], "f" * 64], before["heads"][0], "heads_changed")):
            with pytest.raises(SyncStorageError, match=reason):
                resolve(runtime, identity, "conversation", "chat", expected, chosen)
        assert runtime.stores["main"].next_seq() == sequence
        assert client.app.state.database.fetchone("SELECT title FROM conversation WHERE id='chat'")[0] == "Local selected choice"
        assert not hasattr(runtime.local, "capture_override")


def test_projection_or_capture_failure_rolls_back_choice_and_clears_override(tmp_path, monkeypatch):
    with conflict(tmp_path) as (client, runtime, identity, _, right):
        before = preview(runtime, identity, "conversation", "chat")
        sequence = runtime.stores["main"].next_seq()
        original = client.app.state.database.fetchone("SELECT title FROM conversation WHERE id='chat'")[0]
        runtime.fault = lambda at: (_ for _ in ()).throw(RuntimeError("capture-failed")) if at == "before_capture_commit" else None
        with pytest.raises(RuntimeError, match="capture-failed"):
            resolve(runtime, identity, "conversation", "chat", before["heads"], right[1][0]["revision_id"])
        runtime.fault = lambda _: None
        assert preview(runtime, identity, "conversation", "chat") == before
        assert runtime.stores["main"].next_seq() == sequence
        assert client.app.state.database.fetchone("SELECT title FROM conversation WHERE id='chat'")[0] == original
        assert not hasattr(runtime.local, "capture_override")
        with monkeypatch.context() as patch:
            patch.setattr("app.sync_conversation.project", lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("projection-failed")))
            with pytest.raises(RuntimeError, match="projection-failed"):
                resolve(runtime, identity, "conversation", "chat", before["heads"], right[1][0]["revision_id"])
        assert preview(runtime, identity, "conversation", "chat") == before
        assert not hasattr(runtime.local, "capture_override")


def test_tampered_payload_metadata_missing_body_and_purge_fence_cannot_be_previewed(tmp_path, monkeypatch):
    with conflict(tmp_path) as (_, runtime, identity, left, _):
        store = runtime.stores["main"]
        revision = left[1][0]["revision"]
        sha = revision["payload"]["sha256"]
        original = store.db.fetchone("SELECT content_cipher FROM sync_payload WHERE sha256=?", (sha,))[0]
        with runtime.internal(), store.db.transaction() as c:
            c.execute("UPDATE sync_payload SET content_cipher=? WHERE sha256=?", (store.cipher.seal(b"{}"), sha))
        with pytest.raises(SyncStorageError, match="payload_digest"):
            preview(runtime, identity, "conversation", "chat")
        with runtime.internal(), store.db.transaction() as c:
            c.execute("UPDATE sync_payload SET content_cipher=? WHERE sha256=?", (original, sha))
            changed = deepcopy(revision)
            changed["origin_device_id"] = "metadata-forgery"
            c.execute("UPDATE sync_revision SET revision_cipher=? WHERE revision_id=?", (store.cipher.seal(encode(changed)), left[1][0]["revision_id"]))
        with pytest.raises(SyncStorageError, match="revision_invalid"):
            preview(runtime, identity, "conversation", "chat")
        with runtime.internal(), store.db.transaction() as c:
            c.execute("UPDATE sync_revision SET revision_cipher=? WHERE revision_id=?", (store.cipher.seal(encode(revision)), left[1][0]["revision_id"]))
        fetch = store.db.fetchone
        with monkeypatch.context() as patch:
            patch.setattr(store.db, "fetchone", lambda sql, args=(): None if sql.startswith("SELECT byte_length,codec,content_cipher") and args == (sha,) else fetch(sql, args))
            with pytest.raises(SyncStorageError, match="payload_unavailable"):
                preview(runtime, identity, "conversation", "chat")
        monkeypatch.setattr(runtime.purges, "all_fences", lambda: [dict(target_roots=[dict(kind="coach_conversation", object_id="chat")])])
        with pytest.raises(SyncStorageError, match="content_purged"):
            preview(runtime, identity, "conversation", "chat")
