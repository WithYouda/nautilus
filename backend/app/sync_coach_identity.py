"""Coach conversation role history; no grants, preferences or execution state.

Main-store conversation ownership is a host-validated organization reference.
The adapter only writes learning_coach_conversation inside the caller's SQL
transaction. Permanent erasure requires the host's fence, never an active put.
"""
from __future__ import annotations

import hashlib
import sqlite3

from .sync_assessment import _id, _nullable, _row, _rows, _s, _shape
from .sync_canonical import encode, normalize_revision
from .sync_storage import SyncStorageError


KINDS = frozenset({"coach_conversation_role"})
PARTITION = "learning"
SCHEMA_VERSION = 2
_COLUMNS = {"owner_id", "conversation_id", "role_version", "created_at", "updated_at", "purged_at"}


def _fail(code="invalid_payload"):
    raise SyncStorageError("sync_coach_identity_" + code)


def _version(value):
    if type(value) is not int or value != 1:
        _fail("role_version")
    return value


_BODY = _shape({"owner_id": _id, "id": _id, "conversation_id": _id, "role_version": _version,
    "created_at": _s, "updated_at": _s, "purged_at": _nullable(_s)})


def _schema(c):
    if {row[1] for row in c.execute("PRAGMA table_info(learning_coach_conversation)")} != _COLUMNS:
        _fail("unclassified_columns")


def _mapping(c, owner, workspace_owner):
    row = c.execute("SELECT workspace_owner FROM sync_owner_map WHERE local_owner=?", (owner,)).fetchone()
    if row is None or row[0] != workspace_owner:
        _fail("owner_mismatch")


def _validate(kind, body):
    if kind not in KINDS:
        _fail("unsupported")
    _BODY(body)
    if body["id"] != body["conversation_id"]:
        _fail("object_identity")
    if body["purged_at"] is not None:
        _fail("purged_content")


def snapshot(c, kind, object_id, workspace_owner):
    """The portable object ID is the existing main-store conversation ID."""
    if kind not in KINDS:
        _fail("unsupported")
    _schema(c)
    rows = _rows(c, "SELECT owner_id,conversation_id,role_version,created_at,updated_at,purged_at FROM learning_coach_conversation WHERE conversation_id=?", (object_id,))
    if not rows:
        return None
    if len(rows) != 1:
        _fail("owner_mismatch")
    row = rows[0]
    _mapping(c, row["owner_id"], workspace_owner)
    body = row | {"owner_id": workspace_owner, "id": object_id}
    _validate(kind, body)
    encode(body)
    return body


def validate_payload(revision, body):
    try:
        revision = normalize_revision(revision)
        if revision["schema_version"] != SCHEMA_VERSION or revision["operation"] not in {"put", "resolve"}:
            _fail("unsupported")
        _validate(revision["kind"], body)
        if revision["object_id"] != body["id"]:
            _fail("object_identity")
        raw = encode(body)
        if revision["payload"] != {"sha256": hashlib.sha256(raw).hexdigest(), "byte_length": len(raw), "codec": "json"}:
            _fail("payload_digest")
    except SyncStorageError:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        _fail()


def dependencies(kind, body):
    _validate(kind, body)
    return [("conversation", body["conversation_id"], "organization")]


def represented_objects(kind, body):
    _validate(kind, body)
    return sorted({(kind, body["id"]), ("learning_coach_conversation", body["conversation_id"])})


def required_blobs(revision, body):
    validate_payload(revision, body)
    return []


def project(c, revision, body, local_owner, read_blob):
    validate_payload(revision, body)
    if not c.in_transaction:
        _fail("transaction_required")
    _schema(c)
    _id(local_owner)
    _mapping(c, local_owner, body["owner_id"])
    if c.execute("SELECT 1 FROM local_identity WHERE id=?", (local_owner,)).fetchone() is None:
        _fail("local_owner_missing")
    # The main store has a globally unique conversation ID. A second local
    # owner cannot claim that same identity through this composite-key table.
    if c.execute("SELECT 1 FROM learning_coach_conversation WHERE conversation_id=? AND owner_id<>?", (body["conversation_id"], local_owner)).fetchone():
        _fail("owner_mismatch")
    previous = _row(c, "SELECT owner_id,conversation_id,role_version,created_at,updated_at,purged_at FROM learning_coach_conversation WHERE owner_id=? AND conversation_id=?", (local_owner, body["conversation_id"]))
    if previous:
        if previous["purged_at"] is not None:
            _fail("purged_content")
        if any(previous[key] != body[key] for key in ("conversation_id", "role_version", "created_at")):
            _fail("immutable_content")
        if previous["updated_at"] != body["updated_at"]:
            c.execute("UPDATE learning_coach_conversation SET updated_at=? WHERE owner_id=? AND conversation_id=?", (body["updated_at"], local_owner, body["conversation_id"]))
        return
    try:
        c.execute("INSERT INTO learning_coach_conversation(owner_id,conversation_id,role_version,created_at,updated_at,purged_at) VALUES (?,?,?,?,?,NULL)",
            (local_owner, body["conversation_id"], body["role_version"], body["created_at"], body["updated_at"]))
    except sqlite3.IntegrityError:
        _fail("sql_relationship")
