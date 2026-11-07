"""Portable conversation metadata and inert, terminal answer/title history.

The host resolves cross-store logical references, selects revisions, and owns
purge fences and baseline organization anchors. This module uses SQL only;
imported history never installs a Provider, resumes a run, or schedules a title.
"""
from __future__ import annotations

import copy
import hashlib
import sqlite3

from .sync_assessment import _array, _b, _enum, _i, _id, _nullable, _row, _rows, _s, _shape
from .sync_canonical import encode, normalize_revision, parse
from .sync_snapshot import SyncSnapshotError, export_run_snapshot
from .sync_snapshot_ext import export_extension, history_dependencies
from .sync_storage import SyncStorageError


KINDS = frozenset({"conversation_identity", "conversation", "ordinary_answer", "conversation_title_run"})
PARTITION = "main"
SCHEMA_VERSION = 2
NS, NI, NID = _nullable(_s), _nullable(_i), _nullable(_id)
SS = _array(_s)
_SCOPE = _enum("independent", "global", "plan", "task")
_TERMINAL = _enum("succeeded", "failed", "canceled")
_CONVERSATION_COLUMNS = {"id", "identity_id", "title", "conversation_kind", "status", "last_message_at", "created_at", "updated_at", "deleted_at", "title_source", "title_generation_status", "title_revision", "title_generated_at", "context_scope"}
_LINK_COLUMNS = {"id", "conversation_id", "link_role", "target_type", "target_id", "created_at"}
_MESSAGE_COLUMNS = {"id", "conversation_id", "role", "content", "sequence", "status", "client_message_id", "ai_run_id", "created_at", "updated_at", "reasoning_content"}
_CONTEXT_COLUMNS = {"id", "conversation_id", "source_kind", "task_id", "goal_id", "summary", "payload", "created_at", "scope_kind"}
_RUN_COLUMNS = {"id", "identity_id", "conversation_id", "workflow", "status", "provider_profile_id", "provider_kind", "model", "config_version", "context_snapshot_id", "request_message_id", "response_message_id", "error_kind", "error_message", "started_at", "finished_at", "created_at", "updated_at", "provider_model_id", "snapshot_schema_version", "config_snapshot_json", "credential_version"}
_TITLE_COLUMNS = {"id", "identity_id", "conversation_id", "trigger_ai_run_id", "status", "forced", "provider_profile_id", "provider_model_id", "provider_kind", "model", "snapshot_schema_version", "config_snapshot_json", "credential_version", "expected_title_revision", "input_message_ids_json", "generated_title", "error_kind", "error_message", "started_at", "finished_at", "created_at", "updated_at"}
_IDENTITY = {"owner_id": _id, "id": _id, "created_at": _s}


def _fail(code="invalid_payload"):
    raise SyncStorageError("sync_conversation_" + code)


def _json(value):
    return parse(_s(value).encode("utf-8"))


def _schema(c, table, columns):
    if {row[1] for row in c.execute(f"PRAGMA table_info({table})")} != columns:
        _fail("unclassified_columns")


def _mapping(c, owner, workspace_owner=None):
    row = c.execute("SELECT workspace_owner FROM sync_owner_map WHERE local_owner=?", (owner,)).fetchone()
    if row is None or workspace_owner is not None and row[0] != workspace_owner:
        _fail("owner_mismatch")
    return row[0]


def _owned_conversation(c, identifier, owner):
    row = _row(c, "SELECT * FROM conversation WHERE id=?", (identifier,))
    if row is None:
        _fail("dependency_missing")
    if row["identity_id"] != owner:
        _fail("owner_mismatch")
    # deleted_at is reversible metadata. Permanent erasure is a host fence.
    return row


_COUNT = _shape({"total": _i, "included": _i, "truncated": _b})
_TASK_COUNT = _shape({"total": _i, "included": _i, "truncated": _b, "overdue": _i})
_TASK = _shape({"id": _id, "title": _s, "task_type": _s, "status": _s,
    "start_date": NS, "due_date": NS, "planned_start": NS, "planned_end": NS,
    "estimate_minutes": NI, "actual_minutes": NI, "progress": NI, "overdue": _nullable(_b),
    "goal_id": NID, "goal_title": NS, "subject_title": NS, "topic_title": NS})
_PLAN_SUMMARY = _shape({"id": _id, "title": _s, "status": _s, "start_date": NS, "end_date": NS,
    "subject_count": _i, "topic_count": _i, "task_count": _i, "completed_task_count": _i,
    "progress": _i, "estimate_minutes": _i, "actual_minutes": _i})
_TOPIC = _shape({"id": _id, "title": _s, "task_count": _i, "completed_task_count": _i, "progress": _i})
_SUBJECT = _shape({"id": _id, "title": _s, "task_count": _i, "completed_task_count": _i,
    "progress": _i, "topics": _array(_TOPIC)})
_COACH_PLAN = _shape({"id": _id, "title": _s, "status": _s, "goal_id": NID, "goal_status": NS, "goal_version": NI})
_COACH_TASK = _shape({"id": _id, "title": _s, "status": _s, "version": _i, "plan_id": _id})
_ARRANGEMENT = _shape({"id": _id, "plan_id": _id, "action_id": _id, "delegation_id": _id, "title": _s,
    "status": _s, "future_due_at": NS, "future_timezone": NS, "action_version": _i,
    "goal_version": NI, "commitment_revision": _i, "estimate_min_minutes": _i, "estimate_max_minutes": _i,
    "running": _b, "begun": _b, "execution_started": _b})
_PATH = _shape({"plan_id": _id, "current_node_id": NID, "adopted_version_id": NID, "status": _s, "revision": _i})
_SESSION = _shape({"id": _id, "delegation_id": _id, "status": _s, "version": _i})


def _relative_href(value):
    value = _s(value)
    if not value.startswith(("?", "/")) or value.startswith("//") or "\\" in value or any(ord(v) < 32 for v in value):
        _fail("coach_target")
    return value


_TARGET = _shape({"kind": _enum("task", "commitment_review", "new_task"),
    "plan_id": NID, "action_id": NID, "delegation_id": NID, "object_id": NID, "href": _relative_href, "label": _s})
_NAVIGATION = _shape({"id": _id, "label": _s, "target": _TARGET,
    "binding": _shape({"action_version": _i, "contract_version": _i}, optional={"action_version", "contract_version"})})
_COACH_ACTION = _shape({"id": _id, "label": _s, "target": _TARGET, "source_revision": _s, "available": _b, "reason": NS})
_COACH_INPUT = _shape({"plans": _array(_COACH_PLAN), "tasks": _array(_COACH_TASK), "arrangements": _array(_ARRANGEMENT),
    "paths": _array(_PATH), "running_sessions": _array(_SESSION), "targets": _array(_NAVIGATION),
    "counts": _shape({"plans": _COUNT, "tasks": _COUNT, "arrangements": _COUNT, "running_sessions": _COUNT}),
    "unknowns": SS, "source_revision": _s, "actions": _array(_COACH_ACTION)})
_COACH = _shape({"role": _enum("coach"), "schema_version": (lambda value: 1 if type(value) is int and value == 1 else _fail("snapshot_schema")),
    "token": _s, "output": _enum("plain", "json"), "inputs": _COACH_INPUT, "source_revision": _s,
    "actions": _array(_COACH_ACTION), "unknowns": SS, "content_available": _b}, optional={"token"})


def _context_payload(value):
    if value == {} and type(value) is dict:
        return {}
    if type(value) is not dict:
        _fail("context_payload")
    scope = value.get("scope_kind")
    if "coach_inputs" in value:
        result = _shape({"scope_kind": _enum("global"), "summary": _s, "plans": _array(_COACH_PLAN),
            "tasks": _array(_COACH_TASK), "plan_counts": _COUNT, "task_counts": _TASK_COUNT, "coach_inputs": _COACH_INPUT})(value)
        if result["plans"] != result["coach_inputs"]["plans"] or result["tasks"] != result["coach_inputs"]["tasks"]:
            _fail("context_relationship")
        return result
    if scope == "task":
        return _shape({"scope_kind": _enum("task"), "task_id": _id, "task_title": _s, "task_type": _s,
            "status": _s, "start_date": NS, "due_date": NS, "estimate_minutes": NI, "progress": _i,
            "overdue": _b, "goal_id": _id, "goal_title": _s, "subject_title": _s, "topic_title": _s,
            "route": _s, "summary": _s, "counts": _COUNT})(value)
    if scope == "plan":
        return _shape({"scope_kind": _enum("plan"), "goal_id": _id, "goal_title": _s, "description": NS,
            "status": _s, "start_date": NS, "end_date": NS, "progress": _i, "subject_count": _i,
            "topic_count": _i, "task_count": _i, "completed_task_count": _i, "estimate_minutes": _i,
            "actual_minutes": _i, "subjects": _array(_SUBJECT), "tasks": _array(_TASK), "counts": _COUNT, "summary": _s})(value)
    if scope == "global":
        return _shape({"scope_kind": _enum("global"), "plans": _array(_PLAN_SUMMARY), "tasks": _array(_TASK),
            "plan_counts": _COUNT, "task_counts": _TASK_COUNT, "summary": _s})(value)
    _fail("context_payload")


def _coach(value):
    result = _COACH(value)
    if not result["content_available"]:
        _fail("purged_content")
    if result["source_revision"] != result["inputs"]["source_revision"]:
        _fail("context_relationship")
    result.pop("token", None)
    return result


def _history_turn(value, frozen):
    """Normalize current coach/legacy teaching formats before shared export.

    The shared wire parser still checks every vendor block, tool argument and
    result. Only explicitly validated assistant envelopes are converted to the
    public reply; runtime tokens and teaching-input prompts are omitted.
    """
    if not value or type(value) is not dict or "format" in value:
        return export_extension("model_turn", value)
    turn = copy.deepcopy(value)
    output = turn.get("teaching_output", "legacy" if turn.get("teaching_input") else "plain")
    coach = frozen.get("coach")
    teaching = frozen.get("teaching") or {}
    if not (coach and output == "json" or output == "legacy"):
        return export_extension("model_turn", turn)
    token = teaching.get("token")
    def public(text):
        if not text:
            return text
        _s(text)
        if coach and output == "json":
            envelope = _shape({"reply": _s, "coach": _shape({"actions": SS, "unknowns": SS}), "token": _s})(_json(text))
            return envelope["reply"]
        # Historical legacy runs retain their exact token in the native source
        # snapshot. Unrecognized trailers are rejected instead of exported.
        if not token:
            _fail("legacy_teaching_token")
        opening, closing = "<nautilus_teaching_" + token + ">", "</nautilus_teaching_" + token + ">"
        if opening not in text:
            if "<nautilus_teaching_" in text or "</nautilus_teaching_" in text:
                _fail("legacy_teaching_trailer")
            return text
        reply, trailer = text.split(opening, 1)
        if not trailer.rstrip().endswith(closing):
            _fail("legacy_teaching_trailer")
        from .sync_snapshot_ext import _teaching_metadata
        _teaching_metadata(_json(trailer.rstrip()[:-len(closing)].strip()))
        return reply
    kind = turn.get("provider_kind")
    if type(turn.get("messages")) is not list:
        _fail("snapshot")
    for message in turn["messages"]:
        if type(message) is not dict:
            _fail("snapshot")
        if kind == "openai_compatible" and message.get("role") == "assistant" and message.get("content") is not None:
            message["content"] = public(message["content"])
        elif kind == "openai_responses" and message.get("type") == "message":
            for block in message.get("content", []):
                if type(block) is dict and block.get("type") == "output_text":
                    block["text"] = public(block["text"])
        elif kind == "google" and message.get("role") == "model":
            blocks = message.get("parts", [])
            text_blocks = [b for b in blocks if type(b) is dict and "text" in b and not b.get("thought")]
            if text_blocks:
                text_blocks[0]["text"] = public("".join(b["text"] for b in text_blocks))
                for block in text_blocks[1:]:
                    block["text"] = ""
        elif kind == "anthropic" and message.get("role") == "assistant":
            blocks = [b for b in message.get("content", []) if type(b) is dict and b.get("type") == "text"]
            if blocks:
                blocks[0]["text"] = public("".join(b["text"] for b in blocks))
                for block in blocks[1:]:
                    block["text"] = ""
    turn["teaching_output"] = "plain"
    result = export_extension("model_turn", turn)
    # The format remains historical and cannot satisfy ToolSession's native
    # replay shape/base_url check, even when the source used legacy output.
    result["teaching_output"] = output
    return result


def export_snapshot(value):
    """Classify complete ordinary/title snapshots, including coach history."""
    if type(value) is not dict:
        _fail("snapshot")
    source = copy.deepcopy(value)
    coach = _coach(source.pop("coach")) if source.get("coach") is not None else None
    source.pop("coach", None)
    turn = source.pop("model_turn", None)
    # Catalog discovery is a saved public result. Its endpoint binding is local.
    discovery = None
    capabilities = (source.get("model") or {}).get("capabilities")
    if type(capabilities) is dict and capabilities.get("reasoning_discovery"):
        discovery = _shape({"binding": _shape({"protocol": _s, "model": _s, "endpoint": _s}, optional={"endpoint"}),
            "metadata": _shape({"format": _enum("google_thinking", "anthropic_capabilities", "deepseek_effort"),
                "thinking_supported": _b, "effort_levels": SS, "thinking_modes": SS, "default_effort": _s,
                "max_output_tokens": _i}, optional={"format", "thinking_supported", "effort_levels", "thinking_modes", "default_effort", "max_output_tokens"})})(capabilities.pop("reasoning_discovery"))
        discovery["binding"].pop("endpoint", None)
    try:
        result = export_run_snapshot(source)
        if turn is not None:
            result["model_turn"] = _history_turn(turn, value)
    except SyncSnapshotError:
        _fail("snapshot")
    if coach is not None:
        result["coach"] = coach
    if "provider" in result:
        result["provider"] = {key: item for key, item in result["provider"].items() if key == "kind"}
    if "model" in result:
        result["model"].pop("id", None)
        caps = result["model"].get("capabilities") or {}
        for section in (caps.get("teaching_output"),):
            if section and section.get("binding"):
                section["binding"] = {key: item for key, item in section["binding"].items() if key in {"protocol", "model"}}
        if discovery is not None:
            caps["reasoning_discovery"] = discovery
    result.pop("effective", None)
    output = (result.get("teaching") or {}).get("output")
    if output and output.get("binding"):
        output["binding"] = {key: item for key, item in output["binding"].items() if key in {"protocol", "model"}}
    def origins(item):
        # The shared teaching schema validates fields; this domain additionally
        # classifies their origin kind before mapping any logical reference.
        if type(item) is dict:
            if item.get("origin"):
                _enum("conversation", "discussion")(item["origin"]["kind"])
            for nested in item.values():
                if type(nested) in {dict, list}:
                    origins(nested)
        elif type(item) is list:
            for nested in item:
                origins(nested)
    origins(result.get("teaching"))
    for key in ("source_scope", "source_request"):
        knowledge = (result.get(key) or {}).get("knowledge_base")
        if knowledge:
            knowledge.pop("connection_id", None)
            knowledge.pop("connection_revision", None)
    if result.get("search_request"):
        result["search_request"].pop("service_id", None)
    return result


def _portable(value):
    if encode(export_snapshot(value)) != encode(value):
        _fail("unfiltered_snapshot")
    return value


def _legacy_body(kind, body):
    """Recognize the exact, restricted schema-1 contract, never missing keys."""
    from . import sync_projection as legacy
    fields = {"conversation": legacy._CONVERSATION, "ordinary_answer": legacy._ANSWER}.get(kind)
    if fields is None or type(body) is not dict or set(body) != set(fields):
        return False
    if kind == "conversation":
        legacy._object(body, fields)
    else:
        legacy._validate_answer(body)
    return True


_MESSAGE = {"id": _id, "conversation_id": _id, "role": _enum("user", "assistant"), "content": _s,
    "sequence": _i, "status": _enum("complete", "failed", "canceled"), "created_at": _s,
    "updated_at": _s, "reasoning_content": _s, "ai_run_id": NID}
_CONTEXT = _shape({"id": _id, "conversation_id": _id, "source_kind": _enum("none", "task_plan"),
    "task_id": NID, "goal_id": NID, "summary": _s, "created_at": _s, "scope_kind": _SCOPE, "payload": _context_payload})
_LINK = _shape({"id": _id, "conversation_id": _id, "link_role": _enum("primary", "reference"),
    "target_type": _enum("task", "topic", "subject", "goal"), "target_id": _id, "created_at": _s})
_CONVERSATION = {"owner_id": _id, "id": _id, "title": _s, "conversation_kind": _enum("linear"),
    "status": _enum("active", "archived"), "last_message_at": NS, "created_at": _s, "updated_at": _s,
    "deleted_at": NS, "title_source": _enum("placeholder", "fallback", "ai", "manual"), "title_revision": _i,
    "title_generated_at": NS, "context_scope": _SCOPE, "links": _array(_LINK), "title_proof": lambda value: value,
    "origins": _array(_shape({"run_id": _id, "origin": lambda value: export_extension("branch_origin", value)})),
    "merges": _array(_shape({"run_id": _id, "merge": lambda value: export_extension("branch_merge", value)}))}
_ANSWER = {"owner_id": _id, "id": _id, "conversation_id": _id, "workflow": _enum("tutor_chat"),
    "status": _TERMINAL, "provider_kind": NS, "model": NS, "context_snapshot_id": NID,
    "request_message_id": NID, "response_message_id": _id, "error_kind": NS, "error_message": NS,
    "started_at": NS, "finished_at": NS, "created_at": _s, "updated_at": _s, "snapshot_schema_version": _i,
    "snapshot": _portable, "messages": _array(_shape(_MESSAGE)), "context": _nullable(_CONTEXT)}
_TITLE = {"owner_id": _id, "id": _id, "conversation_id": _id, "trigger_ai_run_id": NID,
    "status": _enum("succeeded", "failed", "superseded"), "forced": _b, "provider_kind": _s, "model": _s,
    "snapshot_schema_version": _i, "snapshot": _portable, "expected_title_revision": _i,
    "input_message_ids": _array(_id), "generated_title": NS, "error_kind": NS, "error_message": NS,
    "started_at": NS, "finished_at": NS, "created_at": _s, "updated_at": _s}


def _title_proof(value):
    if type(value) is not dict:
        _fail("title_proof")
    kind = value.get("kind")
    if kind in {"manual", "placeholder"}:
        return _shape({"kind": _enum(kind)})(value)
    if kind == "question":
        return _shape({"kind": _enum(kind), "question_id": _id, "formatter": _enum("fallback", "compact")})(value)
    return _shape({"kind": _enum("ai", "merge"), "run_id": _id})(value)


def _unique(items, key="id"):
    values = [item[key] for item in items]
    if len(set(values)) != len(values):
        _fail("duplicate_identity")


def _validate(kind, body):
    fields = {"conversation_identity": _IDENTITY, "conversation": _CONVERSATION, "ordinary_answer": _ANSWER, "conversation_title_run": _TITLE}.get(kind)
    if fields is None:
        _fail("unsupported")
    _shape(fields)(body)
    if kind == "conversation_identity":
        return
    if kind == "conversation":
        _title_proof(body["title_proof"])
        proof_kind = body["title_proof"]["kind"]
        if proof_kind not in ({"question", "merge"} if body["title_source"] == "fallback" else {body["title_source"]}):
            _fail("title_proof")
        _unique(body["links"])
        _unique(body["origins"], "run_id")
        _unique(body["merges"], "run_id")
        primary = [link for link in body["links"] if link["link_role"] == "primary"]
        if len(primary) > 1 or any(link["conversation_id"] != body["id"] for link in body["links"]):
            _fail("link_relationship")
        if body["context_scope"] in {"task", "plan"} and (not primary or primary[0]["target_type"] != ("task" if body["context_scope"] == "task" else "goal")):
            _fail("link_relationship")
        for origin in body["origins"]:
            if "conversation_id" not in origin["origin"] or encode(export_extension("branch_origin", origin["origin"])) != encode(origin["origin"]):
                _fail("history_relationship")
        for merge in body["merges"]:
            if encode(export_extension("branch_merge", merge["merge"])) != encode(merge["merge"]):
                _fail("unfiltered_snapshot")
        return
    if body["error_kind"] == "content_purged" or (body["snapshot"].get("source_scope") or {}).get("purged"):
        _fail("purged_content")
    if body["snapshot_schema_version"] not in ({0, 1} if kind == "ordinary_answer" else {1}) or body["snapshot"].get("schema_version", 1) != 1:
        _fail("snapshot_schema")
    if kind == "conversation_title_run":
        if not body["forced"] and not body["trigger_ai_run_id"] or not body["input_message_ids"] or len(set(body["input_message_ids"])) != len(body["input_message_ids"]):
            _fail("title_inputs")
        if body["status"] == "succeeded" and (not body["generated_title"] or body["finished_at"] is None):
            _fail("title_result")
        return
    reply = body["snapshot"].get("reply") or {}
    if any(key in reply for key in {"parent_turn_id", "history_turn_ids"}):
        _fail("history_relationship")
    question_id = reply.get("question_id") or body["request_message_id"]
    if not question_id or body["request_message_id"] not in {None, question_id} or len(body["messages"]) != 2:
        _fail("message_relationship")
    question, answer = body["messages"]
    if (question["id"] != question_id or question["role"] != "user" or question["ai_run_id"] is not None
            or question["status"] != "complete" or answer["id"] != body["response_message_id"]
            or answer["role"] != "assistant" or answer["ai_run_id"] != body["id"] or question["id"] == answer["id"]
            or question["sequence"] >= answer["sequence"] or answer["status"] != ("complete" if body["status"] == "succeeded" else body["status"])
            or any(item["conversation_id"] != body["conversation_id"] for item in body["messages"])):
        _fail("message_relationship")
    context = body["context"]
    if context is None:
        if body["context_snapshot_id"] is not None:
            _fail("context_relationship")
    elif context["id"] != body["context_snapshot_id"] or context["conversation_id"] != body["conversation_id"]:
        _fail("context_relationship")
    elif context["source_kind"] == "none":
        if context["payload"] or context["task_id"] is not None or context["goal_id"] is not None:
            _fail("context_relationship")
    elif not context["payload"] or context["scope_kind"] != context["payload"]["scope_kind"] or any(context[key] != context["payload"].get(key) for key in ("task_id", "goal_id")):
        _fail("context_relationship")
    coach = body["snapshot"].get("coach")
    if coach and (context is None or context["payload"].get("coach_inputs") != coach["inputs"]):
        _fail("context_relationship")


def validate_payload(revision, body):
    if body.get('native_history') is True:
        from .sync_native_redaction import validate_payload as validate_view
        return validate_view(revision, body)
    try:
        revision = normalize_revision(revision)
        if revision["schema_version"] == 5:
            if revision["kind"] not in KINDS:
                _fail("unsupported")
            from .sync_baseline_conversation import validate_payload as validate_native
            validate_native(revision, body)
            return
        if revision["schema_version"] == 3:
            from .sync_conversation_redaction import validate_payload as validate_safe
            validate_safe(revision, body)
            return
        if revision["schema_version"] == 1:
            if revision["kind"] not in {"conversation", "ordinary_answer"}:
                _fail("unsupported")
            from .sync_projection import validate_payload as legacy_validate
            legacy_validate(revision, body)
            return
        if revision["schema_version"] != SCHEMA_VERSION or revision["operation"] not in {"put", "resolve"}:
            _fail("unsupported")
        _validate(revision["kind"], body)
        if body["id"] != revision["object_id"]:
            _fail("object_identity")
        raw = encode(body)
        if revision["payload"] != {"sha256": hashlib.sha256(raw).hexdigest(), "byte_length": len(raw), "codec": "json"}:
            _fail("payload_digest")
    except SyncStorageError:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        _fail()


def required_blobs(revision, body):
    if body.get('native_history') is True:
        from .sync_native_redaction import required_blobs as view_blobs
        return view_blobs(revision, body)
    validate_payload(revision, body)
    if revision["schema_version"] == 5:
        from .sync_baseline_conversation import required_blobs as native_blobs
        return native_blobs(revision, body)
    return []


def payload_schema(body):
    if type(body) is dict and body.get("conversation_schema") == 5:
        from .sync_baseline_conversation import validate_body
        validate_body(body)
        if body["source_kind"] not in KINDS:
            _fail("unsupported")
        return 5
    if type(body) is dict and body.get("conversation_schema") == 3:
        from .sync_conversation_redaction import validate_body
        validate_body(body)
        if body["source_kind"] not in KINDS:
            _fail("unsupported")
        return 3
    if _legacy_body("conversation", body) or _legacy_body("ordinary_answer", body):
        return 1
    return SCHEMA_VERSION


def represented_objects(kind, body):
    if body.get('native_history') is True:
        from .sync_native_redaction import represented_objects as view_objects
        return view_objects(body)
    if type(body) is dict and body.get("conversation_schema") == 5:
        if kind not in KINDS or body.get("source_kind") != kind:
            _fail("object_identity")
        from .sync_baseline_conversation import represented_objects as native_objects
        return sorted(native_objects(body))
    if type(body) is dict and body.get("conversation_schema") == 3:
        from .sync_conversation_redaction import represented_objects as safe_objects
        if body.get("source_kind") != kind:
            _fail("object_identity")
        return sorted(safe_objects(body))
    if _legacy_body(kind, body):
        result = {(kind, body["id"])}
        if kind == "ordinary_answer":
            result.update(("message", item["id"]) for item in body["messages"])
            if body["context"]:
                result.add(("context_snapshot", body["context"]["id"]))
        return sorted(result)
    _validate(kind, body)
    result = {(kind, body["id"])}
    if kind == "conversation_identity":
        result.add(("conversation", body["id"]))
    elif kind == "conversation":
        result.update(("conversation_link", item["id"]) for item in body["links"])
    elif kind == "ordinary_answer":
        result.update(("message", item["id"]) for item in body["messages"])
        if body["context"]:
            result.add(("context_snapshot", body["context"]["id"]))
    return sorted(result)


def _coach_dependencies(inputs):
    result = set()
    def add(kind, identifier):
        if identifier:
            result.add((kind, identifier, "content"))
    for item in inputs["plans"]:
        add("learning_plan", item["id"])
        add("learning_goal", item["goal_id"])
    for item in inputs["tasks"]:
        add("learning_action", item["id"])
        add("learning_plan", item["plan_id"])
    for item in inputs["arrangements"]:
        for key, kind in (("id", "learning_commitment_item"), ("plan_id", "learning_plan"), ("action_id", "learning_action"), ("delegation_id", "learning_delegation")):
            add(kind, item[key])
    for item in inputs["paths"]:
        add("learning_plan", item["plan_id"])
        add("learning_path_version", item["adopted_version_id"])
    for item in inputs["running_sessions"]:
        add("learning_session", item["id"])
        add("learning_delegation", item["delegation_id"])
    for item in [*inputs["targets"], *inputs["actions"]]:
        target = item["target"]
        for key, kind in (("plan_id", "learning_plan"), ("action_id", "learning_action"), ("delegation_id", "learning_delegation")):
            add(kind, target[key])
        if target["object_id"]:
            # Current coach navigation never sets object_id. Other coach
            # features use a different source schema and need their own codec.
            _fail("coach_target")
    return result


def _context_dependencies(context):
    result = set()
    if not context:
        return result
    payload = context["payload"]
    if payload.get("coach_inputs"):
        return _coach_dependencies(payload["coach_inputs"])
    def add(kind, identifier):
        if identifier:
            result.add((kind, identifier, "content"))
    add("legacy_task", context["task_id"])
    add("legacy_goal", context["goal_id"])
    for plan in payload.get("plans", []):
        add("legacy_goal", plan["id"])
    for task in payload.get("tasks", []):
        add("legacy_task", task["id"])
        add("legacy_goal", task["goal_id"])
    for subject in payload.get("subjects", []):
        add("legacy_subject", subject["id"])
        for topic in subject["topics"]:
            add("legacy_topic", topic["id"])
    return result


def _snapshot_dependencies(snapshot):
    # Reuse the typed teaching-span walk, with an explicit ordinary origin.
    from .sync_assessment import _snapshot_dependencies as teaching_dependencies
    rest = {key: item for key, item in snapshot.items() if key not in {"branch_origin", "branch_merge", "python_runs", "reply", "coach",
                                                                       "interactive_attempt", "artifact_revision"}}
    result = teaching_dependencies({key: value for key, value in rest.items() if key != "teaching"})
    teaching = snapshot.get("teaching")
    scopes = set()
    def origin_scopes(value):
        if type(value) is dict:
            origin = value.get("origin")
            if origin and origin["kind"] == "conversation":
                scopes.add(origin["scope_id"])
            for nested in value.values():
                if type(nested) in {dict, list}:
                    origin_scopes(nested)
        elif type(value) is list:
            for nested in value:
                origin_scopes(nested)
    origin_scopes(teaching)
    for logical, identifier, role in teaching_dependencies({"teaching": teaching}):
        # Only explicit teaching.origin.scope_id denotes this organization
        # anchor. Every disclosed message/span remains a content reference;
        # conversation content references from other sections stay unchanged.
        result.add((logical, identifier, "organization" if logical == "conversation" and identifier in scopes else role))
    history = history_dependencies(snapshot)
    result.update(("material_version", identifier, "content") for identifier in history["material_version_ids"])
    result.update(("conversation", identifier, "organization") for identifier in history["conversation_ids"])
    result.update(("message", identifier, "content") for identifier in history["message_ids"])
    reply = snapshot.get("reply") or {}
    for key in ("question_id", "question_version_id", "parent_answer_id", "retry_of", "requested_parent", "edit_of"):
        if reply.get(key):
            result.add(("message", reply[key], "content"))
    if snapshot.get("interactive_attempt"):
        result.add(("message", snapshot["interactive_attempt"]["answer_id"], "content"))
    for point in snapshot.get("learning_position", []):
        result.update(("message", identifier, "content") for identifier in point.get("basis_message_ids", []))
    if snapshot.get("coach"):
        result.update(_coach_dependencies(snapshot["coach"]["inputs"]))
    return result


def dependencies(kind, body):
    if body.get('native_history') is True:
        from .sync_native_redaction import dependencies as view_dependencies
        return view_dependencies(body)
    if type(body) is dict and body.get("conversation_schema") == 5:
        if kind not in KINDS or body.get("source_kind") != kind:
            _fail("object_identity")
        from .sync_baseline_conversation import dependencies as native_dependencies
        return native_dependencies(body)
    if type(body) is dict and body.get("conversation_schema") == 3:
        from .sync_conversation_redaction import dependencies as safe_dependencies
        if body.get("source_kind") != kind:
            _fail("object_identity")
        return safe_dependencies(body)
    if _legacy_body(kind, body):
        from .sync_projection import history_message_ids, required_references
        refs = required_references(body, kind)
        if kind == "ordinary_answer":
            refs.update(("message", identifier, "content") for identifier in history_message_ids(body))
        represented = set(represented_objects(kind, body))
        return sorted(ref for ref in refs if ref[:2] not in represented)
    _validate(kind, body)
    refs = set()
    if kind == "conversation_identity":
        return []
    if kind == "conversation":
        refs.add(("conversation_identity", body["id"], "organization"))
        for link in body["links"]:
            refs.add(("legacy_" + link["target_type"], link["target_id"], "organization"))
        proof = body["title_proof"]
        if proof["kind"] == "question":
            refs.add(("message", proof["question_id"], "content"))
        elif proof["kind"] in {"ai", "merge"}:
            refs.add(("conversation_title_run" if proof["kind"] == "ai" else "ordinary_answer", proof["run_id"], "content"))
        for item in body["origins"]:
            origin = item["origin"]
            refs.add(("ordinary_answer", item["run_id"], "content"))
            refs.add(("conversation", origin["conversation_id"], "organization"))
            refs.update(("message", origin[key], "content") for key in ("message_id", "source_message_id"))
        for item in body["merges"]:
            refs.add(("ordinary_answer", item["run_id"], "content"))
            for parent in item["merge"]["parents"]:
                refs.add(("conversation", parent["id"], "organization"))
                refs.add(("message", parent["source_id"], "content"))
            refs.update(("message", ref["id"], "content") for ref in item["merge"].get("references", []))
    else:
        refs.add(("conversation", body["conversation_id"], "organization"))
        refs.update(_snapshot_dependencies(body["snapshot"]))
        if kind == "ordinary_answer":
            refs.update(_context_dependencies(body["context"]))
        else:
            refs.update(("message", identifier, "content") for identifier in body["input_message_ids"])
            if body["trigger_ai_run_id"]:
                refs.add(("ordinary_answer", body["trigger_ai_run_id"], "content"))
    represented = set(represented_objects(kind, body))
    return sorted(ref for ref in refs if ref[:2] not in represented)


def _main_dependencies(c, kind, body, owner):
    for logical, identifier, _role in dependencies(kind, body):
        if logical in {"conversation", "conversation_identity"}:
            _owned_conversation(c, identifier, owner)
        elif logical == "message":
            row = _row(c, "SELECT conversation_id FROM message WHERE id=?", (identifier,))
            if row is None:
                _fail("dependency_missing")
            _owned_conversation(c, row["conversation_id"], owner)
        elif logical in {"ordinary_answer", "conversation_title_run"}:
            table = "ai_run" if logical == "ordinary_answer" else "conversation_title_run"
            row = _row(c, f"SELECT identity_id FROM {table} WHERE id=?", (identifier,))
            if row is None:
                _fail("dependency_missing")
            if row["identity_id"] != owner:
                _fail("owner_mismatch")
        elif logical in {"legacy_goal", "legacy_task", "legacy_subject", "legacy_topic"}:
            sql = {"legacy_goal": "SELECT identity_id FROM learning_goal WHERE id=?",
                "legacy_subject": "SELECT g.identity_id FROM subject s JOIN learning_goal g ON g.id=s.goal_id WHERE s.id=?",
                "legacy_topic": "SELECT g.identity_id FROM topic t JOIN subject s ON s.id=t.subject_id JOIN learning_goal g ON g.id=s.goal_id WHERE t.id=?",
                "legacy_task": "SELECT g.identity_id FROM task t JOIN topic p ON p.id=t.topic_id JOIN subject s ON s.id=p.subject_id JOIN learning_goal g ON g.id=s.goal_id WHERE t.id=?"}[logical]
            row = c.execute(sql, (identifier,)).fetchone()
            if row is None:
                _fail("dependency_missing")
            if row[0] != owner:
                _fail("owner_mismatch")
        # Learning partition references require the host's cross-store check.


def _proof(c, row, runs):
    source = row["title_source"]
    # delete_conversation increments the title fence without changing its
    # source/title. That actual tombstone mutation is independent of generation.
    title_revision = row["title_revision"] - int(row["deleted_at"] is not None)
    if source in {"manual", "placeholder"}:
        return {"kind": source}
    if source == "ai":
        candidates = _rows(c, "SELECT id,identity_id FROM conversation_title_run WHERE conversation_id=? AND status='succeeded' AND expected_title_revision=? AND generated_title=? AND finished_at IS ? ORDER BY id", (row["id"], title_revision - 1, row["title"], row["title_generated_at"]))
        if len(candidates) != 1 or candidates[0]["identity_id"] != row["identity_id"]:
            _fail("title_source_missing")
        return {"kind": "ai", "run_id": candidates[0]["id"]}
    from .conversations import _clip, _fallback_title
    # Constructors store their origin/merge on the inherited seed runs. The
    # resulting title is proved by that constructor or the first eligible turn.
    branched = any(run["snapshot"].get("branch_origin") for run in runs)
    merges = [run for run in runs if run["snapshot"].get("branch_merge")]
    if not branched and merges and title_revision == 1:
        return {"kind": "merge", "run_id": merges[0]["id"]}
    eligible = runs
    formatter = "fallback"
    if branched:
        formatter = "compact"
        if title_revision == 0:
            eligible = [run for run in runs if (run["snapshot"].get("branch_origin") or {}).get("source_message_id") == (run["snapshot"].get("branch_origin") or {}).get("message_id") and run["snapshot"].get("branch_origin")]
        else:
            eligible = [run for run in runs if run["status"] == "succeeded" and run["request_message_id"] and not run["snapshot"].get("branch_origin") and not run["snapshot"].get("help_request")]
    if not eligible:
        _fail("title_source_missing")
    def ordinal(run):
        qid = (run["snapshot"].get("reply") or {}).get("question_id") or run["request_message_id"]
        item = c.execute("SELECT sequence FROM message WHERE id=? AND conversation_id=?", (qid, row["id"])).fetchone()
        if item is None:
            _fail("title_source_missing")
        return item[0], run["id"]
    run = min(eligible, key=ordinal)
    qid = (run["snapshot"].get("reply") or {}).get("question_id") or run["request_message_id"]
    question = _row(c, "SELECT conversation_id,role,content FROM message WHERE id=?", (qid,))
    if question is None or question["conversation_id"] != row["id"] or question["role"] != "user" or ( _clip(question["content"]) if formatter == "compact" else _fallback_title(question["content"]) ) != row["title"]:
        _fail("title_source_missing")
    return {"kind": "question", "question_id": qid, "formatter": formatter}


def _restore_sequences(c, body, read_archive):
    selected = c.execute("SELECT revision_id FROM sync_selected WHERE kind='ordinary_answer' AND object_id=?", (body["id"],)).fetchone()
    if selected is None:
        return
    # Source-local selected versions can also be read. A missing callback is an
    # explicit error: local display ordinals are not a new wire history fact.
    if read_archive is None:
        _fail("archive_required")
    previous = read_archive(selected[0])
    if not _legacy_body("ordinary_answer", previous):
        _validate("ordinary_answer", previous)
    if previous["id"] != body["id"] or previous["owner_id"] != body["owner_id"]:
        _fail("archive_mismatch")
    for current, saved in zip(body["messages"], previous["messages"]):
        if any(current[key] != saved[key] for key in _MESSAGE if key != "sequence"):
            _fail("archive_mismatch")
        current["sequence"] = saved["sequence"]


def snapshot(c, kind, object_id, workspace_owner, read_archive=None):
    """Capture identity with the same API, without reading titles or content.

    The host must publish a newly introduced identity together with the same
    ID's complete conversation in one atomic group, never expose its SQL stub.
    Organization references may use this anchor; content references may not.
    """
    if kind not in KINDS:
        _fail("unsupported")
    _schema(c, "conversation", _CONVERSATION_COLUMNS)
    if kind == "conversation_identity":
        row = _row(c, "SELECT id,identity_id,created_at FROM conversation WHERE id=?", (object_id,))
        if row is None:
            return None
        _mapping(c, row["identity_id"], workspace_owner)
        body = {"owner_id": workspace_owner, "id": row["id"], "created_at": row["created_at"]}
        _validate(kind, body)
        encode(body)
        return body
    _schema(c, "ai_run", _RUN_COLUMNS)
    _schema(c, "message", _MESSAGE_COLUMNS)
    _schema(c, "context_snapshot", _CONTEXT_COLUMNS)
    _schema(c, "conversation_link", _LINK_COLUMNS)
    _schema(c, "conversation_title_run", _TITLE_COLUMNS)
    table = {"conversation": "conversation", "ordinary_answer": "ai_run", "conversation_title_run": "conversation_title_run"}[kind]
    row = _row(c, f"SELECT * FROM {table} WHERE id=?", (object_id,))
    if row is None:
        return None
    owner = row["identity_id"]
    _mapping(c, owner, workspace_owner)
    if kind == "conversation":
        runs = _rows(c, "SELECT id,identity_id,status,request_message_id,config_snapshot_json FROM ai_run WHERE conversation_id=? ORDER BY created_at,id", (object_id,))
        for run in runs:
            if run["identity_id"] != owner:
                _fail("owner_mismatch")
            run["snapshot"] = export_snapshot(_json(run.pop("config_snapshot_json")))
        body = {key: row[key] for key in _CONVERSATION if key not in {"owner_id", "links", "title_proof", "origins", "merges"}}
        body.update(owner_id=workspace_owner, links=_rows(c, "SELECT id,conversation_id,link_role,target_type,target_id,created_at FROM conversation_link WHERE conversation_id=? ORDER BY id", (object_id,)),
            title_proof=_proof(c, row, runs), origins=[{"run_id": run["id"], "origin": run["snapshot"]["branch_origin"]} for run in runs if run["snapshot"].get("branch_origin")],
            merges=[{"run_id": run["id"], "merge": run["snapshot"]["branch_merge"]} for run in runs if run["snapshot"].get("branch_merge")])
    else:
        _owned_conversation(c, row["conversation_id"], owner)
        raw = _json(row["config_snapshot_json"])
        portable = export_snapshot(raw)  # Malformed/unknown active data also fails.
        if row["error_kind"] == "content_purged" or (portable.get("source_scope") or {}).get("purged"):
            _fail("purged_content")
        if row["status"] in {"queued", "running"} or any(run["status"] in {"queued", "running"} for run in raw.get("python_runs", [])):
            return None
        fields = _ANSWER if kind == "ordinary_answer" else _TITLE
        body = {key: row[key] for key in fields if key not in {"owner_id", "snapshot", "messages", "context", "input_message_ids"}}
        body.update(owner_id=workspace_owner, snapshot=portable)
        if kind == "ordinary_answer":
            qid = (portable.get("reply") or {}).get("question_id") or row["request_message_id"]
            body["messages"] = []
            for identifier in (qid, row["response_message_id"]):
                message = _row(c, "SELECT id,conversation_id,role,content,sequence,status,created_at,updated_at,reasoning_content,ai_run_id FROM message WHERE id=?", (identifier,))
                if message is None:
                    _fail("message_missing")
                _owned_conversation(c, message["conversation_id"], owner)
                body["messages"].append(message)
            context = _row(c, "SELECT id,conversation_id,source_kind,task_id,goal_id,summary,payload,created_at,scope_kind FROM context_snapshot WHERE id=?", (row["context_snapshot_id"],)) if row["context_snapshot_id"] else None
            if context:
                context["payload"] = _json(context["payload"])
            body["context"] = context
            _restore_sequences(c, body, read_archive)
        else:
            body["forced"] = bool(row["forced"])
            body["input_message_ids"] = _json(row["input_message_ids_json"])
    _validate(kind, body)
    _main_dependencies(c, kind, body, owner)
    encode(body)
    return body


def _same(previous, values, keys):
    if any(previous[key] != values[key] for key in keys):
        _fail("immutable_content")


def _metadata_sources(c, body, owner):
    proof = body["title_proof"]
    if proof["kind"] == "question":
        from .conversations import _clip, _fallback_title
        message = _row(c, "SELECT conversation_id,role,content FROM message WHERE id=?", (proof["question_id"],))
        if message is None or message["conversation_id"] != body["id"] or message["role"] != "user":
            _fail("title_proof")
        title = _clip(message["content"]) if proof["formatter"] == "compact" else _fallback_title(message["content"])
        if title != body["title"]:
            _fail("title_proof")
    elif proof["kind"] == "ai":
        run = _row(c, "SELECT * FROM conversation_title_run WHERE id=?", (proof["run_id"],))
        title_revision = body["title_revision"] - int(body["deleted_at"] is not None)
        if (run is None or run["identity_id"] != owner or run["conversation_id"] != body["id"]
                or run["status"] != "succeeded" or run["expected_title_revision"] + 1 != title_revision
                or run["generated_title"] != body["title"] or run["finished_at"] != body["title_generated_at"]):
            _fail("title_proof")
    elif proof["kind"] == "merge" and proof["run_id"] not in {item["run_id"] for item in body["merges"]}:
        _fail("title_proof")
    for section, key in (("origins", "branch_origin"), ("merges", "branch_merge")):
        for item in body[section]:
            row = _row(c, "SELECT identity_id,conversation_id,config_snapshot_json FROM ai_run WHERE id=?", (item["run_id"],))
            value = item["origin" if section == "origins" else "merge"]
            if (row is None or row["identity_id"] != owner or row["conversation_id"] != body["id"]
                    or export_snapshot(_json(row["config_snapshot_json"])).get(key) != value):
                _fail("history_relationship")


_ANNOTATIONS = {"help_display", "teaching_attempt_corrections", "learning_observation_corrections",
    "learning_position", "next_suggestion", "python_runs"}


def _frozen_snapshot(previous, incoming):
    if any(run["status"] in {"queued", "running"} for run in previous.get("python_runs", [])) or (previous.get("next_suggestion") or {}).get("status") == "pending":
        _fail("local_activity")
    portable = export_snapshot(previous)
    if {key: value for key, value in portable.items() if key not in _ANNOTATIONS} != {key: value for key, value in incoming.items() if key not in _ANNOTATIONS}:
        _fail("immutable_content")
    # Completed Python results are immutable facts; the same stable execution
    # ID cannot acquire a different program or result in another revision.
    old_runs = {run["id"]: run for run in portable.get("python_runs", [])}
    for run in incoming.get("python_runs", []):
        if run["id"] in old_runs and old_runs[run["id"]] != run:
            _fail("immutable_content")


def _insert(c, table, values):
    columns = list(values)
    c.execute(f"INSERT INTO {table} ({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})", tuple(values[key] for key in columns))


def _project_identity(c, body, owner):
    existing = _row(c, "SELECT identity_id,created_at FROM conversation WHERE id=?", (body["id"],))
    if existing is not None:
        if existing["identity_id"] != owner:
            _fail("owner_mismatch")
        _same(existing, body, ("created_at",))
        return
    # This inert, minimal legal SQL row is private to the host's atomic group.
    # Its empty title/default context are storage placeholders, never a remote
    # title proposal, reading position, Provider selection or execution grant.
    _insert(c, "conversation", {"id": body["id"], "identity_id": owner, "title": "",
        "created_at": body["created_at"], "updated_at": body["created_at"], "title_generation_status": "idle"})


def _project_conversation(c, body, owner):
    _metadata_sources(c, body, owner)
    existing = _row(c, "SELECT * FROM conversation WHERE id=?", (body["id"],))
    if existing:
        if existing["identity_id"] != owner:
            _fail("owner_mismatch")
        _same(existing, body, ("created_at", "conversation_kind"))
        # Preserve all execution state, including an independently active local
        # answer/title. Metadata that would change its context stays staged.
        if (existing["title_generation_status"] in {"queued", "running"}
                or c.execute("SELECT 1 FROM conversation_title_run WHERE conversation_id=? AND status IN ('queued','running')", (body["id"],)).fetchone()
                or c.execute("SELECT 1 FROM ai_run WHERE conversation_id=? AND status IN ('queued','running')", (body["id"],)).fetchone()):
            _fail("local_activity")
    for link in body["links"]:
        previous = _row(c, "SELECT * FROM conversation_link WHERE id=?", (link["id"],))
        if previous:
            _owned_conversation(c, previous["conversation_id"], owner)
            _same(previous, link, _LINK_COLUMNS)
    values = {key: body[key] for key in _CONVERSATION_COLUMNS if key not in {"identity_id", "title_generation_status"}}
    values["identity_id"] = owner
    if existing is None:
        _insert(c, "conversation", values | {"title_generation_status": "idle"})
    else:
        keys = [key for key in values if key not in {"id", "identity_id", "created_at", "conversation_kind"}]
        c.execute(f"UPDATE conversation SET {','.join(key+'=?' for key in keys)} WHERE id=?", (*[values[key] for key in keys], body["id"]))
    incoming = {link["id"] for link in body["links"]}
    for row in c.execute("SELECT id FROM conversation_link WHERE conversation_id=?", (body["id"],)).fetchall():
        if row[0] not in incoming:
            c.execute("DELETE FROM conversation_link WHERE id=?", (row[0],))
    for link in body["links"]:
        if c.execute("SELECT 1 FROM conversation_link WHERE id=?", (link["id"],)).fetchone() is None:
            _insert(c, "conversation_link", link)


def _project_answer(c, body, owner):
    _owned_conversation(c, body["conversation_id"], owner)
    previous = _row(c, "SELECT * FROM ai_run WHERE id=?", (body["id"],))
    if previous:
        if previous["identity_id"] != owner:
            _fail("owner_mismatch")
        if previous["error_kind"] == "content_purged" or (_json(previous["config_snapshot_json"]).get("source_scope") or {}).get("purged"):
            _fail("purged_content")
        _same(previous, body, set(_ANSWER) - {"owner_id", "messages", "context", "snapshot", "updated_at"})
        _frozen_snapshot(_json(previous["config_snapshot_json"]), body["snapshot"])
    for message in body["messages"]:
        existing = _row(c, "SELECT * FROM message WHERE id=?", (message["id"],))
        if existing:
            _owned_conversation(c, existing["conversation_id"], owner)
            _same(existing, message, set(_MESSAGE) - {"sequence"})
        for column in ("request_message_id", "response_message_id"):
            occupied = _row(c, f"SELECT id,identity_id FROM ai_run WHERE {column}=?", (message["id"],))
            if occupied:
                if occupied["identity_id"] != owner:
                    _fail("owner_mismatch")
                if occupied["id"] != body["id"] and (column == "response_message_id" or body["request_message_id"] == message["id"]):
                    _fail("message_relationship")
    context = body["context"]
    if context:
        existing = _row(c, "SELECT * FROM context_snapshot WHERE id=?", (context["id"],))
        if existing:
            _owned_conversation(c, existing["conversation_id"], owner)
            _same(existing, context, set(context) - {"payload"})
            if encode(_json(existing["payload"])) != encode(context["payload"]):
                _fail("immutable_content")
        else:
            _insert(c, "context_snapshot", context | {"payload": encode(context["payload"]).decode()})
    values = {key: item for key, item in body.items() if key not in {"owner_id", "messages", "context", "snapshot"}}
    values.update(identity_id=owner, provider_profile_id=None, provider_model_id=None, credential_version=None,
        config_version=None, config_snapshot_json=encode(body["snapshot"]).decode())
    if previous is None:
        _insert(c, "ai_run", values | {"request_message_id": None, "response_message_id": None})
    sequence = c.execute("SELECT COALESCE(MAX(sequence),-1)+1 FROM message WHERE conversation_id=?", (body["conversation_id"],)).fetchone()[0]
    for message in body["messages"]:
        if c.execute("SELECT 1 FROM message WHERE id=?", (message["id"],)).fetchone() is None:
            _insert(c, "message", message | {"sequence": sequence, "client_message_id": None})
            sequence += 1
    c.execute("UPDATE ai_run SET request_message_id=?,response_message_id=?,config_snapshot_json=?,updated_at=? WHERE id=?", (body["request_message_id"], body["response_message_id"], values["config_snapshot_json"], body["updated_at"], body["id"]))


def _project_title(c, body, owner):
    conversation = _owned_conversation(c, body["conversation_id"], owner)
    previous = _row(c, "SELECT * FROM conversation_title_run WHERE id=?", (body["id"],))
    if previous:
        if previous["identity_id"] != owner:
            _fail("owner_mismatch")
        if previous["error_kind"] == "content_purged":
            _fail("purged_content")
        expected = body | {"forced": int(body["forced"])}
        _same(previous, expected, set(_TITLE) - {"owner_id", "snapshot", "input_message_ids"})
        if _json(previous["input_message_ids_json"]) != body["input_message_ids"] or export_snapshot(_json(previous["config_snapshot_json"])) != body["snapshot"]:
            _fail("immutable_content")
        return
    # A distinct imported terminal row does not touch any local active row or
    # the conversation's title_generation_status/current title pointer.
    if body["trigger_ai_run_id"]:
        trigger = _row(c, "SELECT identity_id,conversation_id FROM ai_run WHERE id=?", (body["trigger_ai_run_id"],))
        if trigger is None or trigger["identity_id"] != owner or trigger["conversation_id"] != conversation["id"]:
            _fail("title_inputs")
    for identifier in body["input_message_ids"]:
        message = _row(c, "SELECT conversation_id,status FROM message WHERE id=?", (identifier,))
        if message is None or message["conversation_id"] != conversation["id"] or message["status"] != "complete":
            _fail("title_inputs")
    values = {key: item for key, item in body.items() if key not in {"owner_id", "snapshot", "input_message_ids"}}
    values.update(identity_id=owner, forced=int(body["forced"]), provider_profile_id=None, provider_model_id=None,
        credential_version=None, config_snapshot_json=encode(body["snapshot"]).decode(), input_message_ids_json=encode(body["input_message_ids"]).decode())
    _insert(c, "conversation_title_run", values)


def project(c, revision, body, local_owner, read_blob):
    validate_payload(revision, body)
    if revision["schema_version"] == 5:
        _fail("fence_authority_required")
    if revision["schema_version"] == 3:
        _fail("replacement_proof_required")
    if not c.in_transaction:
        _fail("transaction_required")
    tables = (("conversation", _CONVERSATION_COLUMNS), ("conversation_link", _LINK_COLUMNS),
            ("ai_run", _RUN_COLUMNS), ("message", _MESSAGE_COLUMNS),
            ("context_snapshot", _CONTEXT_COLUMNS), ("conversation_title_run", _TITLE_COLUMNS))
    for table, columns in tables[:1] if revision["kind"] == "conversation_identity" else tables:
        _schema(c, table, columns)
    _id(local_owner)
    if c.execute("SELECT 1 FROM local_identity WHERE id=?", (local_owner,)).fetchone() is None:
        _fail("local_owner_missing")
    _mapping(c, local_owner, body["owner_id"])
    if revision["kind"] == "ordinary_answer":
        # Legacy schema-1 projection must honor the same permanent tombstones
        # as the current projector. A parent/old Change cannot revive a run.
        previous = _row(c, "SELECT identity_id,error_kind,config_snapshot_json FROM ai_run WHERE id=?", (body["id"],))
        if previous:
            if previous["identity_id"] != local_owner:
                _fail("owner_mismatch")
            if previous["error_kind"] == "content_purged" or (_json(previous["config_snapshot_json"]).get("source_scope") or {}).get("purged"):
                _fail("purged_content")
    if revision["schema_version"] == 1:
        from .sync_projection import project as legacy_project
        legacy_project(c, revision, body, local_owner, read_blob)
        return
    kind = revision["kind"]
    if kind == "conversation_identity":
        _project_identity(c, body, local_owner)
        return
    _main_dependencies(c, kind, body, local_owner)
    try:
        if kind == "conversation":
            _project_conversation(c, body, local_owner)
        elif kind == "ordinary_answer":
            _project_answer(c, body, local_owner)
        else:
            _project_title(c, body, local_owner)
    except sqlite3.IntegrityError:
        _fail("sql_relationship")
