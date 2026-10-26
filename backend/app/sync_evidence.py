"""Typed evidence, completion and delayed-observation SQL sync adapters.

Original evidence envelopes retain original hashes; local owner-mapped hashes
are separate. Projection never calls an analyzer, checker, Core command, replay,
queue refresher or reminder. The caller owns revision selection and the SQL
transaction, workspace authorization, archive decryption and permanent fences.
"""
from __future__ import annotations

import hashlib
import sqlite3

from .core.events import canonical, digest
from .evidence_events import _event_hash
from .learning_domain import CriterionRecipe
from .sync_assessment import _array, _b, _enum, _i, _id, _nullable, _row, _rows, _s, _shape
from .sync_canonical import encode, normalize_revision, parse, revision_id
from .sync_snapshot import export_source_url
from .sync_storage import SyncStorageError


KINDS = frozenset({"learning_analysis_run", "learning_completion", "learning_delayed_follow_up", "learning_evidence_stream"})
PARTITION = "learning"
NS, NI = _nullable(_s), _nullable(_i)
SS = _array(_id)
_CLAIM_STATUS = _enum("candidate", "adopted", "questioned", "withdrawn", "superseded", "invalidated")
_STATE_STATUS = _enum("awaiting_evidence", "pending_review", "insufficient_evidence", "partially_supported", "supported", "contradicted")
_ACTION = _enum("adopt", "question", "withdraw", "supersede", "defer")


def _fail(code="invalid_payload"):
    raise SyncStorageError("sync_evidence_" + code)


def _sha(value):
    if len(_s(value)) != 64 or any(char not in "0123456789abcdef" for char in value):
        _fail("digest")
    return value


def _positive(value):
    if _i(value) < 1:
        _fail()
    return value


def _json(value):
    return parse(_s(value).encode("utf-8"))


def _recipe(value):
    try:
        CriterionRecipe.model_validate(_json(value), strict=True)
    except (ValueError, TypeError):
        _fail("recipe")
    return value


_PROVENANCE = _shape({"source": _enum("ai_analysis", "deterministic_check", "human_review"),
    "verification_method": _s, "evidence_condition": _enum("independent", "with_materials", "with_hints"),
    "condition_basis": _enum("user_self_report", "unobserved"), "executor_kind": _s,
    "executor_version": _s, "observed_at": _s})


def _provenance_json(value):
    if value is not None:
        _PROVENANCE(_json(value))
    return value


_RUN = {"artifact_id": _id, "content_version": _positive, "fact_event_id": _id, "criterion_id": NS,
    "request_key": _id, "attempt": _positive,
    "status": _enum("succeeded", "failed", "timeout", "cancelled", "invalid_output", "permission_denied", "blocked_no_criterion"),
    "reason": _nullable(_enum('provider_unavailable', 'analysis_timeout', 'analysis_cancelled',
        'analysis_output_invalid', 'analysis_permission_denied', 'internal_error', 'no approved criterion')),
    "created_at": _s, "finished_at": NS, "provider_model": NS, "provider_kind": NS,
    "analysis_prompt_schema_version": NI}
_RUN_LOCAL = {"provider_selection_source", "provider_profile_id", "provider_model_id", "provider_config_version", "provider_timeout_seconds"}
_CLAIM = {"id": _id, "artifact_id": _id, "content_version": _positive, "fact_event_id": _id,
    "criterion_id": _id, "dimension_id": _id, "stance": _enum("supports", "refutes", "insufficient"),
    "status": _CLAIM_STATUS, "source": _enum("ai_analysis", "human_review", "deterministic_check"),
    "statement": _s, "verification_method": _s, "evidence_condition": _enum("independent", "with_materials", "with_hints"),
    "scope": _s, "analysis_run_id": _id, "created_at": _s, "provenance": _nullable(_PROVENANCE)}
_FOLLOW = {"id": _id, "claim_id": _id, "kind": _enum("human_review", "supplemental_verification"),
    "status": _enum("pending", "completed", "cancelled"), "request_key": _id, "note": NS, "due_at": NS,
    "created_at": _s, "decided_at": NS}
_REPLACEMENT = {"id": _id, "superseded_claim_id": _id, "replacement_claim_id": _id, "reason": _s, "created_at": _s}
_REVIEW = {"id": _id, "claim_id": _id, "action": _ACTION, "from_status": _CLAIM_STATUS, "to_status": _CLAIM_STATUS,
    "reason": NS, "request_key": _id, "created_at": _s, "replacement_claim_id": NS}
_BATCH = {"id": _id, "action": _enum("adopt", "question", "withdraw", "defer"), "reason": NS,
    "request_key": _id, "claim_ids": SS, "created_at": _s}
_EXCLUSION = _shape({"claim_id": _id, "reason": _s})
_STATE = {"id": _id, "outcome_id": _id, "criterion_id": _id, "dimension_id": _id, "status": _STATE_STATUS,
    "reason_code": _s, "standard_version": _positive, "calculation_version": _positive,
    "participating_claim_ids": SS, "excluded_claim_ids": SS, "excluded_claim_reasons": _array(_EXCLUSION), "calculated_at": _s}
_REVISIT = {"id": _id, "source_kind": _enum("questioned_claim", "insufficient_state", "supplemental_verification"),
    "source_id": _id, "claim_id": NS, "criterion_id": _id, "dimension_id": NS, "reason": _s, "due_at": _s,
    "status": _enum("pending", "completed", "cancelled"), "created_at": _s, "updated_at": _s}

_REPORT = _shape({"method": _s, "result": _s})
_MATERIAL = _shape({"kind": _enum("work", "result"), "label": _s, "text": _s})
_COMPLETION_CONTENT = _shape({"note": _s, "report": _nullable(_REPORT), "material": _nullable(_MATERIAL)})
_STANDARD = _shape({"id": _id, "version": _positive, "recipe_json": _recipe,
    "review_status": _enum("candidate", "approved"), "availability": _nullable(_enum("retired", "invalidated"))})
_CONTRACT = _shape({"version": _positive, "criterion_id": NS, "boundaries": _s, "stop_conditions": _s,
    "outcome": _shape({"object_description": _s, "behavior": _s}), "standard": _nullable(_STANDARD)})
_COMPLETION = {"action_id": _id, "delegation_id": _id,
    "verification_kind": _enum("unverified", "external_material", "external_report"),
    "request_key": _id, "request_fingerprint": NS, "content": _COMPLETION_CONTENT,
    "contract": _CONTRACT, "created_at": _s, "purged_at": NS}
_FINDING = _shape({"kind": _enum("issue", "question", "insufficient", "no_issue"), "quote": _s, "comment": _s})
_OPINION = _shape({"summary": _s, "findings": _array(_FINDING), "limitations": _s, "next_step": _s})
_COMPLETION_REVIEW = {"id": _id, "completion_id": _id, "request_key": _id, "status": _enum("succeeded", "failed"),
    "result": _nullable(_OPINION), "provider_name": NS, "model": NS, "reason": NS,
    "user_response": NS, "created_at": _s, "finished_at": NS}

_BANK_ITEM = {"id": _id, "pattern": _s, "text": _s, "expected": _b}
_PACKAGE = _shape({"id": _id, "version": _positive, "title": _s, "source": export_source_url,
    "review_status": _enum("approved"), "reviewed_by": _s, "reviewed_at": _s, "source_context": _s,
    "minimum_interval_seconds": _positive, "suggested_interval_seconds": _positive,
    "executor_version": _s, "limitations": _s, "banks": _shape({"initial": _array(_shape(_BANK_ITEM)),
    "followup": _array(_shape(_BANK_ITEM))}), "content_hash": _sha})


def _history(value):
    if type(value) is not dict:
        _fail()
    fields = {"operation": _enum("schedule", "start", "skip"), "request_key": _id, "fingerprint": _sha, "at": _s}
    if value.get("operation") == "schedule":
        fields.update(due_at=_s, timezone=_s)
    return _shape(fields)(value)


_DELAYED = {"outcome_id": _id, "delegation_id": _id, "source_artifact_id": _id, "source_content_version": _positive, "source_fact_event_id": _id,
    "source_criterion_id": NS, "standard_id": _id, "standard": _PACKAGE, "request_key": _id,
    "request_fingerprint": NS, "status": _enum("initial", "scheduled", "started", "completed", "skipped"),
    "due_at": NS, "timezone": NS, "arranged_at": NS, "started_at": NS, "history": _array(_history),
    "created_at": _s, "purged_at": NS}
_VIEW_FIELDS = {"attempt_id": _id, "provided_at": NS, "displayed_at": NS, "after_arranging": _b}
_VIEW = {"id": _id, "follow_up_id": _id, **_VIEW_FIELDS, "purged_at": NS}
_DELAY_CONDITION = _shape({"user_report": _enum("none", "used", "unknown"), "observed_views": _array(_shape(_VIEW_FIELDS)),
    "independence": _enum("unverified")})


def _answers(value):
    if type(value) is not dict or len(value) > 8:
        _fail()
    return {_id(key): _b(item) for key, item in value.items()}


_CHECKED = _shape({"executor_version": _s, "standard_hash": _sha, "python_version": _s, "correct": _i, "total": _i,
    "items": _array(_shape(_BANK_ITEM | {"answer": _b, "correct": _b})), "description": _s})
_DELAY_SUBMISSION = {"revision": _positive, "answers": _answers, "user_report": _enum("none", "used", "unknown"),
    "condition": _DELAY_CONDITION, "submitted_at": _s, "submit_key": _id, "submit_fingerprint": _sha,
    "check_status": _enum("not_checked", "succeeded", "failed"), "result": _nullable(_CHECKED), "checked_at": NS}
_DELAY_ATTEMPT = {"id": _id, "follow_up_id": _id, "phase": _enum("initial", "followup"), "created_at": _s,
    "draft_omitted": _b, "submission": _nullable(_shape(_DELAY_SUBMISSION))}

_EVENT = {"id": _id, "owner_id": _id, "aggregate_type": _enum("claim", "review", "state", "follow_up"),
    "aggregate_id": _id, "event_type": _s, "event_version": _positive, "payload_json": _s,
    "previous_hash": _nullable(_sha), "created_at": _s, "schema_version": _enum("unused")}
_EVENT["schema_version"] = lambda value: value if type(value) is int and value in {1, 2} else _fail("event_schema")
_PRIVATE = {"event_id": _id, "claim_ids": SS, "content": lambda value: value}
_EVENT_PAYLOADS = {
    "claim.created": ({key: check for key, check in _CLAIM.items() if key != "provenance"} | {"provenance_json": _provenance_json}, {"provenance_json"}),
    "claim.replaced": (_REPLACEMENT, set()),
    "review.recorded": (_REVIEW, {"replacement_claim_id"}),
    "batch.reviewed": (_BATCH, set()),
    "state.derived": (_STATE, set()),
    "follow_up.created": (_FOLLOW, {"decided_at"}),
}
_EVENT_AGGREGATE = {"claim.created": "claim", "claim.replaced": "claim", "review.recorded": "review",
                    "batch.reviewed": "review", "state.derived": "state", "follow_up.created": "follow_up"}
_PRIVATE_FIELDS = {"statement": _s, "reason": NS, "note": NS, "scope": _s, "verification_method": _s}
_JSON_COLUMNS = {"provenance": "provenance_json", "content": "content_json", "contract": "contract_snapshot_json",
    "result": "result_json", "claim_ids": "claim_ids_json", "participating_claim_ids": "participating_claim_ids_json",
    "excluded_claim_ids": "excluded_claim_ids_json", "excluded_claim_reasons": "excluded_claim_reasons_json",
    "standard": "standard_snapshot_json", "history": "history_json", "answers": "answers_json", "condition": "condition_json"}


def stream_id(aggregate_type, aggregate_id, dimension_id=None):
    if aggregate_type not in {"claim", "review", "follow_up", "state"}:
        _fail("unsupported")
    _id(aggregate_id)
    if aggregate_type == "state":
        _id(dimension_id)
        return encode([aggregate_type, aggregate_id, dimension_id]).decode()
    if dimension_id is not None:
        _fail("object_identity")
    return encode([aggregate_type, aggregate_id]).decode()


def _read(c, table, fields, where, args, *, extra=(), owner=True):
    columns = [_JSON_COLUMNS.get(key, key) for key in fields]
    expected = set(columns) | {"id"} | set(extra) | ({"owner_id"} if owner else set())
    if {row[1] for row in c.execute(f"PRAGMA table_info({table})")} != expected:
        _fail("unclassified_columns")
    result = _rows(c, f"SELECT {','.join(columns)} FROM {table} WHERE {where} ORDER BY rowid", args)
    output = []
    for row in result:
        item = {}
        for key in fields:
            value = row[_JSON_COLUMNS.get(key, key)]
            if key in _JSON_COLUMNS and value is not None:
                value = _json(value)
            elif key == "after_arranging" and value is not None:
                value = bool(value)
            item[key] = value
        output.append(item)
    return output


def _wire_values(row):
    return {_JSON_COLUMNS.get(key, key): canonical(value) if key in _JSON_COLUMNS and value is not None
            else int(value) if key == "after_arranging" and value is not None else value for key, value in row.items()}


def _put(c, table, row, *, mutable=(), key="id"):
    values = _wire_values(row)
    old = _row(c, f"SELECT * FROM {table} WHERE {key}=?", (values[key],))
    if old:
        if "owner_id" in values and old["owner_id"] != values["owner_id"]:
            _fail("owner_mismatch")
        if old.get("purged_at"):
            _fail("purged_content")
        for field, value in values.items():
            if field in mutable:
                continue
            before, after = old[field], value
            if field in set(_JSON_COLUMNS.values()) and before is not None and after is not None:
                before, after = _json(before), _json(after)
            if before != after:
                _fail("immutable_content")
        changes = {field: value for field, value in values.items() if field in mutable and old[field] != value}
        if changes:
            c.execute(f"UPDATE {table} SET {','.join(field+'=?' for field in changes)} WHERE {key}=?", (*changes.values(), values[key]))
    else:
        c.execute(f"INSERT INTO {table} ({','.join(values)}) VALUES ({','.join('?' for _ in values)})", tuple(values.values()))


def portable_event_digest(envelope):
    return hashlib.sha256(b"nautilus/portable-evidence-event/1\0" + encode({key: value for key, value in envelope.items() if key != "portable_event_digest"})).hexdigest()


def _event(envelope):
    _shape({"event": _shape(_EVENT), "source_event_hash": _sha, "source_device_id": _id,
            "previous_event_id": NS, "portable_event_digest": _sha})(envelope)
    event = envelope["event"]
    if _event_hash(event) != envelope["source_event_hash"] or portable_event_digest(envelope) != envelope["portable_event_digest"]:
        _fail("event_integrity")
    name = event["event_type"]
    if name not in _EVENT_PAYLOADS or event["aggregate_type"] != _EVENT_AGGREGATE[name]:
        _fail("unsupported_event")
    fields, optional = _EVENT_PAYLOADS[name]
    payload = _json(event["payload_json"])
    _shape(fields | {"private_content_hash": _sha}, optional=optional | {"private_content_hash"})(payload)
    if (event["schema_version"] == 2) != ("private_content_hash" in payload):
        _fail("event_schema")
    if name != "claim.replaced" and payload["id"] != event["aggregate_id"]:
        _fail("event_identity")
    if name == "claim.replaced" and payload["superseded_claim_id"] != event["aggregate_id"]:
        _fail("event_identity")
    return payload


def _validate_stream(body):
    _shape({"owner_id": _id, "id": _id, "aggregate_type": _enum("claim", "review", "state", "follow_up"),
            "aggregate_id": _id, "events": _array(lambda value: value), "private_content": _array(_shape(_PRIVATE)),
            "projection": lambda value: value})(body)
    kind, identifier = body["aggregate_type"], body["aggregate_id"]
    dimension = _json(identifier) if kind == "state" else None
    if kind == "state" and (type(dimension) is not list or len(dimension) != 2):
        _fail("object_identity")
    if body["id"] != (stream_id(kind, *dimension) if kind == "state" else stream_id(kind, identifier)):
        _fail("object_identity")
    if not body["events"]:
        _fail("events_missing")
    events, chains = {}, {}
    for envelope in body["events"]:
        payload = _event(envelope)
        event = envelope["event"]
        if event["id"] in events or event["aggregate_type"] != kind:
            _fail("event_identity")
        if kind == "state":
            if (payload["criterion_id"], payload["dimension_id"]) != tuple(dimension):
                _fail("event_identity")
        elif event["aggregate_id"] != identifier:
            _fail("event_identity")
        chain_key = (kind, event["aggregate_id"])
        prior = chains.get(chain_key)
        if event["event_version"] != (1 if prior is None else prior["event"]["event_version"] + 1):
            _fail("event_chain")
        if envelope["previous_event_id"] != (None if prior is None else prior["event"]["id"]):
            _fail("event_chain")
        if prior is None and event["previous_hash"] is not None:
            _fail("event_chain")
        if prior and prior["source_device_id"] == envelope["source_device_id"] and prior["event"]["owner_id"] == event["owner_id"] and event["previous_hash"] != prior["source_event_hash"]:
            _fail("event_chain")
        chains[chain_key] = envelope
        events[event["id"]] = (event, payload)
    seen = set()
    for private in body["private_content"]:
        identifier = private["event_id"]
        if identifier not in events or identifier in seen:
            _fail("private_relationship")
        event, payload = events[identifier]
        content = private["content"]
        _shape(_PRIVATE_FIELDS, optional=_PRIVATE_FIELDS)(content)
        expected = set(payload) & _PRIVATE_FIELDS.keys()
        if event["schema_version"] != 2 or set(content) != expected or digest(content) != payload["private_content_hash"]:
            _fail("private_integrity")
        claims = private["claim_ids"]
        if not claims or claims != sorted(set(claims)):
            _fail("private_relationship")
        required = {payload[key] for key in ("claim_id", "superseded_claim_id", "replacement_claim_id") if payload.get(key)} | set(payload.get("claim_ids", []))
        if event["aggregate_type"] == "claim":
            required.add(event["aggregate_id"])
        if not required <= set(claims):
            _fail("private_relationship")
        seen.add(identifier)
    if seen != {identifier for identifier, (event, _) in events.items() if event["schema_version"] == 2}:
        _fail("private_missing")
    projection = body["projection"]
    if kind == "claim":
        _shape({"claim": _shape(_CLAIM), "replacements": _array(_shape(_REPLACEMENT)), "revisit_items": _array(_shape(_REVISIT))})(projection)
        if projection["claim"]["id"] != body["aggregate_id"]:
            _fail("projection_identity")
    elif kind == "review":
        _shape({"reviews": _array(_shape(_REVIEW)), "batches": _array(_shape(_BATCH))})(projection)
        if {row["id"] for key in ("reviews", "batches") for row in projection[key]} != {body["aggregate_id"]}:
            _fail("projection_identity")
    elif kind == "follow_up":
        _shape({"follow_up": _shape(_FOLLOW), "revisit_items": _array(_shape(_REVISIT))})(projection)
        if projection["follow_up"]["id"] != body["aggregate_id"]:
            _fail("projection_identity")
    else:
        _shape({"current": _nullable(_shape(_STATE)), "history": _array(_shape(_STATE)), "revisit_items": _array(_shape(_REVISIT))})(projection)
        for row in projection["history"] + ([projection["current"]] if projection["current"] else []):
            if (row["criterion_id"], row["dimension_id"]) != tuple(dimension):
                _fail("projection_identity")
    _validate_projection_facts(body, events)


def _validate_projection_facts(body, events):
    private = {row["event_id"]: row["content"] for row in body["private_content"]}
    facts = {}
    for identifier, (event, payload) in events.items():
        facts[event["event_type"], payload["id"]] = payload | private.get(identifier, {})
    projection = body["projection"]
    if body["aggregate_type"] == "claim":
        row = projection["claim"]
        fact = facts.get(("claim.created", row["id"]))
        if fact is None:
            _fail("projection_identity")
        for key, value in row.items():
            if key == "status":
                continue  # Explicit later reviews/lifecycle decisions are separate source facts.
            expected = _json(fact["provenance_json"]) if key == "provenance" and fact.get("provenance_json") is not None else None if key == "provenance" else fact[key]
            if expected != value:
                _fail("projection_integrity")
        if any(row["superseded_claim_id"] != body["aggregate_id"] for row in projection["replacements"]):
            _fail("projection_identity")
    elif body["aggregate_type"] in {"review", "follow_up"}:
        choices = (("reviews", "review.recorded"), ("batches", "batch.reviewed")) if body["aggregate_type"] == "review" else (("follow_up", "follow_up.created"),)
        for key, event_type in choices:
            for row in projection[key] if type(projection[key]) is list else [projection[key]]:
                fact = facts.get((event_type, row["id"]))
                if fact is None or any(fact.get(field) != value for field, value in row.items() if field not in {"status", "decided_at"}):
                    _fail("projection_integrity")
    else:
        semantic = {digest({key: value for key, value in row.items() if key != "id"}) for row in projection["history"]}
        expected = {digest({key: value for key, value in payload.items() if key not in {"id", "private_content_hash"}}) for event, payload in events.values()}
        if semantic != expected or len(projection["history"]) != len(events):
            _fail("projection_integrity")
        current = projection["current"]
        if current and not any(payload == current for event, payload in events.values()):
            _fail("projection_integrity")


def _validate(kind, body):
    if kind in {'learning_completion', 'learning_delayed_follow_up'} and type(body) is dict and body.get('outcome_schema') == 3:
        from .sync_outcome_redaction import validate_body
        if body.get('source_kind') != kind:
            _fail('object_identity')
        validate_body(body)
        return
    if kind == "learning_evidence_stream":
        if body.get('history_schema') in {3, 4}:
            from .sync_evidence_redaction import validate_body
            validate_body(body)
            return
        _validate_stream(body)
        return
    if kind not in KINDS:
        _fail("unsupported")
    extras = {"learning_analysis_run": {}, "learning_completion": {"reviews": _array(_shape(_COMPLETION_REVIEW))},
              "learning_delayed_follow_up": {"attempts": _array(_shape(_DELAY_ATTEMPT)), "views": _array(_shape(_VIEW))}}[kind]
    schema = {"learning_analysis_run": _RUN, "learning_completion": _COMPLETION, "learning_delayed_follow_up": _DELAYED}[kind]
    _shape({"id": _id, "owner_id": _id, "state": _shape(schema), **extras})(body)
    state = body["state"]
    if state.get("purged_at"):
        _fail("purged_content")
    if kind == "learning_completion":
        if any(row["completion_id"] != body["id"] or row["status"] == "succeeded" and row["result"] is None for row in body["reviews"]):
            _fail("relationship")
        content, verification = state["content"], state["verification_kind"]
        if verification == "unverified" and (content["report"] is not None or content["material"] and content["material"]["kind"] != "work"):
            _fail("relationship")
        if verification != "unverified" and content["report"] is None or verification == "external_material" and content["material"] is None or verification == "external_report" and content["material"] is not None:
            _fail("relationship")
    if kind == "learning_delayed_follow_up":
        package = state["standard"]
        if package["content_hash"] != digest({key: value for key, value in package.items() if key != "content_hash"}) or state["standard_id"] != package["id"]:
            _fail("standard_integrity")
        attempts, phases = {}, set()
        for row in body["attempts"]:
            if row["id"] in attempts or row["phase"] in phases or row["follow_up_id"] != body["id"] or row["draft_omitted"] != (row["submission"] is None):
                _fail("relationship")
            attempts[row["id"]] = row
            phases.add(row["phase"])
            if row["submission"]:
                submission = row["submission"]
                if set(submission["answers"]) != {item["id"] for item in package["banks"][row["phase"]]}:
                    _fail("relationship")
                if submission["check_status"] == "succeeded" and submission["result"] is None:
                    _fail("result_missing")
                if submission["result"] and submission["result"]["standard_hash"] != package["content_hash"]:
                    _fail("standard_integrity")
        if any(row["follow_up_id"] != body["id"] or row["attempt_id"] not in attempts or row["purged_at"] for row in body["views"]):
            _fail("relationship")


def validate_payload(revision, body):
    if body.get('native_history') is True:
        from .sync_native_redaction import validate_payload as validate_view
        return validate_view(revision, body)
    try:
        revision = normalize_revision(revision)
        if revision['schema_version'] == 5:
            if revision['kind'] not in KINDS:
                _fail('unsupported')
            from .sync_baseline_evidence import validate_payload as validate_native
            validate_native(revision, body)
            return
        if revision['schema_version'] == 3 and revision['kind'] in {'learning_completion', 'learning_delayed_follow_up'}:
            from .sync_outcome_redaction import validate_payload as validate_safe
            validate_safe(revision, body)
            return
        if revision['kind'] in {'learning_completion', 'learning_delayed_follow_up'} and body.get('outcome_schema') == 3:
            _fail('unsupported')
        if revision['schema_version'] in {3, 4} and revision['kind'] == 'learning_evidence_stream':
            if body.get('history_schema') != revision['schema_version'] or revision['operation'] != 'put':
                _fail('unsupported')
        elif revision["schema_version"] != 1 or revision["operation"] not in {"put", "resolve"}:
            _fail("unsupported")
        elif body.get('history_schema') in {3, 4}:
            _fail('unsupported')
        _validate(revision["kind"], body)
        if revision["object_id"] != body["id"]:
            _fail("object_identity")
        raw = encode(body)
        if revision["payload"] != dict(sha256=hashlib.sha256(raw).hexdigest(), byte_length=len(raw), codec="json"):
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
    if revision['schema_version'] == 5:
        from .sync_baseline_evidence import required_blobs as native_blobs
        return native_blobs(revision, body)
    return []


def payload_schema(body):
    if type(body) is dict and body.get('evidence_schema') == 5:
        from .sync_baseline_evidence import validate_body
        validate_body(body)
        if body['source_kind'] not in KINDS:
            _fail('unsupported')
        return 5
    if type(body) is dict and body.get('outcome_schema') == 3 and type(body.get('source_kind')) is str and body['source_kind'] in {'learning_completion', 'learning_delayed_follow_up'}:
        return 3
    from .sync_evidence_redaction import payload_schema as schema
    return schema(body)


def _stream_snapshot(c, identifier, workspace_owner, read_archive, source_device_id):
    key = _json(identifier)
    if type(key) is not list or len(key) not in {2, 3}:
        _fail("object_identity")
    aggregate_type = key[0]
    if aggregate_type == "state" and len(key) == 3:
        where = "aggregate_type='state' AND json_extract(payload_json,'$.criterion_id')=? AND json_extract(payload_json,'$.dimension_id')=?"
        args = tuple(key[1:])
        aggregate_id = encode(key[1:]).decode()
    elif aggregate_type in {"claim", "review", "follow_up"} and len(key) == 2:
        where, args, aggregate_id = "aggregate_type=? AND aggregate_id=?", tuple(key), key[1]
    else:
        _fail("object_identity")
    rows = _rows(c, f"SELECT * FROM learning_evidence_event WHERE {where} ORDER BY rowid", args)
    if not rows:
        return None
    owners = {row["owner_id"] for row in rows}
    if len(owners) != 1:
        _fail("owner_mismatch")
    owner = rows[0]["owner_id"]
    _mapping(c, owner, workspace_owner)
    from .sync_evidence_redaction import snapshot_after_redaction
    continuation = snapshot_after_redaction(c, identifier, rows, read_archive)
    if continuation is not False:
        return continuation
    device = c.execute("SELECT device_id FROM sync_identity WHERE singleton=1").fetchone()
    device = _id(source_device_id) if source_device_id is not None else device[0] if device else "legacy-import"
    native_archive = {}
    if read_archive is not None:
        selected = c.execute("SELECT revision_id FROM sync_selected WHERE kind='learning_evidence_stream' AND object_id=?", (identifier,)).fetchone()
        heads = [row[0] for row in c.execute("SELECT revision_id FROM sync_head WHERE kind='learning_evidence_stream' AND object_id=?", (identifier,))]
        if selected is None and len(heads) > 1:
            _fail("archive_selection_required")
        previous_revision = selected[0] if selected else heads[0] if heads else None
        if previous_revision is not None:
            archived = read_archive(previous_revision)
            if type(archived) is not dict or archived.get("id") != identifier or type(archived.get("events")) is not list:
                _fail("archive_mismatch")
            for entry in archived["events"]:
                _event(entry)
                native_archive[entry["event"]["id"]] = entry
    body = dict(owner_id=workspace_owner, id=identifier, aggregate_type=aggregate_type, aggregate_id=aggregate_id, events=[], private_content=[], projection={})
    previous = {}
    for row in rows:
        origin = _row(c, "SELECT * FROM sync_event_origin WHERE event_id=?", (row["id"],))
        if row["event_hash"] != _event_hash(row):
            _fail("event_integrity")
        chain = (row["aggregate_type"], row["aggregate_id"])
        prior = previous.get(chain)
        if origin:
            if read_archive is None or row["event_hash"] != origin["local_event_hash"]:
                _fail("archive_required")
            archive = read_archive(origin["revision_id"])
            if type(archive) is not dict or type(archive.get("events")) is not list:
                _fail("archive_mismatch")
            matches = [entry for entry in archive["events"] if type(entry) is dict and entry.get("event", {}).get("id") == row["id"]]
            if len(matches) != 1 or matches[0]["source_event_hash"] != origin["source_event_hash"]:
                _fail("archive_mismatch")
            envelope = matches[0]
            _event(envelope)
            if any(envelope["event"][field] != row[field] for field in _EVENT if field not in {"owner_id", "previous_hash"}):
                _fail("archive_mismatch")
        else:
            envelope = native_archive.get(row["id"])
            if envelope is not None:
                if envelope["source_event_hash"] != row["event_hash"] or any(envelope["event"][field] != row[field] for field in _EVENT):
                    _fail("archive_mismatch")
            else:
                envelope = dict(event={field: row[field] for field in _EVENT}, source_event_hash=row["event_hash"],
                    source_device_id=device, previous_event_id=None if prior is None else prior["id"])
                envelope["portable_event_digest"] = portable_event_digest(envelope)
        if envelope["previous_event_id"] != (None if prior is None else prior["id"]):
            _fail("archive_mismatch")
        body["events"].append(envelope)
        previous[chain] = row
        if row["schema_version"] == 2:
            private = _row(c, "SELECT claim_ids_json,content_json,purged_at FROM learning_evidence_private_content WHERE owner_id=? AND event_id=?", (owner, row["id"]))
            if private is None or private["purged_at"] or private["content_json"] is None:
                _fail("purged_content")
            body["private_content"].append(dict(event_id=row["id"], claim_ids=_json(private["claim_ids_json"]), content=_json(private["content_json"])))
    body['projection'] = _stream_projection(c, owner, aggregate_type, aggregate_id, key)
    return body


def _stream_projection(c, owner, aggregate_type, aggregate_id, key):
    body = {}
    if aggregate_type == "claim":
        claim = _read(c, "learning_evidence_claim", _CLAIM, "owner_id=? AND id=?", (owner, aggregate_id))
        if not claim:
            _fail("projection_missing")
        body["projection"] = dict(claim=claim[0], replacements=_read(c, "learning_claim_replacement", _REPLACEMENT, "owner_id=? AND superseded_claim_id=?", (owner, aggregate_id)),
            revisit_items=_read(c, "learning_revisit_item", _REVISIT, "owner_id=? AND source_kind='questioned_claim' AND source_id=?", (owner, aggregate_id)))
    elif aggregate_type == "review":
        body["projection"] = dict(reviews=_read(c, "learning_review_action", _REVIEW, "owner_id=? AND id=?", (owner, aggregate_id)),
            batches=_read(c, "learning_batch_review_action", _BATCH, "owner_id=? AND id=?", (owner, aggregate_id)))
    elif aggregate_type == "follow_up":
        follow = _read(c, "learning_evidence_follow_up", _FOLLOW, "owner_id=? AND id=?", (owner, aggregate_id))
        if not follow:
            _fail("projection_missing")
        body["projection"] = dict(follow_up=follow[0], revisit_items=_read(c, "learning_revisit_item", _REVISIT, "owner_id=? AND source_kind='supplemental_verification' AND source_id=?", (owner, aggregate_id)))
    else:
        scope = (owner, key[1], key[2])
        current = _read(c, "learning_derived_state", _STATE, "owner_id=? AND criterion_id=? AND dimension_id=?", scope)
        history = _read(c, "learning_derived_state_history", _STATE, "owner_id=? AND criterion_id=? AND dimension_id=?", scope)
        body["projection"] = dict(current=current[0] if current else None, history=history,
            revisit_items=_read(c, "learning_revisit_item", _REVISIT, "owner_id=? AND source_kind='insufficient_state' AND criterion_id=? AND dimension_id=?", scope))
    return body['projection']


def _mapping(c, owner, workspace_owner):
    row = c.execute("SELECT workspace_owner FROM sync_owner_map WHERE local_owner=?", (owner,)).fetchone()
    if row is None or row[0] != workspace_owner:
        _fail("owner_mismatch")


def snapshot(c, kind, object_id, workspace_owner, read_archive=None, source_device_id=None):
    if kind == "learning_evidence_stream":
        body = _stream_snapshot(c, object_id, workspace_owner, read_archive, source_device_id)
    elif kind in KINDS:
        source = _row(c, f"SELECT owner_id FROM {kind} WHERE id=?", (object_id,))
        if source is None:
            return None
        owner = source["owner_id"]
        _mapping(c, owner, workspace_owner)
        if kind == "learning_analysis_run" and c.execute("SELECT 1 FROM learning_analysis_run WHERE id=? AND status IN ('queued','running')", (object_id,)).fetchone():
            return None
        if kind == "learning_completion" and c.execute("SELECT 1 FROM learning_completion_review WHERE completion_id=? AND status='running'", (object_id,)).fetchone():
            return None
        fields = {"learning_analysis_run": _RUN, "learning_completion": _COMPLETION, "learning_delayed_follow_up": _DELAYED}[kind]
        body = dict(id=object_id, owner_id=workspace_owner,
            state=_read(c, kind, fields, "owner_id=? AND id=?", (owner, object_id), extra=_RUN_LOCAL if kind == "learning_analysis_run" else ())[0])
        if kind == "learning_completion":
            body["reviews"] = _read(c, "learning_completion_review", _COMPLETION_REVIEW, "owner_id=? AND completion_id=?", (owner, object_id))
        elif kind == "learning_delayed_follow_up":
            body["attempts"] = []
            for row in _rows(c, "SELECT * FROM learning_delayed_attempt WHERE owner_id=? AND follow_up_id=? ORDER BY rowid", (owner, object_id)):
                if row["purged_at"]:
                    _fail("purged_content")
                submission = None
                if row["submitted_at"]:
                    submission = {key: _json(row[_JSON_COLUMNS[key]]) if key in _JSON_COLUMNS and row[_JSON_COLUMNS[key]] is not None else row[_JSON_COLUMNS.get(key, key)] for key in _DELAY_SUBMISSION}
                body["attempts"].append({key: row[key] for key in ("id", "follow_up_id", "phase", "created_at")} | dict(draft_omitted=submission is None, submission=submission))
            body["views"] = _read(c, "learning_delayed_view", _VIEW, "owner_id=? AND follow_up_id=?", (owner, object_id))
    else:
        _fail("unsupported")
    if body is not None:
        _validate(kind, body)
        encode(body)
    return body


def represented_objects(kind, body):
    if body.get('native_history') is True:
        from .sync_native_redaction import represented_objects as view_objects
        return view_objects(body)
    if type(body) is dict and body.get('evidence_schema') == 5:
        if kind not in KINDS:
            _fail('unsupported')
        from .sync_baseline_evidence import represented_objects as native_objects
        return native_objects(kind, body)
    _validate(kind, body)
    if kind in {'learning_completion', 'learning_delayed_follow_up'} and body.get('outcome_schema') == 3:
        from .sync_outcome_redaction import represented_objects as safe_objects
        return safe_objects(body)
    result = {(kind, body["id"])}
    if kind == "learning_completion":
        result.update(("learning_completion_review", row["id"]) for row in body["reviews"])
    elif kind == "learning_delayed_follow_up":
        for key, logical in (("attempts", "learning_delayed_attempt"), ("views", "learning_delayed_view")):
            result.update((logical, row["id"]) for row in body[key])
    elif kind == "learning_evidence_stream":
        result.update(("learning_evidence_event", row["event"]["id"]) for row in body["events"])
        for key, value in body["projection"].items():
            logical = {"claim": "learning_evidence_claim", "replacements": "learning_claim_replacement", "revisit_items": "learning_revisit_item",
                "reviews": "learning_review_action", "batches": "learning_batch_review_action", "follow_up": "learning_evidence_follow_up",
                "current": "learning_derived_state", "history": "learning_derived_state_history"}[key]
            if type(value) is list:
                result.update((logical, row["id"]) for row in value)
            if type(value) is dict:
                result.add((logical, value["id"]))
    return result


def dependencies(kind, body):
    if body.get('native_history') is True:
        from .sync_native_redaction import dependencies as view_dependencies
        return view_dependencies(body)
    if type(body) is dict and body.get('evidence_schema') == 5:
        if kind not in KINDS:
            _fail('unsupported')
        from .sync_baseline_evidence import dependencies as native_dependencies
        return native_dependencies(kind, body)
    _validate(kind, body)
    if kind in {'learning_completion', 'learning_delayed_follow_up'} and body.get('outcome_schema') == 3:
        from .sync_outcome_redaction import dependencies as safe_dependencies
        return safe_dependencies(body)
    if kind == 'learning_evidence_stream' and body.get('history_schema') in {3, 4}:
        from .sync_evidence_redaction import dependencies as surviving_dependencies
        return surviving_dependencies(body)
    refs = set()
    def add(logical, identifier, role="content"):
        if identifier:
            refs.add((logical, identifier, role))
    if kind == "learning_analysis_run":
        state = body["state"]
        add("learning_artifact", state["artifact_id"], 'organization')
        add("learning_criterion_version", state["criterion_id"], "organization")
    elif kind == "learning_completion":
        state = body["state"]
        add("learning_action", state["action_id"], "organization")
        add("learning_delegation", state["delegation_id"], "organization")
        add("learning_criterion_version", state["contract"]["criterion_id"], "organization")
    elif kind == "learning_delayed_follow_up":
        state = body["state"]
        for key, logical in (("outcome_id", "learning_outcome"), ("delegation_id", "learning_delegation"), ("source_artifact_id", "learning_artifact"), ("source_criterion_id", "learning_criterion_version")):
            add(logical, state[key], "content" if key == "source_artifact_id" else "organization")
    else:
        for envelope in body["events"]:
            payload = _json(envelope["event"]["payload_json"])
            for key, logical in (("artifact_id", "learning_artifact"), ("criterion_id", "learning_criterion_version"),
                ("outcome_id", "learning_outcome"), ("analysis_run_id", "learning_analysis_run"), ("claim_id", "learning_evidence_claim"),
                ("superseded_claim_id", "learning_evidence_claim"), ("replacement_claim_id", "learning_evidence_claim")):
                add(logical, payload.get(key), "organization" if key in {"criterion_id", "outcome_id", "analysis_run_id"} else "content")
            for key in ("claim_ids", "participating_claim_ids", "excluded_claim_ids"):
                for identifier in payload.get(key, []):
                    add("learning_evidence_claim", identifier)
        for private in body["private_content"]:
            for identifier in private["claim_ids"]:
                add("learning_evidence_claim", identifier)
        for row in body["projection"].get("replacements", []):
            add("learning_evidence_claim", row["replacement_claim_id"])
        for row in body["projection"].get("revisit_items", []):
            add("learning_evidence_claim", row["claim_id"])
            add("learning_criterion_version", row["criterion_id"], "organization")
    represented = represented_objects(kind, body)
    return sorted(ref for ref in refs if ref[:2] not in represented)


def _owned(c, table, identifier, owner):
    row = _row(c, f"SELECT * FROM {table} WHERE id=?", (identifier,))
    if row is None:
        _fail("dependency_missing")
    if row["owner_id"] != owner:
        _fail("owner_mismatch")
    if row.get("purged_at") or table == "learning_artifact" and row["visibility"] == "purged":
        _fail("purged_content")
    return row


def _raw(c, owner, artifact, version, fact):
    _owned(c, "learning_artifact", artifact, owner)
    row = _row(c, "SELECT * FROM learning_raw_artifact WHERE owner_id=? AND artifact_id=? AND content_version=? AND fact_event_id=?", (owner, artifact, version, fact))
    if row is None or row["purged_at"] or row["content"] is None or fact is not None and row["fact_event_id"] != fact:
        _fail("source_unavailable")
    return row


def _raw_identity(c, owner, artifact, version, fact):
    """Analysis provenance needs the stable artifact fact, including tombstones."""
    row = _row(c, 'SELECT * FROM learning_raw_artifact WHERE owner_id=? AND artifact_id=? AND content_version=? AND fact_event_id=?',
        (owner, artifact, version, fact))
    visible = _row(c, 'SELECT * FROM learning_artifact WHERE owner_id=? AND id=?', (owner, artifact))
    if row is None or visible is None:
        _fail('source_unavailable')
    return row


def _project_events(c, revision, body, owner):
    chains = {}
    for envelope in body["events"]:
        source = envelope["event"]
        key = source["aggregate_type"], source["aggregate_id"]
        previous = chains.get(key)
        local = source | dict(owner_id=owner, previous_hash=None if previous is None else previous["event_hash"])
        local["event_hash"] = _event_hash(local)
        old = _row(c, "SELECT * FROM learning_evidence_event WHERE id=?", (source["id"],))
        if old:
            origin = _row(c, "SELECT * FROM sync_event_origin WHERE event_id=?", (source["id"],))
            native = origin is None and envelope["source_event_hash"] == old["event_hash"]
            imported = origin is not None and origin["source_event_hash"] == envelope["source_event_hash"] and origin["local_event_hash"] == local["event_hash"]
            if old != local or not (native or imported):
                _fail("event_collision")
        else:
            c.execute(f"INSERT INTO learning_evidence_event ({','.join(local)}) VALUES ({','.join('?' for _ in local)})", tuple(local.values()))
            c.execute("INSERT INTO sync_event_origin VALUES (?,?,?,?)", (source["id"], revision_id(revision), envelope["source_event_hash"], local["event_hash"]))
        chains[key] = local
    for private in body["private_content"]:
        values = dict(event_id=private["event_id"], owner_id=owner, claim_ids=private["claim_ids"], content=private["content"], purged_at=None)
        _put(c, "learning_evidence_private_content", values, key="event_id")


def _project_stream(c, revision, body, owner):
    projection = body["projection"]
    for key, value in projection.items():
        table = {"claim": "learning_evidence_claim", "replacements": "learning_claim_replacement", "revisit_items": "learning_revisit_item",
            "reviews": "learning_review_action", "batches": "learning_batch_review_action", "follow_up": "learning_evidence_follow_up",
            "current": "learning_derived_state", "history": "learning_derived_state_history"}[key]
        for row in value if type(value) is list else [value] if value is not None else []:
            if key == "claim":
                _raw(c, owner, row["artifact_id"], row["content_version"], row["fact_event_id"])
            if key == "current":
                old = _row(c, "SELECT * FROM learning_derived_state WHERE owner_id=? AND criterion_id=? AND dimension_id=?", (owner, row["criterion_id"], row["dimension_id"]))
                if old and old["id"] != row["id"]:
                    c.execute("DELETE FROM learning_derived_state WHERE owner_id=? AND id=?", (owner, old["id"]))
            mutable = {"status"} if key == "claim" else {"status", "decided_at"} if key == "follow_up" else {"status", "updated_at", "reason", "due_at", "claim_id", "dimension_id"} if key == "revisit_items" else set()
            _put(c, table, dict(owner_id=owner, **row), mutable=mutable)
    _project_events(c, revision, body, owner)


def _project_delayed(c, body, owner):
    state = body["state"]
    raw = _raw(c, owner, state["source_artifact_id"], state["source_content_version"], state["source_fact_event_id"])
    delegation = _owned(c, "learning_delegation", state["delegation_id"], owner)
    session = _row(c, "SELECT delegation_id FROM learning_session WHERE owner_id=? AND id=?", (owner, raw["session_id"]))
    if delegation["outcome_id"] != state["outcome_id"] or session is None or session["delegation_id"] != state["delegation_id"]:
        _fail("relationship")
    # Check before any mutation, so a caller can leave this group staged.
    for attempt in body["attempts"]:
        old = _row(c, "SELECT * FROM learning_delayed_attempt WHERE id=?", (attempt["id"],))
        if old and old["owner_id"] != owner:
            _fail("owner_mismatch")
        if old and attempt["submission"] is not None and old["submitted_at"] is None and (old["revision"] > 0 or old["answers_json"] is not None or old["user_report"] is not None):
            _fail("local_draft_active")
    _put(c, "learning_delayed_follow_up", dict(id=body["id"], owner_id=owner, **state),
        mutable={"status", "due_at", "timezone", "arranged_at", "started_at", "history_json"})
    for attempt in body["attempts"]:
        basic = {key: attempt[key] for key in ("id", "follow_up_id", "phase", "created_at")} | dict(owner_id=owner)
        if attempt["submission"] is None:
            old = _row(c, "SELECT * FROM learning_delayed_attempt WHERE id=?", (attempt["id"],))
            if old:
                if any(old[key] != value for key, value in basic.items()):
                    _fail("immutable_content")
            else:
                _put(c, "learning_delayed_attempt", basic)
            continue
        submission = attempt["submission"]
        old = _row(c, "SELECT * FROM learning_delayed_attempt WHERE id=?", (attempt["id"],))
        mutable = set(_wire_values(submission)) if old and old["submitted_at"] is None else {"check_status", "result_json", "checked_at"} if old and old["check_status"] != "succeeded" else set()
        _put(c, "learning_delayed_attempt", basic | submission, mutable=mutable)
    for view in body["views"]:
        _put(c, "learning_delayed_view", dict(owner_id=owner, **view), mutable={"displayed_at", "after_arranging"})


def project(c, revision, body, local_owner, read_blob):
    validate_payload(revision, body)
    if revision['schema_version'] == 5:
        _fail('fence_authority_required')
    if revision['kind'] in {'learning_completion', 'learning_delayed_follow_up'} and revision['schema_version'] == 3:
        _fail('replacement_proof_required')
    if revision['schema_version'] in {3, 4}:
        _fail('replacement_authority_required')
    if not c.in_transaction:
        _fail("transaction_required")
    if c.execute("SELECT 1 FROM local_identity WHERE id=?", (local_owner,)).fetchone() is None:
        _fail("local_owner_missing")
    _mapping(c, local_owner, body["owner_id"])
    try:
        for logical, identifier, _role in dependencies(revision["kind"], body):
            if revision['kind'] == 'learning_analysis_run' and logical == 'learning_artifact':
                continue  # Checked by the complete owner/version/fact identity below.
            _owned(c, logical, identifier, local_owner)
        kind = revision["kind"]
        if kind == "learning_evidence_stream":
            _project_stream(c, revision, body, local_owner)
        elif kind == "learning_delayed_follow_up":
            _project_delayed(c, body, local_owner)
        elif kind == "learning_analysis_run":
            state = body["state"]
            _raw_identity(c, local_owner, state["artifact_id"], state["content_version"], state["fact_event_id"])
            _put(c, kind, dict(id=body["id"], owner_id=local_owner, **state))
        else:
            state = body["state"]
            if _owned(c, "learning_delegation", state["delegation_id"], local_owner)["action_id"] != state["action_id"]:
                _fail("relationship")
            _put(c, kind, dict(id=body["id"], owner_id=local_owner, **state))
            for review in body["reviews"]:
                _put(c, "learning_completion_review", dict(owner_id=local_owner, **review), mutable={"user_response"})
    except SyncStorageError:
        raise
    except (sqlite3.Error, ValueError, TypeError, KeyError):
        _fail("projection_failed")
