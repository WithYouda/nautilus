"""Native assessment history cleared before its first Sync revision existed.

Schema 5 describes retained SQL facts and explicit missing private bodies. It
never invents an original Revision, pre-erasure snapshot, hash or success state.
The host authenticates fixed references and installs permanent fences first.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib

from . import sync_assessment as assessment, sync_assessment_redaction as safe, sync_submission as submission
from .sync_canonical import encode, normalize_revision, parse
from .sync_history_redaction import _fences
from .sync_storage import SyncStorageError


KINDS = safe.KINDS
PARTITION = "learning"
SCHEMA_VERSION = 5
FIELDS = {"owner_id", "id", "assessment_schema", "source_kind", "source_body", "baseline_fences", "private_dispositions"}


def fail(reason):
    raise SyncStorageError("sync_baseline_assessment_" + reason)


def _disposed(body):
    result = {}
    for raw in body["private_dispositions"]:
        safe.exact(raw, safe.DISPOSITION_FIELDS | {"body_missing"})
        if raw["body_missing"] is not True:
            fail("missing_body_marker")
        item = {key: raw[key] for key in safe.DISPOSITION_FIELDS}
        safe._disposition(item)
        key = item["source_table"], item["key"]["id"]
        if key in result:
            fail("disposition_collision")
        result[key] = item
    return result


def _retained(table, row, item):
    at = item["purged_at"]
    if row.get("purged_at") is not None and row["purged_at"] != at:
        fail("disposition_time")
    if table == "learning_verification" and row.get("purged_at") and not safe._whole(item):
        fail("whole_verification_scope")
    if table == "learning_verification" and safe._whole(item) and row["purged_at"] is None:
        fail("retained_tombstone")
    if table == "learning_question_discussion" and row.get("purged_at") and not safe._whole_discussion(item):
        fail("whole_discussion_scope")
    if table == "learning_question_discussion" and safe._whole_discussion(item) and row["purged_at"] is None:
        fail("retained_tombstone")
    if table == "learning_verification_submission" and "purged_at" in row and row["purged_at"] is None:
        fail("retained_tombstone")
    # finished_at is a retained SQL fact, not an invented purge timestamp.
    # In particular a repeated eraser may have updated it after the first fence.
    if table == "learning_discussion_turn" and row["status"] != "purged":
        fail("retained_tombstone")
    if table == "learning_practice" and (row["status"] != "purged" or row["purged_at"] is None):
        fail("retained_tombstone")
    if table in {"learning_practice_attempt", "learning_practice_run"} and row["purged_at"] is None:
        fail("retained_tombstone")
    if table == "learning_practice_run" and row["status"] != "failed":
        fail("retained_tombstone")


def validate_body(body, *, view=False):
    safe.exact(body, FIELDS)
    if (type(body["assessment_schema"]) is not int or body["assessment_schema"] != 5
            or type(body["source_kind"]) is not str or body["source_kind"] not in KINDS
            or type(body["source_body"]) is not dict or type(body["private_dispositions"]) is not list):
        fail("schema")
    assessment._id(body["owner_id"]); assessment._id(body["id"])
    if body["owner_id"] != body["source_body"].get("owner_id") or body["id"] != body["source_body"].get("id"):
        fail("object_identity")
    ids = assessment._array(assessment._id)(body["baseline_fences"])
    disposed = _disposed(body)
    if not disposed or ids != sorted(set(ids)) or set(ids) != {item["purge_id"] for item in disposed.values()}:
        fail("fence_required")
    records = safe._safe_source(body["source_kind"], body["source_body"], disposed, retained=True)
    if not view:
        for key, item in disposed.items():
            _retained(key[0], records[key][0], item)


def validate_payload(revision, body):
    if body.get('native_history') is True:
        from .sync_native_redaction import validate_payload as validate_view
        return validate_view(revision, body)
    try:
        revision = normalize_revision(revision)
    except (TypeError, ValueError):
        fail("revision")
    validate_body(body)
    if (revision["kind"] != body["source_kind"] or revision["schema_version"] != 5
            or revision["operation"] != "put" or revision["object_id"] != body["id"] or len(revision["parents"]) > 1):
        fail("revision")
    raw = encode(body)
    if revision["payload"] != dict(codec="json", byte_length=len(raw), sha256=hashlib.sha256(raw).hexdigest()):
        fail("payload_digest")


def required_blobs(revision, body):
    validate_payload(revision, body)
    return []


def represented_objects(kind, body):
    validate_body(body, view=True)
    if kind != body["source_kind"]:
        fail("kind")
    return {(kind, body["id"])} | set(safe._records(kind, body["source_body"]))


def dependencies(kind, body):
    validate_body(body, view=True)
    if kind != body["source_kind"]:
        fail("kind")
    return [(item["kind"], item["object_id"], item["role"]) for item in
            safe._logical_dependencies(kind, body["source_body"], _disposed(body))]


def _authority(body, known):
    source, kind, disposed = body["source_body"], body["source_kind"], _disposed(body)
    if set(body["baseline_fences"]) - known.keys():
        fail("fence_required")
    safe._authority(kind, source, disposed, known)
    records = safe._records(kind, source)
    # Whole-object erasers cannot be represented as a narrow title/turn mask
    # with undisposed sibling prose left in the same native source aggregate.
    if kind in {"question_discussion", "targeted_practice"} and any(
            item["lineage_path"][0]["kind"] in {"artifact", "learning_artifact", "verification", "practice", "targeted_practice", "question_discussion"}
            for item in disposed.values()) and set(records) - disposed.keys():
        fail("incomplete_closure")
    if kind == "verification":
        for fence in known.values():
            if dict(kind="verification", object_id=source["id"]) in fence["target_roots"] and set(records) - disposed.keys():
                fail("residual_body_fenced")
            for row in source["submissions"]:
                if any(root["kind"] in {"artifact", "learning_artifact"} and root["object_id"] == row["artifact_id"] for root in fence["target_roots"]):
                    key = "learning_verification_submission", row["id"]
                    if key not in disposed:
                        fail("residual_body_fenced")
    aliases = {"artifact": "learning_artifact", "verification": "learning_verification", "practice": "learning_practice",
               "targeted_practice": "learning_practice", "question_discussion": "learning_question_discussion"}
    erased = {(aliases.get(root["kind"], root["kind"]), root["object_id"]) for fence in known.values() for root in fence["target_roots"]}
    if any((kind, identifier) in erased for kind, identifier, role in dependencies(kind, body) if role == "content"):
        fail("residual_dependency_fenced")


def validate_fences(revision, body, purge_fences):
    validate_payload(revision, body)
    from .sync_native_redaction import inner
    body = inner(body)
    known = _fences(list(purge_fences.values()) if type(purge_fences) is dict else purge_fences, revision["workspace_id"])
    _authority(body, known)
    return known


def _read(c, owner, kind, identifier, portable):
    table = "learning_verification_submission" if kind == "verification_submission_source" else safe.STATE_TABLE[kind]
    fields = assessment._SAVED_SUBMISSION if kind == "verification_submission_source" else safe.STATE_FIELDS[kind]
    row = assessment._row(c, "SELECT owner_id FROM " + table + " WHERE id=?", (identifier,))
    if row is None:
        return None
    if row["owner_id"] != owner:
        fail("owner_mismatch")
    state = assessment._load(c, table, fields, "id=? AND owner_id=?", (identifier, owner))[0]
    if kind == "verification_submission_source":
        return {key: state[key] for key in submission.FIELDS if key != "owner_id"} | dict(owner_id=portable)
    source = dict(owner_id=portable, id=identifier, state=state)
    for name, (child, spec) in safe.COLLECTIONS[kind].items():
        if kind == "verification":
            where, args = (("verification_id=?", (identifier,)) if name == "submissions" else
                           ("submission_id IN (SELECT id FROM learning_verification_submission WHERE verification_id=?)", (identifier,)))
        else:
            where, args = ("discussion_id=?" if kind == "question_discussion" else "practice_id=?"), (identifier,)
        if child != "learning_discussion_turn":
            if c.execute("SELECT 1 FROM " + child + " WHERE " + where + " AND owner_id<>?", (*args, owner)).fetchone():
                fail("owner_mismatch")
            where += " AND owner_id=?"; args += (owner,)
        source[name] = sorted(assessment._load(c, child, spec, where, args), key=lambda row: row["id"])
    if kind == "question_discussion":
        if {row[1] for row in c.execute("PRAGMA table_info(learning_discussion_dependency)")} != {"discussion_id", "source_discussion_id"}:
            fail("unclassified_columns")
        source["source_discussion_ids"] = [row[0] for row in c.execute(
            "SELECT source_discussion_id FROM learning_discussion_dependency WHERE discussion_id=? ORDER BY source_discussion_id", (identifier,))]
    return source


def _schema(c, kind):
    specs = {"learning_verification_submission": assessment._SAVED_SUBMISSION} if kind == "verification_submission_source" else {
        safe.STATE_TABLE[kind]: safe.STATE_FIELDS[kind], **{table: fields for table, fields in safe.COLLECTIONS[kind].values()}}
    for table, fields in specs.items():
        assessment._load(c, table, fields, "1=0", ())
    if kind == "question_discussion" and {row[1] for row in c.execute("PRAGMA table_info(learning_discussion_dependency)")} != {"discussion_id", "source_discussion_id"}:
        fail("unclassified_columns")


def _erased_sql(table, row, item, c, owner, identifier):
    expected = dict(safe.MASKS[table])
    if table == "learning_verification":
        expected.update(challenge={}, answer_key={}, contract={"version": 0, "stop_conditions": ""})
    elif table == "learning_verification_submission":
        expected["content"] = {}
        saved = assessment._row(c, "SELECT purged_at FROM learning_verification_submission WHERE id=? AND owner_id=?", (identifier, owner))
        if saved is None or saved["purged_at"] != item["purged_at"]:
            fail("disposition_time")
    if table in {"learning_verification_evaluation", "learning_discussion_turn", "learning_practice", "learning_practice_run"}:
        expected["reason"] = "content_purged"
    for field in item["fields"]:
        if field == 'provider_snapshot' and row[field]:
            if table == 'learning_verification_evaluation':
                # Core's older artifact eraser retained model metadata. The
                # fixed fence mask removes that known snapshot on export.
                assessment._provider_snapshot(row[field])
                continue
            if table == 'learning_discussion_turn':
                from .sync_baseline_conversation import _turn_marker
                _turn_marker(row[field])
                continue
        if type(row[field]) is not type(expected[field]) or row[field] != expected[field]:
            fail("residual_private_body")
    if row.get("purged_at") is not None and row["purged_at"] != item["purged_at"]:
        fail("disposition_time")


def _linked_content(c, owner, row, session=None):
    if not row["artifact_id"]:
        return
    artifact = safe._owned(c, "learning_artifact", row["artifact_id"], owner, "content")
    raw = assessment._rows(c, "SELECT * FROM learning_raw_artifact WHERE owner_id=? AND artifact_id=? AND content_version=1", (owner, row["artifact_id"]))
    if (artifact["visibility"] == "purged" or len(raw) != 1 or raw[0]["purged_at"] or raw[0]["content"] is None
            or session is not None and raw[0]["session_id"] != session):
        fail("linked_body_unavailable")
    row["content"] = parse(raw[0]["content"].encode())


def _linked_authority(c, owner, kind, source, disposed):
    if kind not in {"question_discussion", "targeted_practice"}:
        return
    saved = safe._owned(c, "learning_verification_submission", source["state"]["submission_id"], owner)
    if any(item["lineage_path"][0]["kind"] in {"artifact", "learning_artifact"}
           and item["lineage_path"][0]["object_id"] != saved["artifact_id"] for item in disposed.values()):
        fail("artifact_scope")


def build(runtime, c, owner, kind, identifier):
    if kind not in KINDS:
        fail("kind")
    if owner not in runtime.owner_mapping:
        fail("owner_unmapped")
    portable = runtime.owner_mapping[owner]
    mapping = c.execute("SELECT workspace_owner FROM sync_owner_map WHERE local_owner=?", (owner,)).fetchone()
    if mapping is None or mapping[0] != portable:
        fail("owner_mismatch")
    source = _read(c, owner, kind, identifier, portable)
    if source is None:
        return None
    purges = getattr(runtime, "purges", None)
    if purges is None or not callable(getattr(purges, "all_fences", None)):
        fail("fence_registry_required")
    known = _fences(purges.all_fences(), runtime.workspace)
    records = safe._records(kind, source)
    candidates = {}
    for fence_id, fence in known.items():
        for item in safe._select_dispositions(runtime, kind, source, {fence_id: fence}):
            key = item["source_table"], item["key"]["id"]
            at = records[key][0].get("purged_at")
            if at is None or at == item["purged_at"]:
                candidates.setdefault(key, []).append(item)
    disposed = {key: min(items, key=lambda item: (-len(item["fields"]), encode(item))) for key, items in candidates.items()}
    device = c.execute("SELECT device_id FROM local_identity WHERE id=?", (owner,)).fetchone()
    if device is None or any(known[item["purge_id"]].get("legacy_origin") and known[item["purge_id"]]["initiator_device_id"] != device[0] for item in disposed.values()):
        fail("legacy_source_device")
    for key, item in disposed.items():
        row = records[key][0]
        _erased_sql(key[0], row, item, c, owner, key[1])
        row.update({field: deepcopy(safe.MASKS[key[0]][field]) for field in item["fields"]})
    if kind == "verification_submission_source":
        if ("learning_verification_submission", identifier) not in disposed:
            _linked_content(c, owner, source)
    elif kind == "verification":
        for row in source["submissions"]:
            if ("learning_verification_submission", row["id"]) not in disposed:
                _linked_content(c, owner, row, source["state"]["session_id"])
        for row in source["evaluations"]:
            if ("learning_verification_evaluation", row["id"]) not in disposed and row["provider_snapshot"] is not None:
                row["provider_snapshot"] = assessment._provider_snapshot(row["provider_snapshot"])
    elif kind == "question_discussion":
        for row in source["turns"]:
            if ("learning_discussion_turn", row["id"]) not in disposed:
                row["provider_snapshot"] = assessment._provider_snapshot(row["provider_snapshot"])
    body = dict(owner_id=portable, id=identifier, assessment_schema=5, source_kind=kind, source_body=source,
                baseline_fences=sorted({item["purge_id"] for item in disposed.values()}),
                private_dispositions=[item | {"body_missing": True} for _, item in sorted(disposed.items())])
    validate_body(body)
    _authority(body, known)
    _linked_authority(c, owner, kind, source, disposed)
    return body


def _project_row(table, identifier, row, item):
    value = deepcopy(row) | dict(id=identifier)
    if item is None:
        return value
    if table == "learning_verification" and safe._whole(item):
        value.update(challenge={}, answer_key={}, contract={"version": 0, "stop_conditions": ""})
    elif table == "learning_verification_submission":
        value.update(content={}, purged_at=item["purged_at"])
    if table in {"learning_verification_evaluation", "learning_discussion_turn", "learning_practice", "learning_practice_run"}:
        value["reason"] = "content_purged"
    return value


def project(c, revision, body, owner, read_blob, *, purge_fences):
    known = validate_fences(revision, body, purge_fences)
    from .sync_native_redaction import inner
    body = inner(body)
    if not c.in_transaction:
        fail("transaction_required")
    mapping = c.execute("SELECT workspace_owner FROM sync_owner_map WHERE local_owner=?", (owner,)).fetchone()
    if mapping is None or mapping[0] != body["owner_id"] or not c.execute("SELECT 1 FROM local_identity WHERE id=?", (owner,)).fetchone():
        fail("owner_mismatch")
    _schema(c, body["source_kind"])
    for logical, identifier, role in dependencies(body["source_kind"], body):
        if logical == "learning_discussion_turn":
            turn = assessment._row(c, "SELECT discussion_id FROM learning_discussion_turn WHERE id=?", (identifier,))
            if turn is None:
                fail("dependency_missing")
            safe._owned(c, "learning_question_discussion", turn["discussion_id"], owner, role)
        elif logical.startswith("learning_"):
            allowed = set(safe.MASKS) | {"learning_action", "learning_delegation", "learning_session", "learning_artifact", "learning_criterion_version", "learning_analysis_run", "learning_plan"}
            if logical not in allowed:
                fail("dependency_kind")
            safe._owned(c, logical, identifier, owner, role)
    kind, source, disposed = body["source_kind"], body["source_body"], _disposed(body)
    if kind == "verification":
        state = source["state"]
        delegation = safe._owned(c, "learning_delegation", state["delegation_id"], owner)
        if delegation["action_id"] != state["action_id"] or state["session_id"] and safe._owned(c, "learning_session", state["session_id"], owner)["delegation_id"] != state["delegation_id"]:
            fail("relationship")
    elif kind != "verification_submission_source":
        state = source["state"]
        saved = safe._owned(c, "learning_verification_submission", state["submission_id"], owner)
        evaluation = safe._owned(c, "learning_verification_evaluation", state["evaluation_id"], owner) if state["evaluation_id"] else None
        if saved["verification_id"] != state["verification_id"] or evaluation and evaluation["submission_id"] != saved["id"]:
            fail("relationship")
    _linked_authority(c, owner, kind, source, disposed)
    from .sync_purge_scope import empty, load, merge, save
    for purge_id in body["baseline_fences"]:
        scope = empty()
        scope["assessment"] = [{key: item[key] for key in safe.SCOPE_FIELDS} for item in disposed.values() if item["purge_id"] == purge_id]
        previous = load(c, purge_id, owner)
        if merge(previous, scope) != previous:
            save(c, purge_id, owner, scope)
    for key, (row, _) in safe._records(kind, source).items():
        table, identifier = key
        item = disposed.get(key)
        value = _project_row(table, identifier, row, item)
        if kind == "verification_submission_source":
            value.pop("owner_id", None)
            old = assessment._row(c, "SELECT artifact_id FROM learning_verification_submission WHERE id=?", (identifier,))
            value["artifact_id"] = old["artifact_id"] if old else None
        elif table == "learning_verification_submission" and row["artifact_id"]:
            raw = assessment._rows(c, "SELECT * FROM learning_raw_artifact WHERE owner_id=? AND artifact_id=? AND content_version=1", (owner, row["artifact_id"]))
            if len(raw) != 1 or raw[0]["session_id"] != source["state"]["session_id"]:
                fail("artifact_relationship")
            if item:
                if raw[0]["purged_at"] is None or raw[0]["content"] is not None or raw[0]["content_hash"] is not None:
                    fail("artifact_content")
            elif raw[0]["purged_at"] or raw[0]["content"] is None or parse(raw[0]["content"].encode()) != row["content"]:
                fail("artifact_content")
            value["content"] = {}
        safe._put(c, table, value, owner, item)
    if kind == "question_discussion":
        for identifier in source["source_discussion_ids"]:
            c.execute("INSERT OR IGNORE INTO learning_discussion_dependency VALUES (?,?)", (body["id"], identifier))
