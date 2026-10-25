"""Sync V3 adapter for immutable, fully finished manual clock periods.

The open period, clock revision and idempotency requests belong to this device.
The host supplies its verified owner mapping and transaction; reception only
inserts historical SQL rows and never invokes the clock service.
"""
from __future__ import annotations

import hashlib
from datetime import datetime

from .sync_canonical import encode, normalize_revision, parse
from .sync_storage import SyncStorageError


KIND = "study_clock_period"
PARTITION = "learning"
_PERIOD_FIELDS = {"id", "owner_id", "status", "started_at", "finished_at"}
_INTERVAL_FIELDS = {"id", "period_id", "started_at", "ended_at"}


def _fail(category="invalid_payload"):
    # Remote content and identifiers must not appear in error messages.
    raise SyncStorageError("sync_clock_" + category)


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


def _fields(value, expected):
    if type(value) is not dict or set(value) != expected:
        _fail("payload_fields")


def _validate_body(body):
    _fields(body, _PERIOD_FIELDS | {"intervals"})
    _identifier(body["owner_id"])
    _identifier(body["id"])
    if type(body["status"]) is not str or body["status"] != "finished":
        _fail("unsupported")
    start, finish = _instant(body["started_at"]), _instant(body["finished_at"])
    if finish < start:
        _fail("time_relationship")
    intervals = body["intervals"]
    if type(intervals) is not list or not intervals:
        _fail("interval_relationship")
    seen = set()
    bounds = []
    for interval in intervals:
        _fields(interval, _INTERVAL_FIELDS)
        _identifier(interval["id"])
        _identifier(interval["period_id"])
        if interval["id"] in seen or interval["period_id"] != body["id"]:
            _fail("interval_relationship")
        seen.add(interval["id"])
        low, high = _instant(interval["started_at"]), _instant(interval["ended_at"])
        # The current source schema also constrains the saved timestamp text.
        if low < start or high < low or high > finish or interval["ended_at"] < interval["started_at"]:
            _fail("time_relationship")
        bounds.append((low, high))
    bounds.sort()
    if bounds[0][0] != start or any(a[1] > b[0] for a, b in zip(bounds, bounds[1:])):
        _fail("time_relationship")


def validate_payload(revision: dict, body: dict) -> None:
    """Accept only the schema-1 put aggregate with no evidence dependencies."""
    try:
        normalized = normalize_revision(revision)
    except (ValueError, TypeError):
        _fail("invalid_revision")
    if (normalized["kind"] != KIND or normalized["schema_version"] != 1
            or normalized["operation"] != "put"):
        _fail("unsupported")
    if normalized["refs"] or normalized["lineage"]:
        _fail("unexpected_dependencies")
    _validate_body(body)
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
    validate_payload(revision, body)
    return []


def _row(connection, sql, params):
    cursor = connection.execute(sql, params)
    row = cursor.fetchone()
    return None if row is None else dict(zip((field[0] for field in cursor.description), row))


def _intervals(connection, period_id):
    cursor = connection.execute("SELECT * FROM study_clock_interval WHERE period_id=? ORDER BY started_at,id", (period_id,))
    names = [field[0] for field in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def _check_history(runtime, connection, period_id, body):
    store = runtime.stores[PARTITION]
    for head in store.heads(KIND, period_id):
        row = connection.execute("SELECT revision_cipher FROM sync_revision WHERE revision_id=?", (head,)).fetchone()
        if row is None:
            _fail("history_unavailable")
        revision = parse(store.cipher.open(row[0]))
        row = connection.execute("SELECT content_cipher FROM sync_payload WHERE sha256=?", (revision["payload"]["sha256"],)).fetchone()
        if row is None:
            _fail("history_unavailable")
        previous = parse(store.cipher.open(row[0]))
        validate_payload(revision, previous)
        # Portable owner names are permission mappings, not clock facts.
        previous.pop("owner_id")
        # Interval identities and timestamps are facts; list order is derived.
        previous["intervals"] = sorted(previous["intervals"], key=lambda item: item["id"])
        current = body | dict(intervals=sorted(body["intervals"], key=lambda item: item["id"]))
        if encode(previous) != encode(current):
            _fail("immutable_content")


def capture(runtime, connection, group, period_id):
    """Capture after all period/interval writes in their existing transaction.

    Closing an interval in a still-open period is deliberately not exported by
    this adapter. Its later device-ownership adaptation remains separate work.
    """
    row = _row(connection, "SELECT * FROM study_clock_period WHERE id=?", (period_id,))
    if row is None:
        _fail("history_deleted")
    _fields(row, _PERIOD_FIELDS)
    intervals = _intervals(connection, period_id)
    for interval in intervals:
        _fields(interval, _INTERVAL_FIELDS)
    body = {key: value for key, value in row.items() if key != "owner_id"}
    body["intervals"] = intervals
    _check_history(runtime, connection, period_id, body)
    if row["status"] in {"running", "paused"}:
        return None
    if any(interval["ended_at"] is None for interval in intervals):
        _fail('finished_interval_incomplete')
    _validate_body(row | dict(intervals=intervals))
    return runtime._record(PARTITION, connection, group, row["owner_id"], KIND,
                           period_id, body, at=row["finished_at"])


def project(connection, revision: dict, body: dict, local_owner: str, read_blob) -> None:
    """Insert facts, or verify a replay, inside the host-owned transaction."""
    validate_payload(revision, body)
    _identifier(local_owner)
    if not connection.in_transaction:
        _fail("transaction_required")
    if connection.execute("SELECT 1 FROM local_identity WHERE id=?", (local_owner,)).fetchone() is None:
        _fail("local_owner_missing")
    expected = {key: value for key, value in body.items() if key != "intervals"}
    expected["owner_id"] = local_owner
    existing = _row(connection, "SELECT * FROM study_clock_period WHERE id=?", (body["id"],))
    if existing is not None:
        if existing["owner_id"] != local_owner:
            _fail("owner_mismatch")
        saved_intervals = sorted(_intervals(connection, body["id"]), key=lambda row: row["id"])
        incoming_intervals = sorted(body["intervals"], key=lambda row: row["id"])
        if existing != expected or saved_intervals != incoming_intervals:
            _fail("immutable_content")
        return
    # Preflight interval identities too, before inserting the aggregate.
    for interval in body["intervals"]:
        prior = _row(connection, """SELECT p.owner_id FROM study_clock_interval i
            JOIN study_clock_period p ON p.id=i.period_id WHERE i.id=?""", (interval["id"],))
        if prior is not None:
            _fail("owner_mismatch" if prior["owner_id"] != local_owner else "immutable_content")
    connection.execute("""INSERT INTO study_clock_period (id,owner_id,status,started_at,finished_at)
        VALUES (?,?,'finished',?,?)""", (body["id"], local_owner, body["started_at"], body["finished_at"]))
    connection.executemany("""INSERT INTO study_clock_interval (id,period_id,started_at,ended_at)
        VALUES (?,?,?,?)""", [(i["id"], i["period_id"], i["started_at"], i["ended_at"]) for i in body["intervals"]])
