"""Strict SQL projections for the three currently captured Sync V3 aggregates.

The host validates workspace/owner mappings, dependencies, revision selection,
and purge fences before calling this module inside its transaction. These
projections never commit, create execution configuration, or invoke a service.
Remote ordinals remain in revision payloads; display ordinals are local.
"""
from __future__ import annotations

import hashlib
import re
from typing import Callable

from .sync_canonical import MAX_SAFE_INTEGER, encode, normalize_revision, parse
from .sync_snapshot import (
    SyncSnapshotError, export_material_provenance, export_run_snapshot,
    export_source_url,
)
from .sync_storage import SyncStorageError


KIND_PARTITIONS = {
    "conversation": "main", "material_version": "learning", "ordinary_answer": "main",
}


def _fail(category="invalid_payload"):
    # Do not echo remote values, unknown field names, or private content.
    raise SyncStorageError("sync_projection_" + category)


def _string(value):
    if type(value) is not str:
        _fail()


def _identifier(value):
    _string(value)
    if not value:
        _fail()


def _integer(value):
    if type(value) is not int or not 0 <= value <= MAX_SAFE_INTEGER:
        _fail()


def _nullable(check):
    def validate(value):
        if value is not None:
            check(value)
    return validate


def _enum(*values):
    def validate(value):
        if type(value) is not str or value not in values:
            _fail("unsupported")
    return validate


def _null(value):
    if value is not None:
        _fail("unsupported")


def _object(value, fields):
    if type(value) is not dict or set(value) != set(fields):
        _fail("payload_fields")
    for key, check in fields.items():
        check(value[key])


S, ID, I = _string, _identifier, _integer
NS, NID, NI = _nullable(S), _nullable(ID), _nullable(I)
_CONVERSATION = dict(
    owner_id=ID, id=ID, title=S, conversation_kind=_enum("linear"),
    status=_enum("active", "archived"), last_message_at=NS, created_at=S,
    updated_at=S, deleted_at=_null,
    title_source=_enum("placeholder", "fallback", "ai", "manual"),
    title_revision=I, title_generated_at=NS, context_scope=_enum("independent"),
)
_MATERIAL = dict(
    owner_id=ID, id=ID, material_id=ID, scope_kind=_enum("conversation"),
    scope_id=ID, version=I, title=NS, content=NS, url=NS,
    content_kind=_enum("text", "excerpt", "page"), created_at=S,
    provenance=lambda _: None, original=lambda _: None,
)
_ORIGINAL = dict(version_id=ID, filename=NS, media_type=NS, sha256=S, byte_length=I)
_ANSWER = dict(
    owner_id=ID, id=ID, conversation_id=ID, workflow=_enum("tutor_chat"),
    status=_enum("succeeded", "failed", "canceled"), provider_kind=NS, model=NS,
    config_version=NI, context_snapshot_id=NID, request_message_id=NID,
    response_message_id=ID, error_kind=NS, error_message=NS, started_at=NS,
    finished_at=NS, created_at=S, updated_at=S, snapshot_schema_version=I,
    provider_profile_id=NID, provider_model_id=NID,
    snapshot=lambda _: None, messages=lambda _: None, context=lambda _: None,
)
_MESSAGE = dict(
    id=ID, conversation_id=ID, role=_enum("user", "assistant"), content=S,
    sequence=I, status=_enum("complete", "failed", "canceled"), created_at=S,
    updated_at=S, reasoning_content=S, ai_run_id=NID,
)
_CONTEXT = dict(
    id=ID, conversation_id=ID, source_kind=_enum("none"), task_id=_null,
    goal_id=_null, summary=S, created_at=S, scope_kind=_enum("independent"),
    payload=lambda value: None if type(value) is dict and not value else _fail("unsupported"),
)


def _exported(value, export):
    try:
        # The export boundary deliberately omits credentials, active job IDs,
        # inheritance layers, etc. Reception requires an already filtered value.
        if encode(export(value)) != encode(value):
            _fail("unfiltered_snapshot")
    except (SyncSnapshotError, TypeError, ValueError, KeyError):
        _fail("invalid_snapshot")


def _validate_material(body):
    _object(body, _MATERIAL)
    if body["version"] < 1:
        _fail()
    _exported(body["provenance"], export_material_provenance)
    provenance = body["provenance"]
    if provenance.get("kind") == "web":
        _identifier(provenance.get("run_id"))
    if provenance.get("kind") == "ocr_text":
        _identifier(provenance.get("source_version_id"))
    try:
        export_source_url(body["url"])
    except SyncSnapshotError:
        _fail("invalid_snapshot")
    original = body["original"]
    if original is not None:
        _object(original, _ORIGINAL)
        if original["version_id"] != body["id"] or not re.fullmatch(r"[0-9a-f]{64}", original["sha256"]):
            _fail()
        filename = original["filename"]
        if filename is not None and ("/" in filename or "\\" in filename or "\x00" in filename):
            _fail("invalid_filename")


def _validate_answer(body):
    _object(body, _ANSWER)
    if body["snapshot_schema_version"] not in {0, 1}:
        _fail("unsupported")
    _exported(body["snapshot"], export_run_snapshot)
    snapshot = body["snapshot"]
    if snapshot.get("schema_version", body["snapshot_schema_version"]) != body["snapshot_schema_version"]:
        _fail("unsupported")
    if body["error_kind"] == "content_purged" or (snapshot.get("source_scope") or {}).get("purged"):
        _fail("content_purged")
    question_id = (snapshot.get("reply") or {}).get("question_id") or body["request_message_id"]
    if not question_id or body["request_message_id"] not in {None, question_id}:
        _fail("message_relationship")
    messages = body["messages"]
    if type(messages) is not list or len(messages) != 2:
        _fail("message_relationship")
    for message in messages:
        _object(message, _MESSAGE)
        if message["conversation_id"] != body["conversation_id"]:
            _fail("message_relationship")
    user, answer = messages
    expected_status = "complete" if body["status"] == "succeeded" else body["status"]
    if (user["id"] != question_id or user["role"] != "user" or user["status"] != "complete"
            or user["ai_run_id"] is not None or answer["id"] != body["response_message_id"]
            or answer["id"] == user["id"] or answer["role"] != "assistant"
            or answer["ai_run_id"] != body["id"] or answer["status"] != expected_status
            or user["sequence"] >= answer["sequence"]):
        _fail("message_relationship")
    context = body["context"]
    if context is None:
        if body["context_snapshot_id"] is not None:
            _fail("context_relationship")
    else:
        _object(context, _CONTEXT)
        if context["id"] != body["context_snapshot_id"] or context["conversation_id"] != body["conversation_id"]:
            _fail("context_relationship")


def validate_payload(revision: dict, body: dict) -> None:
    """Validate exact source shapes and the supported schema-1 put boundary."""
    try:
        normalized = normalize_revision(revision)
    except (ValueError, TypeError):
        _fail("invalid_revision")
    if normalized["kind"] not in KIND_PARTITIONS or normalized["schema_version"] != 1 or normalized["operation"] not in {"put","resolve"}:
        _fail("unsupported")
    kind = normalized["kind"]
    if kind == "conversation":
        _object(body, _CONVERSATION)
    elif kind == "material_version":
        _validate_material(body)
    else:
        _validate_answer(body)
    if body["id"] != normalized["object_id"]:
        _fail("object_identity")
    try:
        raw = encode(body)
    except (ValueError, TypeError):
        _fail()
    descriptor = normalized["payload"]
    if (descriptor["codec"] != "json" or descriptor["byte_length"] != len(raw)
            or descriptor["sha256"] != hashlib.sha256(raw).hexdigest()):
        _fail("payload_digest")


def required_blobs(revision: dict, body: dict) -> list[dict]:
    """Return exact original-file dependencies, excluding the JSON payload."""
    validate_payload(revision, body)
    original = body.get("original") if revision["kind"] == "material_version" else None
    return [] if original is None else [dict(sha256=original["sha256"], byte_length=original["byte_length"], codec="raw")]


def required_references(body: dict, kind: str) -> set[tuple[str, str, str]]:
    """Derive direct references so omitted wire refs cannot hide dependencies.

    The host first validates the payload, then resolves history_message_ids to
    runs using existing and same-group response-message IDs. Each resolved
    prior run also requires an ordinary_answer/content ref. Source material
    roots in source_scope.material_ids must be present in the host's computed
    transitive lineage; material_version adds its own material_root lineage.
    """
    if kind == "conversation":
        return set()
    if kind == "material_version":
        refs = {("conversation", body["scope_id"], "organization")}
        provenance = body["provenance"]
        if provenance.get("kind") == "web":
            refs.add(("ordinary_answer", provenance["run_id"], "content"))
        if provenance.get("source_version_id"):
            refs.add(("material_version", provenance["source_version_id"], "content"))
        return refs
    if kind != "ordinary_answer":
        _fail("unsupported")
    snapshot = body["snapshot"]
    scope = snapshot.get("source_scope") or {}
    versions = set(scope.get("version_ids", [])) | set(scope.get("image_version_ids", []))
    from .sync_snapshot_ext import history_dependencies
    dependencies=history_dependencies(snapshot)
    versions.update(dependencies['material_version_ids'])
    versions.update(snapshot.get("attachment_version_ids", []))
    versions.update(item["id"] for item in scope.get("materials", []) if item.get("id"))
    return {("conversation", value, "organization") for value in {body['conversation_id']}|dependencies['conversation_ids']} | {
        ("material_version", version, "content") for version in versions
    }


def history_message_ids(body: dict) -> set[str]:
    """History IDs requiring host-side message-to-run and owner validation."""
    snapshot = body["snapshot"]
    from .sync_snapshot_ext import history_dependencies
    result = set(snapshot.get("source_history_message_ids", []))|history_dependencies(snapshot)['message_ids']
    parent = (snapshot.get("reply") or {}).get("parent_answer_id")
    if parent:
        result.add(parent)
    return result


def _row(connection, sql, params):
    cursor = connection.execute(sql, params)
    row = cursor.fetchone()
    return None if row is None else dict(zip((item[0] for item in cursor.description), row))


def _existing(connection, table, object_id, key="id"):
    # table/key are module constants, never peer-supplied SQL identifiers.
    return _row(connection, f"SELECT * FROM {table} WHERE {key}=?", (object_id,))


def _same(existing, expected, keys):
    if any(existing[key] != expected[key] for key in keys):
        _fail("immutable_content")


def _owned(existing, owner, column="identity_id"):
    if existing is not None and existing[column] != owner:
        _fail("owner_mismatch")


def _conversation(connection, conversation_id, owner):
    existing = _existing(connection, "conversation", conversation_id)
    if existing is None:
        _fail("dependency_missing")
    _owned(existing, owner)
    if existing["deleted_at"] is not None:
        _fail("content_purged")
    if existing["context_scope"] != "independent":
        _fail("unsupported")
    return existing


def _insert(connection, table, values):
    columns = list(values)
    connection.execute(f"INSERT INTO {table} ({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})", tuple(values[key] for key in columns))


def _project_conversation(connection, body, owner):
    existing = _existing(connection, "conversation", body["id"])
    _owned(existing, owner)
    values = {key: value for key, value in body.items() if key != "owner_id"}
    values.update(identity_id=owner, title_generation_status="idle")
    if existing is None:
        _insert(connection, "conversation", values)
        return
    if existing["deleted_at"] is not None:
        _fail("content_purged")
    if existing["context_scope"] != "independent":
        _fail("unsupported")
    if existing["title_generation_status"] in {"queued", "running"}:
        _fail("local_activity")
    _same(existing, values, ("created_at", "conversation_kind"))
    columns = [key for key in values if key not in {"id", "identity_id", "created_at", "conversation_kind"}]
    connection.execute(f"UPDATE conversation SET {','.join(key+'=?' for key in columns)} WHERE id=?", (*[values[key] for key in columns], body["id"]))


def _original_bytes(original, read_blob):
    if original is None:
        return None
    raw = read_blob(original["sha256"])
    if type(raw) is not bytes or len(raw) != original["byte_length"] or hashlib.sha256(raw).hexdigest() != original["sha256"]:
        _fail("original_digest")
    return raw


def _project_material(connection, body, owner, read_blob):
    existing = _existing(connection, "learning_task_material", body["id"])
    _owned(existing, owner, "owner_id")
    if connection.execute("SELECT 1 FROM learning_task_material WHERE material_id=? AND owner_id<>? LIMIT 1", (body["material_id"], owner)).fetchone():
        _fail("owner_mismatch")
    values = {key: value for key, value in body.items() if key not in {"provenance", "original", "owner_id"}}
    values.update(owner_id=owner, provenance_json=encode(body["provenance"]).decode(), purged_at=None)
    original = body["original"]
    previous = _existing(connection, "learning_material_original", body["id"], "version_id")
    if existing is not None:
        if existing["purged_at"] is not None or previous is not None and previous["purged_at"] is not None:
            _fail("content_purged")
    raw = _original_bytes(original, read_blob)
    if existing is not None:
        _same(existing, values, ("material_id", "scope_kind", "scope_id", "title", "content", "url", "content_kind", "created_at"))
        if encode(parse(existing["provenance_json"].encode())) != encode(body["provenance"]):
            _fail("immutable_content")
        if (original is None) != (previous is None):
            _fail("immutable_content")
        if previous is not None:
            _same(previous, original, ("version_id", "filename", "media_type", "sha256"))
            if previous["content"] != raw:
                _fail("immutable_content")
        return
    if connection.execute("SELECT 1 FROM learning_task_material WHERE owner_id=? AND material_id=? AND version=?", (owner, body["material_id"], body["version"])).fetchone():
        values["version"] = connection.execute("SELECT MAX(version)+1 FROM learning_task_material WHERE owner_id=? AND material_id=?", (owner, body["material_id"])).fetchone()[0]
    _insert(connection, "learning_task_material", values)
    if original is not None:
        _insert(connection, "learning_material_original", {key: original[key] for key in ("version_id", "filename", "media_type", "sha256")} | dict(content=raw, purged_at=None))


def _project_answer(connection, body, owner):
    _conversation(connection, body["conversation_id"], owner)
    existing = _existing(connection, "ai_run", body["id"])
    _owned(existing, owner)
    if existing is not None:
        if existing["error_kind"] == "content_purged" or (parse(existing["config_snapshot_json"].encode()).get("source_scope") or {}).get("purged"):
            _fail("content_purged")
        _same(existing, body, ("conversation_id", "workflow", "status", "provider_kind", "model", "config_version", "context_snapshot_id", "request_message_id", "response_message_id", "error_kind", "error_message", "started_at", "finished_at", "created_at", "snapshot_schema_version"))
    # Preflight all immutable rows before inserting anything; host transaction
    # still owns rollback of projection and sync bookkeeping together.
    for message in body["messages"]:
        prior = _existing(connection, "message", message["id"])
        if prior is not None:
            _conversation(connection, prior["conversation_id"], owner)
            _same(prior, message, ("conversation_id", "role", "content", "status", "created_at", "updated_at", "reasoning_content", "ai_run_id"))
        for column in ("request_message_id", "response_message_id"):
            occupied = _row(connection, f"SELECT id,identity_id FROM ai_run WHERE {column}=?", (message["id"],))
            if occupied is not None:
                _owned(occupied, owner)
                # Retries reuse a user message whose original unique request
                # link belongs to the first run; they do not claim that link.
                if column == "response_message_id" and occupied["id"] != body["id"]:
                    _fail("message_relationship")
                if column == "request_message_id" and body["request_message_id"] == message["id"] and occupied["id"] != body["id"]:
                    _fail("message_relationship")
    context = body["context"]
    if context is not None:
        prior = _existing(connection, "context_snapshot", context["id"])
        if prior is not None:
            _conversation(connection, prior["conversation_id"], owner)
            _same(prior, context, ("conversation_id", "source_kind", "task_id", "goal_id", "summary", "created_at", "scope_kind"))
            if parse(prior["payload"].encode()) != context["payload"]:
                _fail("immutable_content")
        else:
            _insert(connection, "context_snapshot", context | dict(payload="{}"))
    values = {key: value for key, value in body.items() if key not in {"owner_id", "messages", "snapshot", "context"}}
    values.update(identity_id=owner, provider_profile_id=None, provider_model_id=None,
                  credential_version=None, config_snapshot_json=encode(body["snapshot"]).decode())
    if existing is None:
        # The run/message FKs are cyclic. First insert the terminal run with
        # null message links, then its messages, then the unique run links.
        _insert(connection, "ai_run", values | dict(request_message_id=None, response_message_id=None))
    next_sequence = connection.execute("SELECT COALESCE(MAX(sequence),-1)+1 FROM message WHERE conversation_id=?", (body["conversation_id"],)).fetchone()[0]
    for message in body["messages"]:
        if _existing(connection, "message", message["id"]) is None:
            _insert(connection, "message", message | dict(sequence=next_sequence, client_message_id=None))
            next_sequence += 1
    connection.execute("""UPDATE ai_run SET request_message_id=?,response_message_id=?,
        provider_profile_id=NULL,provider_model_id=NULL,credential_version=NULL,
        config_snapshot_json=?,updated_at=? WHERE id=?""", (body["request_message_id"], body["response_message_id"], values["config_snapshot_json"], body["updated_at"], body["id"]))


def project(connection, revision: dict, body: dict, local_owner: str,
            read_blob: Callable[[str], bytes]) -> None:
    """Apply one host-selected version using only the caller's SQL transaction."""
    validate_payload(revision, body)
    _identifier(local_owner)
    if not connection.in_transaction:
        _fail("transaction_required")
    if connection.execute("SELECT 1 FROM local_identity WHERE id=?", (local_owner,)).fetchone() is None:
        _fail("local_owner_missing")
    kind = revision["kind"]
    if kind == "conversation":
        _project_conversation(connection, body, local_owner)
    elif kind == "material_version":
        _project_material(connection, body, local_owner, read_blob)
    else:
        _project_answer(connection, body, local_owner)
