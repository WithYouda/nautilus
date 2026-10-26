"""Real chat/material/branch constructors; only synthetic MockTransport calls."""
import copy
import hashlib
import json
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet

from app.conversation_branches import create_branch
from app.material_purge import erase_ordinary as erase_material
from app.coach_conversation_purge import erase_ordinary as erase_coach
from app.sync_canonical import encode, revision_id
from app.sync_conversation import project as ordinary_project, validate_payload
from app.sync_conversation_redaction import (dependencies, endpoint, index_replacement, prepare, project,
    represented_objects, validate_replacement)
from app.sync_storage import PayloadCipher, SyncStorageError, SyncStore
from test_ai_conversations import authorize, configure_provider, make_client
from test_branch_comparisons import ComparisonProvider, checked
from test_sync_conversation import (PORTABLE, TARGET, anchor, apply, capture, mapped, packet, receiver, send)  # noqa: F401
from test_coach_conversation import coach_chat, open_chat, send as send_coach  # noqa: F401


NOW = "2026-10-26T07:00:00Z"
FIELDS = {"ai_run": ("config_snapshot_json", "error_message"), "message": ("content", "reasoning_content"),
    "context_snapshot": ("summary", "payload"), "conversation_title_run": ("generated_title", "config_snapshot_json", "error_message"),
    "conversation": ("title",)}


def host(db, owner):
    store = SyncStore(db, PayloadCipher(Fernet.generate_key()), workspace_id="synthetic-workspace",
        actor_id="source-actor", device_id="source-device", partition="main")
    runtime = SimpleNamespace(stores={"main": store}, workspace="synthetic-workspace", device="source-device",
        owner_mapping={owner: PORTABLE}, history_fences=[], scopes={})
    runtime.history_conversation_scope = lambda fence: runtime.scopes.get(fence["purge_id"], [])
    runtime.logical_reference = lambda *_args, **_kwargs: (None, [])
    return runtime


def fence(runtime, kind, identifier, suffix="a"):
    return dict(purge_id="purge-" + suffix, workspace_id=runtime.workspace, initiator_device_id=runtime.device,
        target_roots=[dict(kind=kind, object_id=identifier)], closure_rule_version=1,
        confirmed_scope_digest=hashlib.sha256(encode([kind, identifier])).hexdigest(),
        target_devices=["source-device", "target-device"], created_at=NOW)


def before(db):
    return {(table, row["id"]): tuple(row[field] for field in fields)
        for table, fields in FIELDS.items() for row in db.fetchall("SELECT * FROM " + table)}


def scope_after(db, runtime, purge, previous):
    runtime.scopes[purge["purge_id"]] = [dict(source_table=table, key={"id": identifier},
        lineage_path=[purge["target_roots"][0], endpoint(table, identifier)])
        for (table, identifier), values in before(db).items() if previous.get((table, identifier)) != values]
    runtime.history_fences.append(purge)


def proof(original, purge, safe, *, source_metadata=True):
    revision = original[0]
    source = revision_id(revision)
    return dict(workspace_id=revision["workspace_id"], position=dict(stream=dict(actor_id="source-actor", partition="main"), seq=7),
        group_id="original-chat-group", revision_id=source, object=dict(kind=revision["kind"], object_id=revision["object_id"]),
        purge_id=purge["purge_id"], lineage_path=[purge["target_roots"][0], dict(kind=revision["kind"], object_id=revision["object_id"])],
        group_member_index=2, proof_version=2, replacement=dict(source_revision_id=source, revision=safe,
            **({"source_revision": copy.deepcopy(revision)} if source_metadata else {})))


def archive(db, runtime, pair):
    revision, body = pair
    cipher = runtime.stores["main"].cipher
    db.connection.execute("INSERT OR IGNORE INTO sync_revision VALUES (?,?,?,?)",
        (revision_id(revision), revision["kind"], revision["object_id"], cipher.seal(encode(revision))))
    db.connection.execute("INSERT OR IGNORE INTO sync_payload VALUES (?,?,?,?)",
        (revision["payload"]["sha256"], len(encode(body)), "json", cipher.seal(encode(body))))


def transfer(db, runtime, original, safe, purge):
    authority = proof(original, purge, safe[0])
    with db.transaction() as c:
        archive(db, runtime, safe)
        index_replacement(runtime, c, *safe, authority, runtime.history_fences)
        project(runtime, c, *safe, TARGET, authority, runtime.history_fences)
    return authority


def test_material_answers_branch_and_generated_title_survive_first_receiver(tmp_path, receiver, monkeypatch):
    provider = ComparisonProvider()
    with make_client(tmp_path / "source", provider) as client:
        authorize(client); configure_provider(client)
        chats, source = client.app.state.conversations, client.app.state.database
        owner = client.app.state.auth.ensure_local_identity()["id"]
        mapped(source, owner)
        cid = chats.create_conversation(owner, title="Manual title survives unrelated answer erasure")["conversation"]["id"]
        untouched, _ = send(client, cid, "UNRELATED_QUESTION", "untouched")
        material = checked(client.post(f"/api/materials/conversation/{cid}", json={"title": "MATERIAL_PRIVATE", "content": "MATERIAL_PRIVATE_BODY"}), 201)
        target, answer = send(client, cid, "TARGET_QUESTION_PRIVATE", "target", source_scope={"mode": "reference", "version_ids": [material["id"]]})
        branch_detail = create_branch(chats, owner, cid, answer, "fork")
        bid = branch_detail["conversation"]["id"]
        send(client, bid, "DERIVED_PRIVATE_QUESTION", "derived", parent_message_id=branch_detail["messages"][-1]["id"],
            source_scope={"mode": "unspecified", "version_ids": []})
        title_id = chats.prepare_manual_title_run(owner, bid)["run"]["id"]
        chats.mark_title_run_running(title_id)
        chats.finalize_title_run(title_id, "succeeded", generated_title="TITLE_PRIVATE_BODY")
        runs = [capture(source, "ordinary_answer", row[0]) for row in source.fetchall(
            "SELECT r.id FROM ai_run r JOIN message m ON m.id=r.response_message_id ORDER BY CASE r.conversation_id WHEN ? THEN 0 ELSE 1 END,m.sequence", (cid,))]
        title = capture(source, "conversation_title_run", title_id)
        metadata = {identifier: capture(source, "conversation", identifier) for identifier in (cid, bid)}
        runtime = host(source, owner)
        purge = fence(runtime, "material_root", material["material_id"])
        previous = before(source)
        with source.transaction() as c:
            affected = erase_material(c, owner, material["material_id"], NOW)
        scope_after(source, runtime, purge, previous)
        assert target in affected and untouched not in affected
        assert not any(item["source_table"] == "conversation" and item["key"]["id"] == cid for item in runtime.scopes[purge["purge_id"]])
        assert source.fetchone("SELECT title FROM conversation WHERE id=?", (cid,))[0] == metadata[cid][1]["title"]
        safe = {pair[1]["id"]: prepare(runtime, purge, *pair) for pair in [*runs, title, *metadata.values()]
            if any(item["key"]["id"] in {pair[1]["id"], *(row["id"] for row in pair[1].get("messages", []))} for item in runtime.scopes[purge["purge_id"]])}
        target_runtime = host(receiver, TARGET)
        target_runtime.history_fences = [purge]
        calls = len(provider.payloads)
        monkeypatch.setattr("app.ai_runtime.build_provider", lambda *a, **k: pytest.fail("No imported execution"))
        for identifier in (cid, bid):
            anchor(source, receiver, identifier)
        for pair in runs:
            if pair[1]["id"] in safe:
                transfer(receiver, target_runtime, pair, safe[pair[1]["id"]], purge)
            else:
                apply(receiver, pair)
        # The title codec excludes material-scoped exchanges, so this run's
        # actual input messages are unrelated. The conversation title still
        # resets according to the business eraser's existing coarse boundary.
        assert title_id not in safe
        apply(receiver, title)
        apply(receiver, metadata[cid])
        transfer(receiver, target_runtime, metadata[bid], safe[bid], purge)
        original = next(pair for pair in runs if pair[1]["id"] == target)
        body = safe[target][1]
        assert body["source_body"]["status"] == original[1]["status"] == "succeeded"
        assert body["source_body"]["finished_at"] == original[1]["finished_at"]
        assert [row["id"] for row in body["source_body"]["messages"]] == [row["id"] for row in original[1]["messages"]]
        assert b"TARGET_QUESTION_PRIVATE" not in encode(body) and b"MATERIAL_PRIVATE" not in encode(body)
        assert "source_scope" not in body["source_body"]["snapshot"] and "model_turn" not in body["source_body"]["snapshot"]
        assert all(role == "organization" for _, _, role in dependencies(body))
        assert ("conversation_identity", cid, "organization") in dependencies(body)
        assert ("message", answer) in represented_objects(body)
        assert receiver.fetchone("SELECT status,error_kind FROM ai_run WHERE id=?", (target,))[:] == ("canceled", "content_purged")
        assert all(row[0] == "" for row in receiver.fetchall("SELECT content FROM message WHERE ai_run_id=?", (target,)))
        assert receiver.fetchone("SELECT content FROM message WHERE id=?", (original[1]["messages"][0]["id"],))[0] == ""
        assert receiver.fetchone("SELECT content FROM message WHERE ai_run_id=?", (untouched,))[0]
        assert receiver.fetchone("SELECT generated_title,status FROM conversation_title_run WHERE id=?", (title_id,))[:] == (title[1]["generated_title"], "succeeded")
        assert receiver.fetchone("SELECT title FROM conversation WHERE id=?", (cid,))[0] == metadata[cid][1]["title"]
        assert receiver.fetchone("SELECT title FROM conversation WHERE id=?", (bid,))[0] == "新的学习对话"
        branch = next(pair for pair in runs if pair[1]["conversation_id"] == bid and pair[1]["id"] in safe)
        branch_snapshot = json.loads(receiver.fetchone("SELECT config_snapshot_json FROM ai_run WHERE id=?", (branch[1]["id"],))[0])
        assert branch_snapshot["branch_origin"]["conversation_id"] == cid
        assert len(provider.payloads) == calls
        forged = copy.deepcopy(body)
        forged["source_body"]["snapshot"] = copy.deepcopy(original[1]["snapshot"])
        forged["source_body"]["context"] = copy.deepcopy(original[1]["context"])
        forged["private_dispositions"] = [item for item in forged["private_dispositions"] if item["source_table"] == "message"]
        forged_revision = packet("ordinary_answer", forged) | dict(schema_version=3, parents=safe[target][0]["parents"])
        with pytest.raises(SyncStorageError, match="residual_body_fenced"):
            validate_replacement(forged_revision, forged, proof(original, purge, forged_revision), [purge])
        with pytest.raises(SyncStorageError, match="purged_content"):
            apply(receiver, original)
        # A user can write a fresh manual title using the safe metadata parent.
        fresh = copy.deepcopy(safe[bid][1]["source_body"])
        fresh.update(title="A new manual title", title_source="manual", title_proof={"kind": "manual"}, title_revision=fresh["title_revision"] + 2)
        apply(receiver, (packet("conversation", fresh) | dict(parents=[revision_id(safe[bid][0])]), fresh))
        assert receiver.fetchone("SELECT title FROM conversation WHERE id=?", (bid,))[0] == "A new manual title"


def test_plan_scope_retains_user_question_and_manual_title(coach_chat, receiver):
    ctx = coach_chat
    cid = open_chat(ctx)["conversation"]["id"]
    response, _ = send_coach(ctx, cid)
    source, owner = ctx["chats"].database, ctx["identity"]["id"]
    mapped(source, owner)
    title_id = ctx["chats"].prepare_manual_title_run(owner, cid)["run"]["id"]
    ctx["chats"].mark_title_run_running(title_id)
    ctx["chats"].finalize_title_run(title_id, "succeeded", generated_title="Coach title private")
    title = capture(source, "conversation_title_run", title_id)
    ctx["chats"].rename_conversation(owner, cid, "MANUAL_COACH_TITLE")
    original = capture(source, "ordinary_answer", response["run"]["id"])
    runtime = host(source, owner)
    purge = fence(runtime, "plan_content", ctx["plan"])
    previous = before(source)
    with source.transaction() as c:
        erase_coach(c, owner, NOW, plan_id=ctx["plan"])
    scope_after(source, runtime, purge, previous)
    safe = prepare(runtime, purge, *original)
    safe_title = prepare(runtime, purge, *title)
    assert "COACH_USER_PRIVATE" in safe[1]["source_body"]["messages"][0]["content"]
    assert safe[1]["source_body"]["messages"][1]["content"] == ""
    assert b"COACH_REPLY_PRIVATE" not in encode(safe[1]) and b"COACH_PLAN_PRIVATE_TITLE" not in encode(safe[1])
    assert source.fetchone("SELECT title FROM conversation WHERE id=?", (cid,))[0] == "MANUAL_COACH_TITLE"
    target_runtime = host(receiver, TARGET); target_runtime.history_fences = [purge]
    anchor(source, receiver, cid)
    transfer(receiver, target_runtime, original, safe, purge)
    transfer(receiver, target_runtime, title, safe_title, purge)
    assert safe_title[1]["source_body"]["status"] == "succeeded" and safe_title[1]["source_body"]["generated_title"] is None
    assert safe_title[1]["source_body"]["input_message_ids"] == title[1]["input_message_ids"]
    assert receiver.fetchone("SELECT generated_title,status FROM conversation_title_run WHERE id=?", (title_id,))[:] == (None, "superseded")
    assert "COACH_USER_PRIVATE" in receiver.fetchone("SELECT content FROM message WHERE id=?", (original[1]["messages"][0]["id"],))[0]


def test_cumulative_original_identity_owner_scope_and_proof_rejections(tmp_path, receiver):
    with make_client(tmp_path / "source", ComparisonProvider()) as client:
        authorize(client); configure_provider(client)
        chats, source = client.app.state.conversations, client.app.state.database
        owner = client.app.state.auth.ensure_local_identity()["id"]
        mapped(source, owner)
        cid = chats.create_conversation(owner, title="MANUAL_TITLE")["conversation"]["id"]
        run, _ = send(client, cid, "PRIVATE_QUESTION", "first")
        original = capture(source, "ordinary_answer", run)
        runtime = host(source, owner)
        first = fence(runtime, "plan_content", "plan-a")
        previous = before(source)
        with source.transaction() as c:
            erase_coach(c, owner, NOW, run_ids=[run])
        scope_after(source, runtime, first, previous)
        safe = prepare(runtime, first, *original)
        second = fence(runtime, "coach_conversation", cid, "b")
        previous = before(source)
        with source.transaction() as c:
            erase_coach(c, owner, NOW, conversations=[cid])
        scope_after(source, runtime, second, previous)
        cumulative = prepare(runtime, second, *safe)
        assert cumulative[1]["replaces"]["revision_id"] == revision_id(original[0])
        assert cumulative[0]["parents"] == [revision_id(original[0])]
        assert cumulative[1]["replaces"]["purge_ids"] == ["purge-a", "purge-b"]
        assert cumulative[1]["source_body"]["messages"][0]["content"] == ""
        target_runtime = host(receiver, TARGET); target_runtime.history_fences = [first, second]
        anchor(source, receiver, cid)
        transfer(receiver, target_runtime, original, safe, first)
        transfer(receiver, target_runtime, original, cumulative, second)
        with pytest.raises(SyncStorageError, match="nonmonotonic|source_facts"):
            transfer(receiver, target_runtime, original, safe, first)
        authority = proof(original, second, cumulative[0], source_metadata=False)
        validate_replacement(*cumulative, authority, [first, second])
        for mutation in (lambda p: p.update(proof_version=1), lambda p: p.update(revision_id="f" * 64),
                lambda p: p.update(group_member_index=-1), lambda p: p["object"].update(object_id="other"),
                lambda p: p["lineage_path"][0].update(object_id="other"),
                lambda p: p["replacement"].update(source_revision=original[0] | {"schema_version": 1})):
            bad = copy.deepcopy(authority); mutation(bad)
            with pytest.raises(SyncStorageError):
                validate_replacement(*cumulative, bad, [first, second])
        with receiver.transaction() as c, pytest.raises(SyncStorageError, match="owner_mismatch"):
            project(target_runtime, c, *cumulative, "other-owner", authority, [first, second])
        bad_scope = copy.deepcopy(runtime.scopes[second["purge_id"]])
        runtime.scopes[second["purge_id"]][0]["lineage_path"][-1]["object_id"] = "wrong-row"
        with pytest.raises(SyncStorageError, match="path"):
            prepare(runtime, second, *safe)
        runtime.scopes[second["purge_id"]] = bad_scope
        tampered = copy.deepcopy(cumulative[1]); tampered["source_body"]["status"] = "failed"
        tampered["source_body"]["messages"][1]["status"] = "failed"
        bad = packet("ordinary_answer", tampered) | dict(schema_version=3, parents=cumulative[0]["parents"])
        with pytest.raises(SyncStorageError, match="source_facts_changed"):
            validate_replacement(bad, tampered, proof(original, second, bad), [first, second], original_revision=original[0], original_body=original[1])
        with receiver.transaction() as c:
            archive(receiver, target_runtime, original)
        with pytest.raises(SyncStorageError, match="source_facts_changed"):
            with receiver.transaction() as c:
                archive(receiver, target_runtime, (bad, tampered))
                index_replacement(target_runtime, c, bad, tampered, proof(original, second, bad), [first, second])


def test_schema_one_safe_view_preserves_strict_legacy_archive_and_tombstone(tmp_path, receiver):
    from app.sync_snapshot import export_run_snapshot
    from test_sync_assessment import packet as legacy_packet
    with make_client(tmp_path / "source", ComparisonProvider()) as client:
        authorize(client); configure_provider(client)
        chats, source = client.app.state.conversations, client.app.state.database
        owner = client.app.state.auth.ensure_local_identity()["id"]
        mapped(source, owner)
        cid = chats.create_conversation(owner, title="Legacy manual")["conversation"]["id"]
        prepared = chats.prepare_run(owner, cid, content="LEGACY_PRIVATE", client_message_id="legacy")
        rid = prepared["run"]["id"]
        chats.mark_run_running(rid); chats.finalize_run(rid, "succeeded", content="LEGACY_REPLY")
        source_body = capture(source, "ordinary_answer", rid)[1]
        row = source.fetchone("SELECT * FROM ai_run WHERE id=?", (rid,))
        source_body.update(config_version=row["config_version"], provider_profile_id=row["provider_profile_id"], provider_model_id=row["provider_model_id"],
            snapshot=export_run_snapshot(json.loads(row["config_snapshot_json"])))
        original = legacy_packet("ordinary_answer", source_body), source_body
        validate_payload(*original)
        original_bytes = encode(list(original))
        runtime = host(source, owner); purge = fence(runtime, "material_root", "legacy-material")
        previous = before(source)
        with source.transaction() as c:
            erase_material(c, owner, "legacy-material", NOW, source_run_ids=[rid])
        scope_after(source, runtime, purge, previous)
        safe = prepare(runtime, purge, *original)
        assert safe[1]["replaces"]["schema_version"] == 1 and safe[1]["source_body"]["status"] == "succeeded"
        assert encode(list(original)) == original_bytes
        target_runtime = host(receiver, TARGET); target_runtime.history_fences = [purge]
        anchor(source, receiver, cid)
        transfer(receiver, target_runtime, original, safe, purge)
        with pytest.raises(SyncStorageError, match="purged_content"):
            apply(receiver, original)
        invalid = copy.deepcopy(source_body); invalid["snapshot"]["arbitrary"] = "private"
        with pytest.raises(SyncStorageError):
            prepare(runtime, purge, legacy_packet("ordinary_answer", invalid), invalid)
