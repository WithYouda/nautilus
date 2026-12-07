"""Typed export boundary for historical answers and material provenance.

These are export schemas, not Provider configuration or execution permissions.
IDs in an exported answer are historical references only. The supported source
shapes come from conversations.prepare_run, model_control.runtime,
teaching_runtime.freeze/adopt, generation_trace, and materials.create/capture.
New fields fail closed until their meaning is classified here.
"""
from __future__ import annotations

import math
import re
from pathlib import PurePosixPath, PureWindowsPath
from urllib.parse import urlsplit


class SyncSnapshotError(ValueError):
    """A stable category only; never includes a value or an unknown field name."""


def _invalid():
    raise SyncSnapshotError("invalid_snapshot_value")


def _string(value):
    if type(value) is not str:
        _invalid()
    return value


def _integer(value):
    if type(value) is not int:
        _invalid()
    return value


def _boolean(value):
    if type(value) is not bool:
        _invalid()
    return value


def _number(value):
    if type(value) not in {int, float} or type(value) is float and not math.isfinite(value):
        _invalid()
    return value


def _nullable(check):
    return lambda value: None if value is None else check(value)


def _array(check):
    def validate(value):
        if type(value) is not list:
            _invalid()
        return [check(item) for item in value]
    return validate


def _unsupported(value):
    # Null and empty containers carry no unsupported history. A nonempty section
    # must not be silently dropped to make an export appear complete.
    if value is None or type(value) in {list, dict} and not value:
        return value
    raise SyncSnapshotError("unsupported_snapshot_section")


def _object(fields, *, omit=()):
    def validate(value):
        if type(value) is not dict:
            _invalid()
        if value.keys() - fields.keys():
            raise SyncSnapshotError("unknown_snapshot_field")
        result = {}
        for key, item in value.items():
            checked = fields[key](item)
            if key not in omit:
                result[key] = checked
        return result
    return validate


S = _string
I = _integer
B = _boolean
NS = _nullable(S)
NI = _nullable(I)
NB = _nullable(B)
SS = _array(S)


def _web_url(value):
    value = S(value)
    try:
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            _invalid()
    except ValueError:
        raise SyncSnapshotError("invalid_snapshot_value") from None
    return value


def export_source_url(value):
    return None if value is None else _web_url(value)


def _relative_path(value):
    value = S(value)
    windows = PureWindowsPath(value)
    if (not value or "\x00" in value or "\\" in value or windows.drive
            or PurePosixPath(value).is_absolute()
            or any(part in {"", ".", ".."} for part in value.split("/"))):
        raise SyncSnapshotError("invalid_snapshot_path")
    return value


# Source: model_control.runtime and conversations.runtime_for_conversation.
_MODEL_SELECTION = _object({"provider_profile_id": NS, "provider_model_id": NS})
_REASONING = _object({"mode": S, "effort": S, "budget_tokens": I})
_OVERRIDE = _object({"model": _nullable(_MODEL_SELECTION), "timeout_seconds": NI,
                     "reasoning": _nullable(_REASONING), "reasoning_model": _nullable(_MODEL_SELECTION)})
_SCOPE_REFERENCE = _object({"kind": S, "id": NS})
_MODEL_SOURCES = _object({"model": _nullable(_SCOPE_REFERENCE), "timeout": _nullable(_SCOPE_REFERENCE),
                         "reasoning": _nullable(_SCOPE_REFERENCE)})
_LAYER = _object({"kind": S, "id": S, "revision": S, "override": _OVERRIDE})
_REASONING_PARAMETERS = _object({
    "reasoning_effort": S, "enable_thinking": B, "thinking_budget": I,
    "reasoning": _object({"effort": S}),
    "thinking": _object({"type": S, "budget_tokens": I}),
    "output_config": _object({"effort": S}),
    "generationConfig": _object({"thinkingConfig": _object({"thinkingBudget": I, "thinkingLevel": S})}),
})
_TEACHING_BINDING = _object({"provider_id": NS, "provider_version": NI, "credential_version": I,
                            "protocol": S, "model": S}, omit={"credential_version"})
_REASONING_BINDING = _object({"protocol": S, "model": S, "endpoint": S}, omit={"endpoint"})
_CAPABILITIES = _object({
    "input_modalities": SS, "output_modalities": SS, "supports_streaming": NB,
    "supports_reasoning": NB, "supports_web_search": NB, "supports_image_input": NB,
    "supports_file_input": NB, "max_context_tokens": NI, "max_output_tokens": NI,
    "teaching_output": _object({"version": I, "binding": _TEACHING_BINDING, "plain": S,
                                 "tools": S, "checked_at": NS}),
    "reasoning_control": _object({"profile_id": NS, "binding": _REASONING_BINDING}),
    # Discovery metadata is provider-dependent and is not a general JSON escape.
    "reasoning_discovery": _unsupported,
})
_MODEL_CONTROL = _object({
    "provider_profile_id": NS, "provider_model_id": NS, "provider_display_name": NS,
    "model_id": NS, "model_display_name": NS, "provider_kind": NS,
    "provider_config_version": NI, "timeout_seconds": NI, "idle_timeout_seconds": _nullable(_number),
    "timeout_policy": S, "reasoning": _REASONING, "reasoning_parameters": _REASONING_PARAMETERS,
    "sources": _MODEL_SOURCES, "captured_at": S, "layers": _array(_LAYER),
}, omit={"layers", "provider_profile_id", "provider_model_id", "provider_config_version",
         "timeout_seconds", "idle_timeout_seconds", "timeout_policy", "sources"})

# Source: materials.freeze, source_runtime.public_scope, search_runtime.merge_knowledge_reference.
_KNOWLEDGE = _object({"kind": S, "connection_id": S, "connection_revision": I})
_MATERIAL_REFERENCE = _object({
    "id": S, "material_id": S, "version": I, "title": S, "url": _nullable(_web_url),
    "content_kind": S, "cited": B, "input_mode": S, "source_version_id": S,
    "page_numbers": _array(I), "source_kind": S,
})
_SOURCE_REQUEST = _object({"mode": S, "version_ids": SS, "image_version_ids": SS,
                           "conflict_policy": S, "knowledge_base": _nullable(_KNOWLEDGE)})
_SOURCE_SCOPE = _object({
    "mode": S, "version_ids": SS, "image_version_ids": SS, "conflict_policy": S,
    "material_ids": SS, "fingerprint": S, "materials": _array(_MATERIAL_REFERENCE),
    "knowledge_base": _nullable(_KNOWLEDGE), "knowledge_base_name": S, "selection_version_ids": SS,
    "knowledge_references": lambda value: _extension("knowledge_references")(value), "purged": B,
})

# Source: help_records and teaching_runtime. Span references remain history,
# never become mastery evidence or permission to execute a remote operation.
_SPAN = {"start": I, "end": I}
_ORIGIN = _object({"kind": S, "scope_id": S, "answer_id": S, "message_id": S})
_ANSWER_SPAN = _object({"answer_id": S, **_SPAN})
_MESSAGE_SPAN = _object({"message_id": S, **_SPAN})
_STEP = _object({"id": S, "source_answer_id": S, "text": S, **_SPAN, "origin": _ORIGIN})
_GUIDANCE = _object({"level": I, "stuck_count": I, "reset_answer_id": NS, "reason": NS})
_HELP_REQUEST = _object({"kind": S, "at": S, **_SPAN})
_HELP_DISPLAY = _object({"characters": I, "at": S, "basis": S})
_HELP_RECORD_FIELDS = {
    "answer_id": S, "request": _nullable(_HELP_REQUEST), "display": _nullable(_HELP_DISPLAY),
    "provided": _nullable(_object({"kind": S, "characters": I, "at": NS, "partial": B})),
    "method": NS,
}
_HELP_RECORD = _object(_HELP_RECORD_FIELDS)
_FRAME = _object({"id": S, "kind": S, "basis_step": _STEP, "return_guidance": _nullable(_GUIDANCE),
                  "question": _ANSWER_SPAN, "phase": S, "last_observation_id": NS})
_PROJECT_STEP = _object({"id": S, "instruction": _ANSWER_SPAN, "change": S, "previous_step_id": NS,
                         "phase": S, "last_observation_id": NS, "change_request": _nullable(_MESSAGE_SPAN)})
_PROJECT = _object({"id": S, "goal": _ANSWER_SPAN, "step": _PROJECT_STEP})
_CHECKPOINT = _object({
    "mode": S, "step": _nullable(_STEP), "mode_source": S, "policy": S,
    "guidance": _nullable(_GUIDANCE), "practice": _nullable(_FRAME), "exercise": _nullable(_FRAME),
    "retelling": _object({"step_id": S, "phase": S, "last_observation_id": NS}),
    "project": _nullable(_PROJECT),
})
_ATTEMPT = _object({"message_id": S, "step_id": S, "source": S, **_SPAN, "origin": _ORIGIN,
                    "needs_help": NB, "answer_id": S, "is_attempt": B, "revision": I})
_ACTIVITY_OBSERVATION = _object({
    "question_id": S, "project_id": S, "message_id": S, "answer_id": S, **_SPAN,
    "feedback_start": I, "feedback_end": I, "help_context": _array(_HELP_RECORD),
})
_OBSERVATION = _object({
    "id": S, "point_id": S, "topic": S, "state": S, "source": _MESSAGE_SPAN, "feedback": _ANSWER_SPAN,
    "at": S, "help_context": _array(_HELP_RECORD), "note": S, "revision": I, "recorded_help_count": I,
})
_PREFERENCE_CONFIGURATION = _object({"scenario": S, "method": S, "start": S, "help": S})
_PROFILE = _object({
    "revision": I, "rules": _array(_object({"id": S, "configuration": _PREFERENCE_CONFIGURATION})),
    "suppressed": _array(_PREFERENCE_CONFIGURATION),
})
_ADAPTATION = _object({
    "method": S, "reason": NS, "rule_id": NS, "profile_revision": I,
    "draft": _nullable(_object({"configuration": _PREFERENCE_CONFIGURATION, "reason": S, "source": _MESSAGE_SPAN})),
})
_TEACHING_RESULT = _object({
    "after": _CHECKPOINT, "effective_mode": S,
    "mode_request": _nullable(_object({"mode": S, "scope": S, **_SPAN, "persistence": _object(_SPAN)})),
    "attempt": _nullable(_ATTEMPT), "guidance": _nullable(_GUIDANCE),
    "help_request": _nullable(_HELP_REQUEST), "at": S, "reply_start": I,
    "practice_question": _nullable(_FRAME), "exercise_question": _nullable(_FRAME),
    "practice_observation": _nullable(_ACTIVITY_OBSERVATION),
    "retelling_observation": _nullable(_ACTIVITY_OBSERVATION),
    "exercise_observation": _nullable(_ACTIVITY_OBSERVATION),
    "project_step": _nullable(_PROJECT), "project_observation": _nullable(_ACTIVITY_OBSERVATION),
    "adaptation": _nullable(_ADAPTATION), "learning_observations": _array(_OBSERVATION), "learning_used": SS,
})
_TEACHING = _object({
    "protocol": S, "token": S, "before": _CHECKPOINT,
    "learning_context": _array(_object({"point_id": S, "topic": S, "observations": _array(_OBSERVATION)})),
    "learning_help_context": _array(_HELP_RECORD), "adaptive_profile": _PROFILE,
    "choice_context": _array(_object({"answer_id": S, "requested_mode": NS, "mode_request": NS,
                                      "action": NS, "help": NS})),
    "output": _object({"format": S, "version": I, "mode": S, "reason": NS,
                        "binding": _TEACHING_BINDING, "checked_at": NS}),
    "answer_id": S, "message_id": S, "parent_answer_id": NS, "origin": _ORIGIN,
    "attempt_context": _array(_ATTEMPT), "requested_mode": NS, "help_kind": NS, "default_mode": S,
    "action": NS, "help_context": _array(_HELP_RECORD), "result": _TEACHING_RESULT, "not_applied_reason": S,
    "coach_context": _nullable(_object({"action_id": S, "delegation_id": S, "session_id": NS, "plan_id": NS})),
    "assignment_signal": _object({"id": S, "kind": S, **_SPAN}),
}, omit={"token"})  # Per-request output nonce is not a historical teaching fact.

# Sources: search_service.SearchRun.initial_trace, search_runtime, generation_trace.
# Full tool messages/vendor protocol blocks need separate typed schemas.
_SEARCH_ITEM = _object({
    "title": S, "url": _web_url, "text": S, "published_date": NS, "retrieved_at": S,
    "content_kind": S, "content_truncated": B, "highlights": SS,
    "thumbnail_url": _web_url, "favicon_url": _web_url, "site_name": S,
})
_SEARCH_TRACE = _object({
    "mode": S, "status": S, "service_name": NS, "items": _array(_SEARCH_ITEM),
    "retrieved_at": S, "message": S, "query": S, "answer": S,
    "images": _array(_web_url), "search_suggestions_html": S, "requests": lambda value: _extension("search_requests")(value),
})
_TEXT_GENERATION_PART = _object({
    "id": S, "type": S, "status": S, "started_at": S, "finished_at": S,
    "duration_ms": I, "text": S,
})


def _extension(name):
    def export(value):
        from .sync_snapshot_ext import export_extension
        return export_extension(name,value)
    return export


def _generation_part(value):
    if type(value) is not dict:
        _invalid()
    if value.get("type") not in {"text", "reasoning"}:
        return _extension('generation_part')(value)
    return _TEXT_GENERATION_PART(value)


_GENERATION_TRACE = _object({
    "version": I, "status": S, "started_at": S, "updated_at": S, "finished_at": S,
    "elapsed_ms": I, "parts": _array(_generation_part),
    "last_provider_usage": _object({"input_tokens": I, "output_tokens": I}),
    "usage": _object({"input_tokens": NI, "output_tokens": NI, "cached_tokens": NI,
                       "generation_ms": I, "requests": I}),
})
_SUGGESTION = _object({
    "job_id": S, "context_key": S, "status": S, "created_at": S,
    "finished_at": S, "content": S, "model_config": _MODEL_CONTROL,
}, omit={"job_id"})


def _suggestion(value):
    saved = _SUGGESTION(value)
    if saved.get("status") not in {"pending", "ready", "failed"}:
        _invalid()
    if saved["status"] == "pending":
        return None  # Local active job, not a portable completed suggestion.
    if "finished_at" not in saved or (saved["status"] == "ready" and not saved.get("content")):
        _invalid()
    return saved


def _interactive_attempt(value):
    from .interactive_learning import validate_attempt, InteractiveError
    try:
        return validate_attempt(value)
    except (InteractiveError, TypeError, ValueError):
        raise SyncSnapshotError('invalid_interactive_attempt') from None


def _artifact_revision(value):
    fields = {'parent_answer_id', 'parent_digest', 'candidate_digest', 'state_digest', 'contract'}
    if (type(value) is not dict or set(value) - {'local_state_shape'} != fields
            or value.get('contract') != 'interaction/1'):
        _invalid()
    if 'local_state_shape' in value and not 1 <= len(S(value['local_state_shape'])) <= 2048:
        _invalid()
    if not S(value['parent_answer_id']) or any(
            not re.fullmatch(r'[0-9a-f]{64}', S(value[key])) for key in ('parent_digest', 'candidate_digest', 'state_digest')):
        _invalid()
    return dict(value)


def _artifact_creation(value):
    if (type(value) is not dict or set(value) != {'contract','candidate_digest','verification'}
            or value.get('contract') != 'interaction/1' or value.get('verification') not in ('actions','render_reload')
            or not re.fullmatch(r'[0-9a-f]{64}', S(value['candidate_digest']))):
        _invalid()
    return dict(value)


def _ocr_pages(value):
    if type(value) is not dict:
        _invalid()
    for version, pages in value.items():
        if not S(version) or type(pages) is not dict:
            _invalid()
        for number, text in pages.items():
            if not S(number).isdecimal() or not S(text).strip():
                _invalid()
    return value


_RUN_SNAPSHOT = _object({
    "chat_prompt": NS, "auto_ocr_pages": _ocr_pages,
    "auto_ocr_fallback": _object({"provider_profile_id": S, "provider_model_id": S, "model": S,
                                   "protocol": S, "provider_config_version": I, "capability_source": S}),
    "schema_version": I,
    "presentation": _object({"mode": S, "revision": I,
        "decision": _object({"renderer": S, "visualization": S, "confidence": _number, "source": S})}),
    "interactive_attempt": _interactive_attempt,
    "artifact_revision": _artifact_revision,
    "artifact_creation": _artifact_creation,
    "executor": _object({"kind": S, "adapter_version": I, "persistence": S, "prompt_schema_version": I,
        "policy_time": NS, "policy_query": NS, "client_tools": SS, "artifact_contract": S, "creation_contract": S,
        "artifact_source": _object({"kind": S, "answer_id": S, "digest": S})}),
    "prompt_schema_version": I, "prompt_history_message_ids": SS, "prompt_replay_tools": B,
    "context_compaction": _nullable(_object({"id": S, "anchor_message_id": S, "summary": S})),
    "context_pressure_policy": _object({"version": I, "limit_tokens": NI}),
    "provider": _object({"id": S, "kind": S, "base_url": S, "config_version": I}, omit={"base_url"}),
    "model": _object({"id": S, "model_id": S, "display_name": S, "capabilities": _CAPABILITIES}),
    "effective": _object({"timeout_seconds": I, "idle_timeout_seconds": _number, "conversation_config_version": I}),
    "credential": _object({"ref": S, "version": I}),
    "model_control": _MODEL_CONTROL, "model_override": _OVERRIDE,
    "attachment_version_ids": SS, "persona": _nullable(_object({"profile_id": S, "version": I})),
    "source_request": _SOURCE_REQUEST, "source_scope": _nullable(_SOURCE_SCOPE),
    "search_request": _object({"mode": S, "service_id": NS, "query": NS, "parameters": _unsupported, "ui_locale": S}),
    "search_trace": _SEARCH_TRACE,
    "teaching_mode": NS, "teaching_action": NS, "help_request": _HELP_REQUEST, "help_display": _HELP_DISPLAY,
    "source_history_message_ids": SS, "teaching": _nullable(_TEACHING),
    "reply": _object({"schema_version": I, "question_id": S, "question_version_id": S,
                       "parent_answer_id": NS, "retry_of": NS, "requested_parent": NS, "edit_of": NS,
                       "parent_turn_id": NS, "history_turn_ids": SS}),
    "teaching_attempt_corrections": _array(_object({"revision": I, "is_attempt": B, "at": S,
                                                    "request_key": S, "needs_help": NB})),
    "learning_observation_corrections": _array(_object({"observation_id": S, "revision": I, "topic": S,
                                                        "state": S, "note": S, "excluded": B,
                                                        "request_key": S, "at": S})),
    "learning_position": _array(_object({"current": S, "next": S, "source": S, "created_at": S,
                                          "basis_message_ids": SS, "provider_model": NS})),
    "generation_trace": _GENERATION_TRACE,
    "next_suggestion": _suggestion,
    "branch_origin": _extension('branch_origin'), "branch_merge": _extension('branch_merge'), "coach": _unsupported,
    "model_turn": _extension('model_turn'), "python_runs": _extension('python_runs'),
    "branch_material_version_ids": _extension('branch_material_version_ids'),
    "knowledge_references": _extension('knowledge_references'),
}, omit={"chat_prompt", "auto_ocr_fallback", "auto_ocr_pages", "credential", "model_override", "executor",
         "prompt_schema_version", "prompt_history_message_ids", "prompt_replay_tools", "context_compaction",
         "context_pressure_policy"})


def export_run_snapshot(snapshot: dict) -> dict:
    """Export supported historical run fields without local execution authority."""
    result = _RUN_SNAPSHOT(snapshot)
    if result.get("next_suggestion", False) is None:
        result.pop("next_suggestion")
    if "schema_version" in result and result["schema_version"] != 1:
        raise SyncSnapshotError("unsupported_snapshot_schema")
    return result


# Source: materials.create/capture_obsidian and material_ocr.confirm.
_PAGE = _object({"number": I, "text": S, "status": S, "error_code": NS,
                 "reviewed": B})
_PROVENANCE_FIELDS = {
    "user_text": {"kind": S},
    "web": {"kind": S, "run_id": S, "item_index": I, "retrieved_at": NS, "content_truncated": B},
    "file": {"kind": S, "input_kind": S, "input_mode": S, "pages": _array(_PAGE)},
    "ocr_text": {"kind": S, "source_version_id": S, "ocr_job_id": S,
                 "input_kind": S, "input_mode": S, "pages": _array(_PAGE),
                 "model": _object({"provider_profile_id": S, "provider_model_id": S,
                                    "model": S, "protocol": S, "provider_config_version": I,
                                    "capability_source": S}),
                 "reviewed_at": S, "incomplete_acknowledged": B},
    "obsidian_local": {"kind": S, "schema_version": I, "connection_id": S, "vault_name": S,
                       "relative_path": _relative_path, "sha256": S, "captured_at": S,
                       "locator": _object({"kind": S, "start_line": I, "end_line": I}),
                       "retrieval_scope": _SCOPE_REFERENCE},
}


def export_material_provenance(provenance: dict) -> dict:
    """Export known source facts; paths identify content only within a vault."""
    if type(provenance) is not dict:
        _invalid()
    if not provenance:
        return {}  # Legacy user-created material has no provenance object.
    kind = provenance.get("kind")
    if type(kind) is not str or kind not in _PROVENANCE_FIELDS:
        raise SyncSnapshotError("unsupported_snapshot_section")
    result = _object(_PROVENANCE_FIELDS[kind])(provenance)
    if kind == "obsidian_local" and result.get("schema_version", 1) != 1:
        raise SyncSnapshotError("unsupported_snapshot_schema")
    return result
