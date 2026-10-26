"""Sync reminder business preferences without transferring device activation.

Owner authority, version selection, and the stable local application timestamp
come from the host. Projection only updates preferences and its scheduling
fence; it never runs reminder generation, dispatch, or model execution.
"""
from __future__ import annotations

import hashlib
from datetime import datetime

from .coach_reminders import ReminderSettings
from .sync_canonical import encode, normalize_revision, parse
from .sync_storage import SyncStorageError


KIND = "reminder_preferences"
PARTITION = "learning"
PREFERENCE_FIELDS = frozenset({
    "timezone", "followup_enabled", "quiet_enabled", "study_times",
    "followup_delay_minutes", "max_per_day", "quiet_start", "quiet_end",
})
_DEVICE_FIELDS = {"enabled", "browser_enabled"}
_ROW_FIELDS = {"owner_id", "revision", "settings_json", "updated_at"}


def _fail(category="invalid_payload"):
    raise SyncStorageError("sync_reminders_" + category)


def _identifier(value):
    if type(value) is not str or not value:
        _fail()


def _instant(value):
    if type(value) is not str:
        _fail("invalid_time")
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if result.tzinfo is None or result.utcoffset() is None:
            _fail("invalid_time")
        return result
    except (ValueError, OverflowError):
        _fail("invalid_time")


def _model(value):
    try:
        # strict=True applies to nested StudyTime values too: bools are not
        # weekday integers, and strings are not permission switches or counts.
        return ReminderSettings.model_validate(value, strict=True).model_dump(mode="json")
    except (ValueError, TypeError):
        _fail("invalid_settings")


def _preferences(value):
    if type(value) is not dict or set(value) != PREFERENCE_FIELDS:
        _fail("settings_fields")
    validated = _model(value | dict(enabled=False, browser_enabled=False))
    return {key: validated[key] for key in PREFERENCE_FIELDS}


def validate_payload(revision: dict, body: dict) -> None:
    try:
        normalized = normalize_revision(revision)
    except (ValueError, TypeError):
        _fail("invalid_revision")
    if (normalized["kind"] != KIND or normalized["schema_version"] != 1
            or normalized["operation"] not in {"put","resolve"}):
        _fail("unsupported")
    if normalized["refs"] or normalized["lineage"]:
        _fail("unexpected_dependencies")
    if type(body) is not dict or set(body) != {"owner_id", "id", "settings"}:
        _fail("payload_fields")
    _identifier(body["owner_id"])
    _identifier(body["id"])
    if body["owner_id"] != body["id"] or body["id"] != normalized["object_id"]:
        _fail("owner_identity")
    _preferences(body["settings"])
    try:
        raw = encode(body)
    except (ValueError, TypeError):
        _fail()
    descriptor = normalized["payload"]
    if (descriptor["codec"] != "json" or descriptor["byte_length"] != len(raw)
            or descriptor["sha256"] != hashlib.sha256(raw).hexdigest()):
        _fail("payload_digest")


def required_blobs(revision: dict, body: dict) -> list[dict]:
    validate_payload(revision, body)
    return []


def _stored(connection, owner):
    cursor = connection.execute("SELECT * FROM learning_coach_reminder_settings WHERE owner_id=?", (owner,))
    row = cursor.fetchone()
    if row is None:
        return None
    row = dict(zip((field[0] for field in cursor.description), row))
    if set(row) != _ROW_FIELDS or type(row["settings_json"]) is not str:
        _fail("source_fields")
    if type(row["revision"]) is not int or row["revision"] < 0:
        _fail("invalid_local_revision")
    try:
        stored = parse(row["settings_json"].encode())
    except (ValueError, TypeError):
        _fail("invalid_settings")
    expected = PREFERENCE_FIELDS | _DEVICE_FIELDS
    if type(stored) is not dict or set(stored) not in (expected, expected | {"activated_at"}):
        _fail("source_fields")
    values = _model({key: value for key, value in stored.items() if key != "activated_at"})
    activated = stored.get("activated_at", row["updated_at"])
    _instant(activated)
    return row, values, activated


def capture(runtime, connection, group, local_owner):
    _identifier(local_owner)
    if local_owner not in runtime.owner_mapping:
        _fail("owner_unmapped")
    portable = runtime.owner_mapping[local_owner]
    _identifier(portable)
    stored = _stored(connection, local_owner)
    if stored is None:
        _fail("settings_missing")
    row, values, _ = stored
    body = dict(id=portable, settings={key: values[key] for key in PREFERENCE_FIELDS})
    return runtime._record(PARTITION, connection, group, local_owner, KIND,
                           portable, body, at=row['updated_at'])


def project(connection, revision: dict, body: dict, local_owner: str, read_blob,
            *, applied_at: str) -> None:
    """Apply host-selected preferences; keep all device switches unchanged."""
    validate_payload(revision, body)
    _identifier(local_owner)
    if not connection.in_transaction:
        _fail("transaction_required")
    if connection.execute("SELECT 1 FROM local_identity WHERE id=?", (local_owner,)).fetchone() is None:
        _fail("local_owner_missing")
    applied = _instant(applied_at)
    existing = _stored(connection, local_owner)
    if existing is not None:
        row, values, activated = existing
        previous = {key: values[key] for key in PREFERENCE_FIELDS}
        if encode(previous) == encode(body["settings"]):
            return
        local_revision = row["revision"] + 1
    else:
        values = ReminderSettings().model_dump(mode="json")
        activated, local_revision = applied_at, 1
    # Compare actual instants; offset spelling and clock rollback cannot lower
    # the latest local reception boundary for newly scheduled occurrences.
    fence = connection.execute("SELECT not_before FROM sync_reminder_fence WHERE owner_id=?", (local_owner,)).fetchone()
    advance_fence = fence is None or _instant(fence[0]) < applied
    settings = values | body["settings"] | dict(activated_at=activated)
    connection.execute("""INSERT INTO learning_coach_reminder_settings (owner_id,revision,settings_json,updated_at)
        VALUES (?,?,?,?) ON CONFLICT(owner_id) DO UPDATE SET revision=excluded.revision,
        settings_json=excluded.settings_json,updated_at=excluded.updated_at""",
        (local_owner, local_revision, encode(settings).decode(), applied_at))
    if advance_fence:
        connection.execute("""INSERT INTO sync_reminder_fence (owner_id,not_before) VALUES (?,?)
            ON CONFLICT(owner_id) DO UPDATE SET not_before=excluded.not_before""", (local_owner, applied_at))
