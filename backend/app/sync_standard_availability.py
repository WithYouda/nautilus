"""Portable standard retirement facts, separate from immutable standards."""
import hashlib

from .sync_assessment import _enum, _id, _row, _shape
from .sync_canonical import encode, normalize_revision
from .sync_storage import SyncStorageError


KINDS = frozenset({"criterion_availability"})
PARTITION = "learning"
SCHEMA_VERSION = 1
TABLE = "learning_criterion_availability"
COLUMNS = {"owner_id", "criterion_id", "reason", "changed_at"}
BODY = {"owner_id": _id, "id": _id, "reason": _enum("retired", "invalidated"), "changed_at": _id}


def fail(reason):
    raise SyncStorageError("sync_standard_availability_" + reason)


def _schema(c):
    if {row[1] for row in c.execute("PRAGMA table_info(learning_criterion_availability)")} != COLUMNS:
        fail("unclassified_columns")


def _mapping(c, owner, portable):
    row = c.execute("SELECT workspace_owner FROM sync_owner_map WHERE local_owner=?", (owner,)).fetchone()
    if row is None or row[0] != portable:
        fail("owner_mismatch")


def _criterion(c, identifier, owner):
    row = c.execute("SELECT owner_id FROM learning_criterion_version WHERE id=?", (identifier,)).fetchone()
    if row is None:
        fail("dependency_missing")
    if row[0] != owner:
        fail("owner_mismatch")


def _validate(kind, body):
    if kind not in KINDS:
        fail("kind")
    _shape(BODY)(body)


def snapshot(c, kind, object_id, workspace_owner):
    if kind not in KINDS:
        fail("kind")
    _id(object_id)
    _schema(c)
    row = _row(c, "SELECT * FROM learning_criterion_availability WHERE criterion_id=?", (object_id,))
    if row is None:
        return None
    _mapping(c, row["owner_id"], workspace_owner)
    _criterion(c, object_id, row["owner_id"])
    body = dict(owner_id=workspace_owner, id=object_id, reason=row["reason"], changed_at=row["changed_at"])
    _validate(kind, body)
    return body


def validate_payload(revision, body):
    revision = normalize_revision(revision)
    _validate(revision["kind"], body)
    if revision["schema_version"] != 1 or revision["operation"] not in {"put", "resolve"}:
        fail("schema")
    raw = encode(body)
    if revision["object_id"] != body["id"] or revision["payload"] != dict(
            sha256=hashlib.sha256(raw).hexdigest(), byte_length=len(raw), codec="json"):
        fail("payload_digest")


def required_blobs(revision, body):
    validate_payload(revision, body)
    return []


def dependencies(kind, body):
    _validate(kind, body)
    return [("learning_criterion_version", body["id"], "organization")]


def represented_objects(kind, body):
    _validate(kind, body)
    return {(kind, body["id"]), (TABLE, body["id"])}


def project(c, revision, body, local_owner, read_blob):
    validate_payload(revision, body)
    if not c.in_transaction:
        fail("transaction_required")
    _schema(c)
    _mapping(c, local_owner, body["owner_id"])
    if c.execute("SELECT 1 FROM local_identity WHERE id=?", (local_owner,)).fetchone() is None:
        fail("local_owner_missing")
    _criterion(c, body["id"], local_owner)
    old = _row(c, "SELECT * FROM learning_criterion_availability WHERE criterion_id=?", (body["id"],))
    if old and old["owner_id"] != local_owner:
        fail("owner_mismatch")
    if old and (old["reason"], old["changed_at"]) == (body["reason"], body["changed_at"]):
        return
    # Version-graph selection belongs to the host. Timestamps are facts and
    # never decide which concurrent retirement state is projected.
    c.execute("""INSERT INTO learning_criterion_availability(owner_id,criterion_id,reason,changed_at)
        VALUES (?,?,?,?) ON CONFLICT(criterion_id) DO UPDATE SET
        reason=excluded.reason,changed_at=excluded.changed_at""",
        (local_owner, body["id"], body["reason"], body["changed_at"]))
