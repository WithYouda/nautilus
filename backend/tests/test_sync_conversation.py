"""Real chat constructors exported to a different owner, with SQL-only replay."""
import copy
import json
import asyncio

import pytest

from app.config import Settings
from app.db import Database
from app.conversation_branches import create_branch
from app.providers import ProviderChunk
from app.generation_trace import GenerationRecorder
from app.sync_canonical import encode
from app.sync_conversation import (SCHEMA_VERSION, dependencies, export_snapshot, project, represented_objects,
    required_blobs, snapshot, validate_payload)
from app.sync_storage import SyncStorageError, install_sync_schema
from test_ai_conversations import authorize, configure_provider, create_task, make_client, read_sse
from test_branch_comparisons import ComparisonProvider, checked, draft
from test_sync_assessment import packet as legacy_packet
from test_sync_snapshot_ext import native_turn


PORTABLE, TARGET = "workspace-owner", "receiving-owner"


def packet(kind, body):
    return legacy_packet(kind, body) | {"schema_version": SCHEMA_VERSION}


def mapped(db, owner):
    install_sync_schema(db)
    with db.transaction() as c:
        c.execute("INSERT OR IGNORE INTO sync_owner_map VALUES (?,?)", (owner, PORTABLE))


@pytest.fixture
def receiver(tmp_path):
    db = Database(tmp_path / "receive.sqlite3", Settings.from_env().migrations_dir)
    with db.transaction() as c:
        for owner in (TARGET, "other-owner"):
            c.execute("INSERT INTO local_identity(id,device_id,display_name,created_at,updated_at) VALUES (?,?,?,?,?)", (owner, owner + "-device", "Synthetic", "then", "then"))
    mapped(db, TARGET)
    yield db
    db.close()


def capture(db, kind, identifier, read_archive=None):
    with db.transaction() as c:
        body = snapshot(c, kind, identifier, PORTABLE, read_archive=read_archive)
    assert body is not None
    revision = packet(kind, body)
    validate_payload(revision, body)
    return revision, body


def apply(db, item):
    revision, body = item
    with db.transaction() as c:
        if revision["kind"] == "conversation" and revision["schema_version"] == SCHEMA_VERSION and c.execute("SELECT 1 FROM conversation WHERE id=?", (body["id"],)).fetchone() is None:
            identity = {key: body[key] for key in ("id", "owner_id", "created_at")}
            project(c, packet("conversation_identity", identity), identity, TARGET, lambda _: pytest.fail("No identity blob"))
        project(c, revision, body, TARGET, lambda _: pytest.fail("No extra blobs in typed chat bodies"))


def anchor(source, target, cid):
    # Host-owned baseline fixture only. The actual host groups this identity
    # anchor and all content/metadata atomically before exposing the new chat.
    row = source.fetchone("SELECT * FROM conversation WHERE id=?", (cid,))
    with target.transaction() as c:
        c.execute("INSERT OR IGNORE INTO conversation(id,identity_id,title,created_at,updated_at,title_generation_status) VALUES (?,?,?,?,?,'idle')", (cid, TARGET, "", row["created_at"], row["created_at"]))


def send(client, cid, text, key, **extra):
    result = checked(client.post(f"/api/ai/conversations/{cid}/messages", json={"content": text, "client_message_id": key, **extra}), 202)
    read_sse(client, result["run"]["id"])
    return result["run"]["id"], result["run"]["response_message_id"]


def seed_legacy(source, target):
    with target.transaction() as c:
        for table in ("learning_goal", "subject", "topic", "task"):
            for row in source.fetchall(f"SELECT * FROM {table}"):
                values = dict(row)
                if "identity_id" in values:
                    values["identity_id"] = TARGET
                keys = list(values)
                c.execute(f"INSERT INTO {table} ({','.join(keys)}) VALUES ({','.join('?' for _ in keys)})", tuple(values[k] for k in keys))


def test_real_branch_merge_soft_delete_and_terminal_title_across_owner(tmp_path, receiver, monkeypatch):
    provider = ComparisonProvider()
    with make_client(tmp_path / "source", provider) as client:
        authorize(client)
        configure_provider(client)
        chats, source = client.app.state.conversations, client.app.state.database
        owner = client.app.state.auth.ensure_local_identity()["id"]
        mapped(source, owner)
        cid = chats.create_conversation(owner, title="Synthetic manual")["conversation"]["id"]
        first_run, first = send(client, cid, "first question", "first")
        second_run, second = send(client, cid, "SECOND LEAF question", "second", parent_message_id=first)
        fork = create_branch(chats, owner, cid, second, "branch")
        bid = fork["conversation"]["id"]
        fork_initial = capture(source, "conversation", bid)
        assert fork_initial[1]["title_proof"]["question_id"] == fork["messages"][-2]["id"]
        send(client, bid, "BRANCH NEW question", "branch-native")
        send(client, cid, "PARENT NEW question", "parent-native", parent_message_id=second)
        preview = draft(client, "conversation", cid, bid)
        merged = checked(client.post("/api/branch-comparisons/confirm", json={"preview_id": preview["preview_id"], "title": "accepted conclusion",
            "selected": [{"id": preview["cards"][0]["id"], "text": "Edited private synthesis", "choice": "manual"}]}))["id"]
        merge_run = source.fetchone("SELECT id FROM ai_run WHERE conversation_id=?", (merged,))[0]
        merge_packet = capture(source, "ordinary_answer", merge_run)
        assert merge_packet[1]["snapshot_schema_version"] == 0 and merge_packet[1]["snapshot"]["schema_version"] == 1
        prepared = chats.prepare_manual_title_run(owner, cid)
        title_id = prepared["run"]["id"]
        with source.transaction() as c:
            assert snapshot(c, "conversation_title_run", title_id, PORTABLE) is None
        chats.mark_title_run_running(title_id)
        chats.finalize_title_run(title_id, "succeeded", generated_title="Historical generated title")
        title_packet = capture(source, "conversation_title_run", title_id)
        chats.delete_conversation(owner, cid)
        metadata = [capture(source, "conversation", value) for value in (cid, bid, merged)]
        assert metadata[0][1]["deleted_at"] is not None
        assert metadata[0][1]["title_proof"] == {"kind": "ai", "run_id": title_id}
        assert metadata[-1][1]["title_proof"] == {"kind": "merge", "run_id": merge_run}
        answer_packets = [capture(source, "ordinary_answer", r[0]) for r in source.fetchall("SELECT r.id FROM ai_run r JOIN message m ON m.id=r.response_message_id ORDER BY CASE r.conversation_id WHEN ? THEN 0 WHEN ? THEN 1 ELSE 2 END,m.sequence", (cid, bid))]
        original = copy.deepcopy([*answer_packets, title_packet, *metadata])
        calls = len(provider.calls)
        monkeypatch.setattr("app.ai_runtime.build_provider", lambda *a, **k: pytest.fail("No imported Provider execution"))
        monkeypatch.setattr("app.conversations.ConversationService.prepare_run", lambda *a, **k: pytest.fail("No imported chat execution"))
        monkeypatch.setattr("app.conversations.ConversationService.prepare_manual_title_run", lambda *a, **k: pytest.fail("No imported title execution"))
        for value in (cid, bid, merged):
            anchor(source, receiver, value)
        for item in answer_packets:
            apply(receiver, item)
            apply(receiver, item)
        apply(receiver, title_packet)
        apply(receiver, title_packet)
        for item in metadata:
            apply(receiver, item)
            apply(receiver, item)
            assert capture(receiver, "conversation", item[1]["id"])[1] == item[1]
        assert original == [*answer_packets, title_packet, *metadata]
        assert len(provider.calls) == calls
        assert receiver.fetchone("PRAGMA foreign_key_check") is None
        assert receiver.fetchone("SELECT content FROM message WHERE id=?", (merge_packet[1]["response_message_id"],))[0] == "Edited private synthesis"
        assert receiver.fetchone("SELECT COUNT(*) FROM ai_run WHERE status IN ('queued','running')")[0] == 0
        assert receiver.fetchone("SELECT COUNT(*) FROM provider_profile")[0] == 0
        assert receiver.fetchone("SELECT COUNT(*) FROM conversation WHERE title_generation_status<>'idle'")[0] == 0
        serialized = encode(title_packet[1]) + encode(merge_packet[1])
        assert b"api.example.com" not in serialized and b"credential" not in serialized and b"provider_profile_id" not in serialized
        assert ("message", first, "content") in dependencies("ordinary_answer", capture(source, "ordinary_answer", second_run)[1])
        assert ("conversation_title_run", title_id, "content") in dependencies("conversation", metadata[0][1])
        assert ("message", merge_packet[1]["response_message_id"]) in represented_objects("ordinary_answer", merge_packet[1])
        assert required_blobs(*title_packet) == []
        collision = copy.deepcopy(title_packet[1])
        collision["generated_title"] = "Different terminal result"
        with pytest.raises(SyncStorageError, match="immutable_content"):
            apply(receiver, (packet("conversation_title_run", collision), collision))
        collision = copy.deepcopy(metadata[0][1])
        collision["title"] = "Not produced by that title run"
        with pytest.raises(SyncStorageError, match="title_proof"):
            apply(receiver, (packet("conversation", collision), collision))
        with receiver.transaction() as c:
            c.execute("INSERT INTO conversation_title_run(id,identity_id,conversation_id,status,forced,provider_kind,model,expected_title_revision,created_at,updated_at) VALUES ('local-active-title',?,?,'running',1,'openai_compatible','local-model',0,'now','now')", (TARGET, bid))
        with pytest.raises(SyncStorageError, match="local_activity"):
            apply(receiver, metadata[1])
        assert receiver.fetchone("SELECT status FROM conversation_title_run WHERE id='local-active-title'")[0] == "running"
        with receiver.transaction() as c:
            c.execute("DELETE FROM conversation_title_run WHERE id='local-active-title'")


@pytest.mark.parametrize("scope", ["task", "plan", "global", "independent"])
def test_all_real_context_scopes_preserve_frozen_private_source(tmp_path, receiver, scope):
    with make_client(tmp_path / scope, ComparisonProvider()) as client:
        authorize(client)
        configure_provider(client)
        task_id = create_task(client)
        chats, source = client.app.state.conversations, client.app.state.database
        owner = client.app.state.auth.ensure_local_identity()["id"]
        mapped(source, owner)
        goal_id = source.fetchone("SELECT id FROM learning_goal")[0]
        cid = chats.create_conversation(owner, title="Synthetic", task_id=task_id if scope == "task" else None,
            target_id=goal_id if scope == "plan" else None, context_scope=scope)["conversation"]["id"]
        rid, _ = send(client, cid, "context question", scope)
        item = capture(source, "ordinary_answer", rid)
        metadata = capture(source, "conversation", cid)
        seed_legacy(source, receiver)
        apply(receiver, metadata)
        apply(receiver, item)
        apply(receiver, item)
        restored = capture(receiver, "ordinary_answer", rid)[1]
        assert restored == item[1]
        assert restored["context"]["scope_kind"] == scope
        assert restored["context"]["payload"] == ({} if scope == "independent" else chats.context_for_conversation(owner, cid))
        if scope in {"task", "global"}:
            assert ("legacy_task", task_id, "content") in dependencies("ordinary_answer", item[1])
        assert receiver.fetchone("PRAGMA foreign_key_check") is None


def test_real_coach_private_inputs_json_and_learning_dependencies(coach_chat, receiver, monkeypatch):
    from test_coach_conversation import open_chat, send as send_coach
    ctx = coach_chat
    chats, source, owner = ctx["chats"], ctx["chats"].database, ctx["identity"]["id"]
    mapped(source, owner)
    cid = open_chat(ctx)["conversation"]["id"]
    accepted, _ = send_coach(ctx, cid)
    item = capture(source, "ordinary_answer", accepted["run"]["id"])
    refs = dependencies("ordinary_answer", item[1])
    assert ("learning_plan", ctx["plan"], "content") in refs
    assert ("learning_action", ctx["task"]["action_id"], "content") in refs
    assert item[1]["snapshot"]["coach"]["role"] == "coach"
    assert "COACH_PLAN_PRIVATE_TITLE" in json.dumps(item[1], ensure_ascii=False)
    assert "token" not in item[1]["snapshot"]["coach"]
    monkeypatch.setattr("app.coach_conversation.CoachConversationService.finish", lambda *a, **k: pytest.fail("Do not re-run coach projection"))
    apply(receiver, capture(source, "conversation", cid))
    apply(receiver, item)
    apply(receiver, item)
    assert capture(receiver, "ordinary_answer", item[1]["id"])[1] == item[1]
    assert receiver.fetchone("SELECT context_scope FROM conversation WHERE id=?", (cid,))[0] == "global"
    # A real ToolSession JSON envelope is normalized as historical public text;
    # the already validated frozen coach snapshot carries adopted navigation.
    turn = native_turn("openai_compatible")
    turn["teaching_output"] = "json"
    turn["messages"][-1]["content"] = json.dumps({"reply": "Saved coach reply", "coach": {"actions": [], "unknowns": []}, "token": "PRIVATE_NONCE"})
    frozen = {"coach": {**item[1]["snapshot"]["coach"], "token": "PRIVATE_NONCE"}, "model_turn": turn}
    portable = export_snapshot(frozen)
    assert portable["model_turn"]["messages"][-1]["content"] == "Saved coach reply"
    assert b"PRIVATE_NONCE" not in encode(portable)
    assert export_snapshot(portable) == portable


def test_full_postprocess_history_immutable_owner_validation_and_archive_ordinals(tmp_path, receiver, monkeypatch):
    with make_client(tmp_path / "source", ComparisonProvider()) as client:
        authorize(client)
        configure_provider(client)
        chats, source = client.app.state.conversations, client.app.state.database
        owner = client.app.state.auth.ensure_local_identity()["id"]
        mapped(source, owner)
        cid = chats.create_conversation(owner, title="Synthetic")["conversation"]["id"]
        run = chats.prepare_run(owner, cid, content="private question", client_message_id="source-key")
        rid = run["run"]["id"]
        chats.mark_run_running(rid)
        recorder = GenerationRecorder(lambda trace: chats.save_generation_trace(rid, trace))
        recorder.observe(ProviderChunk("reasoning", "Saved reasoning"))
        recorder.observe(ProviderChunk("content", "Saved reply"))
        recorder.record_usage(1, {"input_tokens": 5, "output_tokens": 3, "cached_tokens": 0}, 10)
        recorder.finish("succeeded")
        chats.save_model_turn(rid, native_turn("openai_responses", teaching=True))
        chats.finalize_run(rid, "succeeded", content="Saved reply", reasoning_content="Saved reasoning")
        item = capture(source, "ordinary_answer", rid)
        assert item[1]["snapshot"]["generation_trace"]["usage"]["input_tokens"] == 5
        assert item[1]["snapshot"]["model_turn"]["messages"][-1]["content"] == "Public answer"
        apply(receiver, capture(source, "conversation", cid))
        # An unrelated local display ordinal forces the imported messages to
        # use different SQL sequences, without changing their wire sequences.
        with receiver.transaction() as c:
            c.execute("INSERT INTO message(id,conversation_id,role,content,sequence,created_at,updated_at) VALUES ('local-note',?,'system','local',0,'now','now')", (cid,))
        apply(receiver, item)
        apply(receiver, item)
        with receiver.transaction() as c:
            c.execute("INSERT INTO sync_selected VALUES ('ordinary_answer',?,'archive-key')", (rid,))
        with pytest.raises(SyncStorageError, match="archive_required"):
            capture(receiver, "ordinary_answer", rid)
        restored = capture(receiver, "ordinary_answer", rid, read_archive=lambda key: item[1])
        assert restored[1] == item[1]
        with receiver.transaction() as c:
            c.execute("UPDATE ai_run SET config_snapshot_json=json_set(config_snapshot_json,'$.next_suggestion',json(?)) WHERE id=?", (json.dumps({"job_id": "local-active-job", "context_key": "context", "status": "pending", "created_at": "now"}), rid))
        with pytest.raises(SyncStorageError, match="local_activity"):
            apply(receiver, item)
        assert json.loads(receiver.fetchone("SELECT config_snapshot_json FROM ai_run WHERE id=?", (rid,))[0])["next_suggestion"]["job_id"] == "local-active-job"
        with receiver.transaction() as c:
            c.execute("UPDATE ai_run SET config_snapshot_json=json_remove(config_snapshot_json,'$.next_suggestion') WHERE id=?", (rid,))
        changed = copy.deepcopy(item[1])
        changed["messages"][1]["content"] = "different immutable answer"
        with pytest.raises(SyncStorageError, match="immutable_content"):
            apply(receiver, (packet("ordinary_answer", changed), changed))
        changed = copy.deepcopy(item[1])
        changed["snapshot"]["model_turn"]["messages"][0]["headers"] = {"Authorization": "secret"}
        with pytest.raises(SyncStorageError):
            validate_payload(packet("ordinary_answer", changed), changed)
        changed = copy.deepcopy(item[1])
        changed["context"]["payload"]["future_field"] = "unknown"
        with pytest.raises(SyncStorageError):
            validate_payload(packet("ordinary_answer", changed), changed)
        changed = copy.deepcopy(item[1])
        changed["owner_id"] = "unmapped-remote-owner"
        with pytest.raises(SyncStorageError, match="owner_mismatch"):
            apply(receiver, (packet("ordinary_answer", changed), changed))
        with source.transaction() as c:
            c.execute("INSERT INTO local_identity(id,device_id,display_name,created_at,updated_at) VALUES ('foreign-owner','foreign-device','Synthetic','now','now')")
            c.execute("INSERT INTO conversation(id,identity_id,title,created_at,updated_at) VALUES ('foreign-chat','foreign-owner','Synthetic','now','now')")
            c.execute("INSERT INTO message(id,conversation_id,role,content,sequence,created_at,updated_at) VALUES ('foreign-message','foreign-chat','user','private',0,'now','now')")
            c.execute("UPDATE ai_run SET config_snapshot_json=json_set(config_snapshot_json,'$.source_history_message_ids',json('[\"foreign-message\"]')) WHERE id=?", (rid,))
        with pytest.raises(SyncStorageError, match="owner_mismatch"):
            capture(source, "ordinary_answer", rid)
        with source.transaction() as c:
            c.execute("UPDATE ai_run SET config_snapshot_json=json_set(json_remove(config_snapshot_json,'$.source_history_message_ids'),'$.future_field','unknown') WHERE id=?", (rid,))
        with pytest.raises(SyncStorageError):
            capture(source, "ordinary_answer", rid)
        with receiver.transaction() as c:
            c.execute("ALTER TABLE message ADD COLUMN future_payload TEXT")
        with pytest.raises(SyncStorageError, match="unclassified_columns"):
            apply(receiver, item)


def test_real_teaching_observations_corrections_and_python_terminal_history(tmp_path, receiver, monkeypatch):
    from test_learning_observations import BODY, WORK, observe, ready, correct
    from test_teaching_output_runtime import StructuredTeachingProvider
    from test_teaching_runtime import chat_turn
    provider = StructuredTeachingProvider()
    with make_client(tmp_path / "teaching", provider) as client:
        cid, first = ready(client, provider)
        observe(provider)
        answer = chat_turn(client, cid, WORK)
        record = answer["teaching"]["learning_observations"][1]
        correct(client, cid, answer["id"], record, state="uncertain", note="Private user correction")
        source, owner = client.app.state.database, client.app.state.auth.ensure_local_identity()["id"]
        mapped(source, owner)
        rid = source.fetchone("SELECT id FROM ai_run WHERE response_message_id=?", (answer["id"],))[0]
        python = client.app.state.python_execution
        monkeypatch.setattr(python, "settings", lambda owner: {"enabled": True, "timeout_seconds": 30, "memory_mb": 512})
        async def info(owner):
            return {"available": True, "libraries": ["Python 3.12"]}
        async def no_execute(job):
            return None
        monkeypatch.setattr(python, "info", info)
        monkeypatch.setattr(python, "execute", no_execute)
        python.image = "/LOCAL/EXECUTION/IMAGE"
        async def completed_python():
            result = await python.start(owner, {"kind": "conversation", "id": cid, "answer_id": answer["id"]},
                {"request_key": "LOCAL_EXECUTION_KEY", "code": "print(7)", "stdin": "private stdin"})
            with source.transaction() as c:
                assert snapshot(c, "ordinary_answer", rid, PORTABLE) is None
            job = python.jobs[result["id"]]
            python.update(job, status="succeeded", finished_at="now", result={"exit_code": 0, "stdout": "7\n", "stderr": "", "figures": []})
            await job["task"]
            return result
        completed = asyncio.run(completed_python())
        python.jobs.pop(completed["id"])
        packets = [capture(source, "ordinary_answer", row[0]) for row in source.fetchall("SELECT r.id FROM ai_run r JOIN message m ON m.id=r.response_message_id WHERE r.conversation_id=? ORDER BY m.sequence", (cid,))]
        portable = packets[-1][1]["snapshot"]
        assert portable["teaching"]["result"]["learning_observations"][1]["source"]["message_id"] == answer["parent_message_id"]
        assert portable["learning_observation_corrections"][-1]["note"] == "Private user correction"
        assert portable["python_runs"][-1]["result"]["stdout"] == "7\n"
        assert b"LOCAL_EXECUTION_KEY" not in encode(portable) and b"/LOCAL/EXECUTION/IMAGE" not in encode(portable)
        assert ("message", first["id"], "content") in dependencies("ordinary_answer", packets[-1][1])
        anchor(source, receiver, cid)
        monkeypatch.setattr("app.python_execution.docker", lambda *a, **k: pytest.fail("Imported Python never runs"))
        monkeypatch.setattr("app.teaching_runtime.adopt", lambda *a, **k: pytest.fail("Imported observations never re-evaluate"))
        for item in packets:
            apply(receiver, item)
            apply(receiver, item)
        metadata = capture(source, "conversation", cid)
        apply(receiver, metadata)
        assert capture(receiver, "ordinary_answer", rid)[1] == packets[-1][1]
        assert receiver.fetchone("SELECT content FROM message WHERE id=?", (answer["id"],))[0] == BODY
        changed = copy.deepcopy(packets[-1][1])
        changed["snapshot"]["python_runs"][-1]["result"]["stdout"] = "different immutable output"
        with pytest.raises(SyncStorageError, match="immutable_content"):
            apply(receiver, (packet("ordinary_answer", changed), changed))


from test_coach_conversation import coach_chat  # noqa: E402,F401 - actual service fixture


def test_schema_one_archive_to_real_schema_two_modification_preserves_original(tmp_path, receiver):
    from app.conversations import ConversationService
    from app.sync_snapshot import export_run_snapshot
    from app.sync_canonical import revision_id
    with make_client(tmp_path / "legacy-source", ComparisonProvider()) as client:
        authorize(client)
        configure_provider(client)
        chats, source = client.app.state.conversations, client.app.state.database
        owner = client.app.state.auth.ensure_local_identity()["id"]
        mapped(source, owner)
        cid = chats.create_conversation(owner, title="Synthetic manual")["conversation"]["id"]
        prepared = chats.prepare_run(owner, cid, content="Legacy question", client_message_id="legacy")
        rid = prepared["run"]["id"]
        chats.mark_run_running(rid)
        chats.finalize_run(rid, "succeeded", content="Legacy private reply")
        current = capture(source, "ordinary_answer", rid)[1]
        current_refs = dependencies("ordinary_answer", current)
        assert ("conversation", cid, "organization") in current_refs
        assert ("conversation", cid, "content") not in current_refs
        metadata = capture(source, "conversation", cid)[1]
        old_metadata = {key: value for key, value in metadata.items() if key not in {"links", "title_proof", "origins", "merges"}}
        row = source.fetchone("SELECT * FROM ai_run WHERE id=?", (rid,))
        old_answer = copy.deepcopy(current)
        old_answer.update(config_version=row["config_version"], provider_profile_id=row["provider_profile_id"], provider_model_id=row["provider_model_id"],
            snapshot=export_run_snapshot(json.loads(row["config_snapshot_json"])))
        old_revision = legacy_packet("ordinary_answer", old_answer)
        old_id = revision_id(old_revision)
        archive = {old_id: copy.deepcopy(old_answer)}
        archive_bytes, revision_bytes = encode(archive[old_id]), encode(old_revision)
        validate_payload(old_revision, old_answer)
        apply(receiver, (legacy_packet("conversation", old_metadata), old_metadata))
        with receiver.transaction() as c:
            c.execute("INSERT INTO message(id,conversation_id,role,content,sequence,created_at,updated_at) VALUES ('legacy-local-note',?,'system','local',0,'now','now')", (cid,))
        apply(receiver, (old_revision, old_answer))
        assert required_blobs(old_revision, old_answer) == []
        assert ("conversation", cid, "organization") in dependencies("ordinary_answer", old_answer)
        with receiver.transaction() as c:
            c.execute("INSERT INTO sync_selected VALUES ('ordinary_answer',?,?)", (rid, old_id))
        # The native service records a real post-import user display fact.
        local_chats = ConversationService(receiver, None, None)
        local_chats.record_help_display(TARGET, cid, current["response_message_id"], 6)
        new_revision, new_answer = capture(receiver, "ordinary_answer", rid, read_archive=archive.__getitem__)
        new_revision["parents"] = [old_id]
        validate_payload(new_revision, new_answer)
        assert new_revision["schema_version"] == 2 and new_revision["parents"] == [old_id]
        assert new_answer["snapshot"]["help_display"]["characters"] == 6
        assert [m["sequence"] for m in new_answer["messages"]] == [m["sequence"] for m in old_answer["messages"]]
        assert encode(archive[old_id]) == archive_bytes and encode(old_revision) == revision_bytes
        assert "provider_profile_id" not in new_answer and "config_version" not in new_answer
        apply(receiver, (new_revision, new_answer))
        apply(receiver, (new_revision, new_answer))
        apply(receiver, (packet("conversation", metadata), metadata))
        assert encode(archive[old_id]) == archive_bytes and encode(old_revision) == revision_bytes
        unknown_origin = copy.deepcopy(new_answer)
        unknown_origin["snapshot"]["teaching"]["origin"]["kind"] = "unclassified-origin"
        with pytest.raises(SyncStorageError):
            validate_payload(packet("ordinary_answer", unknown_origin), unknown_origin)
        invalid_old = copy.deepcopy(old_answer)
        invalid_old["context"]["scope_kind"] = "global"
        with pytest.raises(SyncStorageError):
            validate_payload(legacy_packet("ordinary_answer", invalid_old), invalid_old)


def test_conversation_identity_is_immutable_inert_and_atomic_with_metadata(tmp_path, receiver, monkeypatch):
    with make_client(tmp_path / "identity-source", lambda _: pytest.fail("Identity never uses a Provider")) as client:
        authorize(client)
        chats, source = client.app.state.conversations, client.app.state.database
        owner = client.app.state.auth.ensure_local_identity()["id"]
        mapped(source, owner)
        cid = chats.create_conversation(owner, title="Actual private title", context_scope="global")["conversation"]["id"]
        identity = capture(source, "conversation_identity", cid)
        metadata = capture(source, "conversation", cid)
        assert identity[1] == {"owner_id": PORTABLE, "id": cid, "created_at": metadata[1]["created_at"]}
        assert dependencies("conversation_identity", identity[1]) == []
        assert ("conversation", cid) in represented_objects("conversation_identity", identity[1])
        assert ("conversation_identity", cid, "organization") in dependencies("conversation", metadata[1])
        monkeypatch.setattr("app.conversations.ConversationService.create_conversation", lambda *a, **k: pytest.fail("Identity projection is SQL-only"))
        with receiver.transaction() as c:
            project(c, *identity, TARGET, lambda _: pytest.fail("No identity blob"))
            stub = dict(c.execute("SELECT * FROM conversation WHERE id=?", (cid,)).fetchone())
            assert stub["title"] == "" and stub["title_generation_status"] == "idle"
            project(c, *metadata, TARGET, lambda _: pytest.fail("No metadata blob"))
        before = dict(receiver.fetchone("SELECT * FROM conversation WHERE id=?", (cid,)))
        assert before["title"] == "Actual private title" and before["context_scope"] == "global"
        apply(receiver, identity)
        apply(receiver, identity)
        assert dict(receiver.fetchone("SELECT * FROM conversation WHERE id=?", (cid,))) == before
        with receiver.transaction() as c:
            c.execute("UPDATE conversation SET deleted_at='soft-delete',title_generation_status='running' WHERE id=?", (cid,))
        before = dict(receiver.fetchone("SELECT * FROM conversation WHERE id=?", (cid,)))
        apply(receiver, identity)
        assert dict(receiver.fetchone("SELECT * FROM conversation WHERE id=?", (cid,))) == before
        changed = identity[1] | {"created_at": "different"}
        with pytest.raises(SyncStorageError, match="immutable_content"):
            apply(receiver, (packet("conversation_identity", changed), changed))
        for changed in (identity[1] | {"title": "forbidden"}, identity[1] | {"context_scope": "global"}, identity[1] | {"owner_id": "foreign"}):
            with pytest.raises(SyncStorageError):
                apply(receiver, (packet("conversation_identity", changed), changed))
        # A failure in the host group rolls the private stub back with metadata.
        second_id = "second-identity"
        second_identity = identity[1] | {"id": second_id}
        bad_metadata = metadata[1] | {"id": second_id, "future_field": "unclassified"}
        with pytest.raises(SyncStorageError):
            with receiver.transaction() as c:
                project(c, packet("conversation_identity", second_identity), second_identity, TARGET, lambda _: b"")
                project(c, packet("conversation", bad_metadata), bad_metadata, TARGET, lambda _: b"")
        assert receiver.fetchone("SELECT 1 FROM conversation WHERE id=?", (second_id,)) is None
        assert receiver.fetchone("SELECT COUNT(*) FROM ai_run")[0] == 0
        assert receiver.fetchone("SELECT COUNT(*) FROM conversation_title_run")[0] == 0
