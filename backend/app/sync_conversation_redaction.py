"""Fence-authorized, inert surviving structures of original chat archives.

The source body's statuses/times remain historical facts. SQL rows represent
the current erased state. The host owns original journal/member verification,
atomic groups and deletion of the old encrypted payload.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib

from . import sync_conversation as conversation
from .sync_canonical import encode, normalize_revision, parse, revision_id
from .sync_history_redaction import PROOF_FIELDS, _fences, _root, known_fences
from .sync_storage import SyncStorageError


KINDS = conversation.KINDS - {"conversation_identity"}
SCHEMA_VERSION = 3
BODY_FIELDS = {"owner_id", "id", "conversation_schema", "source_kind", "source_body", "replaces", "private_dispositions"}
SCOPE_FIELDS = {"source_table", "key", "lineage_path"}
DISPOSITION_FIELDS = SCOPE_FIELDS | {"fields", "purge_id", "purged_at"}
MASKS = {"ai_run": {"snapshot": {}, "error_message": None},
    "message": {"content": "", "reasoning_content": ""},
    "context_snapshot": {"summary": "", "payload": {}},
    "conversation_title_run": {"snapshot": {}, "generated_title": None, "error_message": None},
    "conversation": {"title": ""}}
ROOTS = {"material_root", "material_version", "coach_conversation", "ordinary_conversation", "plan_content", "learning_plan", "ordinary_answer"}


def whole_chat(root, identifier):
    return root.get("kind") in {"coach_conversation","ordinary_conversation"} and root.get("object_id")==identifier


def fail(reason):
    raise SyncStorageError("sync_conversation_redaction_" + reason)


def exact(value, fields):
    if type(value) is not dict or set(value) != set(fields):
        fail("fields")


def endpoint(table, identifier):
    if type(table) is not str or table not in MASKS:
        fail("table")
    conversation._id(identifier)
    return dict(kind=table, object_id=identifier)


def _path(value, table, identifier, fence):
    if type(value) is not list or not 2 <= len(value) <= 64:
        fail("path")
    nodes = [_root(item) for item in value]
    if (nodes[0] not in {_root(item) for item in fence["target_roots"]} or nodes[0][0] not in ROOTS
            or value[-1] != endpoint(table, identifier)
            or any(kind not in ROOTS | set(MASKS) | {"conversation_identity"} for kind, _ in nodes)):
        fail("path")


def _scope(runtime, fence):
    callback = getattr(runtime, "history_conversation_scope", None)
    if callback is None:
        fail("scope_required")
    values = callback(fence)
    if type(values) is not list:
        fail("scope")
    result = {}
    for item in values:
        exact(item, SCOPE_FIELDS)
        exact(item["key"], {"id"})
        table, identifier = item["source_table"], item["key"]["id"]
        _path(item["lineage_path"], table, identifier, fence)
        key = table, identifier
        if key in result:
            fail("scope_collision")
        result[key] = deepcopy(item["lineage_path"])
    return result


def _metadata(snapshot):
    """A closed shape: no source/model/teaching/Python body can survive here."""
    if type(snapshot) is not dict:
        fail("snapshot")
    result = {}
    if "reply" in snapshot:
        fields = {"schema_version": conversation._i,
            **{key: conversation._id for key in ("question_id", "question_version_id")},
            **{key: conversation.NID for key in ("parent_answer_id", "retry_of", "requested_parent", "edit_of")}}
        reply = snapshot["reply"]
        if type(reply) is not dict or set(reply) - fields.keys():
            fail("snapshot")
        result["reply"] = conversation._shape(fields, optional=set(fields))(reply)
    if snapshot.get("branch_origin") is not None:
        result["branch_origin"] = conversation._shape({key: conversation._id for key in
            ("conversation_id", "message_id", "source_message_id")})(snapshot["branch_origin"])
    if snapshot.get("branch_merge") is not None:
        merge = snapshot["branch_merge"]
        if type(merge) is not dict or set(merge) - {"parents", "request_hash", "references"}:
            fail("snapshot")
        result["branch_merge"] = {"parents": conversation._array(conversation._shape(
            {"id": conversation._id, "source_id": conversation._id}))(merge.get("parents"))}
        if "references" in merge:
            refs = conversation._array(conversation._shape(
                {"side": conversation._enum("left", "right"), "id": conversation._id, "end": conversation._i},
                optional={"end"}))(merge["references"])
            result["branch_merge"]["references"] = [{"side": ref["side"], "id": ref["id"]} for ref in refs]
    if "source_history_message_ids" in snapshot:
        result["source_history_message_ids"] = conversation._array(conversation._id)(snapshot["source_history_message_ids"])
    return result


def _safe_metadata(value):
    if _metadata(value) != value:
        fail("snapshot")
    return value


def _records(kind, source, schema):
    from . import sync_projection as legacy
    if kind == "conversation":
        fields = legacy._CONVERSATION if schema == 1 else conversation._CONVERSATION
        return {("conversation", source["id"]): (source, fields)}
    if kind == "conversation_title_run":
        return {("conversation_title_run", source["id"]): (source, conversation._TITLE)}
    fields = legacy._ANSWER if schema == 1 else conversation._ANSWER
    result = {("ai_run", source["id"]): (source, fields)}
    if type(source.get("messages")) is not list:
        fail("fields")
    for row in source["messages"]:
        if type(row) is not dict:
            fail("fields")
        key = "message", conversation._id(row.get("id"))
        if key in result:
            fail("duplicate_identity")
        result[key] = row, conversation._MESSAGE
    if source.get("context") is not None:
        if type(source["context"]) is not dict:
            fail("fields")
        conversation._id(source["context"].get("id"))
        result["context_snapshot", source["context"]["id"]] = source["context"], (
            legacy._CONTEXT if schema == 1 else {"id": conversation._id, "conversation_id": conversation._id,
                "source_kind": conversation._enum("none", "task_plan"), "task_id": conversation.NID,
                "goal_id": conversation.NID, "summary": conversation._s, "created_at": conversation._s,
                "scope_kind": conversation._SCOPE, "payload": conversation._context_payload})
    return result


def _disposition(item, fences=None):
    exact(item, DISPOSITION_FIELDS)
    exact(item["key"], {"id"})
    table, identifier = item["source_table"], item["key"]["id"]
    endpoint(table, identifier)
    if item["fields"] != sorted(MASKS[table]):
        fail("mask")
    conversation._id(item["purge_id"])
    from .sync_event_ext import _instant
    _instant(item["purged_at"])
    if fences is not None:
        if item["purge_id"] not in fences:
            fail("fence_required")
        fence = fences[item["purge_id"]]
        _path(item["lineage_path"], table, identifier, fence)
        if item["purged_at"] != fence["created_at"]:
            fail("disposition_time")
    elif type(item["lineage_path"]) is not list or not item["lineage_path"] or item["lineage_path"][-1] != endpoint(table, identifier):
        fail("path")
    return item


def _disposed(body):
    result = {}
    for item in body["private_dispositions"]:
        _disposition(item)
        key = item["source_table"], item["key"]["id"]
        if key in result:
            fail("disposition_collision")
        result[key] = item
    return result


def _apply_masks(kind, source, schema, dispositions):
    value = deepcopy(source)
    rows = _records(kind, value, schema)
    for item in dispositions:
        key = item["source_table"], item["key"]["id"]
        if key not in rows:
            fail("disposition_scope")
        row = rows[key][0]
        for field in item["fields"]:
            row[field] = _metadata(row[field]) if key[0] == "ai_run" and field == "snapshot" else deepcopy(MASKS[key[0]][field])
    return value


def _safe_source(body):
    kind, source, schema = body["source_kind"], body["source_body"], body["replaces"]["schema_version"]
    disposed = _disposed(body)
    records = _records(kind, source, schema)
    if set(disposed) - records.keys():
        fail("disposition_scope")
    for key, (row, fields) in records.items():
        checks = dict(fields)
        if key in disposed:
            for field in disposed[key]["fields"]:
                expected = MASKS[key[0]][field]
                checks[field] = (_safe_metadata if key[0] == "ai_run" and field == "snapshot" else
                    lambda value, expected=expected: value if value == expected and type(value) is type(expected) else fail("mask"))
        if kind == "ordinary_answer" and key[0] == "ai_run":
            # Child rows have their own exact validators and dispositions.
            checks["messages"] = lambda value: value
            checks["context"] = lambda value: value
        conversation._shape(checks)(row)
    if kind == "conversation":
        if schema == 2:
            conversation._validate(kind, source)
        item = disposed.get(("conversation", source["id"]))
        if item and source["title_source"] == "manual" and not source.get("merges") and not whole_chat(item["lineage_path"][0], source["id"]):
            fail("manual_title_scope")
        return
    if source["error_kind"] == "content_purged":
        fail("source_already_purged")
    if source["snapshot_schema_version"] not in ({0, 1} if kind == "ordinary_answer" else {1}):
        fail("snapshot_schema")
    if kind == "conversation_title_run":
        if len(source["input_message_ids"]) != len(set(source["input_message_ids"])) or not source["input_message_ids"]:
            fail("title_inputs")
        if not source["forced"] and not source["trigger_ai_run_id"]:
            fail("title_inputs")
        if ("conversation_title_run", source["id"]) not in disposed:
            conversation._validate(kind, source)
        return
    run_mask = disposed.get(("ai_run", source["id"]))
    if run_mask is None:
        (conversation._legacy_body(kind, source) if schema == 1 else conversation._validate(kind, source))
    reply = source["snapshot"].get("reply") or {}
    qid = reply.get("question_id") or source["request_message_id"]
    if not qid or source["request_message_id"] not in {None, qid} or len(source["messages"]) != 2:
        fail("message_relationship")
    question, answer = source["messages"]
    if (question["id"] != qid or question["role"] != "user" or question["ai_run_id"] is not None
            or question["status"] != "complete" or answer["id"] != source["response_message_id"]
            or answer["role"] != "assistant" or answer["ai_run_id"] != source["id"] or question["id"] == answer["id"]
            or question["sequence"] >= answer["sequence"] or answer["status"] != ("complete" if source["status"] == "succeeded" else source["status"])
            or any(row["conversation_id"] != source["conversation_id"] for row in source["messages"])):
        fail("message_relationship")
    context = source["context"]
    if (context is None and source["context_snapshot_id"] is not None or context is not None and
            (context["id"] != source["context_snapshot_id"] or context["conversation_id"] != source["conversation_id"])):
        fail("context_relationship")
    if run_mask:
        required = {("message", answer["id"])}
        if context:
            required.add(("context_snapshot", context["id"]))
        root = run_mask["lineage_path"][0]
        if (root["kind"] in {"material_root", "material_version"} and source["request_message_id"] is not None
                or whole_chat(root, source["conversation_id"])):
            required.add(("message", question["id"]))
        if required - disposed.keys():
            fail("incomplete_closure")


def validate_body(body):
    exact(body, BODY_FIELDS)
    if type(body["conversation_schema"]) is not int or body["conversation_schema"] != 3 or type(body["source_kind"]) is not str or body["source_kind"] not in KINDS:
        fail("schema")
    conversation._id(body["owner_id"]); conversation._id(body["id"])
    if type(body["source_body"]) is not dict or body["source_body"].get("id") != body["id"] or body["source_body"].get("owner_id") != body["owner_id"]:
        fail("object_identity")
    exact(body["replaces"], {"revision_id", "schema_version", "purge_ids"})
    from .sync_event_ext import _hash
    _hash(body["replaces"]["revision_id"])
    schema = body["replaces"]["schema_version"]
    if type(schema) is not int or schema not in {1, 2} or schema == 1 and body["source_kind"] == "conversation_title_run":
        fail("schema")
    purges = body["replaces"]["purge_ids"]
    if conversation._array(conversation._id)(purges) != sorted(set(purges)) or not purges or type(body["private_dispositions"]) is not list:
        fail("fence_required")
    disposed = _disposed(body)
    if not disposed or any(item["purge_id"] not in purges for item in disposed.values()):
        fail("fence_required")
    _safe_source(body)


def validate_payload(revision, body):
    revision = normalize_revision(revision)
    validate_body(body)
    if revision["schema_version"] != 3 or revision["operation"] != "put" or revision["kind"] != body["source_kind"] or revision["object_id"] != body["id"]:
        fail("schema")
    raw = encode(body)
    if revision["payload"] != dict(sha256=hashlib.sha256(raw).hexdigest(), byte_length=len(raw), codec="json"):
        fail("payload_digest")


def represented_objects(body):
    validate_body(body)
    return source_objects(body["source_kind"], body["source_body"], body["replaces"]["schema_version"])


def source_objects(kind, source, schema):
    """Structural identities shared by checked replacement/native codecs."""
    result = {(kind, source["id"])}
    if kind == "ordinary_answer":
        result.update((table, identifier) for table, identifier in _records(kind, source, schema) if table != "ai_run")
    elif kind == "conversation":
        result.update(("conversation_link", row["id"]) for row in source.get("links", []))
    return result


def dependencies(body):
    validate_body(body)
    return source_dependencies(body["source_kind"], body["source_body"], body["replaces"]["schema_version"], _disposed(body))


def source_dependencies(kind, source, schema, disposed):
    """Typed dependency recipe; callers validate their own history envelope."""
    refs = set()
    def add(logical, identifier, role="organization"):
        if identifier:
            refs.add((logical, identifier, role))
    def metadata(snapshot):
        reply = snapshot.get("reply") or {}
        for field in ("question_id", "question_version_id", "parent_answer_id", "retry_of", "requested_parent", "edit_of"):
            add("message", reply.get(field))
        for identifier in snapshot.get("source_history_message_ids", []):
            add("message", identifier)
        origin = snapshot.get("branch_origin") or {}
        add("conversation_identity", origin.get("conversation_id"))
        for field in ("message_id", "source_message_id"):
            add("message", origin.get(field))
        for parent in (snapshot.get("branch_merge") or {}).get("parents", []):
            add("conversation_identity", parent["id"]); add("message", parent["source_id"])
        for item in (snapshot.get("branch_merge") or {}).get("references", []):
            add("message", item["id"])
    if kind == "conversation":
        add("conversation_identity", source["id"])
        for link in source.get("links", []):
            add("legacy_" + link["target_type"], link["target_id"])
        if ("conversation", source["id"]) not in disposed:
            proof = source.get("title_proof", {})
            if proof.get("kind") == "question":
                add("message", proof["question_id"], "content")
            elif proof.get("kind") in {"ai", "merge"}:
                add("conversation_title_run" if proof["kind"] == "ai" else "ordinary_answer", proof["run_id"], "content")
        for row in source.get("origins", []):
            add("ordinary_answer", row["run_id"]); metadata({"branch_origin": row["origin"]})
        for row in source.get("merges", []):
            add("ordinary_answer", row["run_id"]); metadata({"branch_merge": row["merge"]})
    else:
        add("conversation_identity", source["conversation_id"])
        table = "ai_run" if kind == "ordinary_answer" else kind
        if (table, source["id"]) in disposed:
            metadata(source["snapshot"])
        else:
            refs.update(conversation._snapshot_dependencies(source["snapshot"]))
        if kind == "ordinary_answer":
            context = source["context"]
            if context and ("context_snapshot", context["id"]) not in disposed:
                refs.update(conversation._context_dependencies(context))
        else:
            for identifier in source["input_message_ids"]:
                add("message", identifier)
            add("ordinary_answer", source["trigger_ai_run_id"])
    represented = source_objects(kind, source, schema)
    return sorted(ref for ref in refs if ref[:2] not in represented)


def logical_dependencies(body):
    return [dict(kind=kind, object_id=identifier, role=role) for kind, identifier, role in dependencies(body)]


def _select(runtime, kind, source, schema, fences, prior=()):
    records = _records(kind, source, schema)
    candidates = {key: [] for key in records}
    for item in prior:
        _disposition(item, fences)
        key = item["source_table"], item["key"]["id"]
        if key not in candidates:
            fail("disposition_scope")
        candidates[key].append(deepcopy(item))
    for purge_id, fence in fences.items():
        for key, path in _scope(runtime, fence).items():
            if key in records:
                if (key[0]=='conversation' and source['title_source']=='manual'
                        and not whole_chat(path[0],source['id'])):
                    continue
                candidates[key].append(dict(source_table=key[0], key={"id": key[1]}, fields=sorted(MASKS[key[0]]),
                    purge_id=purge_id, purged_at=fence["created_at"], lineage_path=path))
    return sorted((min(items, key=encode) for items in candidates.values() if items), key=lambda item: (item["source_table"], item["key"]["id"]))


def _check_authority(body, fences):
    for item in body["private_dispositions"]:
        _disposition(item, fences)
    if set(body["replaces"]["purge_ids"]) - fences.keys():
        fail("fence_required")
    erased = {_root(root) for fence in fences.values() for root in fence["target_roots"]}
    # A typed scope cannot claim to clear only one message while leaving a
    # directly fenced run's model/source/coach prompt in the same aggregate.
    source, kind = body["source_body"], body["source_kind"]
    if kind == "ordinary_answer" and ("ai_run", source["id"]) not in _disposed(body):
        snapshot = source["snapshot"]
        scope = snapshot.get("source_scope") or {}
        direct = {("ordinary_answer", source["id"]), ("coach_conversation", source["conversation_id"]), ("ordinary_conversation",source["conversation_id"])}
        direct.update(("material_root", identifier) for identifier in scope.get("material_ids", []))
        direct.update(("material_version", identifier) for identifier in scope.get("version_ids", []))
        plans = (snapshot.get("coach") or {}).get("inputs", {}).get("plans", [])
        for plan in plans:
            direct.update((logical, plan["id"]) for logical in ("plan_content", "learning_plan"))
        if direct & erased:
            fail("residual_body_fenced")
    for logical, identifier, role in dependencies(body):
        if role == "content" and ((logical, identifier) in erased or logical == "learning_plan" and ("plan_content", identifier) in erased):
            fail("residual_body_fenced")


def _remaining_safe(runtime, body, fences):
    _check_authority(body, fences)
    expected = _select(runtime, body["source_kind"], body["source_body"], body["replaces"]["schema_version"], fences, body["private_dispositions"])
    if {(item["source_table"], item["key"]["id"]) for item in expected} - _disposed(body).keys():
        fail("residual_body_fenced")


def prepare(runtime, fence, revision, body):
    revision = normalize_revision(revision)
    conversation.validate_payload(revision, body)
    if revision["kind"] not in KINDS or revision["workspace_id"] != runtime.workspace:
        fail("object")
    known = known_fences(runtime, fence)
    if revision["schema_version"] == 3:
        source, prior, replaces = deepcopy(body["source_body"]), body["private_dispositions"], body["replaces"]
    else:
        source, prior = deepcopy(body), []
        replaces = dict(revision_id=revision_id(revision), schema_version=revision["schema_version"], purge_ids=[])
    dispositions = _select(runtime, revision["kind"], source, replaces["schema_version"], known, prior)
    records = _records(revision["kind"], source, replaces["schema_version"])
    scoped_purges = {identifier for identifier, item in known.items() if records.keys() & _scope(runtime, item).keys()}
    if not dispositions or fence["purge_id"] not in scoped_purges | set(replaces["purge_ids"]):
        fail("scope_unrelated")
    purge_ids = sorted(set(replaces["purge_ids"]) | scoped_purges | {item["purge_id"] for item in dispositions})
    value = dict(owner_id=source["owner_id"], id=source["id"], conversation_schema=3, source_kind=revision["kind"],
        source_body=_apply_masks(revision["kind"], source, replaces["schema_version"], dispositions),
        replaces=replaces | dict(purge_ids=purge_ids), private_dispositions=dispositions)
    validate_body(value)
    _remaining_safe(runtime, value, known)
    roots = {_root(item) for item in revision["lineage"]}
    erased = {_root(root) for key in purge_ids for root in known[key]["target_roots"]}
    roots -= erased
    references = []
    local_owner = next((owner for owner, portable in runtime.owner_mapping.items() if portable == value["owner_id"]), None)
    if local_owner is None:
        fail("owner_mismatch")
    callback = getattr(runtime, "logical_reference", None)
    for kind, identifier, role in dependencies(value):
        if callback is None:
            fail("survivor_reference_unavailable")
        ref, inherited = callback(kind, identifier, role, local_owner, skip=(revision["kind"], revision["object_id"]))
        if ref is not None:
            if kind == "conversation_identity" and ((ref["kind"], ref["object_id"]) != (kind, identifier)
                    and not (replaces["schema_version"] == 1 and (ref["kind"], ref["object_id"]) == ("conversation", identifier) and ref["role"] == "organization")):
                fail("identity_reference")
            references.append(ref)
            if role == "content":
                roots.add((ref["kind"], ref["object_id"]))
                roots.update(_root(item) for item in inherited)
    if roots & erased:
        fail("residual_lineage_fenced")
    raw = encode(value)
    canonical = known[min(purge_ids)]
    safe = normalize_revision(revision | dict(schema_version=3, operation="put", parents=[replaces["revision_id"]], refs=references,
        lineage=[dict(kind=kind, object_id=identifier) for kind, identifier in sorted(roots)],
        origin_device_id=canonical["initiator_device_id"], created_at=canonical["created_at"],
        payload=dict(sha256=hashlib.sha256(raw).hexdigest(), byte_length=len(raw), codec="json")))
    return safe, value


def validate_replacement(revision, body, proof, fences, *, original_revision=None, original_body=None):
    revision = normalize_revision(revision)
    validate_payload(revision, body)
    exact(proof, PROOF_FIELDS | {"proof_version", "replacement"})
    from .sync_receive import position
    from .sync_event_ext import _hash
    position(proof["position"]); conversation._id(proof["group_id"]); _hash(proof["revision_id"]); conversation._i(proof["group_member_index"])
    known = _fences(list(fences.values()) if type(fences) is dict else fences, revision["workspace_id"])
    if type(proof["proof_version"]) is not int or proof["proof_version"] != 2:
        fail("proof_version")
    if (proof["workspace_id"] != revision["workspace_id"] or proof["revision_id"] != body["replaces"]["revision_id"]
            or proof["object"] != dict(kind=revision["kind"], object_id=revision["object_id"])
            or revision["parents"] != [proof["revision_id"]] or proof["purge_id"] not in body["replaces"]["purge_ids"]):
        fail("proof_relationship")
    replacement = proof["replacement"]
    if type(replacement) is not dict or set(replacement) not in ({"source_revision_id", "revision"}, {"source_revision_id", "revision", "source_revision"}):
        fail("proof_relationship")
    if {key: value for key, value in replacement.items() if key != "source_revision"} != dict(source_revision_id=proof["revision_id"], revision=revision):
        fail("proof_relationship")
    if "source_revision" in replacement:
        metadata = normalize_revision(replacement["source_revision"])
        if (revision_id(metadata) != proof["revision_id"] or metadata["workspace_id"] != revision["workspace_id"]
                or metadata["kind"] != revision["kind"] or metadata["object_id"] != revision["object_id"]
                or metadata["schema_version"] != body["replaces"]["schema_version"]):
            fail("source_revision")
    if proof["purge_id"] not in known:
        fail("fence_required")
    path = proof["lineage_path"]
    if (type(path) is not list or not 1 <= len(path) <= 64 or path[-1] != proof["object"]
            or _root(path[0]) not in {_root(root) for root in known[proof["purge_id"]]["target_roots"]}):
        fail("path")
    _check_authority(body, known)
    erased = {_root(root) for key in body["replaces"]["purge_ids"] for root in known[key]["target_roots"]}
    if erased & {_root(root) for root in revision["lineage"]}:
        fail("residual_lineage_fenced")
    if any(ref["kind"] == "conversation" and (ref["role"] != "organization" or body["replaces"]["schema_version"] != 1) for ref in revision["refs"]):
        fail("identity_reference")
    if original_revision is not None:
        if original_body is None:
            fail("source_required")
        conversation.validate_payload(original_revision, original_body)
        source_id = original_body["replaces"]["revision_id"] if original_revision["schema_version"] == 3 else revision_id(original_revision)
        if source_id != body["replaces"]["revision_id"] or original_revision["kind"] != revision["kind"] or original_revision["workspace_id"] != revision["workspace_id"]:
            fail("source_revision")
        source = original_body["source_body"] if original_revision["schema_version"] == 3 else original_body
        if _apply_masks(revision["kind"], source, body["replaces"]["schema_version"], body["private_dispositions"]) != body["source_body"]:
            fail("source_facts_changed")
        if original_revision["schema_version"] == 3:
            if (not set(original_body["replaces"]["purge_ids"]) <= set(body["replaces"]["purge_ids"])
                    or not _disposed(original_body).keys() <= _disposed(body).keys()):
                fail("nonmonotonic_replacement")
    return revision, body


def _store(runtime):
    return runtime.stores["main"]


def _load(runtime, c, identifier):
    store = _store(runtime)
    row = c.execute("SELECT revision_cipher FROM sync_revision WHERE revision_id=?", (identifier,)).fetchone()
    if row is None:
        fail("archive_unavailable")
    revision = parse(store.cipher.open(row[0]))
    row = c.execute("SELECT content_cipher FROM sync_payload WHERE sha256=?", (revision["payload"]["sha256"],)).fetchone()
    if row is None or revision_id(revision) != identifier:
        fail("archive_integrity")
    body = parse(store.cipher.open(row[0]))
    validate_payload(revision, body)
    return revision, body


def _check_local_archive(runtime, c, revision, body, proof, fences):
    original = c.execute("SELECT revision_cipher FROM sync_revision WHERE revision_id=?", (proof["revision_id"],)).fetchone()
    if original is None:
        return
    original_revision = parse(_store(runtime).cipher.open(original[0]))
    payload = c.execute("SELECT content_cipher FROM sync_payload WHERE sha256=?", (original_revision["payload"]["sha256"],)).fetchone()
    if payload:
        validate_replacement(revision, body, proof, fences, original_revision=original_revision,
            original_body=parse(_store(runtime).cipher.open(payload[0])))


def index_replacement(runtime, c, revision, body, proof, fences):
    if not c.in_transaction:
        fail("transaction_required")
    known = known_fences(runtime, *(list(fences.values()) if type(fences) is dict else fences))
    revision, body = validate_replacement(revision, body, proof, known)
    _remaining_safe(runtime, body, known)
    _check_local_archive(runtime, c, revision, body, proof, known)
    identifier = revision_id(revision)
    if _load(runtime, c, identifier) != (revision, body):
        fail("archive_integrity")
    source = body["replaces"]["revision_id"]
    old = c.execute("SELECT replacement_revision_id FROM sync_object_replacement WHERE source_revision_id=?", (source,)).fetchone()
    if old and old[0] != identifier:
        old_revision, old_body = _load(runtime, c, old[0])
        validate_replacement(revision, body, proof, known, original_revision=old_revision, original_body=old_body)
    c.execute("""INSERT INTO sync_object_replacement VALUES (?,?,?,1) ON CONFLICT(source_revision_id) DO UPDATE SET
        replacement_revision_id=excluded.replacement_revision_id,purge_ids_json=excluded.purge_ids_json""",
        (source, identifier, encode(body["replaces"]["purge_ids"]).decode()))


def required_blobs(revision, body):
    validate_payload(revision, body)
    return []


def _put(c, table, values, owner, *, immutable=()):
    old = conversation._row(c, f"SELECT * FROM {table} WHERE id=?", (values["id"],))
    if old:
        if "identity_id" in old:
            if old["identity_id"] != owner:
                fail("owner_mismatch")
        else:
            conversation._owned_conversation(c, old["conversation_id"], owner)
        if any(old[key] != values[key] for key in immutable):
            fail("source_facts_changed")
        keys = [key for key in values if key != "id"]
        c.execute(f"UPDATE {table} SET {','.join(key+'=?' for key in keys)} WHERE id=?", (*[values[key] for key in keys], values["id"]))
    else:
        conversation._insert(c, table, values)


def project(runtime, c, revision, body, local_owner, proof, fences):
    validate_replacement(revision, body, proof, fences)
    if not c.in_transaction:
        fail("transaction_required")
    known = _fences(list(fences.values()) if type(fences) is dict else fences, revision["workspace_id"])
    _remaining_safe(runtime, body, known)
    if runtime.owner_mapping.get(local_owner) != body["owner_id"]:
        fail("owner_mismatch")
    conversation._mapping(c, local_owner, body["owner_id"])
    kind, source, disposed = body["source_kind"], body["source_body"], _disposed(body)
    cid = source["id"] if kind == "conversation" else source["conversation_id"]
    conversation._owned_conversation(c, cid, local_owner)
    conversation._main_dependencies(c, kind, body, local_owner)
    # First receivers need no preexisting source archive. When one exists,
    # compare immutable history against it before touching the business rows.
    _check_local_archive(runtime, c, revision, body, proof, known)
    return project_authorized(runtime,c,revision,body,local_owner,known,disposed)


def project_authorized(runtime,c,revision,body,local_owner,known,disposed):
    """Project a fully validated typed safe archive, including native views."""
    kind, source = body['source_kind'], body['source_body']
    cid = source['id'] if kind=='conversation' else source['conversation_id']
    conversation._mapping(c,local_owner,body['owner_id'])
    conversation._owned_conversation(c,cid,local_owner)
    conversation._main_dependencies(c,kind,body,local_owner)
    if kind == "conversation":
        values = {key: source[key] for key in conversation._CONVERSATION_COLUMNS if key not in {"identity_id", "title_generation_status"}}
        item = disposed.get(("conversation", cid))
        if item and not item.get('unavailable_fields'):
            root = item["lineage_path"][0]
            material = root["kind"] in {"material_root", "material_version"}
            whole = whole_chat(root,cid)
            values.update(title="新的学习对话" if material or root["kind"]=="ordinary_conversation" else "学习教练", title_source="placeholder", title_generated_at=None,
                updated_at=item["purged_at"], title_revision=source["title_revision"] + int(material or whole))
            if whole:
                values["deleted_at"] = item["purged_at"]
        values.update(identity_id=local_owner, title_generation_status="idle")
        _put(c, "conversation", values, local_owner, immutable=("created_at", "conversation_kind"))
        for link in source.get("links", []):
            _put(c, "conversation_link", link, local_owner, immutable=tuple(conversation._LINK_COLUMNS))
        return
    if kind == "conversation_title_run":
        item = disposed["conversation_title_run", source["id"]]
        values = {key: deepcopy(value) for key, value in source.items() if key not in {"owner_id", "snapshot", "input_message_ids"}}
        values.update(identity_id=local_owner, forced=int(source["forced"]), provider_profile_id=None, provider_model_id=None,
            credential_version=None, config_snapshot_json="{}", input_message_ids_json="[]", status="superseded",
            error_kind="content_purged", error_message=None, generated_title=None, finished_at=item["purged_at"], updated_at=item["purged_at"])
        if item.get('unavailable_fields'):
            for field in ('status','finished_at','updated_at'):
                values[field]=source[field]
        _put(c, "conversation_title_run", values, local_owner, immutable=("conversation_id", "created_at", "trigger_ai_run_id"))
        return
    context = source["context"]
    if context:
        values = deepcopy(context)
        values["payload"] = encode(values["payload"]).decode()
        existing = conversation._row(c, "SELECT * FROM context_snapshot WHERE id=?", (context["id"],))
        if existing and ("context_snapshot", context["id"]) not in disposed and any(existing[key] != values[key] for key in values):
            fail("immutable_content")
        _put(c, "context_snapshot", values, local_owner, immutable=("conversation_id", "created_at"))
    item = disposed.get(("ai_run", source["id"]))
    values = {key: deepcopy(value) for key, value in source.items() if key not in {"owner_id", "snapshot", "messages", "context", "config_version", "provider_profile_id", "provider_model_id"}}
    saved_snapshot = deepcopy(source["snapshot"])
    values.update(identity_id=local_owner, provider_profile_id=None, provider_model_id=None, credential_version=None, config_version=None)
    if item and not item.get('unavailable_fields'):
        material_ids = sorted({root["object_id"] for identifier in body.get('replaces',{}).get('purge_ids',body.get('baseline_fences',[]))
            for root in known[identifier]["target_roots"] if root["kind"] == "material_root"})
        saved_snapshot.update(source_scope={"purged": True, **({"material_ids": material_ids} if material_ids else {})})
        root = item["lineage_path"][0]
        if root["kind"] not in {"material_root", "material_version", "ordinary_answer"}:
            saved_snapshot["coach_source_purged"] = True
        values.update(status="canceled", error_kind="content_purged", error_message=None, finished_at=item["purged_at"], updated_at=item["purged_at"])
    values["config_snapshot_json"] = encode(saved_snapshot).decode()
    # Message FKs point back to this inert row; install them after the row.
    request, response = values["request_message_id"], values["response_message_id"]
    previous = conversation._row(c, "SELECT * FROM ai_run WHERE id=?", (source["id"],))
    if previous and previous["error_kind"] == "content_purged" and item is None:
        fail("purged_content")
    if previous and any(previous[key] is not None and previous[key] != source[key] for key in ("request_message_id", "response_message_id", "context_snapshot_id")):
        fail("source_facts_changed")
    _put(c, "ai_run", values | dict(request_message_id=None, response_message_id=None), local_owner,
        immutable=("conversation_id", "created_at", "workflow"))
    sequence = c.execute("SELECT COALESCE(MAX(sequence),-1)+1 FROM message WHERE conversation_id=?", (cid,)).fetchone()[0]
    for message in source["messages"]:
        row = deepcopy(message)
        mask = disposed.get(("message", row["id"]))
        old = conversation._row(c, "SELECT * FROM message WHERE id=?", (row["id"],))
        for column in ("request_message_id", "response_message_id"):
            occupied = c.execute(f"SELECT id,identity_id FROM ai_run WHERE {column}=?", (row["id"],)).fetchone()
            if occupied and (occupied[1] != local_owner or occupied[0] != source["id"] and
                    (column == "response_message_id" or source["request_message_id"] == row["id"])):
                fail("message_relationship")
        row.update(sequence=old["sequence"] if old else sequence, client_message_id=None)
        sequence += int(old is None)
        if mask and not mask.get('unavailable_fields'):
            row.update(content="", reasoning_content="", status="canceled", updated_at=mask["purged_at"])
        elif not mask and old and any(old[key] != row[key] for key in ("content", "reasoning_content", "status")):
            fail("immutable_content")
        _put(c, "message", row, local_owner, immutable=("conversation_id", "created_at", "role", "ai_run_id"))
    c.execute("UPDATE ai_run SET request_message_id=?,response_message_id=? WHERE id=?", (request, response, source["id"]))
