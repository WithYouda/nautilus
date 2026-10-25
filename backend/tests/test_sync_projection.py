"""Remote projections into current schemas in disposable synthetic databases."""
from copy import deepcopy
import hashlib
from pathlib import Path

import pytest

from app.db import Database
from app.learning_storage import open_learning_database
from app.sync_canonical import encode, parse
from app.sync_projection import (
    KIND_PARTITIONS, history_message_ids, project, required_blobs,
    required_references, validate_payload,
)
from app.sync_storage import SyncStorageError


OWNER = "local-owner"
REMOTE_OWNER = "workspace-owner"


@pytest.fixture
def databases(tmp_path):
    main = Database(tmp_path / "main.sqlite3", Path(__file__).parents[1] / "app" / "migrations")
    learning = open_learning_database(tmp_path / "learning.sqlite3")
    for database in (main, learning):
        for owner in (OWNER, "other-owner"):
            database.connection.execute("INSERT INTO local_identity VALUES (?,?,?,?,?,?)", (owner, owner + "-device", "Synthetic", "UTC", "before", "before"))
    try:
        yield {"main": main, "learning": learning}
    finally:
        main.connection.close()
        learning.connection.close()


def revision(kind, body):
    raw = encode(body)
    return dict(workspace_id="synthetic-workspace", kind=kind, object_id=body["id"], schema_version=1,
                operation="put", parents=[], refs=[], lineage=[], origin_device_id="remote-device", created_at="now",
                payload=dict(sha256=hashlib.sha256(raw).hexdigest(), byte_length=len(raw), codec="json"))


def conversation(object_id="chat"):
    return dict(owner_id=REMOTE_OWNER, id=object_id, title="Synthetic conversation", conversation_kind="linear",
                status="active", last_message_at=None, created_at="before", updated_at="now", deleted_at=None,
                title_source="placeholder", title_revision=0, title_generated_at=None, context_scope="independent")


def material(object_id="material-v1", *, raw=None):
    original = None if raw is None else dict(version_id=object_id, filename="source.bin", media_type="application/octet-stream",
                                           sha256=hashlib.sha256(raw).hexdigest(), byte_length=len(raw))
    return dict(owner_id=REMOTE_OWNER, id=object_id, material_id="material-root", scope_kind="conversation", scope_id="chat", version=1,
                title="Synthetic source", content="Exact source text", url=None, content_kind="text", created_at="now",
                provenance={"kind": "user_text"}, original=original)


def answer(object_id="run-a", *, question_id=None, request=True):
    question_id = question_id or object_id + "-question"
    response_id = object_id + "-answer"
    context_id = object_id + "-context"
    return dict(owner_id=REMOTE_OWNER, id=object_id, conversation_id="chat", workflow="tutor_chat", status="succeeded",
                provider_kind="openai_compatible", model="historical-model", config_version=7,
                context_snapshot_id=context_id, request_message_id=question_id if request else None, response_message_id=response_id,
                error_kind=None, error_message=None, started_at="start", finished_at="end", created_at="before", updated_at="end",
                snapshot_schema_version=1, provider_profile_id="remote-profile", provider_model_id="remote-model",
                snapshot=dict(schema_version=1, provider=dict(id="remote-profile", kind="openai_compatible", config_version=7),
                              model=dict(id="remote-model", model_id="historical-model", display_name="Historical", capabilities={}),
                              reply=dict(schema_version=1, question_id=question_id, question_version_id=question_id, parent_answer_id=None,
                                         retry_of=None, requested_parent=None, edit_of=None)),
                messages=[dict(id=question_id, conversation_id="chat", role="user", content="Synthetic question", sequence=0, status="complete",
                               created_at="before", updated_at="before", reasoning_content="", ai_run_id=None),
                          dict(id=response_id, conversation_id="chat", role="assistant", content="Synthetic answer", sequence=1, status="complete",
                               created_at="before", updated_at="end", reasoning_content="Synthetic reasoning", ai_run_id=object_id)],
                context=dict(id=context_id, conversation_id="chat", source_kind="none", task_id=None, goal_id=None,
                             summary="Historical empty context", created_at="before", scope_kind="independent", payload={}))


def apply(databases, kind, body, *, owner=OWNER, blobs=None):
    database = databases[KIND_PARTITIONS[kind]]
    with database.transaction() as connection:
        project(connection, revision(kind, body), body, owner, (blobs or {}).__getitem__)


@pytest.mark.parametrize("kind,factory,change", [
    ("conversation", conversation, lambda body: body.update(unknown="rejected")),
    ("conversation", conversation, lambda body: body.update(title_revision=True)),
    ("conversation", conversation, lambda body: body.update(context_scope="task")),
    ("conversation", conversation, lambda body: body.update(deleted_at="deleted")),
    ("material_version", material, lambda body: body.update(version=0)),
    ("material_version", material, lambda body: body.update(scope_kind="discussion")),
    ("material_version", material, lambda body: body.update(provenance={"kind": "user_text", "credentials": {}})),
    ("material_version", material, lambda body: body.update(url="https://name:secret@example.invalid/")),
    ("ordinary_answer", answer, lambda body: body.update(status="running")),
    ("ordinary_answer", answer, lambda body: body.update(credential_version=2)),
    ("ordinary_answer", answer, lambda body: body["messages"][1].update(status="streaming")),
    ("ordinary_answer", answer, lambda body: body["messages"][1].update(ai_run_id="wrong-run")),
    ("ordinary_answer", answer, lambda body: body["messages"][0].update(conversation_id="other-chat")),
    ("ordinary_answer", answer, lambda body: body["context"].update(payload={"task": "unsupported"})),
])
def test_exact_payload_fields_types_and_supported_scopes(kind, factory, change):
    body = factory()
    change(body)
    with pytest.raises(SyncStorageError):
        validate_payload(revision(kind, body), body)


@pytest.mark.parametrize("change", [
    lambda value: value.update(credential={"ref": "secret-reference", "version": 1}),
    lambda value: value.update(provider={"id": "remote", "kind": "openai_compatible", "config_version": 1, "base_url": "https://private.invalid"}),
    lambda value: value.update(next_suggestion={"job_id": "remote-active-job", "context_key": "context", "status": "ready", "created_at": "before", "finished_at": "end", "content": "Historical suggestion"}),
    lambda value: value.update(next_suggestion={"context_key": "context", "status": "pending", "created_at": "before"}),
    lambda value: value.update(model_control={"layers": []}),
    lambda value: value.update(new_execution_config={}),
])
def test_reception_rejects_unfiltered_and_unknown_snapshots(change):
    body = answer()
    change(body["snapshot"])
    with pytest.raises(SyncStorageError):
        validate_payload(revision("ordinary_answer", body), body)


def test_revision_identity_operation_schema_and_digest_are_checked():
    body = conversation()
    value = revision("conversation", body)
    for changes in ({"object_id": "wrong"}, {"schema_version": 2}, {"operation": "resolve"}, {"kind": "unknown"}):
        with pytest.raises(SyncStorageError):
            validate_payload(value | changes, body)
    changed = body | dict(title="Tampered")
    with pytest.raises(SyncStorageError, match="payload_digest"):
        validate_payload(value, changed)


def test_required_references_come_from_payload_not_peer_reference_list():
    source = material()
    source["provenance"] = dict(kind="web", run_id="web-answer", item_index=0, retrieved_at=None, content_truncated=False)
    validate_payload(revision("material_version", source), source)
    assert required_references(source, "material_version") == {
        ("conversation", "chat", "organization"), ("ordinary_answer", "web-answer", "content"),
    }
    source["provenance"] = dict(kind="ocr_text", source_version_id="source-image")
    assert required_references(source, "material_version") == {
        ("conversation", "chat", "organization"), ("material_version", "source-image", "content"),
    }
    body = answer()
    body["snapshot"].update(attachment_version_ids=["attached"], source_history_message_ids=["prior-user", "prior-answer"],
                            source_scope=dict(version_ids=["text-version"], image_version_ids=["image-version"], materials=[dict(id="material-version")]))
    body["snapshot"]["reply"]["parent_answer_id"] = "prior-answer"
    validate_payload(revision("ordinary_answer", body), body)
    assert required_references(body, "ordinary_answer") == {
        ("conversation", "chat", "organization"),
        *[("material_version", version, "content") for version in ("attached", "text-version", "image-version", "material-version")],
    }
    assert history_message_ids(body) == {"prior-user", "prior-answer"}


def test_owner_is_host_mapping_and_conversation_import_never_schedules_title(databases):
    body = conversation()
    apply(databases, "conversation", body)
    apply(databases, "conversation", body)
    main = databases["main"]
    row = main.fetchone("SELECT * FROM conversation WHERE id='chat'")
    assert row["identity_id"] == OWNER != body["owner_id"]
    assert row["title_generation_status"] == "idle"
    assert main.fetchone("SELECT count(*) FROM conversation_title_run")[0] == 0
    assert main.fetchone("SELECT count(*) FROM conversation_config")[0] == 0
    assert main.fetchone("SELECT count(*) FROM conversation")[0] == 1
    body["title"] = "Remote change"
    with pytest.raises(SyncStorageError, match="owner_mismatch"):
        apply(databases, "conversation", body, owner="other-owner")
    assert main.fetchone("SELECT title FROM conversation WHERE id='chat'")[0] == "Synthetic conversation"
    with pytest.raises(SyncStorageError, match="local_owner_missing"):
        apply(databases, "conversation", conversation("missing-owner-chat"), owner="not-authenticated")


def test_exact_originals_local_material_ordinals_and_idempotence(databases):
    raw = b"\x00\xffEXACT\r\nORIGINAL\x00"
    first = material(raw=raw)
    second = material("material-offline-v1", raw=raw)
    second["content"] = "Different offline immutable version"
    blob = {hashlib.sha256(raw).hexdigest(): raw}
    assert required_blobs(revision("material_version", first), first) == [dict(sha256=hashlib.sha256(raw).hexdigest(), byte_length=len(raw), codec="raw")]
    assert required_blobs(revision("conversation", conversation()), conversation()) == []
    apply(databases, "material_version", first, blobs=blob)
    apply(databases, "material_version", second, blobs=blob)
    apply(databases, "material_version", second, blobs=blob)
    learning = databases["learning"]
    assert [(r["id"], r["version"]) for r in learning.fetchall("SELECT id,version FROM learning_task_material ORDER BY version")] == [(first["id"], 1), (second["id"], 2)]
    assert first["version"] == second["version"] == 1
    assert [r[0] for r in learning.fetchall("SELECT content FROM learning_material_original")] == [raw, raw]
    assert learning.fetchone("SELECT count(*) FROM learning_conversation_current_state")[0] == 0
    assert learning.fetchone("SELECT count(*) FROM learning_material_library")[0] == 0
    assert learning.fetchone("PRAGMA integrity_check")[0] == "ok"
    assert learning.fetchall("PRAGMA foreign_key_check") == []
    with pytest.raises(SyncStorageError, match="immutable_content"):
        apply(databases, "material_version", second | dict(content="Overwritten"), blobs=blob)
    with pytest.raises(SyncStorageError, match="owner_mismatch"):
        apply(databases, "material_version", second, owner="other-owner", blobs=blob)
    assert learning.fetchone("SELECT content FROM learning_task_material WHERE id=?", (second["id"],))[0] == second["content"]


def test_invalid_original_bytes_do_not_become_a_usable_version(databases):
    body = material(raw=b"EXPECTED")
    with pytest.raises(SyncStorageError, match="original_digest"):
        apply(databases, "material_version", body, blobs={body["original"]["sha256"]: b"WRONG"})
    assert databases["learning"].fetchone("SELECT count(*) FROM learning_task_material")[0] == 0
    body["original"]["filename"] = "../private/source.bin"
    with pytest.raises(SyncStorageError, match="invalid_filename"):
        validate_payload(revision("material_version", body), body)


def test_offline_message_ordinals_retry_relationships_and_no_execution_authority(databases):
    apply(databases, "conversation", conversation())
    first, second = answer(), answer("run-b")
    apply(databases, "ordinary_answer", first)
    apply(databases, "ordinary_answer", second)
    retry = answer("retry", question_id=first["messages"][0]["id"], request=False)
    retry["messages"][1]["sequence"] = 2
    retry["snapshot"]["reply"]["retry_of"] = first["response_message_id"]
    apply(databases, "ordinary_answer", retry)
    for body in (first, second, retry):
        apply(databases, "ordinary_answer", body)
    main = databases["main"]
    assert [r[0] for r in main.fetchall("SELECT sequence FROM message ORDER BY sequence")] == list(range(5))
    assert main.fetchone("SELECT count(*) FROM ai_run")[0] == 3
    assert main.fetchone("SELECT count(*) FROM ai_run WHERE status IN ('queued','running')")[0] == 0
    assert main.fetchone("SELECT count(*) FROM ai_run WHERE provider_profile_id IS NOT NULL OR provider_model_id IS NOT NULL OR credential_version IS NOT NULL")[0] == 0
    assert main.fetchone("SELECT count(*) FROM provider_profile")[0] == 0
    assert main.fetchone("SELECT count(*) FROM provider_model")[0] == 0
    assert main.fetchone("SELECT count(*) FROM conversation_config")[0] == 0
    assert main.fetchone("SELECT request_message_id FROM ai_run WHERE id='retry'")[0] is None
    for body in (first, second, retry):
        row = main.fetchone("SELECT * FROM ai_run WHERE id=?", (body["id"],))
        assert row["identity_id"] == OWNER
        assert row["response_message_id"] == body["response_message_id"]
        assert parse(row["config_snapshot_json"].encode()) == body["snapshot"]
        assert main.fetchone("SELECT ai_run_id FROM message WHERE id=?", (body["response_message_id"],))[0] == body["id"]
    assert main.fetchone("PRAGMA integrity_check")[0] == "ok"
    assert main.fetchall("PRAGMA foreign_key_check") == []


def test_post_terminal_snapshot_updates_preserve_immutable_messages(databases):
    apply(databases, "conversation", conversation())
    initial = answer()
    apply(databases, "ordinary_answer", initial)
    updated = deepcopy(initial)
    updated["updated_at"] = "later"
    updated["snapshot"]["help_display"] = dict(characters=5, at="later", basis="explicit")
    updated["snapshot"]["next_suggestion"] = dict(context_key="historical-context", status="ready", created_at="end", finished_at="later", content="Historical suggestion")
    apply(databases, "ordinary_answer", updated)
    main = databases["main"]
    assert parse(main.fetchone("SELECT config_snapshot_json FROM ai_run")[0].encode()) == updated["snapshot"]
    assert main.fetchone("SELECT count(*) FROM message")[0] == 2
    altered = deepcopy(updated)
    altered["messages"][1]["content"] = "Changed immutable answer"
    with pytest.raises(SyncStorageError, match="immutable_content"):
        apply(databases, "ordinary_answer", altered)
    assert main.fetchone("SELECT content FROM message WHERE role='assistant'")[0] == initial["messages"][1]["content"]
    with pytest.raises(SyncStorageError, match="owner_mismatch"):
        apply(databases, "ordinary_answer", updated, owner="other-owner")


def test_context_and_message_id_collisions_cannot_cross_owners(databases):
    apply(databases, "conversation", conversation())
    foreign = conversation("foreign-chat")
    apply(databases, "conversation", foreign, owner="other-owner")
    main = databases["main"]
    with main.transaction() as connection:
        connection.execute("INSERT INTO message(id,conversation_id,role,content,sequence,created_at,updated_at) VALUES ('run-a-question','foreign-chat','user','Foreign',0,'before','before')")
    with pytest.raises(SyncStorageError, match="owner_mismatch"):
        apply(databases, "ordinary_answer", answer())
    assert main.fetchone("SELECT count(*) FROM ai_run")[0] == 0
    assert main.fetchone("SELECT content FROM message WHERE id='run-a-question'")[0] == "Foreign"


def test_cleared_rows_are_never_revived(databases):
    apply(databases, "conversation", conversation())
    body = answer()
    source = material()
    apply(databases, "ordinary_answer", body)
    apply(databases, "material_version", source)
    main, learning = databases["main"], databases["learning"]
    with main.transaction() as connection:
        connection.execute("UPDATE ai_run SET error_kind='content_purged',config_snapshot_json='{}'")
        connection.execute("UPDATE message SET content='',reasoning_content=''")
    with learning.transaction() as connection:
        connection.execute("UPDATE learning_task_material SET title=NULL,content=NULL,provenance_json='{}',purged_at='purged'")
    with pytest.raises(SyncStorageError, match="content_purged"):
        apply(databases, "ordinary_answer", body)
    with pytest.raises(SyncStorageError, match="content_purged"):
        apply(databases, "material_version", source)
    assert main.fetchone("SELECT content FROM message LIMIT 1")[0] == ""
    assert learning.fetchone("SELECT content FROM learning_task_material")[0] is None


def test_caller_transaction_owns_rollback_and_no_implicit_commit(databases):
    main = databases["main"]
    body = conversation()
    with pytest.raises(SyncStorageError, match="transaction_required"):
        project(main.connection, revision("conversation", body), body, OWNER, {}.__getitem__)
    main.connection.execute("BEGIN")
    project(main.connection, revision("conversation", body), body, OWNER, {}.__getitem__)
    assert main.connection.in_transaction
    main.connection.rollback()
    assert main.fetchone("SELECT count(*) FROM conversation")[0] == 0


def test_current_source_payloads_project_without_running_local_services(databases, tmp_path):
    from test_sync_capture import body as captured_body, captured_app, completed_source, records

    with captured_app(tmp_path / "source") as (client, runtime, identity):
        _, _, run = completed_source(client, identity)
        client.app.state.conversations.record_help_display(identity["id"], run["conversation_id"], run["response_message_id"], 5)
        for partition, kind in (("main", "conversation"), ("learning", "material_version"), ("main", "ordinary_answer")):
            change = records(runtime, partition, kind)[-1]
            payload = captured_body(runtime, partition, change)
            store = runtime.stores[partition]

            def read_blob(sha):
                return store.cipher.open(store.db.fetchone("SELECT content_cipher FROM sync_payload WHERE sha256=?", (sha,))[0])

            with databases[partition].transaction() as connection:
                project(connection, change["revision"], payload, OWNER, read_blob)
        imported = databases["main"].fetchone("SELECT * FROM ai_run WHERE id=?", (run["id"],))
        assert parse(imported["config_snapshot_json"].encode()) == payload["snapshot"]
        assert imported["provider_profile_id"] is None
        assert imported["provider_model_id"] is None
        assert databases["learning"].fetchone("SELECT content FROM learning_material_original")[0] == b"ERASABLE ORIGINAL"
