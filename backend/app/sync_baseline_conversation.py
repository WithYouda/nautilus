"""Native first archives of actual pre-Sync erased chat/reading SQL facts.

There is no invented source Revision, replacement proof, snapshot, or original
completion state. Fixed unavailable_fields describe facts the old erasers
overwrote. The host installs the fences/scopes, validates references and owns
atomic groups, selection and subsequent normal revisions.
"""
from copy import deepcopy
import hashlib

from . import sync_conversation as chat, sync_conversation_redaction as safe, sync_reading as reading
from .sync_canonical import encode, normalize_revision, parse
from .sync_event_ext import _instant
from .sync_history_redaction import _fences, _root
from .sync_storage import SyncStorageError


KINDS = safe.KINDS | {"reading_state"}
SCHEMA_VERSION = 5
FIELDS = {"owner_id", "id", "conversation_schema", "source_kind", "source_body", "baseline_fences", "private_dispositions"}
DISPOSITION = safe.DISPOSITION_FIELDS | {"unavailable_fields"}
UNAVAILABLE = {
    "ai_run": ["error_message", "finished_at", "snapshot", "status", "updated_at"],
    "message": ["content", "reasoning_content", "status", "updated_at"],
    "context_snapshot": ["payload", "summary"],
    "conversation_title_run": ["error_message", "finished_at", "generated_title", "input_message_ids", "snapshot", "status", "updated_at"],
    "conversation": ["title", "title_generated_at", "title_revision", "title_source", "updated_at"],
}
READING_FIELDS = {"id", "owner_id", "scope_kind", "scope_id", "state", "reading_schema", "baseline_fences",
    "material_tombstones", "message_tombstones", "private_dispositions"}
READING_DISPOSITION = {"purge_id", "lineage_path", "unavailable_fields"}


def fail(reason):
    raise SyncStorageError("sync_baseline_conversation_" + reason)


def _exact(value, fields):
    if type(value) is not dict or set(value) != set(fields):
        fail("fields")


def _ids(values, *, nonempty=False):
    chat._array(chat._id)(values)
    if values != sorted(set(values)) or nonempty and not values:
        fail("identifiers")


def _marker(value):
    """Only real eraser metadata; no model, Python, source or teaching text."""
    if type(value) is not dict or set(value) - {"reply", "branch_origin", "branch_merge", "branch_material_version_ids", "source_scope", "coach_source_purged"}:
        fail("snapshot")
    scope = value.get("source_scope")
    chat._shape({"purged": lambda v: v if v is True else fail("snapshot"), "material_ids": chat._array(chat._id)}, optional={"material_ids"})(scope)
    if "coach_source_purged" in value and value["coach_source_purged"] is not True:
        fail("snapshot")
    if "branch_material_version_ids" in value:
        ids = chat._array(chat._id)(value["branch_material_version_ids"])
        if len(ids) != len(set(ids)):
            fail("snapshot")
    metadata = safe._metadata(value)
    allowed = {key: item for key, item in value.items() if key not in {"source_scope", "coach_source_purged", "branch_material_version_ids"}}
    if metadata != allowed:
        fail("snapshot")
    return value


def _export_marker(value):
    # Real branch constructors retain a typed device-local model_config_copy.
    # Reuse the existing validator/filter instead of exporting that grant.
    value = deepcopy(value)
    for field in ("branch_origin", "branch_merge"):
        if field in value:
            value[field] = chat.export_extension(field, value[field])
    return _marker(value)


def _turn_marker(value):
    """The discussion eraser retains different, explicitly typed reply IDs."""
    if type(value) is not dict or set(value) - {"reply", "branch_origin", "branch_merge", "branch_material_version_ids", "source_scope"}:
        fail("turn_snapshot")
    chat._shape({"purged": lambda v: v if v is True else fail("turn_snapshot"), "material_ids": chat._array(chat._id)}, optional={"material_ids"})(value.get("source_scope"))
    if "reply" in value:
        fields = {"schema_version": chat._i, "question_id": chat._id, "question_version_id": chat._id,
            "history_turn_ids": chat._array(chat._id), **{key: chat.NID for key in ("parent_turn_id", "retry_of", "requested_parent", "edit_of")}}
        chat._shape(fields, optional=set(fields))(value["reply"])
    if "branch_origin" in value:
        chat._shape({key: chat._id for key in ("discussion_id", "turn_id", "source_turn_id")}, optional={"source_turn_id"})(value["branch_origin"])
    if "branch_merge" in value:
        chat._shape({"parents": chat._array(chat._shape({"id": chat._id, "source_id": chat._id}))})(value["branch_merge"])
    if "branch_material_version_ids" in value:
        chat._array(chat._id)(value["branch_material_version_ids"])
    return value


def _spec(kind, table):
    fields = sorted(safe.MASKS[table])
    unavailable = UNAVAILABLE[table]
    if table == "conversation_title_run":
        fields = sorted([*fields, "input_message_ids"])
    if kind == "conversation" and table == "ai_run":
        fields, unavailable = ["snapshot"], ["snapshot"]
    return fields, unavailable


def _records(kind, source):
    result = safe._records(kind, source, 2)
    if kind == "conversation":
        for row in source["erased_runs"]:
            key = "ai_run", row["id"]
            if key in result:
                fail("duplicate_identity")
            result[key] = row, {"id": chat._id, "conversation_id": chat._id, "snapshot": _marker}
    return result


def _path(item, fence):
    path = item["lineage_path"]
    if type(path) is not list or not 2 <= len(path) <= 64:
        fail("path")
    for node in path:
        _root(node)
    root = path[0]
    if root and root["kind"] == "conversation_title_run":
        if (root not in fence["target_roots"] or item["source_table"] != "conversation_title_run" or
                root["object_id"] != item["key"]["id"] or item["lineage_path"] != [root, safe.endpoint("conversation_title_run", root["object_id"]) ]):
            fail("path")
    else:
        safe._path(item["lineage_path"], item["source_table"], item["key"]["id"], fence)


def _disposed(body, fences=None, *, view=False):
    result = {}
    for item in body["private_dispositions"]:
        _exact(item, DISPOSITION)
        _exact(item["key"], {"id"})
        table, identifier = item["source_table"], item["key"]["id"]
        safe.endpoint(table, identifier); chat._id(item["purge_id"]); _instant(item["purged_at"])
        added = view and item["unavailable_fields"] == [] and item["fields"] == sorted(safe.MASKS[table])
        if not added and (item["fields"], item["unavailable_fields"]) != _spec(body["source_kind"], table):
            fail("mask")
        if fences is not None:
            if item["purge_id"] not in fences:
                fail("fence_required")
            _path(item, fences[item["purge_id"]])
        elif type(item["lineage_path"]) is not list or not item["lineage_path"] or item["lineage_path"][-1] != safe.endpoint(table, identifier):
            fail("path")
        key = table, identifier
        if key in result:
            fail("disposition_collision")
        result[key] = item
    return result


def _source(body, *, view=False):
    kind, source = body["source_kind"], body["source_body"]
    disposed = _disposed(body, view=view)
    records = _records(kind, source)
    if set(disposed) - records.keys():
        fail("disposition_scope")
    for key, (row, checks) in records.items():
        checks = dict(checks)
        table = key[0]
        if kind == "conversation" and table == "conversation":
            checks.update(erased_runs=chat._array(chat._shape({"id": chat._id, "conversation_id": chat._id, "snapshot": _marker})),
                origins=chat._array(chat._shape({"run_id": chat._id, "origin": lambda v: safe._metadata({"branch_origin": v})["branch_origin"]})),
                merges=chat._array(chat._shape({"run_id": chat._id, "merge": lambda v: safe._metadata({"branch_merge": v})["branch_merge"]})))
        if key in disposed:
            added = view and disposed[key]["unavailable_fields"] == []
            if not added and table in {"ai_run", "message", "conversation_title_run"} and "updated_at" in row and disposed[key]["purged_at"] != row["updated_at"]:
                fail("purged_facts")
            if table == "ai_run":
                checks["snapshot"] = _marker
            elif table == "conversation_title_run":
                checks["snapshot"] = lambda v: v if type(v) is dict and not v else fail("snapshot")
        if kind == "ordinary_answer" and table == "ai_run":
            checks.update(messages=lambda v: v, context=lambda v: v)
        chat._shape(checks)(row)
        if key in disposed:
            added = view and disposed[key]["unavailable_fields"] == []
            if table == "message" and (row["content"] or row["reasoning_content"] or not added and row["status"] != "canceled"):
                fail("residual_body_fenced")
            if table == "context_snapshot" and (row["summary"] or row["payload"]):
                fail("residual_body_fenced")
            if table == "conversation_title_run" and ((not added and (row["status"] != "superseded" or row["error_kind"] != "content_purged" or row["input_message_ids"])) or
                    row["error_message"] is not None or row["generated_title"] is not None):
                fail("residual_body_fenced")
            if table == "conversation" and (row["title"] != "" if added else row["title_source"] != "placeholder" or row["title_generated_at"] is not None or row["title"] not in {"新的学习对话", "学习教练"}):
                fail("residual_body_fenced")
    if kind == "conversation":
        chat._title_proof(source["title_proof"])
        if source["title_proof"]["kind"] not in ({"question", "merge"} if source["title_source"] == "fallback" else {source["title_source"]}):
            fail("title_proof")
        for field, identity in (("links", "id"), ("origins", "run_id"), ("merges", "run_id"), ("erased_runs", "id")):
            chat._unique(source[field], identity)
        if (any(row["conversation_id"] != source["id"] for row in [*source["links"], *source["erased_runs"]]) or
                sum(row["link_role"] == "primary" for row in source["links"]) > 1 or
                any(("ai_run", row["id"]) not in disposed for row in source["erased_runs"])):
            fail("conversation_relationship")
        primary = [row for row in source["links"] if row["link_role"] == "primary"]
        if source["context_scope"] in {"task", "plan"} and (not primary or primary[0]["target_type"] != ("task" if source["context_scope"] == "task" else "goal")):
            fail("conversation_relationship")
        return
    if kind == "conversation_title_run":
        if ("conversation_title_run", source["id"]) not in disposed:
            fail("purged_marker_required")
        if source["snapshot_schema_version"] != 1 or source["finished_at"] is None or source["finished_at"] != source["updated_at"]:
            fail("purged_facts")
        return
    if (("ai_run", source["id"]) not in disposed or source["status"] != "canceled" or source["error_kind"] != "content_purged" or source["error_message"] is not None):
        fail("purged_marker_required")
    if source["snapshot_schema_version"] not in {0, 1} or source["finished_at"] is None or source["finished_at"] != source["updated_at"]:
        fail("purged_facts")
    reply = source["snapshot"].get("reply") or {}
    qid = reply.get("question_id") or source["request_message_id"]
    if not qid or source["request_message_id"] not in {None, qid} or len(source["messages"]) != 2:
        fail("question_identity_unavailable")
    question, answer = source["messages"]
    if (question["id"] != qid or question["role"] != "user" or question["ai_run_id"] is not None or
            answer["id"] != source["response_message_id"] or answer["role"] != "assistant" or answer["ai_run_id"] != source["id"] or
            question["id"] == answer["id"] or question["sequence"] >= answer["sequence"] or
            any(row["conversation_id"] != source["conversation_id"] for row in source["messages"])):
        fail("message_relationship")
    required = {("message", answer["id"])}
    context = source["context"]
    if context:
        if (context["id"], context["conversation_id"]) != (source["context_snapshot_id"], source["conversation_id"]):
            fail("context_relationship")
        required.add(("context_snapshot", context["id"]))
    elif source["context_snapshot_id"] is not None:
        fail("context_unavailable")
    if question["status"] != "complete":
        required.add(("message", question["id"]))
    if required - disposed.keys():
        fail("incomplete_closure")


def validate_body(body, *, view=False):
    if type(body) is dict and body.get("reading_schema") == 5:
        _validate_reading(body)
        return
    _exact(body, FIELDS)
    if type(body["conversation_schema"]) is not int or body["conversation_schema"] != 5 or body["source_kind"] not in safe.KINDS:
        fail("schema")
    chat._id(body["owner_id"]); chat._id(body["id"])
    if type(body["source_body"]) is not dict or any(body["source_body"].get(key) != body[key] for key in ("id", "owner_id")):
        fail("identity")
    _ids(body["baseline_fences"], nonempty=True)
    if type(body["private_dispositions"]) is not list:
        fail("dispositions")
    if not body["private_dispositions"] or {item["purge_id"] for item in _disposed(body, view=view).values()} != set(body["baseline_fences"]):
        fail("fence_required")
    _source(body, view=view)


def validate_payload(revision, body):
    if body.get("native_history") is True:
        from . import sync_native_redaction
        return sync_native_redaction.validate_payload(revision, body)
    revision = normalize_revision(revision)
    validate_body(body)
    kind = "reading_state" if body.get("reading_schema") == 5 else body["source_kind"]
    if revision["kind"] != kind or revision["object_id"] != body["id"] or revision["schema_version"] != 5 or revision["operation"] != "put" or len(revision["parents"]) > 1:
        fail("revision")
    raw = encode(body)
    if revision["payload"] != dict(sha256=hashlib.sha256(raw).hexdigest(), byte_length=len(raw), codec="json"):
        fail("digest")


def represented_objects(body):
    validate_body(body, view=True)
    return {("reading_state", body["id"])} if body.get("reading_schema") == 5 else safe.source_objects(body["source_kind"], body["source_body"], 2)


def dependencies(body):
    validate_body(body, view=True)
    if body.get("reading_schema") == 5:
        refs = set(reading.dependencies("reading_state", {key: body[key] for key in ("id", "owner_id", "scope_kind", "scope_id", "state")}))
        erased = {("material_version", item["version_id"]) for item in body["material_tombstones"]}
        erased.update(("message", item["id"]) for item in body["message_tombstones"])
        erased.update(("learning_discussion_turn", item["id"]) for item in body.get("turn_tombstones", []))
        return sorted((kind, identifier, "organization" if (kind, identifier) in erased else role) for kind, identifier, role in refs)
    source, kind = body["source_body"], body["source_kind"]
    refs = set(safe.source_dependencies(kind, source, 2, _disposed(body, view=True)))
    if kind == "conversation":
        refs.update(("ordinary_answer", row["id"], "organization") for row in source["erased_runs"])
    if kind == "ordinary_answer":
        refs.update(("material_version", identifier, "organization") for identifier in source["snapshot"].get("branch_material_version_ids", []))
    return sorted(refs)


def logical_dependencies(body):
    return [dict(kind=kind, object_id=identifier, role=role) for kind, identifier, role in dependencies(body)]


def required_blobs(revision, body):
    validate_payload(revision, body)
    return []


def _direct(fence, kind, source, table, identifier):
    cid = source["id"] if kind == "conversation" else source["conversation_id"]
    for root in fence["target_roots"]:
        if root == dict(kind="coach_conversation", object_id=cid):
            return [root, safe.endpoint(table, identifier)]
        if root["kind"] == "ordinary_answer":
            rid = identifier if kind == "conversation" and table == "ai_run" else source["id"] if kind == "ordinary_answer" else None
            if rid == root["object_id"]:
                return [root, safe.endpoint(table, identifier)]
        if table == "conversation_title_run" and root == dict(kind=table, object_id=identifier):
            return [root, safe.endpoint(table, identifier)]
        snapshot = source.get("snapshot") if kind != "conversation" else next((row["snapshot"] for row in source["erased_runs"] if row["id"] == identifier), None)
        if table == "ai_run" and root["kind"] == "material_root" and root["object_id"] in (snapshot or {}).get("source_scope", {}).get("material_ids", []):
            return [root, safe.endpoint(table, identifier)]
    return None


def _select(runtime, kind, source, known):
    result = []
    for (table, identifier), (row, _) in _records(kind, source).items():
        if table == "conversation" and source["title_source"] != "placeholder":
            continue
        candidates = []
        for purge_id, fence in known.items():
            scope = {}
            callback = getattr(runtime, "history_conversation_scope", None)
            if callable(callback):
                for item in callback(fence):
                    _exact(item, safe.SCOPE_FIELDS); _exact(item["key"], {"id"})
                    _path(item, fence)
                    key = item["source_table"], item["key"]["id"]
                    if key in scope:
                        fail("scope_collision")
                    scope[key] = item["lineage_path"]
            path = scope.get((table, identifier)) or _direct(fence, kind, source, table, identifier)
            if path is None:
                continue
            # A direct run root authorizes its real children, only when their
            # actual SQL has the eraser's missing-body marker.
            if table == "message" and (row["content"] or row["reasoning_content"] or row["status"] != "canceled"):
                continue
            fields, unavailable = _spec(kind, table)
            at = row.get("updated_at", fence["created_at"]) if table != "conversation" else fence["created_at"]
            candidates.append(dict(source_table=table, key={"id": identifier}, fields=fields,
                unavailable_fields=unavailable, purge_id=purge_id, purged_at=at, lineage_path=path))
        if candidates:
            result.append(min(candidates, key=encode))
    return sorted(result, key=lambda item: (item["source_table"], item["key"]["id"]))


def _remaining(body, known):
    erased = {_root(root) for fence in known.values() for root in fence["target_roots"]}
    if any((kind, identifier) in erased for kind, identifier, role in dependencies(body) if role == "content"):
        fail("residual_body_fenced")


def validate_fences(revision, body, fences):
    validate_payload(revision, body)
    from . import sync_native_redaction
    view = body.get("native_history") is True
    body = sync_native_redaction.inner(body)
    known = _fences(list(fences.values()) if type(fences) is dict else fences, revision["workspace_id"])
    if set(body["baseline_fences"]) - known.keys():
        fail("fence_required")
    if body.get("reading_schema") == 5:
        _reading_authority(body, known)
    else:
        _disposed(body, known, view=view)
        for item in body["private_dispositions"]:
            root = item["lineage_path"][0]
            source = body["source_body"]
            if root["kind"] in {"ordinary_answer", "coach_conversation", "conversation_title_run"} and _direct({"target_roots": [root]}, body["source_kind"], source, item["source_table"], item["key"]["id"]) is None:
                fail("scope_unrelated")
    _remaining(body, known)
    if erased := {_root(root) for fence in known.values() for root in fence["target_roots"]} & {_root(root) for root in revision["lineage"]}:
        fail("residual_lineage_fenced")
    return revision, body


def build(runtime, c, owner, kind, identifier):
    """Read actual SQL, before Sync tables exist if necessary. None is clean."""
    if owner not in runtime.owner_mapping or kind not in KINDS:
        fail("owner_or_kind")
    if kind == "reading_state":
        return _build_reading(runtime, c, owner, identifier)
    for table, columns in (("conversation", chat._CONVERSATION_COLUMNS), ("ai_run", chat._RUN_COLUMNS),
            ("message", chat._MESSAGE_COLUMNS), ("context_snapshot", chat._CONTEXT_COLUMNS),
            ("conversation_title_run", chat._TITLE_COLUMNS), ("conversation_link", chat._LINK_COLUMNS)):
        chat._schema(c, table, columns)
    table = {"conversation": "conversation", "ordinary_answer": "ai_run", "conversation_title_run": "conversation_title_run"}[kind]
    row = chat._row(c, "SELECT * FROM " + table + " WHERE id=?", (identifier,))
    if row is None:
        return None
    if row["identity_id"] != owner:
        fail("owner_mismatch")
    known = _fences(runtime.purges.all_fences(), runtime.workspace)
    portable = runtime.owner_mapping[owner]
    if kind == "conversation":
        runs = chat._rows(c, "SELECT id,identity_id,conversation_id,status,request_message_id,error_kind,config_snapshot_json FROM ai_run WHERE conversation_id=? ORDER BY created_at,id", (identifier,))
        erased_runs = []
        for run in runs:
            if run["identity_id"] != owner:
                fail("owner_mismatch")
            snapshot = parse(run.pop("config_snapshot_json").encode())
            run["snapshot"] = _export_marker(snapshot) if run["error_kind"] == "content_purged" else chat.export_snapshot(snapshot)
            if run["error_kind"] == "content_purged":
                erased_runs.append({key: run[key] for key in ("id", "conversation_id", "snapshot")})
        if not erased_runs and not (row["deleted_at"] and any(dict(kind="coach_conversation", object_id=identifier) in fence["target_roots"] for fence in known.values())):
            return None
        source = {key: row[key] for key in chat._CONVERSATION if key not in {"owner_id", "links", "title_proof", "origins", "merges"}}
        source.update(owner_id=portable, erased_runs=erased_runs, title_proof=chat._proof(c, row, runs),
            links=chat._rows(c, "SELECT id,conversation_id,link_role,target_type,target_id,created_at FROM conversation_link WHERE conversation_id=? ORDER BY id", (identifier,)),
            origins=[dict(run_id=run["id"], origin=safe._metadata(run["snapshot"])["branch_origin"]) for run in runs if run["snapshot"].get("branch_origin")],
            merges=[dict(run_id=run["id"], merge=safe._metadata(run["snapshot"])["branch_merge"]) for run in runs if run["snapshot"].get("branch_merge")])
    else:
        chat._owned_conversation(c, row["conversation_id"], owner)
        if row["error_kind"] != "content_purged":
            return None
        fields = chat._ANSWER if kind == "ordinary_answer" else chat._TITLE
        source = {key: row[key] for key in fields if key not in {"owner_id", "snapshot", "messages", "context", "input_message_ids"}}
        source.update(owner_id=portable, snapshot=parse(row["config_snapshot_json"].encode()))
        if kind == "ordinary_answer":
            source["snapshot"] = _export_marker(source["snapshot"])
            qid = (source["snapshot"].get("reply") or {}).get("question_id") or row["request_message_id"]
            if qid is None:
                fail("question_identity_unavailable")
            source["messages"] = []
            for mid in (qid, row["response_message_id"]):
                message = chat._row(c, "SELECT " + ",".join(chat._MESSAGE) + " FROM message WHERE id=?", (mid,))
                if message is None:
                    fail("message_unavailable")
                chat._owned_conversation(c, message["conversation_id"], owner)
                source["messages"].append(message)
            source["context"] = chat._row(c, "SELECT id,conversation_id,source_kind,task_id,goal_id,summary,payload,created_at,scope_kind FROM context_snapshot WHERE id=?", (row["context_snapshot_id"],)) if row["context_snapshot_id"] else None
            if source["context"]:
                source["context"]["payload"] = parse(source["context"]["payload"].encode())
        else:
            source.update(forced=bool(row["forced"]), input_message_ids=parse(row["input_message_ids_json"].encode()))
    dispositions = _select(runtime, kind, source, known)
    if not dispositions:
        fail("scope_unprovable")
    body = dict(owner_id=portable, id=identifier, conversation_schema=5, source_kind=kind, source_body=source,
        baseline_fences=sorted({item["purge_id"] for item in dispositions}), private_dispositions=dispositions)
    validate_body(body)
    _disposed(body, known); _remaining(body, known)
    return body


def _reading_ids(body):
    state = body["state"]
    if state is None:
        return set()
    return set(state["paths"].values()) | {key for key in state["paths"] if not key.startswith("group:")} | ({state["leaf_id"]} if state["leaf_id"] else set())


def _validate_reading(body):
    _exact(body, READING_FIELDS | ({"turn_tombstones"} if "turn_tombstones" in body else set()))
    if type(body["reading_schema"]) is not int or body["reading_schema"] != 5:
        fail("schema")
    reading.validate("reading_state", {key: body[key] for key in ("id", "owner_id", "scope_kind", "scope_id", "state")})
    _ids(body["baseline_fences"], nonempty=True)
    for table, fields, key in (("material_tombstones", {"version_id", "material_id", "purged_at"}, "version_id"),
            ("message_tombstones", {"id", "conversation_id", "run_id", "purged_at"}, "id"),
            ("turn_tombstones", {"id", "discussion_id", "purged_at"}, "id")):
        if type(body.get(table, [])) is not list:
            fail("tombstones")
        seen = set()
        for item in body.get(table, []):
            _exact(item, fields)
            for name, value in item.items():
                (_instant if name == "purged_at" else chat._id)(value)
            if item[key] in seen:
                fail("tombstone_collision")
            seen.add(item[key])
        if table == "material_tombstones" and seen - set((body["state"] or {}).get("source_scope", {}).get("version_ids", [])):
            fail("tombstone_unrelated")
        if table == "message_tombstones" and (body["scope_kind"] != "conversation" and seen or seen - _reading_ids(body)
                or any(item["conversation_id"] != body["scope_id"] for item in body[table])):
            fail("tombstone_unrelated")
        if table == "turn_tombstones" and (body["scope_kind"] != "discussion" and seen or seen - _reading_ids(body)
                or any(item["discussion_id"] != body["scope_id"] for item in body.get(table, []))):
            fail("tombstone_unrelated")
    if type(body["private_dispositions"]) is not list or not body["private_dispositions"]:
        fail("fence_required")
    used = set()
    for item in body["private_dispositions"]:
        _exact(item, READING_DISPOSITION)
        chat._id(item["purge_id"])
        if item["unavailable_fields"] not in ([], ["search_override.parameters"], ["state"]):
            fail("unavailable_fields")
        if (item["unavailable_fields"] == ["state"]) != (body["state"] is None):
            fail("unavailable_fields")
        path = item["lineage_path"]
        if type(path) is not list or not 2 <= len(path) <= 64 or path[-1] != dict(kind="reading_state", object_id=body["id"]):
            fail("path")
        for node in path:
            _root(node)
        used.add(item["purge_id"])
    if used != set(body["baseline_fences"]):
        fail("fence_relationship")


def _reading_authority(body, known):
    covered_materials, covered_messages, covered_turns = set(), set(), set()
    for item in body["private_dispositions"]:
        if item["purge_id"] not in known:
            fail("fence_required")
        path = item["lineage_path"]; root = path[0]
        if root not in known[item["purge_id"]]["target_roots"]:
            fail("path")
        if body["state"] is None:
            if root != dict(kind="coach_conversation", object_id=body["scope_id"]) or body["scope_kind"] != "conversation" or len(path) != 2:
                fail("reading_scope_unprovable")
            continue
        matched = False
        for tombstone in body["material_tombstones"]:
            version = dict(kind="material_version", object_id=tombstone["version_id"])
            expected = [root, *([version] if root["kind"] == "material_root" else []), path[-1]]
            if (root in [dict(kind="material_root", object_id=tombstone["material_id"]), version] and path == expected):
                covered_materials.add(tombstone["version_id"]); matched = True
        for tombstone in body["message_tombstones"]:
            prefix = dict(kind="ordinary_answer", object_id=tombstone["run_id"])
            if len(path) >= 3 and path[-2] == dict(kind="message", object_id=tombstone["id"]) and (
                    root == prefix and path == [prefix, path[-2], path[-1]] or
                    root == dict(kind="coach_conversation", object_id=body["scope_id"]) and path in [[root, path[-2], path[-1]], [root, prefix, path[-2], path[-1]]] or
                    root["kind"] in safe.ROOTS - {"ordinary_answer", "coach_conversation"} and path == [root, prefix, path[-2], path[-1]]):
                covered_messages.add(tombstone["id"]); matched = True
        for tombstone in body.get("turn_tombstones", []):
            node = dict(kind="learning_discussion_turn", object_id=tombstone["id"])
            if path == [root, node, path[-1]] and (root == dict(kind="question_discussion", object_id=body["scope_id"]) or root["kind"] in {"material_root", "material_version", "ordinary_answer"}):
                covered_turns.add(tombstone["id"]); matched = True
        if not matched:
            fail("reading_scope_unprovable")
    if (covered_materials != {item["version_id"] for item in body["material_tombstones"]} or
            covered_messages != {item["id"] for item in body["message_tombstones"]} or
            covered_turns != {item["id"] for item in body.get("turn_tombstones", [])}):
        fail("reading_scope_unprovable")


def _build_reading(runtime, c, owner, identifier):
    try:
        scope_kind, scope_id = parse(identifier.encode())
    except (ValueError, TypeError):
        fail("reading_identity")
    if scope_kind not in {"conversation", "discussion"} or identifier != reading.state_id(scope_kind, scope_id):
        fail("reading_identity")
    known = _fences(runtime.purges.all_fences(), runtime.workspace)
    body = dict(id=identifier, owner_id=runtime.owner_mapping[owner], scope_kind=scope_kind, scope_id=scope_id,
        state=None, reading_schema=5, baseline_fences=[], material_tombstones=[], message_tombstones=[], turn_tombstones=[], private_dispositions=[])
    end = dict(kind="reading_state", object_id=identifier)
    row = chat._row(c, "SELECT * FROM learning_conversation_current_state WHERE owner_id=? AND kind=? AND scope_id=?", (owner, scope_kind, scope_id))
    if scope_kind == "conversation":
        main = runtime.databases["main"].connection
        chat._owned_conversation(main, scope_id, owner)
    else:
        discussion = c.execute("SELECT owner_id FROM learning_question_discussion WHERE id=?", (scope_id,)).fetchone()
        if discussion is None or discussion[0] != owner:
            fail("owner_mismatch")
    if row is None:
        # Absence alone says nothing about an erased selection. A retained
        # actual coach tombstone plus its directed fence authorizes this stub.
        coach = c.execute("SELECT purged_at FROM learning_coach_conversation WHERE owner_id=? AND conversation_id=?", (owner, scope_id)).fetchone() if scope_kind == "conversation" else None
        if coach is None or coach[0] is None:
            return None
        for identifier, fence in known.items():
            root = dict(kind="coach_conversation", object_id=scope_id)
            if root in fence["target_roots"]:
                body["private_dispositions"].append(dict(purge_id=identifier, lineage_path=[root, end], unavailable_fields=["state"]))
    else:
        source = parse(row["source_scope_json"].encode())
        if source.get("knowledge_base") is not None:
            source["knowledge_base"] = {"kind": source["knowledge_base"]["kind"]}
        search = parse(row["search_override_json"].encode()) if row["search_override_json"] else None
        if search is not None and (type(search) is not dict or set(search) - {"mode", "service_id", "parameters", "parameters_purged"} or
                "parameters_purged" in search and search["parameters_purged"] is not True or
                search.get("parameters_purged") and "parameters" in search):
            fail("reading_search")
        unavailable = ["search_override.parameters"] if search and search.get("parameters_purged") else []
        body["state"] = dict(revision=row["revision"], leaf_id=row["leaf_id"], paths=parse(row["paths_json"].encode()),
            source_scope=source, search_override={"mode": search["mode"]} if search else None, updated_at=row["updated_at"])
        reading.STATE(body["state"])
        for version in source["version_ids"]:
            material = chat._row(c, "SELECT id,owner_id,material_id,purged_at,(title IS NULL AND content IS NULL AND url IS NULL AND json(provenance_json)='{}') AS empty_body FROM learning_task_material WHERE id=?", (version,))
            if material is None or material["owner_id"] != owner:
                fail("material_identity_unavailable")
            if material["purged_at"] is None:
                if any(root in [dict(kind="material_root", object_id=material["material_id"]), dict(kind="material_version", object_id=version)] for fence in known.values() for root in fence["target_roots"]):
                    fail("residual_body_fenced")
                continue
            if not material["empty_body"]:
                fail("residual_body_fenced")
            candidates = []
            for identifier, fence in known.items():
                for root in fence["target_roots"]:
                    if root in [dict(kind="material_root", object_id=material["material_id"]), dict(kind="material_version", object_id=version)]:
                        path = [root, *([dict(kind="material_version", object_id=version)] if root["kind"] == "material_root" else []), end]
                        candidates.append(dict(purge_id=identifier, lineage_path=path, unavailable_fields=unavailable))
            if not candidates:
                fail("reading_scope_unprovable")
            body["material_tombstones"].append(dict(version_id=version, material_id=material["material_id"], purged_at=material["purged_at"]))
            body["private_dispositions"].append(min(candidates, key=encode))
        if scope_kind == "conversation":
            for mid in sorted(_reading_ids(body)):
                message = chat._row(main, "SELECT * FROM message WHERE id=?", (mid,))
                if message is None or message["conversation_id"] != scope_id:
                    fail("message_identity_unavailable")
                if message["status"] != "canceled" or message["content"] or message["reasoning_content"]:
                    continue
                runs = chat._rows(main, "SELECT id FROM ai_run WHERE identity_id=? AND conversation_id=? AND error_kind='content_purged' AND (response_message_id=? OR request_message_id=? OR json_extract(config_snapshot_json,'$.reply.question_id')=?) ORDER BY id", (owner, scope_id, mid, mid, mid))
                if not runs:
                    continue
                candidates = []
                for run in runs:
                    value = build(runtime, main, owner, "ordinary_answer", run["id"])
                    for item in value["private_dispositions"]:
                        if (item["source_table"], item["key"]["id"]) == ("message", mid):
                            root = item["lineage_path"][0]
                            prefix = dict(kind="ordinary_answer", object_id=run["id"])
                            path = [root, *([prefix] if prefix != root else []), dict(kind="message", object_id=mid), end]
                            candidates.append((run["id"], dict(purge_id=item["purge_id"], lineage_path=path, unavailable_fields=unavailable)))
                if not candidates:
                    fail("reading_scope_unprovable")
                rid, disposition = min(candidates, key=lambda item: encode([item[0], item[1]]))
                body["message_tombstones"].append(dict(id=mid, conversation_id=scope_id, run_id=rid, purged_at=message["updated_at"]))
                body["private_dispositions"].append(disposition)
        else:
            for tid in sorted(_reading_ids(body)):
                turn = chat._row(c, "SELECT t.*,d.owner_id,d.purged_at AS discussion_purged_at FROM learning_discussion_turn t JOIN learning_question_discussion d ON d.id=t.discussion_id WHERE t.id=?", (tid,))
                if turn is None or turn["owner_id"] != owner or turn["discussion_id"] != scope_id:
                    fail("turn_identity_unavailable")
                if turn["status"] != "purged":
                    continue
                if turn["reason"] != "content_purged" or any(turn[key] is not None for key in ("user_content", "assistant_content", "reasoning_content")) or parse(turn["sources_json"].encode()) != []:
                    fail("residual_body_fenced")
                snapshot = parse(turn["provider_snapshot_json"].encode())
                marker = _turn_marker(snapshot) if snapshot else {}
                candidates = []
                for pid, fence in known.items():
                    for root in fence["target_roots"]:
                        direct = root == dict(kind="question_discussion", object_id=scope_id) and turn["discussion_purged_at"] is not None
                        material = root["kind"] == "material_root" and root["object_id"] in marker.get("source_scope", {}).get("material_ids", [])
                        if direct or material:
                            candidates.append(dict(purge_id=pid, lineage_path=[root, dict(kind="learning_discussion_turn", object_id=tid), end], unavailable_fields=unavailable))
                if not candidates:
                    fail("reading_scope_unprovable")
                body["turn_tombstones"].append(dict(id=tid, discussion_id=scope_id, purged_at=turn["finished_at"]))
                body["private_dispositions"].append(min(candidates, key=encode))
        if not body["private_dispositions"]:
            # Local search parameters are never part of a portable selection.
            # Their erasure alone does not require a body disposition when
            # every retained message/material/turn above is still available.
            return None
    if not body["private_dispositions"]:
        fail("reading_scope_unprovable")
    body["baseline_fences"] = sorted({item["purge_id"] for item in body["private_dispositions"]})
    body["private_dispositions"] = sorted({encode(item): item for item in body["private_dispositions"]}.values(), key=encode)
    validate_body(body); _reading_authority(body, known)
    return body


def _check_refs(c, refs, owner):
    for kind, identifier, _ in refs:
        if kind in {"conversation", "conversation_identity"}:
            chat._owned_conversation(c, identifier, owner)
        elif kind == "message":
            row = c.execute("SELECT conversation_id FROM message WHERE id=?", (identifier,)).fetchone()
            if row is None:
                fail("dependency_missing")
            chat._owned_conversation(c, row[0], owner)
        elif kind in {"ordinary_answer", "conversation_title_run"}:
            table = "ai_run" if kind == "ordinary_answer" else kind
            row = c.execute("SELECT identity_id FROM " + table + " WHERE id=?", (identifier,)).fetchone()
            if row is None or row[0] != owner:
                fail("dependency_owner")
        elif kind.startswith("legacy_"):
            sql = {"legacy_goal": "SELECT identity_id FROM learning_goal WHERE id=?",
                "legacy_task": "SELECT g.identity_id FROM task t JOIN topic p ON p.id=t.topic_id JOIN subject s ON s.id=p.subject_id JOIN learning_goal g ON g.id=s.goal_id WHERE t.id=?",
                "legacy_subject": "SELECT g.identity_id FROM subject s JOIN learning_goal g ON g.id=s.goal_id WHERE s.id=?",
                "legacy_topic": "SELECT g.identity_id FROM topic t JOIN subject s ON s.id=t.subject_id JOIN learning_goal g ON g.id=s.goal_id WHERE t.id=?"}.get(kind)
            row = c.execute(sql, (identifier,)).fetchone() if sql else None
            if row is None or row[0] != owner:
                fail("dependency_owner")


def _compatible(c, table, values, owner, *, ignore=()):
    old = chat._row(c, "SELECT * FROM " + table + " WHERE id=?", (values["id"],))
    if old is None:
        return None
    if "identity_id" in old:
        if old["identity_id"] != owner:
            fail("owner_mismatch")
    else:
        chat._owned_conversation(c, old["conversation_id"], owner)
    for key, value in values.items():
        if key in ignore:
            continue
        previous = old[key]
        if key in {"payload", "config_snapshot_json", "input_message_ids_json"}:
            previous, value = parse(previous.encode()), parse(value.encode())
        if previous != value:
            fail("source_facts_changed")
    return old


def _project_chat(runtime, c, revision, body, owner):
    source, kind = body["source_body"], body["source_kind"]
    cid = source["id"] if kind == "conversation" else source["conversation_id"]
    current = chat._owned_conversation(c, cid, owner)
    _check_refs(c, dependencies(body), owner)
    pending = []
    if kind == "conversation":
        if (current["title_generation_status"] in {"queued", "running"} or
                c.execute("SELECT 1 FROM ai_run WHERE conversation_id=? AND status IN ('queued','running')", (cid,)).fetchone() or
                c.execute("SELECT 1 FROM conversation_title_run WHERE conversation_id=? AND status IN ('queued','running')", (cid,)).fetchone()):
            fail("local_activity")
        for marker in source["erased_runs"]:
            run = chat._row(c, "SELECT identity_id,conversation_id,error_kind,config_snapshot_json FROM ai_run WHERE id=?", (marker["id"],))
            if (run is None or run["identity_id"] != owner or run["conversation_id"] != cid or run["error_kind"] != "content_purged" or
                    _export_marker(parse(run["config_snapshot_json"].encode())) != marker["snapshot"]):
                fail("erased_run_identity")
        values = {key: source[key] for key in chat._CONVERSATION_COLUMNS if key not in {"identity_id", "title_generation_status"}}
        values.update(identity_id=owner, title_generation_status="idle")
        stub = (current["title"] == "" and current["title_source"] == "placeholder" and current["context_scope"] == "independent" and
            current["updated_at"] == current["created_at"] and current["title_revision"] == 0 and
            not c.execute("SELECT 1 FROM conversation_link WHERE conversation_id=?", (cid,)).fetchone())
        if stub:
            if current["created_at"] != source["created_at"]:
                fail("source_facts_changed")
        else:
            _compatible(c, "conversation", values, owner)
            if {row[0] for row in c.execute("SELECT id FROM conversation_link WHERE conversation_id=?", (cid,))} != {row["id"] for row in source["links"]}:
                fail("source_facts_changed")
        pending.append(("conversation", values))
        for row in source["links"]:
            _compatible(c, "conversation_link", row, owner)
            pending.append(("conversation_link", row))
    elif kind == "conversation_title_run":
        if source["trigger_ai_run_id"] is not None:
            run = c.execute("SELECT identity_id,conversation_id FROM ai_run WHERE id=?", (source["trigger_ai_run_id"],)).fetchone()
            if run is None or tuple(run) != (owner, cid):
                fail("title_run_relationship")
        values = {key: deepcopy(value) for key, value in source.items() if key not in {"owner_id", "snapshot", "input_message_ids"}}
        values.update(identity_id=owner, forced=int(source["forced"]), provider_profile_id=None, provider_model_id=None,
            credential_version=None, config_snapshot_json=encode(source["snapshot"]).decode(), input_message_ids_json=encode(source["input_message_ids"]).decode())
        _compatible(c, "conversation_title_run", values, owner, ignore={"provider_profile_id", "provider_model_id", "credential_version"})
        pending.append(("conversation_title_run", values))
    else:
        values = {key: deepcopy(value) for key, value in source.items() if key not in {"owner_id", "snapshot", "messages", "context"}}
        values.update(identity_id=owner, provider_profile_id=None, provider_model_id=None, credential_version=None,
            config_version=None, config_snapshot_json=encode(source["snapshot"]).decode())
        previous = _compatible(c, "ai_run", values, owner, ignore={"provider_profile_id", "provider_model_id", "credential_version", "config_version"})
        context = source["context"]
        if context:
            row = deepcopy(context); row["payload"] = encode(row["payload"]).decode()
            _compatible(c, "context_snapshot", row, owner)
            pending.append(("context_snapshot", row))
        messages = []
        sequence = c.execute("SELECT COALESCE(MAX(sequence),-1)+1 FROM message WHERE conversation_id=?", (cid,)).fetchone()[0]
        for message in source["messages"]:
            old = _compatible(c, "message", message, owner, ignore={"sequence"})
            for column in ("request_message_id", "response_message_id"):
                occupied = c.execute("SELECT id,identity_id FROM ai_run WHERE " + column + "=?", (message["id"],)).fetchone()
                if occupied and (occupied[1] != owner or occupied[0] != source["id"] and (column == "response_message_id" or source["request_message_id"] == message["id"])):
                    fail("message_relationship")
            messages.append(message | dict(sequence=old["sequence"] if old else sequence, client_message_id=None))
            sequence += int(old is None)
        # Everything above is read-only. Preserve the existing circular FK
        # recipe: context, inert run, messages, then actual pointer binding.
        for table, row in pending:
            if c.execute("SELECT 1 FROM " + table + " WHERE id=?", (row["id"],)).fetchone() is None:
                chat._insert(c, table, row)
        if previous is None:
            chat._insert(c, "ai_run", values | dict(request_message_id=None, response_message_id=None))
        for row in messages:
            if c.execute("SELECT 1 FROM message WHERE id=?", (row["id"],)).fetchone() is None:
                chat._insert(c, "message", row)
        if previous is None:
            c.execute("UPDATE ai_run SET request_message_id=?,response_message_id=? WHERE id=?", (source["request_message_id"], source["response_message_id"], source["id"]))
        return
    for table, values in pending:
        if table == "conversation":
            if stub:
                safe._put(c, table, values, owner, immutable=("created_at", "conversation_kind"))
        elif c.execute("SELECT 1 FROM " + table + " WHERE id=?", (values["id"],)).fetchone() is None:
            chat._insert(c, table, values)


def _project_reading(runtime, c, body, owner):
    if body["scope_kind"] == "conversation":
        main = runtime.databases["main"].connection
        chat._owned_conversation(main, body["scope_id"], owner)
    else:
        row = c.execute("SELECT owner_id FROM learning_question_discussion WHERE id=?", (body["scope_id"],)).fetchone()
        if row is None or row[0] != owner:
            fail("owner_mismatch")
    for identifier in _reading_ids(body):
        if body["scope_kind"] == "conversation":
            row = main.execute("SELECT conversation_id,status,content,reasoning_content FROM message WHERE id=?", (identifier,)).fetchone()
        else:
            row = c.execute("SELECT discussion_id,status FROM learning_discussion_turn WHERE id=?", (identifier,)).fetchone()
        if row is None or row[0] != body["scope_id"]:
            fail("message_tombstone_required" if identifier in {item["id"] for item in body["message_tombstones"]} else "reading_dependency_owner")
        if body["scope_kind"] == "conversation" and row[1] == "canceled" and not row[2] and not row[3] and main.execute("SELECT 1 FROM ai_run WHERE conversation_id=? AND identity_id=? AND error_kind='content_purged' AND (request_message_id=? OR response_message_id=? OR json_extract(config_snapshot_json,'$.reply.question_id')=?) LIMIT 1",
                (body["scope_id"], owner, identifier, identifier, identifier)).fetchone():
            if identifier not in {item["id"] for item in body["message_tombstones"]}:
                fail("message_tombstone_required")
        if body["scope_kind"] == "discussion" and row[1] == "purged" and identifier not in {item["id"] for item in body.get("turn_tombstones", [])}:
            fail("turn_tombstone_required")
    for identifier in (body["state"] or {}).get("source_scope", {}).get("version_ids", []):
        row = c.execute("SELECT owner_id,purged_at FROM learning_task_material WHERE id=?", (identifier,)).fetchone()
        if row is None or row[0] != owner:
            fail("material_tombstone_required")
        if row[1] is not None and identifier not in {item["version_id"] for item in body["material_tombstones"]}:
            fail("material_tombstone_required")
    for item in body["material_tombstones"]:
        row = c.execute("SELECT owner_id,material_id,purged_at,(title IS NULL AND content IS NULL AND url IS NULL AND json(provenance_json)='{}') FROM learning_task_material WHERE id=?", (item["version_id"],)).fetchone()
        if row is None or row[0] != owner or row[1] != item["material_id"] or row[2] is None or not row[3]:
            fail("material_tombstone_required")
    for item in body["message_tombstones"]:
        row = chat._row(main, "SELECT * FROM message WHERE id=?", (item["id"],))
        run = chat._row(main, "SELECT * FROM ai_run WHERE id=?", (item["run_id"],))
        if (row is None or run is None or run["identity_id"] != owner or row["conversation_id"] != item["conversation_id"] or
                run["conversation_id"] != item["conversation_id"] or row["content"] or row["reasoning_content"] or row["status"] != "canceled" or run["error_kind"] != "content_purged"):
            fail("message_tombstone_required")
        marker = _marker(parse(run["config_snapshot_json"].encode()))
        if item["id"] not in {run["request_message_id"], run["response_message_id"], (marker.get("reply") or {}).get("question_id")}:
            fail("message_tombstone_required")
    for item in body.get("turn_tombstones", []):
        turn = chat._row(c, "SELECT t.*,d.owner_id FROM learning_discussion_turn t JOIN learning_question_discussion d ON d.id=t.discussion_id WHERE t.id=?", (item["id"],))
        if (turn is None or turn["owner_id"] != owner or turn["discussion_id"] != item["discussion_id"] or turn["status"] != "purged" or turn["reason"] != "content_purged" or
                any(turn[key] is not None for key in ("user_content", "assistant_content", "reasoning_content")) or parse(turn["sources_json"].encode()) != []):
            fail("turn_tombstone_required")
        marker = parse(turn["provider_snapshot_json"].encode())
        if marker:
            _turn_marker(marker)
    key = owner, body["scope_kind"], body["scope_id"]
    old = chat._row(c, "SELECT * FROM learning_conversation_current_state WHERE owner_id=? AND kind=? AND scope_id=?", key)
    state = body["state"]
    if state is None:
        if old is not None:
            # A later real reading choice is not an erased historical row.
            fail("successor_selected")
        return
    values = dict(revision=state["revision"], leaf_id=state["leaf_id"], paths_json=encode(state["paths"]).decode(),
        source_scope_json=encode(state["source_scope"]).decode(), search_override_json=encode(state["search_override"]).decode() if state["search_override"] else None,
        updated_at=state["updated_at"])
    if old:
        for name, value in values.items():
            previous = old[name]
            if name.endswith("_json") and previous is not None and value is not None:
                previous, value = parse(previous.encode()), parse(value.encode())
            if previous != value:
                fail("successor_selected")
        return
    c.execute("INSERT INTO learning_conversation_current_state VALUES (?,?,?,?,?,?,?,?,?)", (*key, *values.values()))


def project(runtime, c, revision, body, owner, read_blob, *, purge_fences):
    """Project inert current facts only, with validation before any SQL write."""
    revision, body = validate_fences(revision, body, purge_fences)
    if revision["workspace_id"] != runtime.workspace:
        fail("workspace")
    if not c.in_transaction:
        fail("transaction_required")
    if runtime.owner_mapping.get(owner) != body["owner_id"]:
        fail("owner_mismatch")
    mapping = c.execute("SELECT workspace_owner FROM sync_owner_map WHERE local_owner=?", (owner,)).fetchone()
    if mapping is None or mapping[0] != body["owner_id"]:
        fail("owner_mismatch")
    if body.get("reading_schema") == 5:
        _project_reading(runtime, c, body, owner)
    else:
        _project_chat(runtime, c, revision, body, owner)
