"""Typed fence-authorized surviving assessment views of original archives.

Source statuses, IDs and relationships remain historical facts in source_body.
SQL tombstones are the current erased view, never a rewritten original Change.
The host verifies original member/sequence/digest, resolves pinned references,
stores replacement bytes and coordinates fences/atomic group visibility.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib

from . import sync_assessment as assessment
from . import sync_submission as submission
from .sync_canonical import encode, normalize_revision, parse, revision_id
from .sync_history_redaction import known_fences, _fences, _root, PROOF_FIELDS
from .sync_storage import SyncStorageError


KINDS = assessment.KINDS | submission.KINDS
SCHEMA_VERSION = 3
BODY_FIELDS = {"owner_id", "id", "assessment_schema", "source_kind", "source_body", "replaces", "private_dispositions"}
DISPOSITION_FIELDS = {"source_table", "key", "fields", "purge_id", "purged_at", "lineage_path"}
SCOPE_FIELDS = {"source_table", "key", "lineage_path"}
ROOTS = {"artifact", "learning_artifact", "verification", "targeted_practice", "practice", "question_discussion", "material_root", "material_version", "ordinary_answer"}
MASKS = {
    "learning_verification": {"challenge": None, "answer_key": None, "legacy_submission": None, "result": None, "contract": None},
    "learning_verification_submission": {"content": None},
    "learning_verification_evaluation": {"result": None, "provider_snapshot": None, "reason": None},
    "learning_question_discussion": {"title": None},
    "learning_discussion_turn": {"user_content": None, "assistant_content": None, "reasoning_content": None,
        "sources": [], "provider_snapshot": {}, "reason": None},
    "learning_practice": {"request_fingerprint": None, "request": None, "contract": None, "content": None,
        "provider_name": None, "model": None, "reason": None},
    "learning_practice_attempt": {"request_fingerprint": None, "answer": None, "condition": None},
    "learning_practice_run": {"result": None, "reason": None, "provider_name": None, "model": None, "displayed_at": None},
}
STATE_TABLE = {"verification": "learning_verification", "question_discussion": "learning_question_discussion", "targeted_practice": "learning_practice"}
COLLECTIONS = {"verification": {"submissions": ("learning_verification_submission", assessment._SAVED_SUBMISSION),
        "evaluations": ("learning_verification_evaluation", assessment._EVALUATION)},
    "question_discussion": {"turns": ("learning_discussion_turn", assessment._TURN)},
    "targeted_practice": {"attempts": ("learning_practice_attempt", assessment._ATTEMPT), "runs": ("learning_practice_run", assessment._RUN)}}
STATE_FIELDS = {"verification": assessment._VERIFICATION, "question_discussion": assessment._DISCUSSION, "targeted_practice": assessment._PRACTICE}
CACHE = ["legacy_submission", "result"]


def fail(reason):
    raise SyncStorageError("sync_assessment_redaction_" + reason)


def exact(value, fields):
    if type(value) is not dict or set(value) != set(fields):
        fail("fields")


def endpoint(table, identifier):
    if type(table) is not str or table not in MASKS:
        fail("table")
    assessment._id(identifier)
    return dict(kind=table, object_id=identifier)


def _path(value, table, identifier, fence):
    if type(value) is not list or not 2 <= len(value) <= 64:
        fail("path")
    nodes = [_root(item) for item in value]
    if nodes[0] not in {_root(item) for item in fence["target_roots"]} or nodes[0][0] not in ROOTS or value[-1] != endpoint(table, identifier):
        fail("path")
    if any(kind not in ROOTS | set(MASKS) for kind, _ in nodes):
        fail("path")


def _scope(runtime, fence):
    callback = getattr(runtime, "history_assessment_scope", None)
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


def _records(kind, body):
    """Only these explicit typed aggregate rows are eligible for a disposition."""
    if kind == "verification_submission_source":
        return {("learning_verification_submission", body["id"]): (body, submission.FIELDS)}
    result = {(STATE_TABLE[kind], body["id"]): (body["state"], STATE_FIELDS[kind])}
    for name, (table, fields) in COLLECTIONS[kind].items():
        if type(body[name]) is not list:
            fail("fields")
        for row in body[name]:
            if type(row) is not dict:
                fail("fields")
            key = table, assessment._id(row.get("id"))
            if key in result:
                fail("duplicate_identity")
            result[key] = row, fields
    return result


def _whole(item):
    return item["source_table"] == "learning_verification" and item["fields"] == sorted(MASKS["learning_verification"])


def _disposition(item, fences=None):
    exact(item, DISPOSITION_FIELDS)
    exact(item["key"], {"id"})
    table, identifier = item["source_table"], item["key"]["id"]
    endpoint(table, identifier)
    assessment._id(item["purge_id"])
    from .sync_event_ext import _instant
    _instant(item["purged_at"])
    if item["fields"] not in ([sorted(MASKS[table]), CACHE] if table == "learning_verification" else [sorted(MASKS[table])]):
        fail("mask")
    if fences is not None:
        if item["purge_id"] not in fences:
            fail("fence_required")
        fence = fences[item["purge_id"]]
        _path(item["lineage_path"], table, identifier, fence)
        if item["purged_at"] != fence["created_at"]:
            fail("disposition_time")
        if _whole(item) and item["lineage_path"][0] != dict(kind="verification", object_id=identifier):
            fail("whole_verification_scope")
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


def _safe_source(kind, source, disposed, *, retained=False):
    if kind == "verification_submission_source":
        exact(source, submission.FIELDS)
    else:
        extras = set(COLLECTIONS[kind]) | ({"source_discussion_ids"} if kind == "question_discussion" else set())
        exact(source, {"owner_id", "id", "state"} | extras)
    assessment._id(source["owner_id"]); assessment._id(source["id"])
    records = _records(kind, source)
    if set(disposed) - records.keys():
        fail("disposition_scope")
    for key, (row, fields) in records.items():
        mask = disposed.get(key)
        checks = dict(fields)
        if mask:
            for field in mask["fields"]:
                expected = MASKS[key[0]][field]
                checks[field] = lambda value, expected=expected: value if value == expected and type(value) is type(expected) else fail("mask")
        assessment._shape(checks)(row)
        if row.get("purged_at") and (not retained or mask is None):
            fail("source_already_purged")
        if key[0] == "learning_verification_evaluation" and not mask and row["status"] == "succeeded" and row["result"] is None:
            fail("result_missing")
        if not mask and key[0] in {"learning_verification_evaluation", "learning_discussion_turn"} and row["provider_snapshot"] is not None and assessment._provider_snapshot(row["provider_snapshot"]) != row["provider_snapshot"]:
            fail("unfiltered_snapshot")
        if key[0] == "learning_practice_run" and not mask:
            if row["result"] is not None:
                (assessment._HINT if row["kind"] == "hint" else assessment._OPINION)(row["result"])
            if row["status"] == "succeeded" and row["result"] is None:
                fail("result_missing")
    if kind == "verification_submission_source":
        return records
    state = source["state"]
    if kind == "verification":
        subs = {row["id"]: row for row in source["submissions"]}
        if state["latest_submission_id"] is not None and state["latest_submission_id"] not in subs:
            fail("relationship")
        for row in source["submissions"]:
            if row["verification_id"] != source["id"]:
                fail("relationship")
        for row in source["evaluations"]:
            if row["submission_id"] not in subs:
                fail("relationship")
        if ("learning_verification", source["id"]) not in disposed or not _whole(disposed["learning_verification", source["id"]]):
            questions = state["challenge"].get("questions")
            answers = state["answer_key"].get("questions")
            if state["mode"] == "ai_challenge":
                if (not questions or not answers or len({row["id"] for row in questions}) != len(questions)
                        or [{key: row[key] for key in assessment._QUESTION} for row in answers] != questions):
                    fail("relationship")
                for row in source["submissions"]:
                    if row["content"] is not None and set(row["content"].get("responses", {})) != {item["id"] for item in questions}:
                        fail("relationship")
            elif questions is not None or answers is not None or any(row["content"] is not None
                    and "material" not in row["content"] for row in source["submissions"]):
                fail("relationship")
        # Clearing the whole verification requires every present private child;
        # partial submission erasure only clears its dependent evaluations/cache.
        whole = disposed.get(("learning_verification", source["id"]))
        if whole and _whole(whole) and set(records) - disposed.keys():
            fail("incomplete_closure")
        for row in source["evaluations"]:
            if ("learning_verification_submission", row["submission_id"]) in disposed and ("learning_verification_evaluation", row["id"]) not in disposed:
                fail("incomplete_closure")
        latest = state["latest_submission_id"]
        if latest and ("learning_verification_submission", latest) in disposed and ("learning_verification", source["id"]) not in disposed:
            fail("cache_not_disposed")
    elif kind == "question_discussion":
        if source["source_discussion_ids"] != sorted(set(assessment._array(assessment._id)(source["source_discussion_ids"]))) or source["id"] in source["source_discussion_ids"]:
            fail("relationship")
        for row in source["turns"]:
            if row["discussion_id"] != source["id"]:
                fail("relationship")
        item = disposed.get(("learning_question_discussion", source["id"]))
        if item and _whole_discussion(item) and set(records) - disposed.keys():
            fail("incomplete_closure")
    else:
        attempts = {row["id"] for row in source["attempts"]}
        for row in source["attempts"] + source["runs"]:
            if row["practice_id"] != source["id"]:
                fail("relationship")
        for row in source["runs"]:
            if row["kind"] == "evaluation" and row["attempt_id"] not in attempts or row["kind"] == "hint" and row["attempt_id"] is not None:
                fail("relationship")
        if ("learning_practice", source["id"]) in disposed and set(records) - disposed.keys():
            fail("incomplete_closure")
    return records


def _whole_discussion(item):
    return item["lineage_path"][0]["kind"] in {"artifact", "learning_artifact", "verification", "question_discussion"}


def validate_body(body):
    exact(body, BODY_FIELDS)
    if type(body["assessment_schema"]) is not int or body["assessment_schema"] != 3 or type(body["source_kind"]) is not str or body["source_kind"] not in KINDS:
        fail("schema")
    if type(body["source_body"]) is not dict:
        fail("fields")
    exact(body["replaces"], {"revision_id", "schema_version", "purge_ids"})
    from .sync_event_ext import _hash
    _hash(body["replaces"]["revision_id"])
    if type(body["replaces"]["schema_version"]) is not int or body["replaces"]["schema_version"] != 1:
        fail("schema")
    purges = body["replaces"]["purge_ids"]
    if assessment._array(assessment._id)(purges) != sorted(set(purges)) or not purges or type(body["private_dispositions"]) is not list:
        fail("fence_required")
    if body["owner_id"] != body["source_body"].get("owner_id") or body["id"] != body["source_body"].get("id"):
        fail("object_identity")
    disposed = _disposed(body)
    if not disposed or any(item["purge_id"] not in purges for item in disposed.values()):
        fail("fence_required")
    _safe_source(body["source_kind"], body["source_body"], disposed)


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
    return {(body["source_kind"], body["id"])} | set(_records(body["source_kind"], body["source_body"]))


def logical_dependencies(body):
    validate_body(body)
    kind, source, disposed = body["source_kind"], body["source_body"], _disposed(body)
    return _logical_dependencies(kind, source, disposed)


def _logical_dependencies(kind, source, disposed):
    """Typed dependency recipe shared with retained-SQL native baselines."""
    refs = set()
    def add(logical, identifier, role="content"):
        if identifier:
            refs.add((logical, identifier, role))
    def help_records(content):
        # These closed records contain only provided/displayed IDs and times;
        # the actual reference answer or discussion prose is not copied here.
        for item in (content or {}).get("help_context", {}).get("records", []):
            if item["kind"] == "reference_answer":
                add("learning_verification_evaluation", item["evaluation_id"], "organization")
            else:
                add("learning_question_discussion", item["discussion_id"], "organization")
                add("learning_discussion_turn", item["turn_id"], "organization")
    if kind == "verification_submission_source":
        add("learning_verification", source["verification_id"], "organization")
        help_records(source["content"])
    elif kind == "verification":
        state = source["state"]
        for field, logical in (("action_id", "learning_action"), ("delegation_id", "learning_delegation"), ("session_id", "learning_session")):
            add(logical, state[field], "organization")
        if state["contract"]:
            add("learning_criterion_version", state["contract"]["criterion_id"], "organization")
        for row in source["submissions"]:
            add("learning_artifact", row["artifact_id"], "organization" if ("learning_verification_submission", row["id"]) in disposed else "content")
            help_records(row["content"])
        for row in source["evaluations"]:
            add("learning_analysis_run", row["evidence_run_id"], "organization" if ("learning_verification_evaluation", row["id"]) in disposed else "content")
    else:
        state = source["state"]
        all_private = all(key in disposed for key in _records(kind, source))
        for field, logical in (("verification_id", "learning_verification"), ("submission_id", "learning_verification_submission"), ("evaluation_id", "learning_verification_evaluation")):
            add(logical, state[field], "organization" if all_private else "content")
        if kind == "question_discussion":
            add("learning_question_discussion", state["branch_parent_id"], "organization")
            add("learning_discussion_turn", state["branch_turn_id"], "organization")
            for identifier in source["source_discussion_ids"]:
                add("learning_question_discussion", identifier, "organization" if all_private else "content")
            for row in source["turns"]:
                if ("learning_discussion_turn", row["id"]) in disposed:
                    continue
                refs.update(assessment._snapshot_dependencies(row["provider_snapshot"]))
                for item in row["sources"]:
                    if item["kind"] == "teaching":
                        add("conversation", item["conversation_id"]); add("message", item["message_id"])
                    else:
                        add("learning_question_discussion", item["discussion_id"]); add("learning_discussion_turn", item["turn_id"])
        else:
            if state["contract"]:
                add("learning_criterion_version", state["contract"]["criterion_id"], "organization")
            if state["request"]:
                for field in ("previous_id", "recheck_id"):
                    add("learning_practice", state["request"][field])
            for row in source["attempts"]:
                for item in (row["condition"] or {}).get("records", []):
                    if item["kind"] == "source_feedback":
                        add("learning_verification_evaluation", item["run_id"])
                    elif item["kind"] in {"hint", "evaluation"}:
                        add("learning_practice_run", item["run_id"])
                    else:
                        prefix = item["kind"] + ":"
                        if not item["run_id"].startswith(prefix):
                            fail("relationship")
                        add("learning_discussion_turn" if item["kind"] == "discussion_reply" else "learning_verification_evaluation", item["run_id"][len(prefix):])
    represented = {(kind, source["id"])} | set(_records(kind, source))
    return [dict(kind=kind, object_id=identifier, role=role) for kind, identifier, role in sorted(refs) if (kind, identifier) not in represented]


def _apply_masks(kind, source, dispositions):
    value = deepcopy(source)
    rows = _records(kind, value)
    for item in dispositions:
        row = rows[item["source_table"], item["key"]["id"]][0]
        for field in item["fields"]:
            row[field] = deepcopy(MASKS[item["source_table"]][field])
    return value


def _select_dispositions(runtime, source_kind, source, fences, prior=()):
    records = _records(source_kind, source)
    scopes = {key: _scope(runtime, value) for key, value in fences.items()}
    candidates = {key: [] for key in records}
    for item in prior:
        _disposition(item, fences)
        key = item["source_table"], item["key"]["id"]
        if key not in candidates:
            fail("disposition_scope")
        candidates[key].append(deepcopy(item))
    for purge_id, fence in fences.items():
        for key in records:
            path = scopes[purge_id].get(key)
            if path is None:
                continue
            table, identifier = key
            if table == "learning_verification" and path[0] != dict(kind="verification", object_id=identifier):
                # A present-day cache update is not authority over every old
                # cache. Derive the old cache solely from its archived latest ID.
                continue
            if source_kind in {"question_discussion", "targeted_practice"} and path[0]["kind"] in {"artifact", "learning_artifact"}:
                # The aggregate retains this stable source ID after its
                # private fields are masked. Carry that typed edge explicitly.
                anchor = endpoint("learning_verification_submission", source["state"]["submission_id"])
                if anchor not in path:
                    path = path[:-1] + [anchor, path[-1]]
            fields = sorted(MASKS[table])
            candidates[key].append(dict(source_table=table, key={"id": identifier}, fields=fields,
                purge_id=purge_id, purged_at=fence["created_at"], lineage_path=path))
    if source_kind == "verification":
        # An old head can still cache A while current SQL already points at B.
        # This relationship comes from that old archive, not current state.
        latest = source["state"]["latest_submission_id"]
        for item in candidates.get(("learning_verification_submission", latest), []):
            path = deepcopy(item["lineage_path"]) + [endpoint("learning_verification", source["id"])]
            candidates["learning_verification", source["id"]].append(dict(source_table="learning_verification", key={"id": source["id"]},
                fields=CACHE, purge_id=item["purge_id"], purged_at=item["purged_at"], lineage_path=path))
    return sorted((min(values, key=lambda item: (-len(item["fields"]), encode(item))) for values in candidates.values() if values), key=lambda item: (item["source_table"], item["key"]["id"]))


def _source_metadata(revision, body, metadata):
    if metadata is None:
        return None
    metadata = normalize_revision(metadata)
    if (revision_id(metadata) != body["replaces"]["revision_id"]
            or metadata["workspace_id"] != revision["workspace_id"]
            or metadata["kind"] != revision["kind"] or metadata["object_id"] != revision["object_id"]
            or metadata["schema_version"] != body["replaces"]["schema_version"]):
        fail("source_revision")
    return metadata


def _original_metadata(runtime, revision, body):
    if revision["schema_version"] != 3:
        return _source_metadata(revision, body, revision)
    identifier = body["replaces"]["revision_id"]
    for store in runtime.stores.values():
        row = store.db.fetchone("SELECT revision_cipher FROM sync_revision WHERE revision_id=?", (identifier,))
        if row:
            return _source_metadata(revision, body, parse(store.cipher.open(row[0])))
    return None


def _descendant(root, kind, metadata):
    # The exact eraser scope authorizes rows at preparation. On a first
    # receiver the original member's canonical metadata additionally proves
    # that this aggregate carried the ancestor before its prose disappeared.
    if kind not in {"question_discussion", "targeted_practice"}:
        fail("unsupported_closure")
    if metadata is None:
        fail("descendant_metadata_required")
    if root not in metadata["lineage"]:
        fail("descendant_lineage_missing")


def _check_authority(body, fences, source_metadata=None):
    source, disposed = body["source_body"], _disposed(body)
    kind = body["source_kind"]
    _authority(kind, source, disposed, fences, source_metadata)
    if set(body["replaces"]["purge_ids"]) - fences.keys():
        fail("fence_required")


def _authority(kind, source, disposed, fences, source_metadata=None):
    """Check typed root relationships without requiring an original Revision."""
    records = _records(kind, source)
    for item in disposed.values():
        _disposition(item, fences)
        table, identifier = item["source_table"], item["key"]["id"]
        root = item["lineage_path"][0]
        root_kind, root_id = _root(root)
        # A paired peer certifies erased edges, but the surviving typed IDs
        # must still agree. A material/answer proof cannot erase assessments,
        # nor can one artifact erase another submission in the same challenge.
        if kind in {"verification", "verification_submission_source"}:
            verification_id = source["id"] if kind == "verification" else source["verification_id"]
            if root_kind == "verification":
                if root_id != verification_id:
                    fail("verification_scope")
            elif root_kind in {"artifact", "learning_artifact"}:
                row = records[table, identifier][0]
                if table == "learning_verification_evaluation":
                    row = records["learning_verification_submission", row["submission_id"]][0]
                if table != "learning_verification" and row["artifact_id"] != root_id:
                    fail("artifact_scope")
            else:
                fail("unsupported_closure")
        elif root_kind in {"material_root", "material_version", "ordinary_answer"}:
            if kind != "question_discussion":
                fail("unsupported_closure")
        elif root_kind == "verification":
            if source["state"]["verification_id"] != root_id:
                _descendant(root, kind, source_metadata)
        elif root_kind in {"practice", "targeted_practice"}:
            if kind != "targeted_practice":
                fail("practice_scope")
            if source["id"] != root_id:
                _descendant(root, kind, source_metadata)
        elif root_kind == "question_discussion":
            if kind != "question_discussion" or (source["id"] != root_id and root_id not in source["source_discussion_ids"]
                    and source["state"]["branch_parent_id"] != root_id):
                _descendant(root, kind, source_metadata)
        elif root_kind in {"artifact", "learning_artifact"}:
            if endpoint("learning_verification_submission", source["state"]["submission_id"]) not in item["lineage_path"]:
                fail("artifact_scope")
        else:
            fail("unsupported_closure")
        if table == "learning_verification" and item["fields"] == CACHE:
            latest = source["state"]["latest_submission_id"]
            child = disposed.get(("learning_verification_submission", latest))
            if (child is None or child["purge_id"] != item["purge_id"]
                    or item["lineage_path"] != child["lineage_path"] + [endpoint("learning_verification", source["id"])]):
                fail("cache_scope")
            if root["kind"] in {"artifact", "learning_artifact"}:
                row = _records(kind, source)["learning_verification_submission", latest][0]
                if row["artifact_id"] != root["object_id"]:
                    fail("cache_scope")


def _remaining_safe(runtime, body, fences, source_metadata=None):
    _check_authority(body, fences, source_metadata)
    expected = _select_dispositions(runtime, body["source_kind"], body["source_body"], fences, body["private_dispositions"])
    masks = {(item["source_table"], item["key"]["id"]): set(item["fields"]) for item in body["private_dispositions"]}
    if any(not set(item["fields"]) <= masks.get((item["source_table"], item["key"]["id"]), set()) for item in expected):
        fail("residual_body_fenced")


def _archive_objects(runtime, ref):
    callback = getattr(runtime, "read_archive", None)
    if callback is None:
        fail("archive_required")
    from .sync_history_store import resolved_id
    body = callback(resolved_id(runtime, ref["revision_id"]))
    if body.get("assessment_schema") == 3:
        objects = represented_objects(body)
    elif ref["kind"] in assessment.KINDS:
        objects = assessment.represented_objects(ref["kind"], body)
    elif ref["kind"] in submission.KINDS:
        objects = submission.represented_objects(ref["kind"], body)
    elif ref["kind"] in {"learning_stream", "standard_package"}:
        from .sync_domain_links import represented
        objects = represented(runtime, ref["revision_id"])
    else:
        from .sync_domain_capture import adapter
        component=adapter(ref['kind'])
        objects = component.represented_objects(ref["kind"], body)
    return set(objects), body["owner_id"]


def _pinned_refs(runtime, revision, body):
    dependencies = logical_dependencies(body)
    if not dependencies:
        return []
    candidates = []
    for ref in revision["refs"]:
        try:
            candidates.append((ref, *_archive_objects(runtime, ref)))
        except SyncStorageError as error:
            # A removed content dependency may have no surviving payload.
            # It may be dropped only if every remaining typed dependency can
            # still be matched below; required structure never gets invented.
            if str(error) != "sync_history_unavailable":
                raise
    result = {}
    for dependency in dependencies:
        key = dependency["kind"], dependency["object_id"]
        if key[0]=='material_root':
            if dict(kind=key[0],object_id=key[1]) not in revision['lineage']:fail('pinned_reference_missing')
            continue
        matches = [ref for ref, objects, owner in candidates if key in objects and owner == body["owner_id"]
            and (dependency["role"] == "organization" or ref["role"] == "content")]
        if not matches:
            fail("pinned_reference_missing")
        ref = min(matches, key=lambda value: encode(value))
        identity = ref["kind"], ref["object_id"], ref["revision_id"]
        role = "content" if dependency["role"] == "content" or result.get(identity, {}).get("role") == "content" else "organization"
        result[identity] = ref | dict(role=role)
    return list(result.values())


def prepare(runtime, fence, revision, body):
    revision = normalize_revision(revision)
    (submission if revision["kind"] in submission.KINDS else assessment).validate_payload(revision, body)
    if revision["kind"] not in KINDS or revision["workspace_id"] != runtime.workspace:
        fail("object")
    known = known_fences(runtime, fence)
    if revision["schema_version"] == 3:
        source, prior, replaces = deepcopy(body["source_body"]), body["private_dispositions"], body["replaces"]
    else:
        source, prior = deepcopy(body), []
        replaces = dict(revision_id=revision_id(revision), schema_version=revision["schema_version"], purge_ids=[])
    relevant = {key: value for key, value in known.items() if key == fence["purge_id"] or key in replaces["purge_ids"]
        or {_root(root) for root in value["target_roots"]} & {_root(root) for root in revision["lineage"]}}
    dispositions = _select_dispositions(runtime, revision["kind"], source, relevant, prior)
    if not dispositions:
        fail("scope_unrelated")
    purge_ids = sorted(set(replaces["purge_ids"]) | {item["purge_id"] for item in dispositions})
    value = dict(owner_id=source["owner_id"], id=source["id"], assessment_schema=3, source_kind=revision["kind"],
        source_body=_apply_masks(revision["kind"], source, dispositions),
        replaces=replaces | dict(purge_ids=purge_ids), private_dispositions=dispositions)
    validate_body(value)
    _remaining_safe(runtime, value, relevant, _original_metadata(runtime, revision, value))
    erased = {_root(root) for key in purge_ids for root in known[key]["target_roots"]}
    roots = {_root(root) for root in revision["lineage"]} - erased
    references = _pinned_refs(runtime, revision, value)
    raw = encode(value)
    canonical = known[min(purge_ids)]
    safe = normalize_revision(revision | dict(schema_version=3, operation="put", parents=[replaces["revision_id"]],
        refs=references, lineage=[dict(kind=kind, object_id=identifier) for kind, identifier in sorted(roots)],
        origin_device_id=canonical["initiator_device_id"], created_at=canonical["created_at"],
        payload=dict(sha256=hashlib.sha256(raw).hexdigest(), byte_length=len(raw), codec="json")))
    return safe, value


def validate_replacement(revision, body, proof, fences, *, original_revision=None, original_body=None):
    revision = normalize_revision(revision)
    validate_payload(revision, body)
    exact(proof, PROOF_FIELDS | {"proof_version", "replacement"})
    from .sync_receive import position
    from .sync_event_ext import _hash
    position(proof["position"]); assessment._id(proof["group_id"]); _hash(proof["revision_id"]); assessment._i(proof["group_member_index"])
    known = _fences(list(fences.values()) if type(fences) is dict else fences, revision["workspace_id"])
    if type(proof["proof_version"]) is not int or proof["proof_version"] != 2:
        fail("proof_version")
    if (proof["workspace_id"] != revision["workspace_id"] or proof["revision_id"] != body["replaces"]["revision_id"]
            or proof["object"] != dict(kind=revision["kind"], object_id=revision["object_id"])
            or revision["parents"] != [proof["revision_id"]]
            or proof["purge_id"] not in body["replaces"]["purge_ids"]):
        fail("proof_relationship")
    replacement = proof["replacement"]
    if type(replacement) is not dict or set(replacement) not in ({"source_revision_id", "revision"}, {"source_revision_id", "revision", "source_revision"}):
        fail("proof_relationship")
    if {key: value for key, value in replacement.items() if key != "source_revision"} != dict(source_revision_id=proof["revision_id"], revision=revision):
        fail("proof_relationship")
    source_metadata = _source_metadata(revision, body, replacement.get("source_revision"))
    if proof["purge_id"] not in known:
        fail("fence_required")
    path = proof["lineage_path"]
    if type(path) is not list or not 1 <= len(path) <= 64 or path[-1] != proof["object"] or _root(path[0]) not in {_root(root) for root in known[proof["purge_id"]]["target_roots"]}:
        fail("path")
    _check_authority(body, known, source_metadata)
    erased = {_root(root) for key in body["replaces"]["purge_ids"] for root in known[key]["target_roots"]}
    if erased & {_root(root) for root in revision["lineage"]}:
        fail("residual_lineage_fenced")
    if original_revision is not None:
        if original_body is None:
            fail("source_required")
        component = submission if original_revision["kind"] in submission.KINDS else assessment
        component.validate_payload(original_revision, original_body)
        source_id = original_body["replaces"]["revision_id"] if original_revision["schema_version"] == 3 else revision_id(original_revision)
        if source_id != body["replaces"]["revision_id"] or original_revision["kind"] != revision["kind"]:
            fail("source_revision")
        source = original_body["source_body"] if original_revision["schema_version"] == 3 else original_body
        if _apply_masks(revision["kind"], source, body["private_dispositions"]) != body["source_body"]:
            fail("source_facts_changed")
        if original_revision["schema_version"] == 3:
            old_masks = _disposed(original_body)
            new_masks = _disposed(body)
            if (not set(original_body["replaces"]["purge_ids"]) <= set(body["replaces"]["purge_ids"])
                    or any(key not in new_masks or not set(value["fields"]) <= set(new_masks[key]["fields"]) for key, value in old_masks.items())):
                fail("nonmonotonic_replacement")
    return revision, body


def _load(runtime, c, identifier):
    store = runtime.stores["learning"]
    row = assessment._row(c, "SELECT revision_cipher FROM sync_revision WHERE revision_id=?", (identifier,))
    if row is None:
        fail("archive_unavailable")
    revision = parse(store.cipher.open(row["revision_cipher"]))
    row = assessment._row(c, "SELECT content_cipher FROM sync_payload WHERE sha256=?", (revision["payload"]["sha256"],))
    if row is None or revision_id(revision) != identifier:
        fail("archive_integrity")
    body = parse(store.cipher.open(row["content_cipher"]))
    validate_payload(revision, body)
    return revision, body


def index_replacement(runtime, c, revision, body, proof, fences):
    if not c.in_transaction:
        fail("transaction_required")
    known = known_fences(runtime, *(list(fences.values()) if type(fences) is dict else fences))
    revision, body = validate_replacement(revision, body, proof, known)
    _remaining_safe(runtime, body, known, proof["replacement"].get("source_revision"))
    identifier = revision_id(revision)
    if _load(runtime, c, identifier) != (revision, body):
        fail("archive_integrity")
    source = body["replaces"]["revision_id"]
    old = assessment._row(c, "SELECT * FROM sync_object_replacement WHERE source_revision_id=?", (source,))
    if old and old["replacement_revision_id"] != identifier:
        old_revision, old_body = _load(runtime, c, old["replacement_revision_id"])
        validate_replacement(revision, body, proof, known, original_revision=old_revision, original_body=old_body)
    else:
        # A holder with the original archive can compare facts; a first holder
        # relies on the authorized typed disposition rather than old plaintext.
        original = assessment._row(c, "SELECT revision_cipher FROM sync_revision WHERE revision_id=?", (source,))
        if original:
            source_revision = parse(runtime.stores["learning"].cipher.open(original["revision_cipher"]))
            payload = assessment._row(c, "SELECT content_cipher FROM sync_payload WHERE sha256=?", (source_revision["payload"]["sha256"],))
            if payload:
                source_body = parse(runtime.stores["learning"].cipher.open(payload["content_cipher"]))
                validate_replacement(revision, body, proof, known, original_revision=source_revision, original_body=source_body)
    c.execute("""INSERT INTO sync_object_replacement VALUES (?,?,?,1) ON CONFLICT(source_revision_id) DO UPDATE SET
        replacement_revision_id=excluded.replacement_revision_id,purge_ids_json=excluded.purge_ids_json""",
        (source, identifier, encode(body["replaces"]["purge_ids"]).decode()))


def required_blobs(revision, body):
    validate_payload(revision, body)
    return []


def _owned(c, table, identifier, owner, role="organization"):
    row = assessment._row(c, f"SELECT * FROM {table} WHERE id=?", (identifier,))
    if row is None:
        fail("dependency_missing")
    if row.get("owner_id") != owner:
        fail("owner_mismatch")
    if role == "content" and (row.get("purged_at") or table == "learning_artifact" and row["visibility"] == "purged"):
        fail("purged_content")
    return row


def _put(c, table, row, owner, mask=None):
    if table not in MASKS:
        fail("table")
    values = assessment._values(row)
    if table != "learning_discussion_turn":
        values["owner_id"] = owner
    existing = assessment._row(c, f"SELECT * FROM {table} WHERE id=?", (row["id"],))
    if existing:
        if table == "learning_discussion_turn":
            _owned(c, "learning_question_discussion", existing["discussion_id"], owner)
        elif existing["owner_id"] != owner:
            fail("owner_mismatch")
        if existing.get("purged_at") and mask is None:
            fail("purged_content")
        frozen = {
            "learning_verification": {"request_fingerprint", "challenge", "answer_key", "contract"},
            "learning_verification_submission": {"request_fingerprint", "content"},
            "learning_verification_evaluation": {"status", "result", "finished_at"} if existing.get("status") == "succeeded" else set(),
            "learning_question_discussion": set(),
            "learning_discussion_turn": {"user_content", "assistant_content", "reasoning_content", "status", "reason", "sources", "finished_at"},
            "learning_practice": {"request_fingerprint", "request", "contract", "content", "finished_at"},
            "learning_practice_attempt": set(row) - {"owner_id", "purged_at"},
            "learning_practice_run": set(row) - {"owner_id", "displayed_at", "purged_at"},
        }[table]
        if mask:
            frozen -= set(mask["fields"]) | {"status", "reason", "finished_at"}
        for field in frozen:
            key = assessment._JSON_COLUMNS.get(field, field)
            old, new = existing[key], values[key]
            if key.endswith("_json") and old is not None and new is not None:
                old, new = parse(old.encode()), parse(new.encode())
            if old != new:
                fail("immutable_content")
        for key in {"id", "created_at", "request_key", "verification_id", "submission_id", "evaluation_id", "discussion_id", "practice_id", "attempt_id", "question_id", "action_id", "delegation_id", "session_id", "mode", "operation", "requested_kind", "kind", "branch_parent_id", "branch_turn_id"} & values.keys():
            if existing[key] != values[key]:
                fail("immutable_content")
        changed = {key: value for key, value in values.items() if existing[key] != value}
        if changed:
            c.execute(f"UPDATE {table} SET {','.join(key+'=?' for key in changed)} WHERE id=?", (*changed.values(), row["id"]))
    else:
        c.execute(f"INSERT INTO {table} ({','.join(values)}) VALUES ({','.join('?' for _ in values)})", tuple(values.values()))


def _sql_row(table, identifier, row, item):
    value = deepcopy(row) | {"id": identifier}
    if item is None:
        return value
    now = item["purged_at"]
    if table == "learning_verification":
        if _whole(item):
            value.update(challenge={}, answer_key={}, contract={"version": 0, "stop_conditions": ""}, purged_at=now)
    elif table == "learning_verification_submission":
        value.update(content={}, purged_at=now)
    elif table == "learning_verification_evaluation":
        value["reason"] = "content_purged"
    elif table == "learning_question_discussion":
        value["title_source"] = "source"
        if _whole_discussion(item):
            value["purged_at"] = now
    elif table == "learning_discussion_turn":
        value.update(status="purged", reason="content_purged", finished_at=now)
    elif table == "learning_practice":
        value.update(status="purged", reason="content_purged", purged_at=now)
    elif table == "learning_practice_attempt":
        value["purged_at"] = now
    else:
        value.update(status="failed", reason="content_purged", finished_at=now, purged_at=now)
    return value


def project(runtime, c, revision, body, local_owner, proof, fences):
    if not c.in_transaction:
        fail("transaction_required")
    known = known_fences(runtime, *(list(fences.values()) if type(fences) is dict else fences))
    revision, body = validate_replacement(revision, body, proof, known)
    _remaining_safe(runtime, body, known, proof["replacement"].get("source_revision"))
    previous = assessment._row(c, "SELECT replacement_revision_id FROM sync_object_replacement WHERE source_revision_id=?", (body["replaces"]["revision_id"],))
    if previous and previous["replacement_revision_id"] != revision_id(revision):
        old_revision, old_body = _load(runtime, c, previous["replacement_revision_id"])
        validate_replacement(revision, body, proof, known, original_revision=old_revision, original_body=old_body)
    mapping = c.execute("SELECT workspace_owner FROM sync_owner_map WHERE local_owner=?", (local_owner,)).fetchone()
    if mapping is None or mapping[0] != body["owner_id"] or c.execute("SELECT 1 FROM local_identity WHERE id=?", (local_owner,)).fetchone() is None:
        fail("owner_mismatch")
    for dependency in logical_dependencies(body):
        table = dependency["kind"]
        if table == "learning_discussion_turn":
            row = assessment._row(c, "SELECT discussion_id FROM learning_discussion_turn WHERE id=?", (dependency["object_id"],))
            if row is None:
                fail("dependency_missing")
            _owned(c, "learning_question_discussion", row["discussion_id"], local_owner, dependency["role"])
        elif table.startswith("learning_"):
            allowed = set(MASKS) | {"learning_action", "learning_delegation", "learning_session", "learning_artifact", "learning_criterion_version", "learning_analysis_run", "learning_plan"}
            if table not in allowed:
                fail("dependency_kind")
            _owned(c, table, dependency["object_id"], local_owner, dependency["role"])
        # Main-store content/ownership is checked by host-pinned references.
    kind, source, disposed = body["source_kind"], body["source_body"], _disposed(body)
    if kind == "verification_submission_source":
        _owned(c, "learning_verification", source["verification_id"], local_owner)
        key = "learning_verification_submission", source["id"]
        value = _sql_row(*key, {key: value for key, value in source.items() if key != "owner_id"}, disposed.get(key))
        old = assessment._row(c, "SELECT artifact_id FROM learning_verification_submission WHERE id=?", (source["id"],))
        value["artifact_id"] = old["artifact_id"] if old else None  # Core.safe attaches the real artifact next.
        _put(c, key[0], value, local_owner, disposed.get(key))
        return
    state = source["state"]
    if kind == "verification":
        delegation = _owned(c, "learning_delegation", state["delegation_id"], local_owner)
        if delegation["action_id"] != state["action_id"] or state["session_id"] and _owned(c, "learning_session", state["session_id"], local_owner)["delegation_id"] != state["delegation_id"]:
            fail("relationship")
    else:
        sub = _owned(c, "learning_verification_submission", state["submission_id"], local_owner)
        evaluation = _owned(c, "learning_verification_evaluation", state["evaluation_id"], local_owner) if state["evaluation_id"] else None
        if sub["verification_id"] != state["verification_id"] or evaluation and evaluation["submission_id"] != sub["id"]:
            fail("relationship")
    rows = _records(kind, source)
    for key, (row, _fields) in rows.items():
        table, identifier = key
        item = disposed.get(key)
        value = _sql_row(table, identifier, row, item)
        if table == "learning_verification_submission" and row["artifact_id"]:
            _owned(c, "learning_artifact", row["artifact_id"], local_owner, "organization" if item else "content")
            raw = assessment._row(c, "SELECT content,content_hash,purged_at,session_id FROM learning_raw_artifact WHERE owner_id=? AND artifact_id=? AND content_version=1", (local_owner, row["artifact_id"]))
            if raw is None or raw["session_id"] != state["session_id"]:
                fail("artifact_relationship")
            if item and (raw["purged_at"] is None or raw["content"] is not None or raw["content_hash"] is not None) or not item and (raw["purged_at"] or raw["content"] is None or parse(raw["content"].encode()) != row["content"]):
                fail("artifact_content")
            value["content"] = {}
        _put(c, table, value, local_owner, item)
    if kind == "question_discussion":
        for identifier in source["source_discussion_ids"]:
            c.execute("INSERT OR IGNORE INTO learning_discussion_dependency VALUES (?,?)", (body["id"], identifier))
