"""Native safe Core history whose private text was erased before Sync existed.

Schema 5 is a first archive, not a replacement of an invented source Revision.
Its original event facts and hashes remain intact; typed dispositions describe
the actual purged SQL rows, under the host's installed permanent fences.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib

from . import sync_event_ext as ext, sync_history_redaction as redaction
from .sync_canonical import encode, normalize_revision, parse
from .sync_storage import SyncStorageError


SCHEMA_VERSION = 5
KIND = "learning_stream"
PARTITION = "learning"


def fail(reason):
    raise SyncStorageError("sync_baseline_history_" + reason)


def _v2(body):
    from .sync_learning_stream import _V2_FIELDS
    return {key: body[key] for key in _V2_FIELDS} | {"history_schema": 2}


def validate_body(body):
    from .sync_learning_stream import _V2_FIELDS, _validate_stream_v2
    redaction._exact(body, _V2_FIELDS | {"baseline_fences", "private_dispositions"} | ({"inline_dispositions"} if "inline_dispositions" in body else set()))
    if type(body["history_schema"]) is not int or body["history_schema"] != SCHEMA_VERSION:
        fail("schema")
    ext._unique_ids(body["baseline_fences"])
    if not body["baseline_fences"] or body["baseline_fences"] != sorted(body["baseline_fences"]):
        fail("fence_required")
    if type(body["private_dispositions"]) is not list or not (body["private_dispositions"] or body.get("inline_dispositions")):
        fail("dispositions_required")
    seen, purges = set(), set()
    for value in body["private_dispositions"]:
        redaction._exact(value, redaction.DISPOSITION_FIELDS)
        redaction.endpoint(value["source_table"], value["key"])
        ext._id(value["source_event_id"]); ext._id(value["purge_id"]); ext._instant(value["purged_at"])
        key = redaction._record_requirement(value)
        if key in seen:
            fail("disposition_collision")
        seen.add(key); purges.add(value["purge_id"])
        # Even without the installed fence, reject untyped or empty paths.
        path = value["lineage_path"]
        if type(path) is not list or not 2 <= len(path) <= 64:
            fail("path")
        for node in path:
            redaction._root(node)
        if path[-1] != redaction.endpoint(value["source_table"], value["key"]):
            fail("path")
    from .sync_inline_history import validate_inline
    purges.update(item["purge_id"] for item in validate_inline(body).values())
    if purges != set(body["baseline_fences"]):
        fail("fence_relationship")
    _validate_stream_v2(_v2(body), private_dispositions=body["private_dispositions"])


def validate_payload(revision, body):
    try:
        revision = normalize_revision(revision)
    except (ValueError, TypeError):
        fail("revision")
    validate_body(body)
    if (revision["kind"] != KIND or revision["schema_version"] != SCHEMA_VERSION or revision["operation"] != "put" or
            revision["object_id"] != body["id"]):
        fail("revision")
    if (body["base"] is None and revision["parents"]) or (body["base"] is not None and len(revision["parents"]) != 1):
        fail("parent_relationship")
    raw = encode(body)
    if revision["payload"] != dict(sha256=hashlib.sha256(raw).hexdigest(), byte_length=len(raw), codec="json"):
        fail("digest")


def _inline(body, fences):
    from .sync_inline_history import validate_inline
    validate_inline(body, fences)


def _logical_root(value):
    # These fixed aliases are the logical content IDs emitted by the existing
    # V2 dependency recipe, not arbitrary links inferred from JSON field names.
    aliases = {"artifact": "learning_artifact", "plan_content": "learning_plan", "module_content": "learning_module",
        "path_content": "learning_path_version", "graph_relation": "learning_outcome_relation", "graph_run": "learning_graph_run",
        "commitment_content": "learning_commitment_draft", "commitment_run": "learning_commitment_run",
        "session_feedback": "learning_session_feedback", "coach_run": "learning_coach_run",
        "verification": "learning_verification", "question_discussion": "learning_question_discussion"}
    kind, identifier = redaction._root(value)
    return aliases.get(kind, kind), identifier


def _remaining(body, fences, scopes=None, revision=None):
    _inline(body, fences)
    for record in body["private_content"]:
        table, key = record["source_table"], redaction.private_key(record["source_table"], record["row"])
        if any(redaction._matching_path(table, key, fence, {} if scopes is None else scopes[identifier]) is not None
               for identifier, fence in fences.items()):
            fail("residual_body_fenced")
    erased = {_logical_root(root) for fence in fences.values() for root in fence["target_roots"]}
    from .sync_learning_stream import _dependencies_v2
    if any((item["kind"], item["object_id"]) in erased for item in _dependencies_v2(body) if item["role"] == "content"):
        fail("residual_dependency_fenced")
    if revision is not None and erased & {_logical_root(root) for root in revision["lineage"]}:
        fail("residual_lineage_fenced")


def validate_fences(revision, body, fences):
    """Validate installed fence authority for a native authenticated member."""
    validate_payload(revision, body)
    revision = normalize_revision(revision)
    known = redaction._fences(list(fences.values()) if type(fences) is dict else fences, revision["workspace_id"])
    if set(body["baseline_fences"]) - known.keys():
        fail("fence_required")
    for value in body["private_dispositions"]:
        redaction._disposition(value, known)
    _remaining(body, known, revision=revision)
    return revision, body


def _private_row(c, owner, requirement):
    event_id, table, kind, identifier, version, _ = requirement
    if table == "learning_raw_artifact":
        key = dict(artifact_id=identifier, content_version=version, fact_event_id=event_id)
    elif table == "learning_coach_private":
        key = dict(run_id=identifier, revision=version, event_id=event_id)
    else:
        key = dict(object_id=identifier, revision=version, event_id=event_id)
        if kind is not None:
            key["kind"] = kind
    condition, params = redaction._condition(table, key, owner)
    row = c.execute("SELECT * FROM " + table + " WHERE " + condition, params).fetchone()
    if row is None:
        fail("private_unavailable")
    row = dict(row)
    redaction._exact(row, ext.PRIVATE_SOURCES[table]["fields"])
    if table == "learning_raw_artifact" and row["fact_event_id"] != event_id or "event_id" in row and row["event_id"] != event_id:
        fail("private_relationship")
    return key, row


def build(runtime, c, owner, base, events, commands, aggregate_type, aggregate_id):
    """Read only actual retained originals and their durable purge authority.

    The host already constructed portable event envelopes/commands from its
    verified current facts. No pre-erasure text or hypothetical Revision is
    accepted or synthesized by this function.
    """
    from .sync_learning_stream import _private_requirements, stream_id
    if owner not in runtime.owner_mapping:
        fail("owner_unmapped")
    if not events:
        fail("empty_events")
    purges = getattr(runtime, "purges", None)
    if purges is None or not callable(getattr(purges, "all_fences", None)):
        fail("fence_registry_required")
    known = redaction._fences(purges.all_fences(), runtime.workspace)
    scopes = {identifier: redaction._scope(runtime, fence) for identifier, fence in known.items()}
    from .sync_purge_domains import authorize_events
    authorize_events(c, owner, events, known.values())
    value = dict(owner_id=runtime.owner_mapping[owner], history_schema=SCHEMA_VERSION,
        id=stream_id(aggregate_type, aggregate_id), aggregate_type=aggregate_type, aggregate_id=aggregate_id,
        through_version=events[-1]["event"]["aggregate_version"], base=deepcopy(base), events=deepcopy(events),
        commands=deepcopy(commands), private_content=[], private_dispositions=[], baseline_fences=[])
    from .sync_inline_history import prepare_inline
    safe_events, inline, inline_fences = prepare_inline(value, known)
    value['events']=safe_events
    if inline:value['inline_dispositions']=inline
    by_event = {entry["event"]["event_id"]: entry["event"] for entry in events}
    for requirement in _private_requirements(events):
        event_id, table, _, _, _, _ = requirement
        key, row = _private_row(c, owner, requirement)
        if table == "learning_raw_artifact":
            event = by_event[event_id]
            payload = parse(event["payload_json"].encode())
            if (row["privacy"] != "private" or row["created_at"] != event["occurred_at"] or
                    payload.get("session_id", row["session_id"]) != row["session_id"]):
                fail("private_relationship")
        content = "content" if table == "learning_raw_artifact" else "content_json"
        if row["purged_at"] is None:
            row.pop("owner_id")
            value["private_content"].append(dict(source_table=table, source_event_id=event_id, row=row))
            continue
        ext._instant(row["purged_at"])
        if row[content] is not None or row["content_hash"] is not None:
            fail("purged_private_body")
        candidates = []
        for identifier, fence in known.items():
            path = redaction._matching_path(table, key, fence, scopes[identifier])
            if path is not None:
                candidates.append((identifier, path))
        if not candidates:
            fail("fence_required")
        identifier, path = min(candidates, key=lambda item: encode(list(item)))
        value["private_dispositions"].append(dict(source_table=table, source_event_id=event_id, key=key,
            purge_id=identifier, purged_at=row["purged_at"], lineage_path=deepcopy(path)))
    value["private_dispositions"].sort(key=lambda item: encode(list(redaction._record_requirement(item))))
    value["baseline_fences"] = sorted({item["purge_id"] for item in value["private_dispositions"]} | inline_fences)
    validate_body(value)
    _remaining(value, known, scopes)
    return value


def logical_dependencies(body):
    from .sync_learning_stream import _dependencies_v2
    validate_body(body)
    return _dependencies_v2(body)


dependencies = logical_dependencies


def represented_objects(body):
    from .sync_learning_stream import _represented_v2
    validate_body(body)
    return _represented_v2(_v2(body))


def required_blobs(revision, body):
    validate_payload(revision, body)
    return []


def remember_scope(c,body,owner):
    # These exact paths were authenticated against installed fences above.
    # Later ordinary purge facts in the same baseline group may refer to a
    # derived draft whose private source appeared in this earlier member.
    from .sync_purge_scope import load, save, merge, empty
    for identifier in body['baseline_fences']:
        scoped=empty()
        scoped['private']=[{key:item[key] for key in ('source_table','key','lineage_path')}
            for item in body['private_dispositions'] if item['purge_id']==identifier]
        save(c,identifier,owner,merge(load(c,identifier,owner),scoped))


def project(c, revision, body, owner, read_blob, *, purge_fences):
    """SQL-only first projection, retaining facts and applying real tombstones."""
    revision, body = validate_fences(revision, body, purge_fences)
    if not c.in_transaction:
        fail("transaction_required")
    ext._id(owner)
    mapping = c.execute("SELECT workspace_owner FROM sync_owner_map WHERE local_owner=?", (owner,)).fetchone()
    if mapping is None or mapping[0] != body["owner_id"] or c.execute("SELECT 1 FROM local_identity WHERE id=?", (owner,)).fetchone() is None:
        fail("owner_mismatch")
    remember_scope(c,body,owner)
    from .sync_learning_stream import _project_stream_v2
    known = redaction._fences(list(purge_fences.values()) if type(purge_fences) is dict else purge_fences, revision["workspace_id"])
    _project_stream_v2(c, revision, body, owner, private_dispositions=body["private_dispositions"], purge_fences=known.values())
    from .sync_inline_history import finish_inline
    finish_inline(c,body,owner)
