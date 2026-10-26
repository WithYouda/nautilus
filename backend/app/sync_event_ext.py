"""Typed, inert portable history for the remaining LearningCore event families.

This module never applies an event, starts work, grants access, or rewrites the
source hash. ``portable_payload`` is an explicit export transformation: the host
must retain the source hash as provenance and hash the exported history anew.
The receiver must merge device settings locally and project runs as history.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime
from urllib.parse import parse_qsl, urlsplit

from .sync_canonical import MAX_SAFE_INTEGER, parse
from .sync_snapshot import SyncSnapshotError, export_run_snapshot
from .sync_storage import SyncStorageError


def _fail(reason="invalid"):
    raise SyncStorageError("sync_learning_event_" + reason)


def _s(value):
    if type(value) is not str:
        _fail()
    value.encode("utf-8", errors="strict")
    return value


def _id(value):
    if not _s(value).strip():
        _fail()
    return value


def _i(value, low=1, high=MAX_SAFE_INTEGER):
    if type(value) is not int or not low <= value <= high:
        _fail()
    return value


def _n(value):
    return _i(value, 0)


def _b(value):
    if type(value) is not bool:
        _fail()
    return value


def _hash(value):
    from .sync_learning_event_codec import _hash as check
    check(value)
    return value


def _instant(value):
    _id(value)
    instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if instant.tzinfo is None or instant.utcoffset() is None:
        _fail()
    return value


def _zone(value):
    from .core.commitment_commands import valid_zone
    valid_zone(_id(value))
    return value


def _nullable(check):
    return lambda value: None if value is None else check(value)


def _enum(*values):
    def check(value):
        if type(value) is not str or value not in values:
            _fail()
        return value
    return check


def _array(check):
    def validate(value):
        if type(value) is not list:
            _fail()
        for item in value:
            check(item)
        return value
    return validate


def _obj(value, fields, optional=()):
    if (type(value) is not dict or value.keys() - fields.keys()
            or fields.keys() - set(optional) - value.keys()):
        _fail("fields")
    for key, item in value.items():
        fields[key](item)
    return value


def _shape(fields, optional=()):
    return lambda value: _obj(value, fields, optional)


def _map(check):
    def validate(value):
        if type(value) is not dict:
            _fail()
        for key, item in value.items():
            _id(key)
            check(item)
        return value
    return validate


NI, NS, NT = _nullable(_i), _nullable(_id), _nullable(_instant)
IDS = _array(_id)
RELATION = _enum("contains", "prerequisite", "equivalent", "overlap")
INTENT = _enum("create", "change_entry", "change_scope", "change_direction", "restore", "undo")


def _unique_ids(value):
    IDS(value)
    if len(value) != len(set(value)):
        _fail("scope")
    return value


def _model(model, value):
    # Existing validators encode graph/range/timezone invariants. They receive
    # strict primitive types; their normalized output is never substituted.
    model.model_validate(value, strict=True)
    return value


def _availability(value):
    from .core.commitment_commands import AvailabilityFields
    return _model(AvailabilityFields, value)


def _source_ref(value, *, internal_run=False):
    kinds = ("feedback", "artifact", "submission", "delayed_attempt", "completion", "path_version",
             "action", "outcome", "plan_content") + (("run",) if internal_run else ())
    return _obj(value, {"kind": _enum(*kinds), "id": _id, "revision": _i})


SOURCE_REFS = _array(_source_ref)
PRIVATE_SOURCE_REFS = _array(lambda value: _source_ref(value, internal_run=True))


def _item(value):
    from .core.commitment_commands import ItemFields
    _obj(value, {"id": _id, "node_id": _id, "action_id": _id, "delegation_id": _id,
        "estimate_min_minutes": NI, "estimate_max_minutes": NI, "due_at": NT,
        "timezone": _nullable(_zone), "source_refs": SOURCE_REFS})
    return _model(ItemFields, value)


ITEMS = _array(_item)
PRIVATE_REF = _shape({"kind": _enum("draft", "run", "feedback"), "id": _id, "revision": _i})
CHILD = _shape({"kind": _enum("module", "task"), "id": _id, "parent_module_id": NS, "position": _n})
PLAN_REF = _shape({"kind": _enum("plan", "module"), "id": _id, "revision": _i, "hash": _hash})


def _children(value):
    _array(CHILD)(value)
    keys = [(item["kind"], item["id"]) for item in value]
    if len(keys) != len(set(keys)):
        _fail("scope")
    parents = {item["id"]: item["parent_module_id"] for item in value if item["kind"] == "module"}
    positions = {}
    for item in value:
        parent = item["parent_module_id"]
        if parent is not None and parent not in parents:
            _fail("scope")
        positions.setdefault(parent, []).append(item["position"])
    if any(sorted(values) != list(range(len(values))) for values in positions.values()):
        _fail("scope")
    for child in parents:
        seen, current = set(), child
        while current is not None:
            if current in seen:
                _fail("scope")
            seen.add(current)
            current = parents[current]
    return value


def _path_data(value):
    from .core.path_commands import PathFields
    _obj(value, {"nodes": _array(_shape({"id": _id, "action_ids": _unique_ids, "outcome_ids": _unique_ids})),
        "edges": _array(_shape({"source": _id, "target": _id})), "entry_node_id": _id, "current_node_id": _id})
    _model(PathFields, {**value, "title": "history", "nodes": [{**node, "title": "history"} for node in value["nodes"]]})
    return value


def _anchor(value):
    if value == {}:
        return value
    return _obj(value, {"kind": _enum("conversation"), "conversation_id": _id, "leaf_id": NS,
        "paths": _map(_id), "state_revision": NI, "annotation_revision": _nullable(_n)})


def _json_anchor(value):
    _s(value)
    return _anchor(parse(value.encode("utf-8")))


def _checkpoint(value):
    return _obj(value, {"version_id": _id, "node_id": _id, "action_id": NS, "delegation_id": NS,
        "session_id": NS, "anchor_json": _json_anchor}, {"version_id"})


CP = _nullable(_checkpoint)


def _change(value):
    return _obj(value, {"kind": _enum("keep", "replace", "defer"), "item_id": _id, "executed": _b,
        "reason_code": _enum("skipped_preserved", "execution_preserved", "new_promise")}, {"reason_code"})


ROUTE_CHANGE = _shape({"item_id": _id, "kind": _enum("keep", "defer"), "from_node_id": _id,
    "to_node_id": NS, "completed": _b, "skip_preserved": _b, "executed": _b,
    "reason_code": _enum("completed_preserved", "skipped_preserved", "explicit_direction_change",
                         "same_task_position", "position_ambiguous_or_missing")})


def _feedback(value):
    from .core.commitment_commands import FeedbackFields
    base = {"actual_min_minutes": _nullable(_n), "actual_max_minutes": _nullable(_n),
        "purpose": _enum("real", "test", "unknown"), "grain": _enum("ok", "too_large", "too_small", "unknown"),
        "pace": _enum("ok", "too_tight", "want_more", "unknown"),
        "method_feedback": _enum("ok", "unsuitable", "unknown"), "progress": _enum("progress", "difficulty", "uncertain"),
        "activity": _enum("learning", "recall", "variation", "transfer"), "artifact_id": NS, "artifact_version": NI,
        "submission_id": NS, "delayed_attempt_id": NS}
    _obj(value, {**base, "origin_basis": _enum("demo_script", "test_script", "user_report"),
        "known_origin": _nullable(_enum("demo", "test")), "source_refs": SOURCE_REFS,
        "association_basis": _enum("user_report"), "association_description_code": _enum("linked_result_to_session")},
        {"association_basis", "association_description_code"})
    _model(FeedbackFields, {key: value[key] for key in base})
    if bool(value["delayed_attempt_id"]) != ("association_basis" in value and "association_description_code" in value):
        _fail("scope")
    return value


def _coach_ref(value):
    return _obj(value, {"kind": _enum("event", "answer", "claim", "delayed_follow_up", "revisit", "permission", "artifact"),
        "id": _id, "revision": _i, "action_id": NS, "session_id": NS, "delegation_id": NS,
        "plan_id": NS, "candidate_id": _id}, {"candidate_id"})


def _target(value):
    return _obj(value, {"kind": _enum("task", "evidence_review", "delayed_follow_up", "path_review",
        "commitment_review", "new_task", "permission_review"), "plan_id": NS, "action_id": NS,
        "delegation_id": NS, "object_id": NS, "href": _href, "label": _id})


def _href(value):
    parsed = urlsplit(_id(value))
    if (parsed.scheme or parsed.netloc or parsed.path or parsed.fragment not in {"", "coach-permissions", "coach-evidence"}
            or not value.startswith("?") or any(key not in {"view", "plan", "plan_view", "action", "record",
                "evidence_action", "review_claim", "review_revisit", "follow_up", "new_task", "permission_action"}
                or not item for key, item in parse_qsl(parsed.query, keep_blank_values=True))):
        _fail("scope")
    return value


def _provider(value, *, portable):
    """Reuse the answer snapshot whitelist for the actual historical choice.

    Run-specific schema counters are typed separately. Inheritance layers are
    known source fields validated by export_run_snapshot and deliberately omitted.
    No generic provider-dependent dictionary is accepted.
    """
    if type(value) is not dict:
        _fail()
    counters = {"max_tokens": NI, "prompt_schema_version": _i, "analysis_prompt_schema_version": _i,
                "selection_source": _enum("explicit", "default"), "rule_version": _id}
    extras = {key: item for key, item in value.items() if key in counters}
    _obj(extras, counters, counters)
    core = {key: item for key, item in value.items() if key not in counters and key != "persona"}
    # Legacy graph evidence snapshots used `model`, rather than `model_id`.
    legacy = "model" in core
    if legacy:
        _obj(core, {"provider_profile_id": NS, "provider_model_id": NS, "model": _id,
            "provider_kind": _id, "provider_config_version": NI, "timeout_seconds": NI,
            "reasoning_parameters": lambda item: export_run_snapshot({"model_control": {"reasoning_parameters": item}})},
            {"provider_profile_id", "provider_model_id", "provider_config_version", "timeout_seconds", "reasoning_parameters"})
        checked = {key: deepcopy(item) for key, item in core.items() if key not in {
            "provider_profile_id", "provider_model_id", "provider_config_version", "timeout_seconds"}}
    else:
        checked = export_run_snapshot({"model_control": core})["model_control"]
    if "persona" in value:
        _nullable(_shape({"profile_id": _id, "version": _i}))(value["persona"])
        extras["persona"] = deepcopy(value["persona"])
    result = {**checked, **extras}
    if portable and result != value:
        _fail("local_settings_in_history")
    return result


_ID = {"id": _id}
_PRIVATE = {"private": PRIVATE_REF, "content_hash": _hash}
_CHILDREN = {"id": _id, "children": _children}
_SCHEMAS = {
    "organization.initialized": {**_CHILDREN, "cutoff_position": _n,
        "modules": _array(_shape({"id": _id, "parent_module_id": NS, "position": _n,
            "status": _enum("active", "paused", "archived"), "created_at": _instant, "updated_at": _instant})),
        "tasks": _array(_shape({"id": _id, "created_at": _instant})),
        "new_plan": _shape({"goal_id": NS, "status": _enum("active")}),
        "private_refs": _array(PLAN_REF), "content_hash": _hash},
    "organization.module_created": {**_CHILDREN, "module_id": _id, "parent_module_id": NS,
        "private_refs": _array(PLAN_REF), "content_hash": _hash},
    "organization.module_revised": {**_CHILDREN, "module_id": _id, "parent_module_id": NS,
        "private_refs": _array(PLAN_REF), "content_hash": _hash},
    "organization.task_added": {**_CHILDREN, "existing_link": _b,
        "task": _shape({"id": _id, "delegation_id": _id, "outcome_id": _id, "created_at": _instant})},
    "organization.task_placed": {**_CHILDREN, "action_id": _id},
    "organization.task_removed": {**_CHILDREN, "action_id": _id},
    "organization.children_ordered": _CHILDREN,
    "organization.content_purged": {**_ID, "kind": _enum("plan", "module"), "object_id": _id},
    "path.draft_saved": {**_ID, "intent": INTENT, "base_version_id": NS, "base_node_id": NS,
        "organization_revision": _n, "reference_hash": _hash, "data": _path_data,
        "source_version_id": NS, "restore_version_id": NS, "content_hash": _hash},
    "path.decision_confirmed": {**_ID, "route_id": _id, "decision_id": _id, "draft_id": _id,
        "private_revision": _i, "data": _path_data, "intent": INTENT, "previous_version_id": NS,
        "parent_version_id": NS, "branch_node_id": NS, "previous_node_id": NS, "old_checkpoint": CP, "new_checkpoint": CP},
    "path.position_selected": {"version_id": _id, "node_id": _id, "previous_node_id": NS, "checkpoint": CP},
    "path.transfer_departed": {"version_id": _id, "node_id": _id, "checkpoint": CP,
        "destination_plan_id": _id, "destination_version_id": _id, "pause_original": _b},
    "path.content_purged": {"object_ids": _unique_ids},
    "commitment.draft_saved": {**_ID, "plan_id": _id, "route_version_id": _id, "base_version_id": NS,
        "source": _enum("manual", "ai"), "run_id": NS, "input_hash": _hash, "items": ITEMS, **_PRIVATE},
    "commitment.confirmed": {**_ID, "plan_id": _id, "draft_id": _id, "private_revision": _i,
        "route_version_id": _id, "source": _enum("manual", "ai"), "items": ITEMS, "changes": _array(_change)},
    "commitment.item_started": {"plan_id": _id, "item_id": _id, "session_id": _id, "version_id": _id,
        "estimate_min_minutes": NI, "estimate_max_minutes": NI, "due_at": NT, "availability_revision": _n},
    "commitment.item_changed": {"plan_id": _id, "item_id": _id, "status": _enum("deferred", "skipped"),
        "due_at": NT, "timezone": _nullable(_zone)},
    "commitment.route_changed": {"plan_id": _id, "route_version_id": _id, "changes": _array(ROUTE_CHANGE)},
    "commitment.availability_saved": {"plan_id": _id, "data": _availability},
    "commitment.content_purged": {"plan_id": _id, "draft_id": _id},
    "commitment.run_started": {**_ID, "plan_id": _id, "input_hash": _hash, "base_revision": _n,
        "provider_snapshot": lambda value: _provider(value, portable=True), **_PRIVATE},
    "commitment.run_finished": {**_ID, "status": _enum("succeeded", "failed"), "reason": _nullable(_s), "draft_id": NS},
    "commitment.run_canceled": _ID, "commitment.run_purged": _ID,
    "feedback.recorded": {**_ID, "plan_id": NS, "data": _feedback, **_PRIVATE},
    "feedback.purged": {**_ID, "plan_id": NS},
    "graph.relation_created": {**_ID, "source_outcome_id": _id, "target_outcome_id": _id,
        "relation_type": RELATION, "source_kind": _enum("manual", "ai_accepted"), "candidate_id": NS, "content_hash": _hash},
    "graph.relation_revised": {**_ID, "source_outcome_id": _id, "target_outcome_id": _id,
        "relation_type": RELATION, "source_kind": _enum("manual", "ai_accepted"), "candidate_id": NS, "content_hash": _hash},
    "graph.relation_revoked": _ID, "graph.relation_purged": _ID,
    "graph.run_started": {**_ID, "outcome_ids": _unique_ids,
        "provider_snapshot": lambda value: _provider(value, portable=True), "content_hash": _hash},
    "graph.run_finished": {**_ID, "status": _enum("succeeded", "failed"), "reason": _nullable(_s),
        "candidates": _array(_shape({"id": _id, "source_outcome_id": _id, "target_outcome_id": _id,
            "relation_type": RELATION, "private_hash": _hash})), "content_hash": _hash},
    "graph.run_canceled": _ID, "graph.run_purged": _ID,
    "graph.candidate_reviewed": {**_ID, "status": _enum("accepted", "rejected"), "relation_id": NS, "run_id": _id},
    "coach.settings_saved": {"timezone": _zone, "max_calls_per_session": lambda value: _i(value, 1, 20),
        "max_calls_per_day": lambda value: _i(value, 1, 100), "cooldown_minutes": lambda value: _i(value, 30, 10080)},
    "coach.signal_recorded": {**_ID, "kind": _enum("separate_work_requested", "repeated_blocker", "scope_conflict",
        "cannot_continue", "permission_or_cost_change"), "plan_id": NS, "action_id": _id, "delegation_id": NS,
        "session_id": NS, "answer_kind": _enum("conversation", "discussion"), "answer_id": _id,
        "source_id": _id, "source_revision": _i, "start_offset": _n, "end_offset": _n},
    "coach.signal_corrected": {"signal_id": _id, "operation": _enum("exclude", "restore")},
    "coach.run_claimed": {"run_id": _id, "scope": _enum("global", "plan"), "plan_id": NS,
        "trigger": _enum("manual", "return", "boundary"), "automatic": _b, "batch_key": _hash, "input_hash": _hash,
        "settings_revision": _n, "provider_snapshot": lambda value: _provider(value, portable=True),
        "session_ids": _unique_ids, "reserved_day": lambda value: date.fromisoformat(_id(value)),
        "retry_run_id": NS, "permission_candidate_id": NS, "permission_request_id": NS,
        "refs": _array(_coach_ref), "content_hash": _hash},
    "coach.run_sent": {"run_id": _id},
    "coach.run_finished": {"run_id": _id, "status": _enum("succeeded", "failed"), "reason": _nullable(_s),
        "candidates": _array(_shape({"id": _id, "kind": _id, "source_keys": _array(_hash), "target": _target})),
        "content_hash": _hash},
    "coach.run_canceled": {"run_id": _id, "reason": _enum("canceled", "disabled", "interrupted")},
    "coach.run_purged": {"run_id": _id},
    "coach.candidate_decided": {"candidate_id": _id, "operation": _enum("accept", "reject", "ignore", "undo")},
    "verification.artifact_recorded": {**_ID, "session_id": _id, "content_version": lambda value: _i(value, 1, 1),
        "content_hash": _hash, "submission_id": _id, "submitted_at": _instant},
    "artifact.purged": {**_ID, "artifact_id": _id, "confirmation": _enum("PURGE")},
}
SUPPORTED_TYPES = frozenset(_SCHEMAS)
_OPTIONAL = {
    "organization.initialized": {"new_plan", "private_refs", "content_hash"},
    "organization.module_revised": {"private_refs", "content_hash"},
    "coach.run_finished": {"content_hash"},
    "coach.run_claimed": {"permission_candidate_id", "permission_request_id"},
}


def _validate(event_type, payload, *, portable):
    if type(event_type) is not str or event_type not in SUPPORTED_TYPES:
        _fail("unsupported")
    fields = dict(_SCHEMAS[event_type])
    if not portable:
        if "provider_snapshot" in fields:
            fields["provider_snapshot"] = lambda value: _provider(value, portable=False)
        if event_type == "coach.settings_saved":
            fields.update(enabled=_b, enabled_position=_n)
    _obj(payload, fields, _OPTIONAL.get(event_type, ()))
    if event_type.startswith("organization."):
        if ("private_refs" in payload) != ("content_hash" in payload):
            _fail("scope")
        refs = [(ref["kind"], ref["id"]) for ref in payload.get("private_refs", [])]
        if len(refs) != len(set(refs)):
            _fail("scope")
    if "private" in payload:
        expected = ("feedback" if event_type == "feedback.recorded" else "run" if event_type == "commitment.run_started" else "draft")
        if payload["private"]["kind"] != expected or payload["private"]["id"] != payload["id"]:
            _fail("scope")
    if event_type in {"commitment.draft_saved", "commitment.confirmed"}:
        ids = [item["id"] for item in payload["items"]]
        if len(ids) != len(set(ids)):
            _fail("scope")
    if event_type == "commitment.item_started":
        lo, hi = payload["estimate_min_minutes"], payload["estimate_max_minutes"]
        if (lo is None) != (hi is None) or lo is not None and (lo > hi or hi > 10080):
            _fail("scope")
    if event_type == "commitment.item_changed":
        if bool(payload["due_at"]) != bool(payload["timezone"]) or payload["status"] == "skipped" and payload["due_at"]:
            _fail("scope")
    if event_type in {"graph.relation_created", "graph.relation_revised"}:
        if payload["source_outcome_id"] == payload["target_outcome_id"] or ((payload["source_kind"] == "ai_accepted") != bool(payload["candidate_id"])):
            _fail("scope")
    if event_type == "graph.run_started" and len(payload["outcome_ids"]) < 2:
        _fail("scope")
    if event_type in {"graph.run_finished", "coach.run_finished"}:
        if payload["status"] == "failed" and payload["candidates"]:
            _fail("scope")
        if event_type == "coach.run_finished" and bool(payload["candidates"]) != ("content_hash" in payload):
            _fail("scope")
    if event_type == "graph.candidate_reviewed" and ((payload["status"] == "accepted") != bool(payload["relation_id"])):
        _fail("scope")
    if event_type == "coach.signal_recorded" and payload["start_offset"] >= payload["end_offset"]:
        _fail("scope")
    if event_type == "coach.run_claimed":
        if ((payload["scope"] == "plan") != bool(payload["plan_id"])
                or payload["automatic"] != (payload["trigger"] != "manual")
                or bool(payload.get("permission_candidate_id")) != bool(payload.get("permission_request_id"))):
            _fail("scope")
    if event_type == "coach.run_finished":
        for candidate in payload["candidates"]:
            if candidate["kind"] != candidate["target"]["kind"]:
                _fail("scope")
    return payload


def _checked(event_type, payload, *, portable):
    try:
        return _validate(event_type, payload, portable=portable)
    except SyncStorageError:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, SyncSnapshotError):
        _fail()


def validate_payload(event_type, payload):
    """Validate portable history; return the same value without normalization."""
    return _checked(event_type, payload, portable=True)


def portable_payload(event_type, payload):
    """Validate known source shape, remove classified device configuration only."""
    _checked(event_type, payload, portable=False)
    result = deepcopy(payload)
    if "provider_snapshot" in result:
        result["provider_snapshot"] = _provider(result["provider_snapshot"], portable=False)
    if event_type == "coach.settings_saved":
        result.pop("enabled")
        result.pop("enabled_position")
    return validate_payload(event_type, result)


# Private bodies below are typed independently from immutable public payloads.
# Dynamic map keys are business IDs and their VALUES have an exact schema;
# there is no arbitrary JSON/raw-row fallback.
def _plan_body(value):
    return _obj(value, {"title": _id, "description": _s})


def _path_body(value):
    return _obj(value, {"title": _id, "node_titles": _map(_id), "reason": _s})


def _graph_source(value):
    from .core.graph_commands import GraphSource
    _obj(value, {"kind": _enum("outcome", "artifact", "criterion", "external"), "id": NS, "version": NI,
        "url": _nullable(_web_url), "fact_event_id": _id}, {"id", "version", "url", "fact_event_id"})
    return _model(GraphSource, value)


def _web_url(value):
    parsed = urlsplit(_id(value))
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        _fail()
    return value


def _graph_body(value):
    return _obj(value, {"context_key": _id, "rationale": _s, "uncertainty": _s, "source_refs": _array(_graph_source)})


OUTCOME_INPUT = _shape({"id": _id, "object_description": _id, "behavior": _id, "context_key": _id,
    "kind": _enum("atomic", "composite"), "version": lambda value: _i(value, 1, 1)})


def _commitment_draft_body(value):
    return _obj(value, {"reason": _s, "item_reasons": _map(_s), "source_refs": PRIVATE_SOURCE_REFS})


def _feedback_body(value):
    return _obj(value, {"notes": _s, "source_refs": SOURCE_REFS})


def _number(value):
    import math
    if type(value) not in {int, float} or not math.isfinite(value) or abs(value) > MAX_SAFE_INTEGER:
        _fail()
    return value


def _calibration(value):
    axis = _shape({"name": _enum("execution", "performance", "effort", "experience", "rhythm"),
        "state": _enum("covered", "unknown", "partial", "conflict"), "source_refs": SOURCE_REFS, "unknowns": _array(_id)})
    return _obj(value, {"rule_version": _id, "range": _enum("short", "extended", "dated"),
        "max_sessions": _n, "min_sessions": _n, "recommended_sessions": _n, "horizon_days": NI,
        "reason_codes": _array(_id), "axes": _array(axis), "sources": SOURCE_REFS, "unknowns": _array(_id),
        "excluded_sources": _array(_shape({"kind": _enum("feedback"), "id": _id, "revision": _i, "reason": _id})),
        "older_sources": _array(_shape({"block_id": _id, "reason": _enum("outside_recent_window"), "source_refs": SOURCE_REFS})),
        "representative_sources": _array(_shape({"block_id": _id, "outcome_id": _id, "scope_hash": _hash,
            "source_refs": SOURCE_REFS, "reason_code": _enum("latest_comparable_source")})),
        "work_block_ids": _array(_id), "scope": _enum("new", "covered", "same"), "input_hash": _hash})


TASK_INPUT = _shape({"id": _id, "title": _id, "context_key": _id, "status": _enum("open", "completed", "cancelled"),
    "version": _i, "delegation_id": _id, "outcome_id": _id, "delegation_status": _enum("ready", "active", "paused", "completed", "cancelled"),
    "outcome_context": _id, "object_description": _id, "behavior": _id, "boundaries": _s, "stop_conditions": _id,
    "time_budget_minutes": NI, "node_ids": _array(_id)})


def _source_summary(value):
    fields = {"kind": _enum("feedback", "artifact", "submission", "delayed_attempt"), "id": _id, "revision": _i,
        "available": _b, "independence": _enum("not_inferred"),
        "source_type": _enum("criterion_verification", "saved_attempt", "delayed_attempt", "saved_artifact_with_user_feedback", "user_report"),
        "verification_status": _id, "submitted_at": NT, "reported_condition": _id, "observed_help_count": _n,
        "help_coverage": _id, "phase": _enum("initial", "followup"), "check_status": _id,
        "actual_interval_seconds": _nullable(_number), "reported_help": _id, "association_basis": _enum("user_report"),
        "association_description_code": _enum("linked_result_to_session")}
    return _obj(value, fields, fields.keys() - {"kind", "id", "revision", "available", "independence"})


def _commitment_inputs(value):
    from .core.path_commands import PathNode
    current_item = lambda item: _obj(item, {"id": _id, "node_id": _id, "action_id": _id, "delegation_id": _id,
        "estimate_min_minutes": NI, "estimate_max_minutes": NI, "due_at": NT, "timezone": _nullable(_zone),
        "source_refs": SOURCE_REFS, "route_version_id": _id, "status": _enum("planned", "started", "deferred", "skipped", "completed"), "executed": _b})
    route = _shape({"version_id": _id, "route_id": _id, "nodes": _array(lambda node: _model(PathNode, node)),
        "edges": _array(_shape({"source": _id, "target": _id})), "title": _id, "entry_node_id": _id,
        "current_node_id": _id, "revision": _i})
    feedback = _shape({"id": _id, "revision": _i, "purpose": _enum("real", "test", "unknown"),
        "origin_basis": _enum("demo_script", "test_script", "user_report"), "actual_min_minutes": _nullable(_n),
        "actual_max_minutes": _nullable(_n), "grain": _enum("ok", "too_large", "too_small", "unknown"),
        "pace": _enum("ok", "too_tight", "want_more", "unknown"), "method_feedback": _enum("ok", "unsuitable", "unknown"),
        "progress": _enum("progress", "difficulty", "uncertain"), "activity": _enum("learning", "recall", "variation", "transfer"),
        "source_refs": SOURCE_REFS})
    return _obj(value, {"plan_id": _id, "plan_title": _id, "plan_status": _enum("active", "paused", "archived"),
        "goal_state": _nullable(_shape({"id": _id, "version": _i, "status": _enum("hypothesis", "active", "completed", "paused", "archived")})),
        "route": _nullable(route), "route_version_id": NS, "direction_fingerprint": _hash, "commitment_revision": _n,
        "current_items": _array(current_item), "tasks": _array(TASK_INPUT), "feedback": _array(feedback), "calibration": _calibration,
        "availability": _nullable(_availability), "source_refs": SOURCE_REFS,
        "source_summaries": _array(_source_summary), "input_hash": _hash})


def _commitment_run_body(value):
    _obj(value, {"inputs": _commitment_inputs, "source_refs": SOURCE_REFS})
    if value["source_refs"] != value["inputs"]["source_refs"]:
        _fail("scope")
    return value


def _coach_summary(value):
    fields = {"source_key": _hash, "unavailable": _b, "event_type": _id, "occurred_at": _instant,
        "signal_kind": _enum("separate_work_requested", "repeated_blocker", "scope_conflict", "cannot_continue", "permission_or_cost_change"),
        "immediate": _b, "status": _id, "stance": _id, "source": _id, "criterion_id": NS, "dimension_id": NS,
        "due_at": NT, "timezone": _nullable(_zone), "source_kind": _id, "source_id": NS, "reason": _nullable(_s),
        "content_hash": _hash, "action_id": _id, "request_id": _id, "grant_id": _id, "candidate_id": _id,
        "purpose": _id, "content_granularity": _enum("full_text"), "expires_at": _instant}
    return _obj(value, fields, fields.keys() - {"source_key"})


def _authorization(value):
    # Historical authorization facts are inert: the importer must never create
    # a permission grant from this snapshot or use its old expiry as authority.
    return _obj(value, {"request_id": _id, "grant_id": _id, "candidate_id": _id, "action_id": _id,
        "purpose": _id, "content_granularity": _enum("full_text"), "expires_at": _instant,
        "artifacts": _array(_shape({"id": _id, "version": _i, "session_id": _id, "start": _n, "end": _n,
            "content": _s, "content_hash": _hash, "partial": _b, "fact_event_id": _id}, {"fact_event_id"})), "available_artifact_count": _n, "limited": _b})


def _coach_inputs(value):
    delegation = _shape({"id": _id, "status": _enum("ready", "active", "paused", "completed", "cancelled"),
        "contract_version": _i, "criterion_id": NS, "outcome_id": _id})
    action = _shape({"id": _id, "title": _id, "status": _enum("open", "completed", "cancelled"), "version": _i,
        "plan_id": NS, "delegations": _array(delegation), "plan_status": NS, "goal_status": NS,
        "goal_version": NI, "plan_revision": _n})
    topology = _shape({"nodes": _array(_shape({"id": _id, "action_ids": _unique_ids, "outcome_ids": _unique_ids})),
        "edges": _array(_shape({"source": _id, "target": _id}))})
    route = _shape({"plan_id": _id, "adopted_version_id": NS, "current_node_id": NS, "revision": _i,
        "status": _enum("active", "paused"), "topology": topology, "topology_hash": _hash, "topology_limited": _b},
        {"topology", "topology_hash", "topology_limited"})
    arrangement = _shape({"id": _id, "node_id": _id, "action_id": _id, "delegation_id": _id,
        "status": _enum("planned", "started", "deferred", "skipped"), "future_due_at": NT, "future_timezone": _nullable(_zone)})
    feedback = _shape({"id": _id, "revision": _i, "purpose": _enum("real", "test", "unknown"),
        "actual_min_minutes": _nullable(_n), "actual_max_minutes": _nullable(_n),
        "grain": _enum("ok", "too_large", "too_small", "unknown"), "pace": _enum("ok", "too_tight", "want_more", "unknown"),
        "method_feedback": _enum("ok", "unsuitable", "unknown"), "progress": _enum("progress", "difficulty", "uncertain"),
        "activity": _enum("learning", "recall", "variation", "transfer")})
    return _obj(value, {"schema_version": lambda item: _i(item, 1, 1), "scope": _enum("global", "plan"),
        "plan_id": NS, "refs": _array(_coach_ref), "signals": _array(_coach_summary), "actions": _array(action),
        "routes": _array(route), "arrangements": _array(arrangement), "feedback": _array(feedback),
        "targets": _array(_target), "authorization": _authorization}, {"authorization"})


def _coach_candidate(value):
    return _obj(value, {"id": _id, "kind": NS, "title": _id, "explanation": _id, "unknowns": _array(_s),
        "source_refs": _array(_coach_ref), "target": _target,
        "access_request": _nullable(_shape({"purpose": _id, "alternative": _id}))})


def _coach_body(value):
    return _obj(value, {"inputs": _coach_inputs, "candidates": _array(_coach_candidate)}, {"candidates"})


def _verification_body(value):
    def help_record(item):
        if type(item) is not dict:
            _fail()
        if item.get("kind") == "reference_answer":
            return _obj(item, {"kind": _enum("reference_answer"), "evaluation_id": _id,
                "question_id": _id, "displayed_at": _instant})
        return _obj(item, {"kind": _enum("discussion_reply"), "discussion_id": _id, "turn_id": _id,
            "question_id": _id, "provided_at": NT, "displayed_at": NT, "characters": _n, "partial": _b})
    fields = {"responses": _map(_s), "material": _s, "learner_work": _s,
        "evidence_condition": _enum("independent", "with_materials", "with_hints"),
        "help_context": _shape({"captured_at": _instant, "user_report": _id, "coverage": _enum("same_verification"),
            "records": _array(help_record), "independence": _enum("not_inferred")})}
    _obj(value, fields, {"responses", "material", "learner_work"})
    if ("responses" in value) == ("material" in value):
        _fail("scope")
    return value


_PRIVATE_VALIDATORS = {
    "plan": _plan_body, "path": _path_body, "graph_relation": _graph_body,
    "graph_candidate": _graph_body, "graph_run": _shape({"inputs": _array(OUTCOME_INPUT)}),
    "commitment_draft": _commitment_draft_body, "commitment_run": _commitment_run_body,
    "feedback": _feedback_body, "coach_run": _coach_body, "verification_artifact": _verification_body,
}


def validate_private(source, value):
    """Validate a decoded private content_json value, never an SQL row.

    The host checks exact original bytes/hash, event binding, row keys, schema,
    corresponding public IDs and all tombstones before selecting this validator.
    Purged rows have no body and must be handled as explicit erasures by the host.
    """
    try:
        if source not in _PRIVATE_VALIDATORS:
            _fail("unsupported_private")
        _PRIVATE_VALIDATORS[source](value)
        return value
    except SyncStorageError:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        _fail("private_invalid")


# Static capture contracts. `fields` are the ONLY row columns permitted in a
# typed private-body record. owner_id is host-authorized and not remote authority.
# No SQL capture/project code is included; source rows must never become a put
# after deletion or source revocation. All revisions of the affected original
# and all synchronized payload copies participate in the purge fence closure.
PRIVATE_SOURCES = {
    "learning_plan_private": {
        "key": ("owner_id", "kind", "object_id", "revision", "event_id"),
        "fields": ("owner_id", "kind", "object_id", "revision", "event_id", "content_json", "content_hash", "purged_at"),
        "events": ("organization.initialized", "organization.module_created", "organization.module_revised"),
        "validator": {"plan": "plan", "module": "plan"},
        "tombstone": "learning_plan_private_tombstone(owner_id,kind,object_id)",
        "binding": "payload.private_refs(kind,id,revision,hash); row.event_id; aggregate_version",
        "purge": "organization.content_purged; all object revisions; module remains a structural container",
    },
    "learning_path_private": {
        "key": ("owner_id", "object_id", "revision", "event_id"),
        "fields": ("owner_id", "object_id", "revision", "event_id", "content_json", "content_hash", "purged_at"),
        "events": ("path.draft_saved", "path.decision_confirmed"), "validator": "path",
        "tombstone": "learning_path_private_tombstone(owner_id,object_id)",
        "binding": "draft.id / version.private_object_id,private_revision; content_hash; row.event_id",
        "purge": "path.content_purged.object_ids; derived drafts via source_version_id/restore_version_id; all revisions",
    },
    "learning_graph_private": {
        "key": ("owner_id", "kind", "object_id", "revision", "event_id"),
        "fields": ("owner_id", "kind", "object_id", "revision", "content_json", "content_hash", "purged_at", "event_id"),
        "events": ("graph.relation_created", "graph.relation_revised", "graph.run_started", "graph.run_finished"),
        "validator": {"relation": "graph_relation", "run": "graph_run", "candidate": "graph_candidate"},
        "tombstone": "purged_at in retained originals; learning_graph_source tracks typed source kind/id/version",
        "binding": "relation aggregate version/content_hash; run revision 1/content_hash; candidate revision 1/private_hash",
        "purge": "relation/run purges and source erasure; erase derived candidate/relation/run bodies without activating work",
    },
    "learning_commitment_private": {
        "key": ("owner_id", "kind", "object_id", "revision", "event_id"),
        "fields": ("owner_id", "kind", "object_id", "revision", "event_id", "content_json", "content_hash", "purged_at"),
        "events": ("commitment.draft_saved", "commitment.run_started", "feedback.recorded", "commitment.confirmed"),
        "validator": {"draft": "commitment_draft", "run": "commitment_run", "feedback": "feedback"},
        "tombstone": "learning_commitment_private_tombstone(owner_id,kind,object_id)",
        "binding": "payload.private(kind,id,revision),content_hash; confirmation.draft_id/private_revision; row.event_id",
        "purge": "content/run/feedback purges; learning_commitment_source typed links determine recursive closure; all revisions",
    },
    "learning_coach_private": {
        "key": ("owner_id", "run_id", "revision", "event_id"),
        "fields": ("owner_id", "run_id", "revision", "event_id", "content_json", "content_hash", "purged_at"),
        "events": ("coach.run_claimed", "coach.run_finished"), "validator": "coach_run",
        "tombstone": "learning_coach_tombstone(owner_id,run_id)",
        "binding": "payload.run_id,content_hash; aggregate_version; row.event_id; candidate.private_revision",
        "purge": "run purge and unavailable source; derived followup runs; all revisions; old authorization is historical only",
    },
    "learning_raw_artifact": {
        "key": ("owner_id", "artifact_id", "content_version", "fact_event_id"),
        "fields": ("owner_id", "artifact_id", "content_version", "session_id", "fact_event_id", "content", "content_hash", "privacy", "created_at", "purged_at"),
        "events": ("verification.artifact_recorded", "artifact.purged"), "validator": "verification_artifact",
        "tombstone": "purged_at on all retained artifact originals",
        "binding": "payload.id,session_id,content_version,content_hash; fact_event_id; submission_id",
        "purge": "artifact.purged contains only IDs; verification submission/evaluation and derived copies cleared",
    },
}


def dependencies(event_type, payload):
    """Explicit logical references, never guesses based on a key name.

    The host additionally binds aggregate IDs, event versions, owner, private
    revision/hash, and source object relationships. IDs created by this event
    are not made into self-dependencies.
    """
    validate_payload(event_type, payload)
    refs = set()

    def add(kind, identifier, role="organization"):
        if identifier is not None:
            refs.add((kind, identifier, role))

    def source(ref):
        kinds = {"feedback": "learning_session_feedback", "artifact": "learning_artifact",
            "submission": "learning_verification_submission", "delayed_attempt": "learning_delayed_attempt",
            "completion": "learning_completion", "path_version": "learning_path_version", "action": "learning_action",
            "outcome": "learning_outcome", "plan_content": "learning_plan", "run": "learning_commitment_run"}
        add(kinds[ref["kind"]], ref["id"], "content")

    def checkpoint(value):
        if value:
            for field, kind in (("version_id", "learning_path_version"), ("action_id", "learning_action"),
                                ("delegation_id", "learning_delegation"), ("session_id", "learning_session")):
                add(kind, value.get(field))
            anchor = parse(value["anchor_json"].encode("utf-8"))
            # Ordinary conversation IDs are host-resolved outside this learning
            # codec; do not mislabel them as learning discussion IDs.

    if event_type.startswith("organization."):
        if not (event_type == "organization.initialized" and "new_plan" in payload):
            add("learning_plan", payload["id"])
        if event_type == "organization.initialized":
            add("learning_goal", payload.get("new_plan", {}).get("goal_id"))
            for task in payload["tasks"]:
                add("learning_action", task["id"])
        if event_type == "organization.task_added":
            for field, kind in (("id", "learning_action"), ("delegation_id", "learning_delegation"), ("outcome_id", "learning_outcome")):
                add(kind, payload["task"][field])
        for child in payload.get("children", []):
            if not (event_type == "organization.module_created" and child["id"] == payload["module_id"]):
                add("learning_module" if child["kind"] == "module" else "learning_action", child["id"])
            add("learning_module", child["parent_module_id"])
        if "action_id" in payload:
            add("learning_action", payload["action_id"])
        if event_type == "organization.module_revised":
            add("learning_module", payload["module_id"])
        if event_type == "organization.content_purged":
            add("learning_" + payload["kind"], payload["object_id"])
    elif event_type.startswith("path."):
        for field in ("base_version_id", "source_version_id", "restore_version_id", "previous_version_id", "parent_version_id", "version_id", "destination_version_id"):
            add("learning_path_version", payload.get(field), "content" if field in {"source_version_id", "restore_version_id"} else "organization")
        add("learning_plan", payload.get("destination_plan_id"))
        if event_type == "path.decision_confirmed":
            add("learning_path_draft", payload["draft_id"], "content")
        for node in payload.get("data", {}).get("nodes", []):
            for field, kind in (("action_ids", "learning_action"), ("outcome_ids", "learning_outcome")):
                for identifier in node[field]:
                    add(kind, identifier)
        for field in ("checkpoint", "old_checkpoint", "new_checkpoint"):
            checkpoint(payload.get(field))
        if event_type == "path.content_purged":
            for identifier in payload["object_ids"]:
                add("learning_path_draft", identifier)
    elif event_type.startswith(("commitment.", "feedback.")):
        add("learning_plan", payload.get("plan_id"))
        for field, kind in (("route_version_id", "learning_path_version"), ("base_version_id", "learning_commitment_version"),
            ("run_id", "learning_commitment_run"), ("draft_id", "learning_commitment_draft"), ("item_id", "learning_commitment_item"),
            ("session_id", "learning_session"), ("version_id", "learning_commitment_version")):
            add(kind, payload.get(field), "content" if field in {"draft_id", "run_id"} else "organization")
        if event_type.startswith("feedback."):
            add("learning_session", payload["id"])
            if event_type == "feedback.purged":
                add("learning_session_feedback", payload["id"])
        if event_type.startswith("commitment.run_") and event_type != "commitment.run_started":
            add("learning_commitment_run", payload["id"])
        for item in payload.get("items", []):
            add("learning_action", item["action_id"])
            add("learning_delegation", item["delegation_id"])
            for ref in item["source_refs"]:
                source(ref)
        for change in payload.get("changes", []):
            # New promises are created by this confirmation.
            if change.get("reason_code") != "new_promise":
                add("learning_commitment_item", change["item_id"])
        for ref in payload.get("data", {}).get("source_refs", []):
            source(ref)
    elif event_type.startswith("graph."):
        for field in ("source_outcome_id", "target_outcome_id"):
            add("learning_outcome", payload.get(field))
        for identifier in payload.get("outcome_ids", []):
            add("learning_outcome", identifier, "content")
        if event_type.startswith("graph.relation_") and event_type != "graph.relation_created":
            add("learning_outcome_relation", payload["id"])
        if event_type.startswith("graph.run_") and event_type != "graph.run_started":
            add("learning_graph_run", payload["id"])
        if event_type == "graph.candidate_reviewed":
            add("learning_graph_candidate", payload["id"])
        add("learning_graph_candidate", payload.get("candidate_id"))
        add("learning_graph_run", payload.get("run_id"))
        add("learning_outcome_relation", payload.get("relation_id"))
        for candidate in payload.get("candidates", []):
            add("learning_outcome", candidate["source_outcome_id"])
            add("learning_outcome", candidate["target_outcome_id"])
    elif event_type.startswith("coach."):
        for field, kind in (("plan_id", "learning_plan"), ("action_id", "learning_action"), ("delegation_id", "learning_delegation"),
                            ("session_id", "learning_session"), ("signal_id", "learning_coach_signal"),
                            ("candidate_id", "learning_coach_candidate"), ("retry_run_id", "learning_coach_run"),
                            ("permission_candidate_id", "learning_coach_candidate")):
            add(kind, payload.get(field))
        if event_type != "coach.run_claimed":
            add("learning_coach_run", payload.get("run_id"))
        for identifier in payload.get("session_ids", []):
            add("learning_session", identifier)
        source_kinds = {"event": "learning_event", "answer": "learning_coach_signal", "claim": "learning_evidence_claim",
            "delayed_follow_up": "learning_delayed_follow_up", "revisit": "learning_revisit_item",
            "permission": "learning_agent_permission_request", "artifact": "learning_artifact"}
        for ref in payload.get("refs", []):
            if ref["kind"] != "permission":
                add(source_kinds[ref["kind"]], ref["id"], "content")
        if event_type == "coach.signal_recorded" and payload["answer_kind"] == "discussion":
            add("learning_discussion_turn", payload["answer_id"], "content")
        for candidate in payload.get("candidates", []):
            target = candidate["target"]
            for field, kind in (("plan_id", "learning_plan"), ("action_id", "learning_action"), ("delegation_id", "learning_delegation")):
                add(kind, target[field])
    elif event_type == "verification.artifact_recorded":
        add("learning_session", payload["session_id"])
        add("learning_verification_submission", payload["submission_id"], "content")
    elif event_type == "artifact.purged":
        add("learning_artifact", payload["artifact_id"])
    return [{"kind": kind, "object_id": identifier, "role": role} for kind, identifier, role in sorted(refs)]
