"""Typed reminder, return-review and usage history; never execute received work.

The host chooses a complete revision through its version graph. Projection
preserves public historical identifiers and checks owner-scoped references; it
does not resolve competing heads by a device's optimistic revision counter.
"""
from __future__ import annotations

import hashlib
import re
import sqlite3

from .core.events import digest
from .sync_canonical import MAX_SAFE_INTEGER, encode, normalize_revision, parse
from .sync_storage import SyncStorageError


KINDS = frozenset({"coach_reminder", "learning_return_review", "learning_usage_event"})
PARTITION = "learning"
_TABLES = {"coach_reminder": "learning_coach_reminder", "learning_return_review": "learning_return_review",
           "learning_usage_event": "learning_usage_event"}


def _fail(code="invalid_payload"):
    raise SyncStorageError("sync_activity_history_" + code)


def _text(value):
    if type(value) is not str or not value.strip():
        _fail()
    return value


def _integer(value):
    if type(value) is not int or not 0 <= value <= MAX_SAFE_INTEGER:
        _fail()
    return value


def _bool(value):
    if type(value) is not bool:
        _fail()
    return value


def _sha(value):
    if type(value) is not str or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        _fail()
    return value


def _optional(check):
    return lambda value: None if value is None else check(value)


def _enum(*choices):
    def check(value):
        if type(value) is not str or value not in choices:
            _fail()
        return value
    return check


def _shape(value, fields):
    if type(value) is not dict or set(value) != set(fields):
        _fail("fields")
    for key, check in fields.items():
        check(value[key])
    return value


def _source(value):
    if type(value) is not dict:
        _fail()
    if value.get("kind") == "coach":
        _shape(value, {"kind": _enum("coach"), "fixed": _bool})
        if value["fixed"] is not True:
            _fail()
    else:
        _shape(value, {"kind": _enum("item"), "id": _text, "due_at": _optional(_text), "fixed": _bool,
                       "mode": _enum("resume", "start"), "revision": _sha})
    return value


_REMINDER = {"occurrence_key": _text, "stage": _enum("initial", "followup", "quiet_digest"),
             "revision": _integer, "status": _enum("pending", "dispatched", "suppressed", "unavailable"),
             "scheduled_at": _text, "dispatched_at": _optional(_text), "source": _source,
             "source_revision": _sha, "settings_revision": _integer, "reason": _optional(_text), "created_at": _text}
_REVIEW = {"context_key": _text, "position_session_id": _optional(_text), "action_id": _optional(_text),
           "delegation_id": _optional(_text), "verification_id": _optional(_text),
           "kind": _text, "reason_code": _text, "created_at": _text}
_USAGE = {"review_id": _optional(_text), "kind": _enum("review_card_shown", "resume_candidate_presented", "continue",
          "choose_other", "stop_for_now", "evidence_viewed", "started", "entered", "corrected", "switched", "completed",
          "setup_ai", "setup_manual", "setup_modified", "first_artifact"), "action_id": _optional(_text),
          "delegation_id": _optional(_text), "session_id": _optional(_text), "request_key": _text, "created_at": _text}
_FIELDS = {"coach_reminder": _REMINDER, "learning_return_review": _REVIEW, "learning_usage_event": _USAGE}


def _validate(kind, body):
    if kind not in KINDS:
        _fail("unsupported")
    fields = {"id": _text, "owner_id": _text, "state": lambda value: _shape(value, _FIELDS[kind])}
    if kind == "coach_reminder":
        fields["source_device_id"] = _text
    _shape(body, fields)
    if kind == "coach_reminder":
        state = body["state"]
        if (state["revision"] < 1 or digest(state["source"]) != state["source_revision"]
                or state["status"] == "dispatched" and state["dispatched_at"] is None):
            _fail("reminder_fact")


def validate_payload(revision, body):
    try:
        revision = normalize_revision(revision)
        if revision["schema_version"] != 1 or revision["operation"] not in {"put", "resolve"}:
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
    validate_payload(revision, body)
    return []


def _row(c, sql, parameters):
    cursor = c.execute(sql, parameters)
    row = cursor.fetchone()
    return None if row is None else dict(zip((column[0] for column in cursor.description), row))


def _device(c, explicit=None):
    if explicit is not None:
        return _text(explicit)
    row = c.execute("SELECT device_id FROM sync_identity WHERE singleton=1").fetchone()
    if row is None:
        _fail("source_device_required")
    return _text(row[0])


def _state(kind, row):
    return {key: parse(row["source_json"].encode("utf-8")) if key == "source" else row[key] for key in _FIELDS[kind]}


def snapshot(c, kind, object_id, workspace_owner, source_device_id=None):
    if kind not in KINDS:
        _fail("unsupported")
    row = _row(c, "SELECT * FROM " + _TABLES[kind] + " WHERE id=?", (object_id,))
    if row is None:
        return None
    mapping = c.execute("SELECT workspace_owner FROM sync_owner_map WHERE local_owner=?", (row["owner_id"],)).fetchone()
    if mapping is None or mapping[0] != workspace_owner:
        _fail("owner_mismatch")
    try:
        body = dict(id=object_id, owner_id=workspace_owner, state=_state(kind, row))
        if kind == "coach_reminder":
            body["source_device_id"] = row["execution_device_id"] or _device(c, source_device_id)
        _validate(kind, body)
        encode(body)
        return body
    except SyncStorageError:
        raise
    except (ValueError, TypeError, KeyError, AttributeError):
        _fail()


def represented_objects(kind, body):
    _validate(kind, body)
    return {(kind, body["id"]), (_TABLES[kind], body["id"])}


def dependencies(kind, body):
    _validate(kind, body)
    state = body["state"]
    if kind == "coach_reminder":
        source = state["source"]
        return {("learning_commitment_item", source["id"], "organization")} if source["kind"] == "item" else set()
    fields = {"position_session_id": "learning_session", "action_id": "learning_action", "delegation_id": "learning_delegation",
              "verification_id": "learning_verification", "review_id": "learning_return_review", "session_id": "learning_session"}
    return {(logical, state[key], "organization") for key, logical in fields.items() if state.get(key) is not None}


def _references(c, kind, body, owner):
    rows = {}
    for logical, identifier, _role in dependencies(kind, body):
        row = _row(c, "SELECT * FROM " + logical + " WHERE id=?", (identifier,))
        if row is None:
            _fail("dependency_missing")
        if row["owner_id"] != owner:
            _fail("owner_mismatch")
        rows[logical] = row
    state = body["state"]
    if state.get("action_id") and state.get("delegation_id") and rows["learning_delegation"]["action_id"] != state["action_id"]:
        _fail("relationship")
    if state.get("session_id") and state.get("delegation_id") and rows["learning_session"]["delegation_id"] != state["delegation_id"]:
        _fail("relationship")


def _values(kind, body, owner):
    state = {("source_json" if key == "source" else key): (encode(value).decode("utf-8") if key == "source" else value)
             for key, value in body["state"].items()}
    return dict(id=body["id"], owner_id=owner, **state)


def _project(c, kind, body, owner):
    table = _TABLES[kind]
    values = _values(kind, body, owner)
    old = _row(c, "SELECT * FROM " + table + " WHERE id=?", (body["id"],))
    if old is not None and old["owner_id"] != owner:
        _fail("owner_mismatch")
    key = {"learning_return_review": "context_key", "learning_usage_event": "request_key"}.get(kind)
    if key:
        collision = c.execute("SELECT id FROM " + table + " WHERE owner_id=? AND " + key + "=?", (owner, values[key])).fetchone()
        if collision is not None and collision[0] != body["id"]:
            _fail("key_collision")
    if kind == "coach_reminder":
        source = body["source_device_id"]
        values["execution_device_id"] = source
        if old is not None:
            if not old["execution_device_id"]:
                if source != _device(c) or _state(kind, old) != body["state"]:
                    _fail("local_execution_conflict")
                return
            for key in ("execution_device_id", "occurrence_key", "stage", "created_at"):
                if old[key] != values[key]:
                    _fail("immutable_content")
    elif old is not None:
        mutable = {"action_id", "delegation_id"} if kind == "learning_return_review" else set()
        if any(old[key] != value for key, value in values.items() if key not in mutable):
            _fail("immutable_content")
        if mutable and any(old[key] != values[key] for key in mutable):
            if (old["kind"] != "choose_next" or any(old[key] is not None for key in mutable)
                    or any(values[key] is None for key in mutable)):
                _fail("immutable_content")
    if old is None:
        c.execute("INSERT INTO " + table + " (" + ",".join(values) + ") VALUES (" + ",".join("?" for _ in values) + ")", tuple(values.values()))
    else:
        changed = {key: value for key, value in values.items() if old[key] != value}
        if changed:
            c.execute("UPDATE " + table + " SET " + ",".join(key + "=?" for key in changed) + " WHERE id=?", (*changed.values(), body["id"]))


def project(c, revision, body, local_owner, read_blob):
    """Apply only the host-selected aggregate inside its transaction."""
    validate_payload(revision, body)
    _text(local_owner)
    if not c.in_transaction:
        _fail("transaction_required")
    mapping = c.execute("SELECT workspace_owner FROM sync_owner_map WHERE local_owner=?", (local_owner,)).fetchone()
    if mapping is None or mapping[0] != body["owner_id"] or c.execute("SELECT 1 FROM local_identity WHERE id=?", (local_owner,)).fetchone() is None:
        _fail("owner_mismatch")
    try:
        _references(c, revision["kind"], body, local_owner)
        _project(c, revision["kind"], body, local_owner)
    except SyncStorageError:
        raise
    except sqlite3.IntegrityError as error:
        raise SyncStorageError("sync_activity_history_identity_conflict") from error
    except (sqlite3.Error, ValueError, TypeError, KeyError):
        _fail("projection_failed")
