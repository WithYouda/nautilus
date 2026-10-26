"""Structure-only verification identity for first-history dependency ordering.

An identity carries no private challenge or invented intermediate state. A
missing SQL row can only be seeded from its host-verified complete verification
companion in the same atomic group. The host owns that group-membership check.
"""
import hashlib
import sqlite3

from . import sync_assessment as assessment
from .sync_canonical import encode, normalize_revision
from .sync_storage import SyncStorageError


KINDS = frozenset({"verification_identity"})
PARTITION = "learning"
SCHEMA_VERSION = 1
STRUCTURE = {"action_id": assessment._id, "delegation_id": assessment._id,
    "session_id": assessment._nullable(assessment._id), "mode": assessment._enum("ai_challenge", "user_material"),
    "created_at": assessment._s}
BODY = {"id": assessment._id, "owner_id": assessment._id, **STRUCTURE}


def fail(reason):
    raise SyncStorageError("sync_verification_identity_" + reason)


def _schema(c):
    expected = {"id", "owner_id"} | {assessment._JSON_COLUMNS.get(field, field) for field in assessment._VERIFICATION}
    if {row[1] for row in c.execute("PRAGMA table_info(learning_verification)")} != expected:
        fail("unclassified_columns")


def _mapping(c, owner, portable):
    row = c.execute("SELECT workspace_owner FROM sync_owner_map WHERE local_owner=?", (owner,)).fetchone()
    if row is None or row[0] != portable:
        fail("owner_mismatch")


def _validate(kind, body):
    if kind not in KINDS:
        fail("kind")
    assessment._shape(BODY)(body)


def snapshot(c, kind, object_id, workspace_owner):
    if kind not in KINDS:
        fail("kind")
    assessment._id(object_id)
    _schema(c)
    fields = ",".join(BODY)
    row = assessment._row(c, "SELECT " + fields + " FROM learning_verification WHERE id=?", (object_id,))
    if row is None:
        return None
    _mapping(c, row["owner_id"], workspace_owner)
    body = row | dict(owner_id=workspace_owner)
    _validate(kind, body)
    _structure(c, body, row["owner_id"])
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


def represented_objects(kind, body):
    _validate(kind, body)
    return {(kind, body["id"]), ("learning_verification", body["id"])}


def dependencies(kind, body):
    _validate(kind, body)
    return [(logical, body[field], "organization") for field, logical in (
        ("action_id", "learning_action"), ("delegation_id", "learning_delegation"), ("session_id", "learning_session"))
        if body[field] is not None]


def _structure(c, body, owner):
    rows = {}
    for table, identifier, _role in dependencies("verification_identity", body):
        row = assessment._row(c, "SELECT * FROM " + table + " WHERE id=?", (identifier,))
        if row is None:
            fail("dependency_missing")
        if row["owner_id"] != owner:
            fail("owner_mismatch")
        rows[table] = row
    if (rows["learning_delegation"]["action_id"] != body["action_id"]
            or body["session_id"] is not None and rows["learning_session"]["delegation_id"] != body["delegation_id"]):
        fail("relationship")


def _companion(revision, body, companion):
    if companion is None:
        fail("companion_required")
    if type(companion) is not dict or set(companion) not in (
            {"revision", "body"}, {"revision", "body", "proof", "fences"}, {"revision", "body", "fences"}):
        fail("companion_fields")
    metadata = normalize_revision(companion["revision"])
    if metadata["kind"] != "verification" or metadata["workspace_id"] != revision["workspace_id"]:
        fail("companion_revision")
    private = companion["body"]
    if metadata["schema_version"] == 1:
        if set(companion) != {"revision", "body"}:
            fail("companion_fields")
        assessment.validate_payload(metadata, private)
        source, disposition = private, None
    elif metadata["schema_version"] == 3:
        if set(companion) != {"revision", "body", "proof", "fences"} or type(companion["fences"]) is not list:
            fail("companion_fields")
        if private.get('native_history') is True:
            from . import sync_native_redaction, sync_baseline_assessment as native
            sync_native_redaction.validate_replacement(metadata, private, companion['proof'], companion['fences'])
            source = private['source_body']
            disposition = native._disposed(private).get(('learning_verification',source['id']))
        else:
            from . import sync_assessment_redaction as safe
            safe.validate_replacement(metadata, private, companion["proof"], companion["fences"])
            source = private["source_body"]
            disposition = safe._disposed(private).get(("learning_verification", source["id"]))
    elif metadata['schema_version']==5:
        if set(companion)!={'revision','body','fences'}:fail('companion_fields')
        from . import sync_baseline_assessment as native
        native.validate_fences(metadata,private,companion['fences'])
        source=private['source_body']
        disposition=native._disposed(private).get(('learning_verification',source['id']))
    else:
        fail("companion_schema")
    if source["owner_id"] != body["owner_id"]:
        fail("owner_mismatch")
    if source["id"] != body["id"] or any(source["state"][field] != body[field] for field in STRUCTURE):
        fail("companion_identity")
    if private.get('native_history') is True:
        return native._project_row('learning_verification',source['id'],source['state'],disposition)
    if metadata["schema_version"] == 3:
        return safe._sql_row("learning_verification", source["id"], source["state"], disposition)
    if metadata['schema_version']==5:
        return native._project_row('learning_verification',source['id'],source['state'],disposition)
    return dict(id=source["id"], **source["state"])


def project(c, revision, body, local_owner, read_blob, *, companion=None):
    revision = normalize_revision(revision)
    validate_payload(revision, body)
    if not c.in_transaction:
        fail("transaction_required")
    _schema(c)
    _mapping(c, local_owner, body["owner_id"])
    if c.execute("SELECT 1 FROM local_identity WHERE id=?", (local_owner,)).fetchone() is None:
        fail("local_owner_missing")
    _structure(c, body, local_owner)
    old = assessment._row(c, "SELECT * FROM learning_verification WHERE id=?", (body["id"],))
    if old:
        if old["owner_id"] != local_owner:
            fail("owner_mismatch")
        if any(old[field] != body[field] for field in STRUCTURE):
            fail("immutable_structure")
        return
    values = dict(owner_id=local_owner, **assessment._values(_companion(revision, body, companion)))
    try:
        c.execute("INSERT INTO learning_verification (" + ",".join(values) + ") VALUES (" +
            ",".join("?" for _ in values) + ")", tuple(values.values()))
    except sqlite3.Error as error:
        raise SyncStorageError("sync_verification_identity_projection_failed") from error
