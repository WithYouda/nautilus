"""Validate portable base LearningCore facts without executing their effects.

Source hashes and authorship are immutable historical data. The host supplies
workspace/owner authority, resolves references, maps aggregates and checks raw
artifact bodies separately. Unknown event types and nested fields fail closed.
"""
from __future__ import annotations

import re
from datetime import datetime

from .core.events import event_digest
from .sync_canonical import MAX_SAFE_INTEGER, parse
from .sync_storage import SyncStorageError


SUPPORTED_TYPES = frozenset({
    "action.created", "outcome.created", "delegation.created", "session.started", "session.ended",
    "action.completed", "delegation.completed", "artifact.created", "artifact.corrected",
    "artifact.soft_deleted", "artifact.restored", "artifact.withdrawn", "setup.confirmed",
    "plan.step_added", "goal.status_changed", "action.removed",
})
EVENT_FIELDS = frozenset({
    "event_id", "owner_id", "aggregate_type", "aggregate_id", "aggregate_version", "event_type",
    "event_version", "command_id", "idempotency_key", "actor_id", "actor_kind", "occurred_at",
    "recorded_at", "payload_json", "metadata_json", "projection_version", "privacy", "event_hash", "previous_hash",
})


def _fail(reason="invalid"):
    raise SyncStorageError("sync_learning_event_" + reason)


def _object(value, fields, *, optional=()):
    if type(value) is not dict or value.keys() - set(fields) or not set(fields) - set(optional) <= value.keys():
        _fail("fields")


def _text(value, *, nonblank=True, limit=None):
    if type(value) is not str or nonblank and not value.strip() or limit is not None and len(value) > limit:
        _fail()
    value.encode("utf-8", errors="strict")


def _description(value):
    _text(value, nonblank=False)


def _integer(value, low=1, high=MAX_SAFE_INTEGER):
    if type(value) is not int or not low <= value <= high:
        _fail()


def _hash(value):
    if type(value) is not str or not re.fullmatch(r"[0-9a-f]{64}", value):
        _fail("integrity")


def _instant(value):
    _text(value)
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        _fail()


def _nullable(check):
    def validate(value):
        if value is not None:
            check(value)
    return validate


def _choice(*choices):
    def validate(value):
        _text(value)
        if value not in choices:
            _fail()
    return validate


def _title(value):
    _text(value, limit=300)


def _context(value):
    _text(value, limit=200)


def _budget(value):
    _integer(value, 1, 1440)


def _first_content_version(value):
    _integer(value, 1, 1)


def _correction_version(value):
    _integer(value, 2)


_COMPLETION = {"id": _text, "action_id": _text, "delegation_id": _text, "completion_id": _nullable(_text)}
_ARTIFACT_LIFECYCLE = {"id": _text, "artifact_id": _text}
_PAYLOAD_FIELDS = {
    "action.created": {"id": _text, "title": _title, "context_key": _context},
    "outcome.created": {"id": _text, "kind": _choice("atomic", "composite"), "object_description": _text,
                        "behavior": _text, "context_key": _context},
    "delegation.created": {"id": _text, "action_id": _text, "outcome_id": _text,
                           "criterion_id": _nullable(_text), "boundaries": _description,
                           "stop_conditions": _text, "time_budget_minutes": _nullable(_budget)},
    "session.started": {"id": _text, "delegation_id": _text, "contract_version": _integer},
    "session.ended": {"id": _text, "session_id": _text, "disposition": _choice("ended", "interrupted")},
    "action.completed": _COMPLETION,
    "delegation.completed": _COMPLETION,
    "artifact.created": {"id": _text, "session_id": _text, "content_version": _first_content_version, "content_hash": _hash},
    "artifact.corrected": {"id": _text, "artifact_id": _text, "content_version": _correction_version, "content_hash": _hash},
    "artifact.soft_deleted": _ARTIFACT_LIFECYCLE,
    "artifact.restored": _ARTIFACT_LIFECYCLE,
    "artifact.withdrawn": _ARTIFACT_LIFECYCLE,
    "goal.status_changed": {"id": _text, "previous_status": _choice("hypothesis", "active", "completed", "paused", "archived"),
                            "status": _choice("active", "completed", "paused", "archived")},
    "action.removed": {"action_id": _text, "plan_id": _text, "previous_status": _choice("open", "completed", "cancelled")},
}
_OPTIONAL = {
    "outcome.created": {"kind"},
    "session.ended": {"id"},
    "action.completed": {"completion_id"},
    "delegation.completed": {"completion_id"},
    "artifact.created": {"content_version"},
}


def _setup(payload, event):
    _object(payload, {"id", "goal", "plan", "action_link", "setup"})
    _text(payload["id"])
    for name, fields, optional in (
        ("goal", {"id", "original_intent", "title", "description"}, set()),
        ("plan", {"id", "title", "description"}, set()),
        ("action_link", {"action_id", "plan_id", "module_id"}, set()),
        ("setup", {"id", "action_id", "outcome_id", "delegation_id", "original_intent"}, {"original_intent"}),
    ):
        _object(payload[name], fields, optional=optional)
        for key, value in payload[name].items():
            if key == "module_id":
                if value is not None:
                    _fail("scope")
            elif key == "description":
                _description(value)
            else:
                _text(value)
    if (payload["id"] != event["aggregate_id"] or payload["setup"]["id"] != payload["id"]
            or payload["action_link"]["action_id"] != payload["setup"]["action_id"]
            or payload["action_link"]["plan_id"] != payload["plan"]["id"]):
        _fail("scope")


def _validate(event):
    if type(event) is not dict or type(event.get("event_type")) is not str:
        _fail()
    event_type = event["event_type"]
    if event_type not in SUPPORTED_TYPES:
        # Includes verification.artifact_recorded and every purge event. They
        # require other domain/fence contracts, never a permissive JSON fallback.
        _fail("unsupported")
    _object(event, EVENT_FIELDS)
    for name in ("event_id", "owner_id", "aggregate_type", "aggregate_id", "command_id", "actor_id"):
        _text(event[name])
    _text(event["idempotency_key"], limit=200)
    _integer(event["aggregate_version"])
    _integer(event["event_version"], 1, 1)
    _integer(event["projection_version"], 1, 1)
    _choice("user", "agent", "system")(event["actor_kind"])
    _choice("private", "metadata")(event["privacy"])
    _instant(event["occurred_at"])
    _instant(event["recorded_at"])
    _hash(event["event_hash"])
    if event["previous_hash"] is not None:
        _hash(event["previous_hash"])
    if (event["aggregate_version"] == 1) != (event["previous_hash"] is None):
        _fail("integrity")
    _text(event["metadata_json"])
    if parse(event["metadata_json"].encode("utf-8")) != {}:
        _fail("metadata")
    _text(event["payload_json"])
    payload = parse(event["payload_json"].encode("utf-8"))
    aggregate_type = ("outcome" if event_type == "outcome.created" else "goal" if event_type == "goal.status_changed"
                      else "setup" if event_type in {"setup.confirmed", "plan.step_added"} else "action")
    if event["aggregate_type"] != aggregate_type:
        _fail("scope")
    if event_type in {"setup.confirmed", "plan.step_added"}:
        _setup(payload, event)
    else:
        fields = _PAYLOAD_FIELDS[event_type]
        _object(payload, fields, optional=_OPTIONAL.get(event_type, ()))
        for key, value in payload.items():
            fields[key](value)
    if event_type in {"action.created", "outcome.created", "setup.confirmed", "plan.step_added"}:
        if event["aggregate_version"] != 1 or payload["id"] != event["aggregate_id"]:
            _fail("scope")
    elif event_type in {"delegation.created", "action.completed", "delegation.completed", "action.removed"}:
        if payload["action_id"] != event["aggregate_id"]:
            _fail("scope")
    elif event_type == "goal.status_changed":
        if payload["id"] != event["aggregate_id"]:
            _fail("scope")
        previous, target = payload["previous_status"], payload["status"]
        if not ((previous in {"hypothesis", "active"} and target in {"completed", "paused", "archived"})
                or (previous in {"completed", "paused", "archived"} and target == "active")):
            _fail("scope")
    if event["event_hash"] != event_digest(event):
        _fail("integrity")
    return payload


def _validated(event):
    try:
        return _validate(event)
    except SyncStorageError:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        raise SyncStorageError("sync_learning_event_invalid") from None


def validate_event(event: dict) -> None:
    """Check the exact source row except its local position; never rewrite it."""
    _validated(event)


def event_dependencies(event: dict) -> list[dict]:
    """Return typed logical references; the host resolves and authorizes them.

    A corrected artifact omits session_id in the source event. Its artifact
    reference lets the host resolve that session and its body version. Likewise
    the host must verify delegation/action/outcome/criterion bindings, contract
    versions, completion ownership and setup relationships against source data.
    """
    payload = _validated(event)
    event_type = event["event_type"]
    references = set()

    def add(kind, object_id, role="organization"):
        if object_id is not None:
            references.add((kind, object_id, role))

    if event["aggregate_type"] == "action" and event_type != "action.created":
        add("learning_action", event["aggregate_id"])
    if event_type == "delegation.created":
        add("learning_outcome", payload["outcome_id"])
        add("learning_criterion_version", payload["criterion_id"])
    elif event_type == "session.started":
        add("learning_delegation", payload["delegation_id"])
    elif event_type in {"session.ended", "artifact.created"}:
        add("learning_session", payload["session_id"])
    elif event_type in {"action.completed", "delegation.completed"}:
        add("learning_delegation", payload["delegation_id"])
        add("learning_completion", payload.get("completion_id"), "content")
    elif event_type.startswith("artifact."):
        add("learning_artifact", payload["artifact_id"], "content" if event_type == "artifact.corrected" else "organization")
    elif event_type in {"setup.confirmed", "plan.step_added"}:
        role = "content" if event_type == "plan.step_added" else "organization"
        add("learning_goal", payload["goal"]["id"], role)
        add("learning_plan", payload["plan"]["id"], role)
        add("learning_action", payload["setup"]["action_id"])
        add("learning_outcome", payload["setup"]["outcome_id"])
        add("learning_delegation", payload["setup"]["delegation_id"])
    elif event_type == "goal.status_changed":
        add("learning_goal", payload["id"])
    elif event_type == "action.removed":
        add("learning_plan", payload["plan_id"])
    return [{"kind": kind, "object_id": object_id, "role": role} for kind, object_id, role in sorted(references)]
