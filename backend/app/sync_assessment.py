"""Typed SQL-only snapshots of verification, discussion and optional practice.

The host selects revisions, authenticates workspace mappings and coordinates
purge fences. This adapter neither executes commands nor resumes model/tool
work. An aggregate containing an unfinished execution is deferred as a whole.
Private answers are portable business content, not execution configuration.
"""
from __future__ import annotations

import hashlib
import sqlite3

from .sync_canonical import MAX_SAFE_INTEGER, encode, normalize_revision, parse
from .sync_snapshot import SyncSnapshotError, export_run_snapshot, export_source_url
from .sync_snapshot_ext import history_dependencies
from .sync_storage import SyncStorageError


KINDS = frozenset({"verification", "question_discussion", "targeted_practice"})
PARTITION = "learning"


def _fail(code="invalid_payload"):
    raise SyncStorageError("sync_assessment_" + code)


def _s(value):
    if type(value) is not str:
        _fail()
    return value


def _id(value):
    if not _s(value).strip():
        _fail()
    return value


def _i(value):
    if type(value) is not int or not 0 <= value <= MAX_SAFE_INTEGER:
        _fail()
    return value


def _b(value):
    if type(value) is not bool:
        _fail()
    return value


def _digest(value):
    if (type(value) is not str or len(value) != 64
            or any(character not in '0123456789abcdef' for character in value)):
        _fail()
    return value


def _enum(*values):
    def check(value):
        if _s(value) not in values:
            _fail()
        return value
    return check


def _nullable(check):
    return lambda value: None if value is None else check(value)


def _array(check):
    def convert(value):
        if type(value) is not list:
            _fail()
        return [check(item) for item in value]
    return convert


def _shape(fields, optional=()):
    def convert(value):
        if type(value) is not dict or value.keys() - fields.keys() or fields.keys() - value.keys() - set(optional):
            _fail("fields")
        return {key: fields[key](item) for key, item in value.items()}
    return convert


NS, NI, NB = _nullable(_s), _nullable(_i), _nullable(_b)
SS = _array(_s)
_CONDITION = _enum("independent", "with_materials", "with_hints")
_CONTRACT = _shape({"version": _i, "boundaries": _s, "stop_conditions": _s,
                    "criterion_id": NS, "standard_version": NI}, optional={"standard_version"})
_QUESTION = {"id": _id, "type": _enum("scenario", "project", "short_response", "true_false"),
             "prompt": _s, "source_urls": _array(export_source_url)}


def _challenge(value):
    fields = ({"questions": _array(_shape(_QUESTION))} if type(value) is dict and "questions" in value
              else {"instructions": _s, "stop_condition": _s})
    return _shape(fields)(value)


def _answer_key(value):
    fields = ({"questions": _array(_shape(_QUESTION | {"pass_criteria": _s, "answer_key": _s}))}
              if type(value) is dict and "questions" in value else {"kind": _enum("user_material")})
    return _shape(fields)(value)


_FEEDBACK = _shape({"question_id": _id, "feedback": _s, "reference_answer": _s,
                    "follow_up_questions": SS, "unmet_requirements": SS})
_RESULT = _shape({"passed": _b, "stop_condition_met": _b, "feedback": _s, "next_step": _s,
                  "question_feedback": _array(_FEEDBACK)}, optional={"question_feedback"})


def _help_record(value):
    if type(value) is not dict:
        _fail()
    fields = ({"kind": _enum("reference_answer"), "evaluation_id": _id, "question_id": _id, "displayed_at": _s}
              if value.get("kind") == "reference_answer" else
              {"kind": _enum("discussion_reply"), "discussion_id": _id, "turn_id": _id,
               "question_id": _id, "provided_at": NS, "displayed_at": NS, "characters": _i, "partial": _b})
    if value.get('kind') == 'discussion_reply':
        return _shape(fields | {'displayed_characters': _i}, optional={'displayed_characters'})(value)
    return _shape(fields)(value)


_HELP_CONTEXT = _shape({"captured_at": _s, "user_report": _CONDITION,
                        "coverage": _enum("same_verification"), "records": _array(_help_record),
                        "independence": _enum("not_inferred")})


def _responses(value):
    # Question identifiers are business keys, never arbitrary nested JSON.
    if type(value) is not dict:
        _fail()
    return {_id(key): _s(item) for key, item in value.items()}


def _submission(value):
    if type(value) is not dict:
        _fail()
    fields = ({"responses": _responses} if "responses" in value else {"material": _s, "learner_work": _s})
    return _shape(fields | {"evidence_condition": _CONDITION, "help_context": _HELP_CONTEXT},
                  optional={"learner_work", "evidence_condition", "help_context"})(value)


_DISPLAY = _shape({"kind": _enum("reference_answer"), "at": _s, "basis": _enum("client_report")})


def _displays(value):
    if type(value) is not dict:
        _fail()
    return {_id(key): _DISPLAY(item) for key, item in value.items()}


# The following keys are known local fields, checked before omission. Unknown
# keys fail closed. No received local Provider binding is written into SQL.
def _discussion_executor(value):
    result = _shape({"kind": _enum("deepseek_core"), "version": _i,
                     "policy_time": NS, "policy_query": NS})(value)
    if result["version"] not in (1, 2):
        _fail("snapshot")
    return result


def _discussion_preparation(value):
    fields = {"version": _i, "history_selection_completed": _b,
              "sources_registered": _b, "presentation_decision_completed": _b,
              "response_ready": _b}
    result = _shape(fields, optional=set(fields) - {"version"})(value)
    if result["version"] != 1:
        _fail("snapshot")
    return result


_LOCAL_SNAPSHOT = {
    "runtime_snapshot_schema_version": _i, "provider_profile_id": NS,
    "provider_model_id": NS, "provider_config_version": NI, "base_url": _s,
    "timeout_seconds": _i, "attempt_id": _s, "executor": _discussion_executor,
    "source_digest": _digest, "current_state_revision": NI,
    "preparation": _discussion_preparation,
}
_EXTRA_SNAPSHOT = {
    "model": _s, "provider_kind": _s, "verification_prompt_schema_version": _i,
    "discussion_prompt_schema_version": _i, "history_searched": _b,
    "help_displays": _displays,
}
_LOCAL_CONTROL = {"provider_profile_id", "provider_model_id", "provider_config_version",
                  "timeout_seconds", "idle_timeout_seconds", "timeout_policy", "sources", "layers"}
_RUN_FIELDS = {"chat_prompt", "auto_ocr_fallback", "auto_ocr_pages", "presentation", "interactive_attempt", "credential", "model_control", "model_override", "attachment_version_ids", "persona",
    "source_request", "source_scope", "search_request", "search_trace", "teaching_mode", "teaching_action",
    "help_request", "help_display", "source_history_message_ids", "teaching", "reply",
    "teaching_attempt_corrections", "learning_observation_corrections", "learning_position", "generation_trace",
    "next_suggestion", "branch_origin", "branch_merge", "model_turn", "python_runs",
    "branch_material_version_ids", "knowledge_references"}


def _provider_snapshot(value):
    if type(value) is not dict:
        _fail()
    rest, result = {}, {}
    for key, item in value.items():
        if key in _LOCAL_SNAPSHOT:
            _LOCAL_SNAPSHOT[key](item)
        elif key in _EXTRA_SNAPSHOT:
            result[key] = _EXTRA_SNAPSHOT[key](item)
        elif key in _RUN_FIELDS:
            rest[key] = item
        else:
            _fail("snapshot")
    try:
        result.update(export_run_snapshot(rest))
    except SyncSnapshotError:
        _fail("snapshot")
    if "model_control" in result:
        result["model_control"] = {key: item for key, item in result["model_control"].items() if key not in _LOCAL_CONTROL}
    suggestion = result.get("next_suggestion")
    if suggestion and "model_config" in suggestion:
        suggestion["model_config"] = {key: item for key, item in suggestion["model_config"].items() if key not in _LOCAL_CONTROL}
    # Historical teaching output identifies the actual protocol/model; local
    # Provider IDs/configuration versions are not portable bindings.
    teaching = result.get("teaching")
    if teaching and teaching.get("output", {}).get("binding"):
        binding = teaching["output"]["binding"]
        teaching["output"]["binding"] = {key: item for key, item in binding.items() if key in {"protocol", "model"}}
    request = result.get("search_request")
    if request:
        request.pop("service_id", None)
    return result


_QUOTE = _shape({"source": _enum("question", "answer", "feedback"), "quote": _s})
_REVIEW = _shape({"status": _enum("supported", "corrected", "insufficient"), "summary": _s,
                  "basis": _array(_QUOTE)})
_EXERCISE = _shape({"kind": _enum("redo", "new_situation"), "focus": _enum("required_gap", "optional"),
                    "reason": _s, "basis": _array(_QUOTE), "prompt": _s, "answer_guidance": _s})
_PROPOSAL = _shape({"review": _REVIEW, "exercise": _nullable(_EXERCISE)})
_REQUEST = _shape({"submission_id": _id, "evaluation_id": _id, "question_id": _id,
                   "operation": _enum("exercise", "recheck"), "requested_kind": _enum("redo", "new_situation"),
                   "objection": _s, "recheck_id": NS, "previous_id": NS})
_PRACTICE_HELP = _shape({"run_id": _id, "kind": _enum("hint", "evaluation", "source_feedback", "reference_answer", "discussion_reply"),
                         "provided_at": NS, "displayed_at": NS, "displayed_characters": _i}, optional={"displayed_characters"})
_PRACTICE_CONDITION = _shape({"user_report": _CONDITION, "evidence_condition": _CONDITION,
                             "attempt_kind": _enum("redo", "new_situation", "same_question_retry"),
                             "captured_at": _s, "records": _array(_PRACTICE_HELP)})
_HINT = _shape({"text": _s})
_OPINION = _shape({"assessment": _enum("meets", "needs_work", "uncertain"), "feedback": _s,
                   "answer_quote": _s, "remaining": SS, "next_step": _s})


def _source(value):
    fields = ({"kind": _enum("teaching"), "conversation_id": _id, "message_id": _id}
              if type(value) is dict and value.get("kind") == "teaching" else
              {"kind": _enum("discussion"), "discussion_id": _id, "turn_id": _id})
    return _shape(fields)(value)


_VERIFICATION = {"action_id": _id, "delegation_id": _id, "session_id": NS,
    "mode": _enum("ai_challenge", "user_material"), "request_key": _id, "request_fingerprint": _id,
    "status": _enum("ready", "submitted", "passed", "failed"), "challenge": _challenge,
    "answer_key": _answer_key, "legacy_submission": _nullable(_submission), "result": _nullable(_RESULT),
    "stop_condition_confirmed": _b, "stop_condition_met": NB, "created_at": _s, "submitted_at": NS,
    "contract": _nullable(_CONTRACT), "latest_submission_id": NS, "purged_at": NS}
_SAVED_SUBMISSION = {"id": _id, "verification_id": _id, "request_key": _id, "request_fingerprint": _id,
    "content": _submission, "created_at": _s, "artifact_id": NS, "purged_at": NS}
_EVALUATION = {"id": _id, "submission_id": _id, "request_key": _id,
    "status": _enum("succeeded", "failed"), "result": _nullable(_RESULT),
    "provider_snapshot": _nullable(_provider_snapshot), "reason": NS, "created_at": _s,
    "finished_at": NS, "evidence_run_id": NS}
_DISCUSSION = {"verification_id": _id, "submission_id": _id, "question_id": _id, "evaluation_id": NS,
    "request_key": _id, "created_at": _s, "purged_at": NS, "title": NS,
    "title_source": _enum("source", "question", "manual"), "branch_parent_id": NS, "branch_turn_id": NS}
_TURN = {"id": _id, "discussion_id": _id, "request_key": _id, "user_content": NS,
    "assistant_content": NS, "status": _enum("succeeded", "failed", "purged"), "reason": NS,
    "sources": _array(_source), "provider_snapshot": _provider_snapshot,
    "created_at": _s, "finished_at": NS, "reasoning_content": NS}
_PRACTICE = {"verification_id": _id, "submission_id": _id, "evaluation_id": _id, "question_id": _id,
    "operation": _enum("exercise", "recheck"), "requested_kind": _enum("redo", "new_situation"),
    "request_key": _id, "request_fingerprint": NS, "request": _nullable(_REQUEST), "contract": _nullable(_CONTRACT),
    "content": _nullable(_PROPOSAL), "status": _enum("ready", "reviewed", "started", "skipped", "failed", "purged"),
    "reason": NS, "provider_name": NS, "model": NS, "created_at": _s, "finished_at": NS,
    "started_at": NS, "purged_at": NS}
_ATTEMPT = {"id": _id, "practice_id": _id, "request_key": _id, "request_fingerprint": NS,
    "answer": NS, "condition": _nullable(_PRACTICE_CONDITION), "created_at": _s, "purged_at": NS}
_RUN = {"id": _id, "practice_id": _id, "attempt_id": NS, "request_key": _id,
    "kind": _enum("hint", "evaluation"), "status": _enum("succeeded", "failed"),
    "result": lambda value: value, "reason": NS, "provider_name": NS, "model": NS,
    "created_at": _s, "finished_at": NS, "displayed_at": NS, "purged_at": NS}

# SQL column names are explicit, static module definitions, never wire names.
_JSON_COLUMNS = {"challenge": "challenge_json", "answer_key": "answer_key_json",
    "legacy_submission": "submission_json", "result": "result_json", "contract": "contract_snapshot_json",
    "content": "content_json", "provider_snapshot": "provider_snapshot_json", "sources": "sources_json",
    "request": "request_json", "condition": "condition_json"}
_BOOL_COLUMNS = {"stop_condition_confirmed", "stop_condition_met"}


def _rows(c, sql, args=()):
    cursor = c.execute(sql, args)
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def _row(c, sql, args=()):
    values = _rows(c, sql, args)
    return values[0] if values else None


def _load(c, table, fields, where, args):
    columns = [_JSON_COLUMNS.get(key, key) for key in fields]
    expected = set(columns) | {"id"}
    if table != "learning_discussion_turn":
        expected.add("owner_id")
    if {row[1] for row in c.execute(f"PRAGMA table_info({table})")} != expected:
        _fail("unclassified_columns")
    rows = _rows(c, f"SELECT {','.join(columns)} FROM {table} WHERE {where} ORDER BY rowid", args)
    output = []
    for row in rows:
        item = {}
        for key in fields:
            value = row[_JSON_COLUMNS.get(key, key)]
            if key in _JSON_COLUMNS and value is not None:
                value = parse(value.encode("utf-8"))
            elif key in _BOOL_COLUMNS and value is not None:
                if value not in (0, 1):
                    _fail()
                value = bool(value)
            item[key] = value
        output.append(item)
    return output


def _index(rows, fields, parent_key, identifier):
    if type(rows) is not list:
        _fail()
    result = {}
    for row in rows:
        _shape(fields)(row)
        if row[parent_key] != identifier or row["id"] in result:
            _fail("relationship")
        result[row["id"]] = row
    return result


def _validate(kind, body):
    if kind not in KINDS:
        _fail("unsupported")
    extras = {"verification": {"submissions", "evaluations"},
              "question_discussion": {"turns", "source_discussion_ids"},
              "targeted_practice": {"attempts", "runs"}}[kind]
    if type(body) is not dict or set(body) != {"owner_id", "id", "state"} | extras:
        _fail("fields")
    _id(body["owner_id"])
    _id(body["id"])
    state = body["state"]
    if type(state) is not dict or state.get("purged_at"):
        _fail("purged_content")
    if kind == "verification":
        _shape(_VERIFICATION)(state)
        questions = state["challenge"].get("questions")
        answer_questions = state["answer_key"].get("questions")
        if state["mode"] == "ai_challenge":
            if not questions or not answer_questions or len({row["id"] for row in questions}) != len(questions):
                _fail("relationship")
            if [{key: row[key] for key in _QUESTION} for row in answer_questions] != questions:
                _fail("relationship")
        elif questions is not None or answer_questions is not None:
            _fail("relationship")
        submissions = _index(body["submissions"], _SAVED_SUBMISSION, "verification_id", body["id"])
        for row in submissions.values():
            content = row["content"]
            if state["mode"] == "ai_challenge":
                if set(content.get("responses", {})) != {item["id"] for item in questions}:
                    _fail("relationship")
            elif "material" not in content or "responses" in content:
                _fail("relationship")
        if state["latest_submission_id"] is not None and state["latest_submission_id"] not in submissions:
            _fail("relationship")
        evaluations = {}
        if type(body["evaluations"]) is not list:
            _fail()
        for row in body["evaluations"]:
            _shape(_EVALUATION)(row)
            if row["submission_id"] not in submissions or row["id"] in evaluations:
                _fail("relationship")
            evaluations[row["id"]] = row
            if row["status"] == "succeeded" and row["result"] is None and not submissions[row["submission_id"]]["purged_at"]:
                _fail("result_missing")
    elif kind == "question_discussion":
        _shape(_DISCUSSION)(state)
        _index(body["turns"], _TURN, "discussion_id", body["id"])
        sources = _array(_id)(body["source_discussion_ids"])
        if sources != sorted(set(sources)) or body["id"] in sources:
            _fail("relationship")
        for turn in body["turns"]:
            if _provider_snapshot(turn["provider_snapshot"]) != turn["provider_snapshot"]:
                _fail("private_snapshot")
    else:
        _shape(_PRACTICE)(state)
        attempts = _index(body["attempts"], _ATTEMPT, "practice_id", body["id"])
        _index(body["runs"], _RUN, "practice_id", body["id"])
        request = state["request"]
        if request and any(request[key] != state[key] for key in ("submission_id", "evaluation_id", "question_id", "operation", "requested_kind")):
            _fail("relationship")
        for row in body["runs"]:
            if row["kind"] == "evaluation" and row["attempt_id"] not in attempts or row["kind"] == "hint" and row["attempt_id"] is not None:
                _fail("relationship")
            if row["result"] is not None:
                (_HINT if row["kind"] == "hint" else _OPINION)(row["result"])
            if row["status"] == "succeeded" and row["result"] is None and not row["purged_at"]:
                _fail("result_missing")
    if kind == "verification":
        for row in body["evaluations"]:
            if row["provider_snapshot"] is not None and _provider_snapshot(row["provider_snapshot"]) != row["provider_snapshot"]:
                _fail("private_snapshot")
    for key in extras - {"source_discussion_ids"}:
        if any(row.get("purged_at") or row.get("status") == "purged" for row in body[key]):
            _fail("purged_content")


def validate_payload(revision, body):
    if body.get('native_history') is True:
        from .sync_native_redaction import validate_payload as validate_view
        return validate_view(revision, body)
    try:
        revision = normalize_revision(revision)
        if revision["schema_version"] == 5:
            if revision["kind"] not in KINDS:
                _fail("unsupported")
            from .sync_baseline_assessment import validate_payload as validate_native
            validate_native(revision, body)
            return
        if revision["schema_version"] == 3:
            from .sync_assessment_redaction import validate_payload as validate_safe
            validate_safe(revision, body)
            return
        if revision["schema_version"] != 1 or revision["operation"] not in {"put", "resolve"}:
            _fail("unsupported")
        _validate(revision["kind"], body)
        if body["id"] != revision["object_id"]:
            _fail("object_identity")
        raw = encode(body)
        if revision["payload"] != {"sha256": hashlib.sha256(raw).hexdigest(), "byte_length": len(raw), "codec": "json"}:
            _fail("payload_digest")
    except SyncStorageError:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        _fail()


def required_blobs(revision, body):
    if body.get('native_history') is True:
        from .sync_native_redaction import required_blobs as view_blobs
        return view_blobs(revision, body)
    validate_payload(revision, body)
    if revision["schema_version"] == 5:
        from .sync_baseline_assessment import required_blobs as native_blobs
        return native_blobs(revision, body)
    return []


def payload_schema(body):
    if type(body) is dict and body.get("assessment_schema") == 5:
        from .sync_baseline_assessment import validate_body
        validate_body(body)
        if body["source_kind"] not in KINDS:
            _fail("unsupported")
        return 5
    if type(body) is dict and body.get("assessment_schema") == 3:
        from .sync_assessment_redaction import validate_body
        validate_body(body)
        if body["source_kind"] not in KINDS:
            _fail("unsupported")
        return 3
    return 1


def snapshot(c, kind, object_id, workspace_owner):
    """Read one complete aggregate; only unfinished execution returns None.

    Source authorization is established by sync_owner_map. An unknown object
    also returns None; unknown fields or malformed persisted JSON raise.
    """
    if kind not in KINDS:
        _fail("unsupported")
    table, fields = {"verification": ("learning_verification", _VERIFICATION),
        "question_discussion": ("learning_question_discussion", _DISCUSSION),
        "targeted_practice": ("learning_practice", _PRACTICE)}[kind]
    source = _row(c, f"SELECT owner_id FROM {table} WHERE id=?", (object_id,))
    if source is None:
        return None
    owner = source["owner_id"]
    mapping = c.execute("SELECT workspace_owner FROM sync_owner_map WHERE local_owner=?", (owner,)).fetchone()
    if mapping is None or mapping[0] != workspace_owner:
        _fail("owner_mismatch")
    active = {
        "verification": ("SELECT 1 FROM learning_verification_evaluation e JOIN learning_verification_submission s ON s.id=e.submission_id WHERE s.verification_id=? AND e.status='running'",),
        "question_discussion": ("SELECT 1 FROM learning_discussion_turn WHERE discussion_id=? AND status='running'",),
        "targeted_practice": ("SELECT 1 FROM learning_practice WHERE id=? AND status='running'", "SELECT 1 FROM learning_practice_run WHERE practice_id=? AND status='running'"),
    }[kind]
    if any(c.execute(sql, (object_id,)).fetchone() for sql in active):
        return None
    body = dict(owner_id=workspace_owner, id=object_id,
                state=_load(c, table, fields, "id=? AND owner_id=?", (object_id, owner))[0])
    if kind == "verification":
        body["submissions"] = _load(c, "learning_verification_submission", _SAVED_SUBMISSION, "verification_id=? AND owner_id=?", (object_id, owner))
        for item in body["submissions"]:
            if item["purged_at"]:
                _fail("purged_content")
            if item["artifact_id"]:
                raw = _row(c, "SELECT content,purged_at FROM learning_raw_artifact WHERE owner_id=? AND artifact_id=? AND content_version=1", (owner, item["artifact_id"]))
                if raw is None or raw["purged_at"] or raw["content"] is None:
                    _fail("private_content_missing")
                item["content"] = parse(raw["content"].encode("utf-8"))
        body["evaluations"] = _load(c, "learning_verification_evaluation", _EVALUATION,
            "owner_id=? AND submission_id IN (SELECT id FROM learning_verification_submission WHERE verification_id=? AND owner_id=?)", (owner, object_id, owner))
        for item in body["evaluations"]:
            if item["provider_snapshot"] is not None:
                item["provider_snapshot"] = _provider_snapshot(item["provider_snapshot"])
    elif kind == "question_discussion":
        body["turns"] = _load(c, "learning_discussion_turn", _TURN, "discussion_id=?", (object_id,))
        for item in body["turns"]:
            item["provider_snapshot"] = _provider_snapshot(item["provider_snapshot"])
        body["source_discussion_ids"] = [row[0] for row in c.execute("SELECT source_discussion_id FROM learning_discussion_dependency WHERE discussion_id=? ORDER BY source_discussion_id", (object_id,))]
    else:
        body["attempts"] = _load(c, "learning_practice_attempt", _ATTEMPT, "practice_id=? AND owner_id=?", (object_id, owner))
        body["runs"] = _load(c, "learning_practice_run", _RUN, "practice_id=? AND owner_id=?", (object_id, owner))
    if body["state"]["purged_at"]:
        _fail("purged_content")  # Permanent erasure travels through the host fence, never a content revision.
    _validate(kind, body)
    encode(body)
    return body


def represented_objects(kind, body):
    if body.get('native_history') is True:
        from .sync_native_redaction import represented_objects as view_objects
        return view_objects(body)
    if type(body) is dict and body.get("assessment_schema") == 5:
        if kind not in KINDS:
            _fail("unsupported")
        from .sync_baseline_assessment import represented_objects as native_objects
        return native_objects(kind, body)
    if type(body) is dict and body.get("assessment_schema") == 3:
        from .sync_assessment_redaction import represented_objects as safe_objects
        if body.get("source_kind") != kind:
            _fail("unsupported")
        return safe_objects(body)
    _validate(kind, body)
    logical = {"verification": "learning_verification", "question_discussion": "learning_question_discussion",
               "targeted_practice": "learning_practice"}[kind]
    result = {(kind, body["id"]), (logical, body["id"])}
    for key, name in {"submissions": "learning_verification_submission", "evaluations": "learning_verification_evaluation",
                      "turns": "learning_discussion_turn", "attempts": "learning_practice_attempt", "runs": "learning_practice_run"}.items():
        result.update((name, row["id"]) for row in body.get(key, []))
    return result


def _snapshot_dependencies(snapshot):
    refs = set()
    if snapshot.get("interactive_attempt"):
        refs.add(("learning_discussion_turn", snapshot["interactive_attempt"]["answer_id"], "content"))
    def add(kind, value, role="content"):
        if value:
            refs.add((kind, value, role))
    portable = {key: value for key, value in snapshot.items() if key not in {"branch_origin", "branch_merge", "python_runs"}}
    history = history_dependencies(portable)
    for value in snapshot.get("source_history_message_ids", []):
        add("message", value)
    for value in history["material_version_ids"]:
        add("material_version", value)
    scope = snapshot.get("source_scope") or {}
    for value in [*scope.get("version_ids", []), *scope.get("image_version_ids", []), *snapshot.get("attachment_version_ids", [])]:
        add("material_version", value)
    for item in scope.get("materials", []):
        add("material_version", item.get("id"))
        add("material_version", item.get("source_version_id"))
    for value in scope.get("material_ids", []):
        add("material_root", value)
    request = snapshot.get("source_request") or {}
    for value in [*request.get("version_ids", []), *request.get("image_version_ids", [])]:
        add("material_version", value)
    origin = snapshot.get("branch_origin")
    if origin:
        if "discussion_id" in origin:
            add("learning_question_discussion", origin["discussion_id"])
            add("learning_discussion_turn", origin["turn_id"])
            add("learning_discussion_turn", origin["source_turn_id"])
        else:
            add("conversation", origin["conversation_id"])
            add("message", origin["message_id"])
            add("message", origin["source_message_id"])
    merge = snapshot.get("branch_merge") or {}
    for parent in merge.get("parents", []):
        add("learning_question_discussion", parent["id"])
        add("learning_discussion_turn", parent["source_id"])
    for ref in merge.get("references", []):
        add("learning_discussion_turn", ref["id"])
    reply = snapshot.get("reply") or {}
    for value in [reply.get(key) for key in ("parent_turn_id", "retry_of", "edit_of", "requested_parent")]:
        add("learning_discussion_turn", value)
    for value in reply.get("history_turn_ids", []):
        add("learning_discussion_turn", value)
    for run in snapshot.get("python_runs", []):
        origin = run["origin"]
        add("learning_question_discussion" if origin["kind"] == "discussion" else "conversation", origin["id"])
        add("learning_discussion_turn" if origin["kind"] == "discussion" else "message", origin["answer_id"])
    # Teaching carries precisely typed spans. Their IDs remain content lineage,
    # including inherited observations and checkpoints from a branch source.
    def origin_ref(origin):
        if origin:
            add("learning_question_discussion" if origin["kind"] == "discussion" else "conversation", origin["scope_id"])
            target = "learning_discussion_turn" if origin["kind"] == "discussion" else "message"
            add(target, origin["answer_id"])
            add(target, origin["message_id"])
    def teaching_refs(value, target="learning_discussion_turn"):
        if type(value) is dict:
            # Only the already validated teaching schema is walked. Fields here
            # have fixed ID semantics, not a generic JSON-to-SQL mapping.
            origin = value.get("origin")
            origin_ref(origin)
            if origin:
                target = "learning_discussion_turn" if origin["kind"] == "discussion" else "message"
            for key in ("answer_id", "message_id", "source_answer_id", "parent_answer_id", "reset_answer_id"):
                add(target, value.get(key))
            for key, item in value.items():
                if key == "origin":
                    continue
                if type(item) in {dict, list}:
                    teaching_refs(item, target)
        elif type(value) is list:
            for item in value:
                teaching_refs(item, target)
    teaching_refs(snapshot.get("teaching"))
    context = (snapshot.get("teaching") or {}).get("coach_context") or {}
    for key, kind in (("action_id", "learning_action"), ("delegation_id", "learning_delegation"), ("session_id", "learning_session"), ("plan_id", "learning_plan")):
        add(kind, context.get(key), "organization")
    return refs


def dependencies(kind, body):
    if body.get('native_history') is True:
        from .sync_native_redaction import dependencies as view_dependencies
        return view_dependencies(body)
    if type(body) is dict and body.get("assessment_schema") == 5:
        if kind not in KINDS:
            _fail("unsupported")
        from .sync_baseline_assessment import dependencies as native_dependencies
        return native_dependencies(kind, body)
    if type(body) is dict and body.get("assessment_schema") == 3:
        from .sync_assessment_redaction import logical_dependencies
        if body.get("source_kind") != kind:
            _fail("unsupported")
        return [(item["kind"], item["object_id"], item["role"]) for item in logical_dependencies(body)]
    _validate(kind, body)
    refs = set()
    def add(logical, value, role="content"):
        if value:
            refs.add((logical, value, role))
    state = body["state"]
    if kind == "verification":
        for key, logical in (("action_id", "learning_action"), ("delegation_id", "learning_delegation"), ("session_id", "learning_session")):
            add(logical, state[key], "organization")
        for row in body["submissions"]:
            add("learning_artifact", row["artifact_id"])
            for record in row["content"].get("help_context", {}).get("records", []):
                if record["kind"] == "reference_answer":
                    add("learning_verification_evaluation", record["evaluation_id"])
                else:
                    add("learning_question_discussion", record["discussion_id"])
                    add("learning_discussion_turn", record["turn_id"])
        for row in body["evaluations"]:
            add("learning_analysis_run", row["evidence_run_id"])
    else:
        add("learning_verification", state["verification_id"])
        add("learning_verification_submission", state["submission_id"])
        add("learning_verification_evaluation", state["evaluation_id"])
    if state.get("contract"):
        add("learning_criterion_version", state["contract"]["criterion_id"], "organization")
    if kind == "question_discussion":
        add("learning_question_discussion", state["branch_parent_id"])
        add("learning_discussion_turn", state["branch_turn_id"])
        for identifier in body["source_discussion_ids"]:
            add("learning_question_discussion", identifier)
        for row in body["turns"]:
            refs.update(_snapshot_dependencies(row["provider_snapshot"]))
            for source in row["sources"]:
                if source["kind"] == "teaching":
                    add("conversation", source["conversation_id"])
                    add("message", source["message_id"])
                else:
                    add("learning_question_discussion", source["discussion_id"])
                    add("learning_discussion_turn", source["turn_id"])
    if kind == "targeted_practice" and state["request"]:
        for key in ("previous_id", "recheck_id"):
            add("learning_practice", state["request"][key])
        for row in body["attempts"]:
            for record in (row["condition"] or {}).get("records", []):
                if record["kind"] == "source_feedback":
                    add("learning_verification_evaluation", record["run_id"])
                elif record["kind"] in {"hint", "evaluation"}:
                    add("learning_practice_run", record["run_id"])
                else:
                    prefix = record["kind"] + ":"
                    if not record["run_id"].startswith(prefix):
                        _fail("relationship")
                    add("learning_discussion_turn" if record["kind"] == "discussion_reply" else "learning_verification_evaluation", record["run_id"][len(prefix):])
    represented = represented_objects(kind, body)
    return sorted(ref for ref in refs if ref[:2] not in represented)


def _owned(c, table, identifier, owner, key="id"):
    row = _row(c, f"SELECT * FROM {table} WHERE {key}=?", (identifier,))
    if row is None:
        _fail("dependency_missing")
    if row["owner_id"] != owner:
        _fail("owner_mismatch")
    return row


def _values(fields):
    return {_JSON_COLUMNS.get(key, key): (encode(value).decode("utf-8") if key in _JSON_COLUMNS and value is not None
                                        else int(value) if key in _BOOL_COLUMNS and value is not None else value)
            for key, value in fields.items()}


def _save(c, table, values, immutable=()):
    existing = _row(c, f"SELECT * FROM {table} WHERE id=?", (values["id"],))
    if existing:
        if "owner_id" in values and existing["owner_id"] != values["owner_id"]:
            _fail("owner_mismatch")
        if existing.get("purged_at") and not values.get("purged_at"):
            _fail("purged_content")
        for key in immutable:
            old, new = existing[key], values[key]
            if key.endswith("_json") and old is not None and new is not None:
                old, new = parse(old.encode("utf-8")), parse(new.encode("utf-8"))
            if old != new:
                _fail("immutable_content")
        changed = {key: item for key, item in values.items() if existing[key] != item}
        if changed:
            c.execute(f"UPDATE {table} SET {','.join(key+'=?' for key in changed)} WHERE id=?", (*changed.values(), values["id"]))
    else:
        c.execute(f"INSERT INTO {table} ({','.join(values)}) VALUES ({','.join('?' for _ in values)})", tuple(values.values()))


def _project_verification(c, body, owner):
    state = body["state"]
    _owned(c, "learning_action", state["action_id"], owner)
    delegation = _owned(c, "learning_delegation", state["delegation_id"], owner)
    if delegation["action_id"] != state["action_id"]:
        _fail("relationship")
    if state["session_id"] and _owned(c, "learning_session", state["session_id"], owner)["delegation_id"] != state["delegation_id"]:
        _fail("relationship")
    if state["contract"] and state["contract"]["criterion_id"]:
        _owned(c, "learning_criterion_version", state["contract"]["criterion_id"], owner)
    _save(c, "learning_verification", dict(id=body["id"], owner_id=owner, **_values(state)),
          ("action_id", "delegation_id", "session_id", "mode", "request_key", "request_fingerprint", "challenge_json", "answer_key_json", "created_at", "contract_snapshot_json"))
    for row in body["submissions"]:
        values = _values(row)
        existing = _row(c, "SELECT artifact_id,content_json FROM learning_verification_submission WHERE id=?", (row["id"],))
        if existing:
            if existing["artifact_id"] and existing["artifact_id"] != row["artifact_id"]:
                _fail("immutable_content")
            if not existing["artifact_id"] and parse(existing["content_json"].encode("utf-8")) != row["content"]:
                _fail("immutable_content")
        if row["artifact_id"]:
            _owned(c, "learning_artifact", row["artifact_id"], owner)
            raw = _row(c, "SELECT content,purged_at,session_id FROM learning_raw_artifact WHERE owner_id=? AND artifact_id=? AND content_version=1", (owner, row["artifact_id"]))
            if raw is None or raw["purged_at"] or raw["content"] is None or raw["session_id"] != state["session_id"] or parse(raw["content"].encode("utf-8")) != row["content"]:
                _fail("private_content_missing")
            values["content_json"] = "{}"
        _save(c, "learning_verification_submission", dict(owner_id=owner, **values),
              ("verification_id", "request_key", "request_fingerprint", "created_at"))
    for row in body["evaluations"]:
        if row["evidence_run_id"]:
            _owned(c, "learning_analysis_run", row["evidence_run_id"], owner)
        old = _row(c, "SELECT status,result_json FROM learning_verification_evaluation WHERE id=?", (row["id"],))
        immutable = ("submission_id", "request_key", "created_at")
        if old and old["status"] == "succeeded":
            immutable += ("status", "result_json", "finished_at")
        _save(c, "learning_verification_evaluation", dict(owner_id=owner, **_values(row)), immutable)


def _source_rows(c, state, owner):
    verification = _owned(c, "learning_verification", state["verification_id"], owner)
    submission = _owned(c, "learning_verification_submission", state["submission_id"], owner)
    if verification["purged_at"] or submission["purged_at"]:
        _fail("purged_content")
    if submission["verification_id"] != state["verification_id"]:
        _fail("relationship")
    if state["evaluation_id"] and _owned(c, "learning_verification_evaluation", state["evaluation_id"], owner)["submission_id"] != state["submission_id"]:
        _fail("relationship")
    questions = parse(verification["challenge_json"].encode("utf-8")).get("questions", [])
    if state["question_id"] not in ({row["id"] for row in questions} or {"material"}):
        _fail("relationship")


def _project_discussion(c, body, owner):
    state = body["state"]
    _source_rows(c, state, owner)
    for identifier in body["source_discussion_ids"]:
        if _owned(c, "learning_question_discussion", identifier, owner)["purged_at"]:
            _fail("purged_content")
    if state["branch_parent_id"]:
        _owned(c, "learning_question_discussion", state["branch_parent_id"], owner)
    if state["branch_turn_id"]:
        turn = _row(c, "SELECT discussion_id FROM learning_discussion_turn WHERE id=?", (state["branch_turn_id"],))
        if turn is None or turn["discussion_id"] != state["branch_parent_id"]:
            _fail("relationship")
    _save(c, "learning_question_discussion", dict(id=body["id"], owner_id=owner, **_values(state)),
          ("verification_id", "submission_id", "evaluation_id", "question_id", "request_key", "created_at", "branch_parent_id", "branch_turn_id"))
    for row in body["turns"]:
        existing = _row(c, "SELECT discussion_id FROM learning_discussion_turn WHERE id=?", (row["id"],))
        if existing and existing["discussion_id"] != body["id"]:
            _fail("owner_mismatch")
        _save(c, "learning_discussion_turn", _values(row),
              ("discussion_id", "request_key", "user_content", "assistant_content", "reasoning_content", "status", "reason", "sources_json", "created_at", "finished_at"))
    for identifier in body["source_discussion_ids"]:
        c.execute("INSERT OR IGNORE INTO learning_discussion_dependency(discussion_id,source_discussion_id) VALUES (?,?)", (body["id"], identifier))


def _project_practice(c, body, owner):
    state = body["state"]
    _source_rows(c, state, owner)
    if state["request"]:
        for key in ("previous_id", "recheck_id"):
            identifier = state["request"][key]
            if identifier:
                parent = _owned(c, "learning_practice", identifier, owner)
                if parent["purged_at"] or any(parent[field] != state[field] for field in ("verification_id", "submission_id", "evaluation_id", "question_id")):
                    _fail("relationship")
    _save(c, "learning_practice", dict(id=body["id"], owner_id=owner, **_values(state)),
          ("verification_id", "submission_id", "evaluation_id", "question_id", "operation", "requested_kind", "request_key", "request_fingerprint", "request_json", "contract_snapshot_json", "content_json", "created_at", "finished_at"))
    for row in body["attempts"]:
        _save(c, "learning_practice_attempt", dict(owner_id=owner, **_values(row)), tuple(_values(row)))
    for row in body["runs"]:
        immutable = tuple(key for key in _values(row) if key not in {"displayed_at"})
        _save(c, "learning_practice_run", dict(owner_id=owner, **_values(row)), immutable)


def project(c, revision, body, local_owner, read_blob):
    """Project within the caller's transaction, preserving its atomic boundary."""
    validate_payload(revision, body)
    if revision["schema_version"] == 5:
        _fail("fence_authority_required")
    if revision["schema_version"] == 3:
        _fail("replacement_authority_required")
    _id(local_owner)
    if not c.in_transaction:
        _fail("transaction_required")
    if c.execute("SELECT 1 FROM local_identity WHERE id=?", (local_owner,)).fetchone() is None:
        _fail("local_owner_missing")
    mapping = c.execute("SELECT workspace_owner FROM sync_owner_map WHERE local_owner=?", (local_owner,)).fetchone()
    if mapping is None or mapping[0] != body["owner_id"]:
        _fail("owner_mismatch")
    try:
        local_kinds = {"learning_action", "learning_delegation", "learning_session", "learning_artifact",
            "learning_criterion_version", "learning_analysis_run", "learning_verification", "learning_verification_submission",
            "learning_verification_evaluation", "learning_question_discussion", "learning_practice", "learning_practice_attempt", "learning_practice_run", "learning_plan"}
        for logical, identifier, _role in dependencies(revision["kind"], body):
            if logical in local_kinds:
                dependent = _owned(c, logical, identifier, local_owner)
                if dependent.get("purged_at"):
                    _fail("purged_content")
            elif logical == "learning_discussion_turn":
                turn = _row(c, "SELECT d.owner_id,d.purged_at FROM learning_discussion_turn t JOIN learning_question_discussion d ON d.id=t.discussion_id WHERE t.id=?", (identifier,))
                if turn is None:
                    _fail("dependency_missing")
                if turn["owner_id"] != local_owner:
                    _fail("owner_mismatch")
                if turn["purged_at"]:
                    _fail("purged_content")
        {"verification": _project_verification, "question_discussion": _project_discussion,
         "targeted_practice": _project_practice}[revision["kind"]](c, body, local_owner)
    except SyncStorageError:
        raise
    except (sqlite3.Error, ValueError, TypeError, KeyError):
        _fail("projection_failed")
