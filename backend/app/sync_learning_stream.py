"""Typed base LearningCore history and immutable static-standard sync adapters.

The host owns authorization, parent revision validation, conflicts and the SQL
transaction. Source events remain intact in encrypted payloads. Projection
rebuilds their local owner/actor hash chain without issuing commands or models.
"""
from __future__ import annotations

import hashlib
import sqlite3
from contextlib import contextmanager
from uuid import uuid4

from .core.events import apply_event, event_digest, upsert_stream_head
from .learning_domain import CriterionRecipe, DomainError
from .standards import StandardPackageDefinition
from .sync_canonical import MAX_SAFE_INTEGER, encode, normalize_revision, parse, revision_id
from .sync_learning_event_codec import event_dependencies, validate_event
from .sync_storage import SyncStorageError
from . import sync_event_ext as event_ext


KIND = "learning_stream"
STANDARD_KIND = "standard_package"
PARTITION = "learning"
_STREAM_FIELDS = {"owner_id", "id", "aggregate_type", "aggregate_id", "through_version", "base", "events", "commands", "private_content"}
_COMMAND_FIELDS = {"id", "owner_id", "actor_id", "idempotency_key", "command_type", "request_hash", "result_json", "recorded_at"}
_PRIVATE_FIELDS = {"artifact_id", "content_version", "session_id", "fact_event_id", "content", "content_hash", "privacy", "created_at", "purged_at"}
_PACKAGE_FIELDS = {"id", "title", "source", "context_key"}
_OUTCOME_FIELDS = {"id", "object_description", "behavior", "context_key", "source", "created_at"}
_CRITERION_FIELDS = {"id", "package_id", "outcome_id", "version", "source", "context_key", "recipe", "review_status", "reviewed_by", "reviewed_at", "created_at"}
_SIMPLE_COMMANDS = {
    "CreateLearningAction": {"action.created"}, "CreateOutcome": {"outcome.created"},
    "CreateDelegation": {"delegation.created"}, "StartSession": {"session.started"},
    "EndSession": {"session.ended"}, "CompleteLearningAction": {"action.completed", "delegation.completed"},
    "SaveTextArtifact": {"artifact.created"}, "CorrectArtifact": {"artifact.corrected"},
    "SoftDeleteArtifact": {"artifact.soft_deleted"}, "RestoreArtifact": {"artifact.restored"},
    "WithdrawArtifact": {"artifact.withdrawn"},
}
_COMMAND_EVENTS = _SIMPLE_COMMANDS | {
    "ConfirmLearningSetup": {"action.created", "outcome.created", "delegation.created", "setup.confirmed", "plan.step_added"},
    "ChangeGoalStatus": {"session.ended", "goal.status_changed"}, "RemovePlanTask": {"action.removed"},
}
AGGREGATE_TYPES = frozenset({"action", "outcome", "setup", "goal", "plan_organization", "path", "commitment",
    "session_feedback", "commitment_run", "outcome_relation", "graph_run", "graph_candidate", "coach_config",
    "coach_signal", "coach_run", "coach_candidate"})


def _fail(code="invalid_payload"):
    raise SyncStorageError("sync_learning_stream_" + code)


def _fields(value, fields):
    if type(value) is not dict or set(value) != set(fields):
        _fail("fields")


def _id(value):
    if type(value) is not str or not value.strip():
        _fail()


def _integer(value, low=1):
    if type(value) is not int or not low <= value <= MAX_SAFE_INTEGER:
        _fail()


def _rows(c, sql, params=()):
    cursor = c.execute(sql, params)
    names = [field[0] for field in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def _row(c, sql, params=()):
    rows = _rows(c, sql, params)
    return rows[0] if rows else None


def _insert(c, table, values):
    c.execute(f"INSERT INTO {table} ({','.join(values)}) VALUES ({','.join('?' for _ in values)})", tuple(values.values()))


def _json(value):
    _id(value)
    return parse(value.encode("utf-8"))


def stream_id(aggregate_type, aggregate_id):
    _id(aggregate_id)
    if aggregate_type not in AGGREGATE_TYPES:
        _fail("unsupported")
    return encode([aggregate_type, aggregate_id]).decode("utf-8")


def _command(command):
    _fields(command, _COMMAND_FIELDS)
    for key in _COMMAND_FIELDS:
        _id(command[key])
    if command["command_type"] not in _COMMAND_EVENTS:
        _fail("unsupported_command")
    if len(command["request_hash"]) != 64 or any(char not in "0123456789abcdef" for char in command["request_hash"]):
        _fail("command_integrity")
    result = _json(command["result_json"])
    name = command["command_type"]
    fields = ({"id", "aggregate_id", "version", "event_id"} if name in _SIMPLE_COMMANDS else
              {"id", "setup_id", "goal_id", "plan_id", "action_id", "outcome_id", "delegation_id", "version", "event_id"}
              if name == "ConfirmLearningSetup" else
              {"id", "version", "status", "event_id", "interrupted_session_ids"} if name == "ChangeGoalStatus" else
              {"plan_id", "object_id", "revision"})
    _fields(result, fields)
    for key, value in result.items():
        if key in {"version", "revision"}:
            _integer(value, 0 if key == "revision" else 1)
        elif key == "interrupted_session_ids":
            if type(value) is not list:
                _fail("command_result")
            for identifier in value:
                _id(identifier)
            if len(set(value)) != len(value):
                _fail("command_result")
        else:
            _id(value)
    if name == "ChangeGoalStatus" and result["status"] not in {"completed", "paused", "archived", "active"}:
        _fail("command_result")


def _private_expected(events):
    expected = {}
    for event in events:
        if event["event_type"] in {"artifact.created", "artifact.corrected"}:
            payload = _json(event["payload_json"])
            expected[event["event_id"]] = (event, payload,
                payload["id"] if event["event_type"] == "artifact.created" else payload["artifact_id"])
    return expected


def _validate_stream(body):
    _fields(body, _STREAM_FIELDS)
    _id(body["owner_id"])
    if body["id"] != stream_id(body["aggregate_type"], body["aggregate_id"]):
        _fail("object_identity")
    _integer(body["through_version"])
    if type(body["events"]) is not list or not body["events"]:
        _fail("empty_events")
    base = body["base"]
    if base is not None:
        _fields(base, {"event_id", "event_hash"})
        _id(base["event_id"])
        _id(base["event_hash"])
    previous, version = (None if base is None else base["event_hash"]), None
    source_owner, event_ids = None, set()
    running = {}
    if type(body["commands"]) is not list:
        _fail("command_relationship")
    commands = {}
    for command in body["commands"]:
        _command(command)
        if command["id"] in commands:
            _fail("command_relationship")
        commands[command["id"]] = command
    used_commands = set()
    for event in body["events"]:
        validate_event(event)
        if (event["aggregate_type"], event["aggregate_id"]) != (body["aggregate_type"], body["aggregate_id"]):
            _fail("event_relationship")
        if event["event_id"] in event_ids:
            _fail("event_relationship")
        event_ids.add(event["event_id"])
        if version is None:
            version = event["aggregate_version"] - 1
            if (base is None) != (version == 0):
                _fail("base_relationship")
        if event["previous_hash"] != previous or event["aggregate_version"] != version + 1:
            _fail("source_chain")
        previous, version = event["event_hash"], event["aggregate_version"]
        source_owner = event["owner_id"] if source_owner is None else source_owner
        if event["owner_id"] != source_owner:
            _fail("source_owner")
        command = commands.get(event["command_id"])
        if (command is None or command["owner_id"] != source_owner or command["actor_id"] != event["actor_id"]
                or command["idempotency_key"] != event["idempotency_key"]
                or event["event_type"] not in _COMMAND_EVENTS[command["command_type"]]):
            _fail("command_relationship")
        used_commands.add(command["id"])
        payload = _json(event["payload_json"])
        result = _json(command["result_json"])
        if command["recorded_at"] != event["recorded_at"]:
            _fail("command_relationship")
        if command["command_type"] in _SIMPLE_COMMANDS and (
                result["id"] != payload.get("artifact_id", payload.get("id"))
                or result["aggregate_id"] != event["aggregate_id"]
                or result["event_id"] != event["event_id"] or result["version"] != event["aggregate_version"]):
            _fail("command_relationship")
        if command["command_type"] == "RemovePlanTask" and (
                result["object_id"] != payload["action_id"] or result["plan_id"] != payload["plan_id"]):
            _fail("command_relationship")
        if command["command_type"] == "ChangeGoalStatus":
            if event["event_type"] == "goal.status_changed" and (
                    result["id"] != payload["id"] or result["status"] != payload["status"]
                    or result["event_id"] != event["event_id"] or result["version"] != event["aggregate_version"] + 1):
                _fail("command_relationship")
            if event["event_type"] == "session.ended" and (
                    payload["session_id"] not in result["interrupted_session_ids"] or payload["disposition"] != "interrupted"):
                _fail("command_relationship")
        if event["event_type"] == "session.started":
            running[payload["id"]] = payload["delegation_id"]
        elif event["event_type"] == "session.ended":
            running.pop(payload["session_id"], None)
        elif event["event_type"] in {"action.completed", "delegation.completed"}:
            running = {sid: did for sid, did in running.items() if did != payload["delegation_id"]}
    if running:
        _fail("active_session")
    if version != body["through_version"] or used_commands != commands.keys():
        _fail("event_relationship")
    expected = _private_expected(body["events"])
    if type(body["private_content"]) is not list:
        _fail("private_relationship")
    seen = set()
    for private in body["private_content"]:
        _fields(private, _PRIVATE_FIELDS)
        for key in ("artifact_id", "session_id", "fact_event_id", "content", "content_hash", "created_at"):
            _id(private[key])
        _integer(private["content_version"])
        identifier = private["fact_event_id"]
        if identifier not in expected or identifier in seen:
            _fail("private_relationship")
        seen.add(identifier)
        event, payload, artifact = expected[identifier]
        if (private["artifact_id"] != artifact or private["content_version"] != payload.get("content_version", 1)
                or private["content_hash"] != payload["content_hash"] or private["created_at"] != event["occurred_at"]
                or private["privacy"] != "private" or private["purged_at"] is not None
                or hashlib.sha256(private["content"].encode("utf-8")).hexdigest() != private["content_hash"]
                or event["event_type"] == "artifact.created" and private["session_id"] != payload["session_id"]):
            _fail("private_relationship")
    if seen != expected.keys():
        _fail("private_relationship")


def _validate_standard(body):
    _fields(body, {"owner_id", "id", "package", "criteria", "outcomes"})
    _id(body["owner_id"])
    _fields(body["package"], _PACKAGE_FIELDS)
    package = body["package"]
    if body["id"] != package["id"]:
        _fail("object_identity")
    if type(body["criteria"]) is not list or not body["criteria"] or type(body["outcomes"]) is not list:
        _fail("standard_relationship")
    outcomes = {}
    for outcome in body["outcomes"]:
        _fields(outcome, _OUTCOME_FIELDS)
        for value in outcome.values():
            _id(value)
        if outcome["id"] in outcomes:
            _fail("standard_relationship")
        outcomes[outcome["id"]] = outcome
    seen, used = set(), set()
    for criterion in body["criteria"]:
        _fields(criterion, _CRITERION_FIELDS)
        _integer(criterion["version"])
        if criterion["id"] in seen or criterion["package_id"] != package["id"] or criterion["outcome_id"] not in outcomes:
            _fail("standard_relationship")
        seen.add(criterion["id"])
        used.add(criterion["outcome_id"])
        outcome = outcomes[criterion["outcome_id"]]
        if (criterion["source"] != package["source"] or criterion["context_key"] != package["context_key"]
                or outcome["context_key"] != package["context_key"]):
            _fail("standard_relationship")
        _id(criterion["created_at"])
        CriterionRecipe.model_validate(criterion["recipe"], strict=True)
        StandardPackageDefinition.model_validate(dict(package_id=package["id"], title=package["title"],
            version=criterion["version"], context_key=package["context_key"], source=package["source"],
            review_status=criterion["review_status"], reviewed_by=criterion["reviewed_by"], reviewed_at=criterion["reviewed_at"],
            outcome_id=outcome["id"], criterion_id=criterion["id"],
            outcome={key: value for key, value in outcome.items() if key not in {"id", "created_at"}}, recipe=criterion["recipe"]), strict=True)
    if used != outcomes.keys():
        _fail("standard_relationship")


def validate_payload(revision, body):
    try:
        revision = normalize_revision(revision)
        if revision['kind'] == KIND and revision['schema_version'] == 6:
            from .sync_learning_resolution import validate_payload as validate_resolution
            validate_resolution(revision, body)
            return
        if revision["kind"] not in {KIND, STANDARD_KIND} or revision["operation"] != "put":
            _fail("unsupported")
        if revision["kind"] == KIND and revision["schema_version"] == 5:
            from .sync_baseline_history import validate_payload as validate_baseline
            validate_baseline(revision, body)
            return
        if revision["kind"] == KIND and revision["schema_version"] == 3:
            from .sync_history_redaction import validate_body
            validate_body(body)
        elif revision["kind"] == KIND and revision["schema_version"] == 2:
            _validate_stream_v2(body)
        elif revision["schema_version"] == 1:
            (_validate_stream if revision["kind"] == KIND else _validate_standard)(body)
        else:
            _fail("unsupported")
        if body["id"] != revision["object_id"]:
            _fail("object_identity")
        if revision["kind"] == KIND and revision['schema_version'] != 3 and ((body["base"] is None and revision["parents"]) or
                                         (body["base"] is not None and len(revision["parents"]) != 1)):
            _fail("parent_relationship")
        raw = encode(body)
        descriptor = revision["payload"]
        if descriptor != dict(sha256=hashlib.sha256(raw).hexdigest(), byte_length=len(raw), codec="json"):
            _fail("payload_digest")
    except SyncStorageError:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        raise SyncStorageError("sync_learning_stream_invalid_payload") from None


def required_blobs(revision, body):
    validate_payload(revision, body)
    return []


def logical_dependencies(body):
    if body.get('history_schema') == 6:
        return []
    if body.get("history_schema") == 5:
        from .sync_baseline_history import logical_dependencies as baseline_dependencies
        return baseline_dependencies(body)
    if body.get("history_schema") in {2, 3}:
        return _dependencies_v2(body)
    references = set()
    if "events" in body:
        for event in body["events"]:
            references.update((ref["kind"], ref["object_id"], ref["role"]) for ref in event_dependencies(event))
    return [dict(kind=kind, object_id=object_id, role=role) for kind, object_id, role in sorted(references)]


def represented_objects(body):
    if body.get('history_schema') == 6:
        return {(KIND, body['id']), ('learning_' + body['aggregate_type'], body['aggregate_id'])}
    if body.get("history_schema") == 5:
        from .sync_baseline_history import represented_objects as baseline_objects
        return baseline_objects(body)
    if body.get("history_schema") in {2, 3}:
        return _represented_v2(body)
    if "package" in body:
        return {(STANDARD_KIND, body["id"]), ("learning_standard_package", body["id"])} | {
            ("learning_criterion_version", row["id"]) for row in body["criteria"]} | {
            ("learning_outcome", row["id"]) for row in body["outcomes"]}
    result = {(KIND, body["id"]), ("learning_" + body["aggregate_type"], body["aggregate_id"])}
    for event in body["events"]:
        payload = _json(event["payload_json"])
        kind = {"action.created": "learning_action", "outcome.created": "learning_outcome",
                "delegation.created": "learning_delegation", "session.started": "learning_session",
                "artifact.created": "learning_artifact"}.get(event["event_type"])
        if kind:
            result.add((kind, payload["id"]))
        if event["event_type"] in {"setup.confirmed", "plan.step_added"}:
            result.add(("learning_setup", payload["id"]))
            if event["event_type"] == "setup.confirmed":
                result.update({("learning_goal", payload["goal"]["id"]), ("learning_plan", payload["plan"]["id"])})
    return result


def _owned(c, table, identifier, owner, key="id"):
    row = _row(c, f"SELECT * FROM {table} WHERE {key}=?", (identifier,))
    if row is None:
        _fail("dependency_unavailable")
    if row["owner_id"] != owner:
        _fail("owner_mismatch")
    return row


def _resolve(c, owner, kind, identifier):
    if kind == "learning_module":
        row = _owned(c, kind, identifier, owner)
        return KIND, stream_id("plan_organization", row["plan_id"])
    if kind in {"learning_path_draft", "learning_path_version"}:
        row = _owned(c, kind, identifier, owner)
        return KIND, stream_id("path", row["plan_id"])
    if kind in {"learning_commitment_draft", "learning_commitment_version", "learning_commitment_item"}:
        row = _owned(c, kind, identifier, owner)
        return KIND, stream_id("commitment", row["plan_id"])
    direct = {"learning_session_feedback": "session_feedback", "learning_commitment_run": "commitment_run",
        "learning_outcome_relation": "outcome_relation", "learning_graph_run": "graph_run", "learning_graph_candidate": "graph_candidate",
        "learning_coach_signal": "coach_signal", "learning_coach_run": "coach_run", "learning_coach_candidate": "coach_candidate"}
    if kind in direct:
        row = _owned(c, kind, identifier, owner)
        # Candidates are created by the finishing run, before their own review
        # stream exists. Point to that immutable creation stream until reviewed.
        aggregate = direct[kind]
        if kind in {"learning_graph_candidate", "learning_coach_candidate"}:
            aggregate = "graph_run" if kind == "learning_graph_candidate" else "coach_run"
            identifier = row["run_id"]
        return KIND, stream_id(aggregate, identifier)
    if kind == "learning_event":
        row = _owned(c, kind, identifier, owner, "event_id")
        return KIND, stream_id(row["aggregate_type"], row["aggregate_id"])
    if kind == "learning_action":
        _owned(c, "learning_action", identifier, owner)
        return KIND, stream_id("action", identifier)
    if kind in {"learning_delegation", "learning_session", "learning_artifact"}:
        if kind == "learning_delegation":
            action = _owned(c, kind, identifier, owner)["action_id"]
        elif kind == "learning_session":
            session = _owned(c, kind, identifier, owner)
            action = _owned(c, "learning_delegation", session["delegation_id"], owner)["action_id"]
        else:
            row = _row(c, '''SELECT raw.* FROM learning_artifact current JOIN learning_raw_artifact raw
                ON raw.owner_id=current.owner_id AND raw.artifact_id=current.id
                AND raw.content_version=current.content_version AND raw.fact_event_id=current.fact_event_id
                WHERE current.id=?''', (identifier,))
            if row is None or row["owner_id"] != owner:
                _fail("dependency_unavailable" if row is None else "owner_mismatch")
            return _resolve(c, owner, "learning_session", row["session_id"])
        return KIND, stream_id("action", action)
    if kind == "learning_criterion_version":
        return STANDARD_KIND, _owned(c, kind, identifier, owner)["package_id"]
    if kind == "learning_outcome":
        _owned(c, kind, identifier, owner)
        packages = _rows(c, "SELECT DISTINCT package_id FROM learning_criterion_version WHERE owner_id=? AND outcome_id=?", (owner, identifier))
        if packages:
            if len(packages) != 1:
                _fail("ambiguous_standard")
            return STANDARD_KIND, packages[0]["package_id"]
        return KIND, stream_id("outcome", identifier)
    if kind in {"learning_goal", "learning_plan", "learning_setup"}:
        _owned(c, kind, identifier, owner)
        if kind == "learning_setup":
            return KIND, stream_id("setup", identifier)
        if kind == "learning_plan" and c.execute("SELECT 1 FROM learning_event WHERE owner_id=? AND aggregate_type='plan_organization' AND aggregate_id=? AND event_type='organization.initialized' AND json_type(payload_json,'$.new_plan')='object'", (owner, identifier)).fetchone():
            return KIND, stream_id("plan_organization", identifier)
        if kind == "learning_goal" and c.execute("SELECT 1 FROM learning_event WHERE owner_id=? AND aggregate_type='goal' AND aggregate_id=?", (owner, identifier)).fetchone():
            return KIND, stream_id("goal", identifier)
        path = "$.goal.id" if kind == "learning_goal" else "$.plan.id"
        event = _row(c, "SELECT aggregate_id FROM learning_event WHERE owner_id=? AND event_type='setup.confirmed' AND json_extract(payload_json,?)=? ORDER BY position LIMIT 1", (owner, path, identifier))
        if event is None:
            _fail("dependency_unavailable")
        return KIND, stream_id("setup", event["aggregate_id"])
    if kind in {"learning_completion", "learning_verification_submission", "learning_delayed_attempt", "learning_evidence_claim",
                "learning_delayed_follow_up", "learning_revisit_item", "learning_agent_permission_request", "learning_discussion_turn"}:
        _owned(c, kind, identifier, owner)
        return kind, identifier  # Its verification adapter must already exist.
    _fail("unsupported_dependency")


def _parent(runtime, c, identifier):
    store = runtime.stores[PARTITION]
    heads = store.heads(KIND, identifier)
    if len(heads) > 1:
        _fail("conflict_resolution_required")
    if not heads:
        return None, None
    row = c.execute("SELECT revision_cipher FROM sync_revision WHERE revision_id=?", (next(iter(heads)),)).fetchone()
    if row is None:
        _fail("history_unavailable")
    revision = parse(store.cipher.open(row[0]))
    row = c.execute("SELECT content_cipher FROM sync_payload WHERE sha256=?", (revision["payload"]["sha256"],)).fetchone()
    if row is None:
        _fail("history_unavailable")
    body = parse(store.cipher.open(row[0]))
    validate_payload(revision, body)
    if revision['schema_version']==6:
        from .sync_learning_resolution import validate_selection
        from .sync_history_store import archive_lookup
        chosen=validate_selection(revision,body,lambda rid:archive_lookup(runtime,rid))
        body=chosen['path'][-1][1]
    return revision, body


def capture_stream(runtime, c, group, identifier):
    identity = _json(identifier)
    if type(identity) is not list or len(identity) != 3:
        _fail("capture_identity")
    owner, aggregate_type, aggregate_id = identity
    _id(owner)
    if owner not in runtime.owner_mapping:
        _fail("owner_unmapped")
    object_id = stream_id(aggregate_type, aggregate_id)
    parent, prior = _parent(runtime, c, object_id)
    through = 0 if prior is None else prior["through_version"]
    all_events = _rows(c, """SELECT e.* FROM learning_event e JOIN learning_event_selection s ON s.owner_id=e.owner_id AND s.event_id=e.event_id
        WHERE e.owner_id=? AND e.aggregate_type=? AND e.aggregate_id=? ORDER BY e.aggregate_version""", tuple(identity))
    if getattr(getattr(runtime,'local',None),'baseline',False):
        all_events=all_events[:through+1]
    if not all_events:
        _fail("history_unavailable")
    if (getattr(runtime, 'learning_history_version', 1) == 2
            or aggregate_type not in {"action", "outcome", "setup", "goal"}
            or any(event["event_type"] in event_ext.SUPPORTED_TYPES for event in all_events)
            or any(_owned(c, "learning_command", event["command_id"], owner)["command_type"] not in _COMMAND_EVENTS for event in all_events)
            or any(c.execute("SELECT 1 FROM sync_event_origin WHERE event_id=?", (event["event_id"],)).fetchone() for event in all_events)):
        return _capture_stream_v2(runtime, c, group, owner, aggregate_type, aggregate_id, parent, prior, all_events)
    previous, expected = None, 1
    for event in all_events:
        event.pop("position")
        validate_event(event)
        if event["previous_hash"] != previous or event["aggregate_version"] != expected:
            _fail("source_chain")
        previous, expected = event["event_hash"], expected + 1
    if through > len(all_events):
        _fail("history_unavailable")
    if prior is not None and prior["events"][-1]["event_id"] != all_events[through - 1]["event_id"]:
        _fail("parent_relationship")
    events = all_events[through:]
    if not events:
        return None
    if aggregate_type == "action" and c.execute("SELECT 1 FROM learning_session s JOIN learning_delegation d ON d.owner_id=s.owner_id AND d.id=s.delegation_id WHERE d.owner_id=? AND d.action_id=? AND s.status='running'", (owner, aggregate_id)).fetchone():
        return None
    commands = [_owned(c, "learning_command", command, owner) for command in sorted({event["command_id"] for event in events})]
    private_content = []
    for event_id, (event, payload, artifact_id) in _private_expected(events).items():
        private = _row(c, "SELECT * FROM learning_raw_artifact WHERE owner_id=? AND artifact_id=? AND content_version=? AND fact_event_id=?", (owner, artifact_id, payload.get("content_version", 1), event_id))
        if private is None:
            _fail("private_unavailable")
        private.pop("owner_id")
        private_content.append(private)
    body = dict(id=object_id, aggregate_type=aggregate_type, aggregate_id=aggregate_id,
                through_version=events[-1]["aggregate_version"], base=None if through == 0 else
                {key: all_events[through - 1][key] for key in ("event_id", "event_hash")},
                events=events, commands=commands, private_content=private_content)
    try:
        _validate_stream(body | dict(owner_id=runtime.owner_mapping[owner]))
    except (ValueError, TypeError, KeyError, AttributeError):
        raise SyncStorageError("sync_learning_stream_invalid_payload") from None
    references, roots = {}, {(root["kind"], root["object_id"]) for root in (parent or {}).get("lineage", [])}
    represented = represented_objects(body)
    if aggregate_type == "goal" and through == 0:
        anchor = _row(c, "SELECT aggregate_id FROM learning_event WHERE owner_id=? AND event_type='setup.confirmed' AND json_extract(payload_json,'$.goal.id')=? ORDER BY position LIMIT 1", (owner, aggregate_id))
        if anchor is None:
            _fail("dependency_unavailable")
        target_id = stream_id("setup", anchor["aggregate_id"])
        reference, _ = runtime._reference(PARTITION, KIND, target_id, "organization", owner)
        references[(KIND, target_id, "organization")] = reference
    for dependency in logical_dependencies(body):
        if (dependency["kind"], dependency["object_id"]) in represented:
            continue
        kind, target_id = _resolve(c, owner, dependency["kind"], dependency["object_id"])
        if (kind, target_id) == (KIND, object_id):
            continue
        reference, inherited = runtime._reference(PARTITION, kind, target_id, dependency["role"], owner)
        references[(kind, target_id, dependency["role"])] = reference
        if dependency["role"] == "content":
            roots.add((kind, target_id))
            roots.update((root["kind"], root["object_id"]) for root in inherited)
    roots.update(("learning_artifact", private["artifact_id"]) for private in private_content)
    return runtime._record(PARTITION, c, group, owner, KIND, object_id, body,
        refs=list(references.values()), lineage=[dict(kind=kind, object_id=identifier) for kind, identifier in sorted(roots)],
        at=events[-1]["occurred_at"])


def capture_standard(runtime, c, group, package_id):
    package = _row(c, "SELECT * FROM learning_standard_package WHERE id=?", (package_id,))
    if package is None:
        _fail("standard_unavailable")
    owner = package.pop("owner_id")
    if owner not in runtime.owner_mapping:
        _fail("owner_unmapped")
    criteria = _rows(c, "SELECT * FROM learning_criterion_version WHERE owner_id=? AND package_id=? ORDER BY id", (owner, package_id))
    outcomes = []
    for outcome_id in sorted({criterion["outcome_id"] for criterion in criteria}):
        outcome = _owned(c, "learning_outcome", outcome_id, owner)
        outcome.pop("owner_id")
        outcomes.append(outcome)
    for criterion in criteria:
        criterion.pop("owner_id")
        criterion["recipe"] = _json(criterion.pop("recipe_json"))
    body = dict(id=package_id, package=package, criteria=criteria, outcomes=outcomes)
    try:
        _validate_standard(body | dict(owner_id=runtime.owner_mapping[owner]))
    except (ValueError, TypeError, KeyError, AttributeError):
        raise SyncStorageError("sync_learning_stream_invalid_standard") from None
    store = runtime.stores[PARTITION]
    for head in store.heads(STANDARD_KIND, package_id):
        row = c.execute("SELECT revision_cipher FROM sync_revision WHERE revision_id=?", (head,)).fetchone()
        previous = parse(store.cipher.open(row[0]))
        row = c.execute("SELECT content_cipher FROM sync_payload WHERE sha256=?", (previous["payload"]["sha256"],)).fetchone()
        prior = parse(store.cipher.open(row[0]))
        validate_payload(previous, prior)
        if prior != body | dict(owner_id=runtime.owner_mapping[owner]):
            _fail("immutable_standard")
    return runtime._record(PARTITION, c, group, owner, STANDARD_KIND, package_id, body,
                           at=min((criterion["created_at"] for criterion in criteria), default=None))


@contextmanager
def historical_sessions(c):
    """Suspend only the local open-session uniqueness check within a savepoint.

    A failed historical batch rolls back before the original index is restored.
    Successful batches must leave its original invariant true. Nested replay
    contexts reuse the outer suspension and never alter stored session history.
    """
    if not c.in_transaction:
        _fail("transaction_required")
    name = "sync_history_" + uuid4().hex
    c.execute("SAVEPOINT " + name)
    index = c.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='learning_one_running_session'").fetchone()
    try:
        if index:
            c.execute("DROP INDEX learning_one_running_session")
        yield
        if index:
            c.execute(index[0])
        c.execute("RELEASE " + name)
    except BaseException:
        c.execute("ROLLBACK TO " + name)
        c.execute("RELEASE " + name)
        raise


def _mapped_command(c, source, owner, device):
    expected = source | dict(owner_id=owner, actor_id="sync:" + device + ":" + source["actor_id"])
    existing = _row(c, "SELECT * FROM learning_command WHERE id=?", (source["id"],))
    if existing is None:
        _insert(c, "learning_command", expected)
        return expected
    if existing["owner_id"] != owner:
        _fail("owner_mismatch")
    if any(existing[key] != expected[key] for key in expected if key != "actor_id"):
        _fail("command_collision")
    actor = existing["actor_id"]
    if actor != expected["actor_id"] and actor != source["actor_id"] and not (actor.startswith("sync:") and actor.endswith(":" + source["actor_id"])):
        _fail("command_collision")
    return existing


def _scope(c, event, owner):
    """Check SQL identities that apply_event assumes its command already checked.

    These are historical relationships, not present-day execution permissions:
    a remote fact must never target another local action's active session/body.
    """
    kind, payload, action = event["event_type"], _json(event["payload_json"]), event["aggregate_id"]
    if event["aggregate_type"] != "action" or kind == "action.created":
        return
    _owned(c, "learning_action", action, owner)

    def delegation(identifier):
        row = _owned(c, "learning_delegation", identifier, owner)
        if row["action_id"] != action:
            _fail("event_scope")
        return row

    def session(identifier):
        row = _owned(c, "learning_session", identifier, owner)
        delegation(row["delegation_id"])
        return row

    if kind == "delegation.created":
        _owned(c, "learning_outcome", payload["outcome_id"], owner)
        if payload["criterion_id"] is not None:
            criterion = _owned(c, "learning_criterion_version", payload["criterion_id"], owner)
            package = _owned(c, "learning_standard_package", criterion["package_id"], owner)
            root = _owned(c, "learning_action", action, owner)
            if (criterion["outcome_id"] != payload["outcome_id"] or criterion["context_key"] != root["context_key"]
                    or package["context_key"] != root["context_key"] or criterion["review_status"] != "approved"):
                _fail("event_scope")
    elif kind == "session.started":
        delegation(payload["delegation_id"])
        if c.execute("SELECT 1 FROM learning_contract_version WHERE owner_id=? AND delegation_id=? AND version=?",
                     (owner, payload["delegation_id"], payload["contract_version"])).fetchone() is None:
            _fail("event_scope")
    elif kind in {"session.ended", "artifact.created"}:
        session(payload["session_id"])
    elif kind.startswith("artifact."):
        current = _owned(c, "learning_artifact", payload["artifact_id"], owner)
        raw = _row(c, "SELECT session_id FROM learning_raw_artifact WHERE owner_id=? AND artifact_id=? AND content_version=? AND fact_event_id=?",
            (owner, payload["artifact_id"], current['content_version'], current['fact_event_id']))
        if raw is None:
            _fail("dependency_unavailable")
        session(raw["session_id"])
        if kind == 'artifact.corrected':
            next_row = _row(c, 'SELECT session_id FROM learning_raw_artifact WHERE owner_id=? AND fact_event_id=?', (owner,event['event_id']))
            if next_row is not None and next_row['session_id'] != raw['session_id']:
                _fail('event_scope')
    elif kind in {"action.completed", "delegation.completed"}:
        delegation(payload["delegation_id"])
    elif kind == "action.removed":
        _owned(c, "learning_plan", payload["plan_id"], owner)


def _project_stream(c, revision, body, owner):
    events = body["events"]
    present = [_row(c, "SELECT * FROM learning_event WHERE event_id=?", (event["event_id"],)) for event in events]
    if any(present) and not all(present):
        _fail("partial_history")
    if all(present):
        for source, local in zip(events, present):
            if local["owner_id"] != owner:
                _fail("owner_mismatch")
            local.pop("position")
            origin = _row(c, "SELECT * FROM sync_event_origin WHERE event_id=?", (source["event_id"],))
            if (origin is None or origin["source_event_hash"] != source["event_hash"]
                    or origin["local_event_hash"] != local["event_hash"] or event_digest(local) != local["event_hash"]
                    or any(source[key] != local[key] for key in source if key not in {"owner_id", "actor_id", "previous_hash", "event_hash"})):
                _fail("event_collision")
        for command in body["commands"]:
            _mapped_command(c, command, owner, revision["origin_device_id"])
        for private in body["private_content"]:
            existing = _row(c, "SELECT * FROM learning_raw_artifact WHERE artifact_id=? AND content_version=?", (private["artifact_id"], private["content_version"]))
            if existing != private | dict(owner_id=owner):
                _fail("private_collision")
        return
    last = _row(c, """SELECT e.* FROM learning_event e JOIN learning_event_selection s ON s.owner_id=e.owner_id AND s.event_id=e.event_id
        WHERE e.owner_id=? AND e.aggregate_type=? AND e.aggregate_id=? ORDER BY e.aggregate_version DESC LIMIT 1""", (owner, body["aggregate_type"], body["aggregate_id"]))
    base = body["base"]
    if ((base is None) != (last is None) or last is not None and
            (last["event_id"] != base["event_id"] or last["aggregate_version"] != events[0]["aggregate_version"] - 1)):
        _fail("local_history_conflict")
    previous = None if last is None else last["event_hash"]
    private = {row["fact_event_id"]: row for row in body["private_content"]}
    with historical_sessions(c):
        commands = {row["id"]: _mapped_command(c, row, owner, revision["origin_device_id"]) for row in body["commands"]}
        for source in events:
            _scope(c, source, owner)
            local = source | dict(owner_id=owner, actor_id=commands[source["command_id"]]["actor_id"], previous_hash=previous)
            local["event_hash"] = event_digest(local)
            _insert(c, "learning_event", local)
            actual = local
            if source["event_id"] in private:
                actual = local | dict(_private_content=private[source["event_id"]]["content"])
            apply_event(c, actual)
            upsert_stream_head(c, local)
            c.execute("INSERT INTO sync_event_origin VALUES (?,?,?,?)", (source["event_id"], revision_id(revision), source["event_hash"], local["event_hash"]))
            if source["event_id"] in private:
                row = private[source["event_id"]]
                stored = _row(c, "SELECT * FROM learning_raw_artifact WHERE artifact_id=? AND content_version=?", (row["artifact_id"], row["content_version"]))
                if stored != row | dict(owner_id=owner):
                    _fail("private_relationship")
            previous = local["event_hash"]


def _project_standard(c, body, owner):
    for table, rows in (("learning_outcome", body["outcomes"]), ("learning_standard_package", [body["package"]]),
                        ("learning_criterion_version", body["criteria"])):
        for row in rows:
            values = row | dict(owner_id=owner)
            if table == "learning_criterion_version":
                values["recipe_json"] = encode(values.pop("recipe")).decode("utf-8")
            existing = _row(c, "SELECT * FROM " + table + " WHERE id=?", (row["id"],))
            if existing is not None:
                if existing["owner_id"] != owner:
                    _fail("owner_mismatch")
                if table == "learning_criterion_version":
                    existing = existing | dict(recipe_json=encode(_json(existing["recipe_json"])).decode("utf-8"))
                if existing != values:
                    _fail("immutable_standard")
            else:
                _insert(c, table, values)


def project(c, revision, body, local_owner, read_blob, *, purge_fences=()):
    validate_payload(revision, body)
    if revision['schema_version'] == 3:
        _fail('replacement_authority_required')
    _id(local_owner)
    if not c.in_transaction:
        _fail("transaction_required")
    if c.execute("SELECT 1 FROM local_identity WHERE id=?", (local_owner,)).fetchone() is None:
        _fail("local_owner_missing")
    mapped = c.execute("SELECT workspace_owner FROM sync_owner_map WHERE local_owner=?", (local_owner,)).fetchone()
    if mapped is not None and mapped[0] != body["owner_id"]:
        _fail("owner_mismatch")
    try:
        if revision["kind"] == KIND:
            if revision['schema_version']==5:
                from .sync_baseline_history import project as project_baseline
                project_baseline(c, revision, body, local_owner, read_blob, purge_fences=purge_fences)
            elif revision['schema_version']==2:
                _project_stream_v2(c,revision,body,local_owner,purge_fences=purge_fences)
            else:_project_stream(c,revision,body,local_owner)
        else:
            _project_standard(c, body, local_owner)
    except SyncStorageError:
        raise
    except (sqlite3.Error, DomainError, ValueError, TypeError, KeyError):
        raise SyncStorageError("sync_learning_stream_projection_failed") from None


# Version 2 separates source hash provenance from validated portable history.
# Source SQL bytes stay local; a filtered payload is never labelled that source
# event, and a receiver's reconstructed chain is never used as source identity.
_V2_FIELDS = _STREAM_FIELDS | {"history_schema"}
_ENVELOPE_FIELDS = {"event", "source_event_hash", "source_device_id", "previous_event_id", "portable_event_digest"}
_EVENT_AGGREGATES = {
    "organization.": "plan_organization", "path.": "path", "commitment.": "commitment",
    "feedback.": "session_feedback", "graph.relation_": "outcome_relation", "graph.run_": "graph_run",
    "graph.candidate_": "graph_candidate", "coach.settings_": "coach_config", "coach.signal_": "coach_signal",
    "coach.run_": "coach_run", "coach.candidate_": "coach_candidate",
}
_V2_COMMAND_EVENTS = _COMMAND_EVENTS | {
    "RecordVerificationArtifact": {"verification.artifact_recorded"}, "PurgeArtifact": {"artifact.purged"},
    "CreatePlan": {"organization.initialized"},
    "CreateModule": {"organization.initialized", "organization.module_created"},
    "ReviseModule": {"organization.initialized", "organization.module_revised"},
    "PlaceTask": {"organization.initialized", "organization.task_placed"},
    "OrderChildren": {"organization.initialized", "organization.children_ordered"},
    "CreatePlanTask": {"organization.initialized", "outcome.created", "action.created", "delegation.created", "organization.task_added"},
    "RemovePlanTask": {"organization.initialized", "action.removed", "organization.task_removed"},
    "PurgePlanContent": {"organization.initialized", "organization.content_purged"},
    "PurgeModuleContent": {"organization.initialized", "organization.content_purged"},
    "ConfirmLearningSetup": _COMMAND_EVENTS["ConfirmLearningSetup"] | {"organization.task_added"},
    "SavePathDraft": {"path.draft_saved"},
    "ConfirmPathDecision": {"path.decision_confirmed", "commitment.route_changed"},
    "SetPathPosition": {"path.position_selected"}, "StartPathTask": {"path.position_selected"},
    "CreatePathTask": {"path.decision_confirmed", "commitment.route_changed"},
    "RemovePathTask": {"path.decision_confirmed", "commitment.route_changed"},
    "TransferPathToPlan": {"path.transfer_departed", "commitment.route_changed"},
    "PurgePathContent": {"path.content_purged"},
    "SaveCommitmentDraft": {"commitment.draft_saved"}, "ConfirmCommitments": {"commitment.confirmed"},
    "StartCommitmentItem": {"session.ended", "path.position_selected", "commitment.item_started"},
    "ChangeCommitmentItem": {"session.ended", "commitment.item_changed"},
    "SaveAvailability": {"commitment.availability_saved"}, "StartCommitmentRun": {"commitment.run_started"},
    "FinishCommitmentRun": {"commitment.run_finished", "commitment.draft_saved"},
    "CancelCommitmentRun": {"commitment.run_canceled"}, "PurgeCommitmentRun": {"commitment.run_purged"},
    "PurgeCommitmentDraft": {"commitment.content_purged"},
    "RecordSessionFeedback": {"feedback.recorded"}, "PurgeSessionFeedback": {"feedback.purged"},
    "CreateRelation": {"graph.relation_created"}, "ReviseRelation": {"graph.relation_revised"},
    "RevokeRelation": {"graph.relation_revoked"}, "PurgeRelation": {"graph.relation_purged"},
    "StartGraphRun": {"graph.run_started"}, "FinishGraphRun": {"graph.run_finished"},
    "CancelGraphRun": {"graph.run_canceled"}, "PurgeGraphRun": {"graph.run_purged"},
    "ReviewGraphCandidate": {"graph.relation_created", "graph.candidate_reviewed"},
    "SaveCoachSettings": {"coach.settings_saved", "coach.run_canceled"},
    "RecordCoachSignal": {"coach.signal_recorded"}, "CorrectCoachSignal": {"coach.signal_corrected"},
    "ClaimCoachRun": {"coach.run_claimed"}, "SendCoachRun": {"coach.run_sent"},
    "FinishCoachRun": {"coach.run_finished"}, "CancelCoachRun": {"coach.run_canceled"},
    "PurgeCoachRun": {"coach.run_purged"}, "DecideCoachCandidate": {"coach.candidate_decided"},
}
_RESULT_VARIANTS = {
    **{name: ("plan_id object_id revision",) for name in ("CreatePlan", "CreateModule", "ReviseModule", "PlaceTask", "OrderChildren", "RemovePlanTask", "PurgePlanContent", "PurgeModuleContent")},
    "CreatePlanTask": ("plan_id action_id outcome_id delegation_id revision",),
    "SavePathDraft": ("plan_id draft_id revision",), "ConfirmPathDecision": ("plan_id version_id decision_id revision",),
    "SetPathPosition": ("plan_id revision",), "StartPathTask": ("plan_id revision session_id", "plan_id revision session_id path_anchor"),
    "CreatePathTask": ("plan_id action_id outcome_id delegation_id revision draft_id node_id", "plan_id action_id outcome_id delegation_id revision version_id node_id"),
    "RemovePathTask": ("plan_id action_id revision",), "TransferPathToPlan": ("plan_id source_plan_id revision",),
    "PurgePathContent": ("plan_id version_id revision",), "SaveCommitmentDraft": ("plan_id draft_id revision",),
    "ConfirmCommitments": ("plan_id version_id revision",),
    "StartCommitmentItem": ("plan_id session_id revision", "plan_id session_id revision path_anchor"),
    "ChangeCommitmentItem": ("plan_id revision",), "SaveAvailability": ("plan_id revision",),
    "StartCommitmentRun": ("plan_id run_id revision",),
    **{name: ("run_id revision draft_id",) for name in ("FinishCommitmentRun", "CancelCommitmentRun", "PurgeCommitmentRun")},
    "PurgeCommitmentDraft": ("plan_id draft_id revision",),
    "RecordSessionFeedback": ("session_id revision",), "PurgeSessionFeedback": ("session_id revision",),
    **{name: ("id event_id aggregate_version",) for name in ("CreateRelation", "ReviseRelation", "RevokeRelation", "PurgeRelation", "StartGraphRun", "FinishGraphRun", "CancelGraphRun", "PurgeGraphRun")},
    "ReviewGraphCandidate": ("candidate_id revision status relation_id",),
    "SaveCoachSettings": ("revision",), "RecordCoachSignal": ("id revision",), "CorrectCoachSignal": ("id revision",),
    **{name: ("run_id revision",) for name in ("ClaimCoachRun", "SendCoachRun", "FinishCoachRun", "CancelCoachRun", "PurgeCoachRun")},
    "DecideCoachCandidate": ("candidate_id",),
}


def portable_event_digest(envelope):
    return hashlib.sha256(b"nautilus/portable-learning-event/2\0" + encode({
        key: value for key, value in envelope.items() if key != "portable_event_digest"})).hexdigest()


def _portable_event(envelope):
    from .sync_learning_event_codec import EVENT_FIELDS
    _fields(envelope, _ENVELOPE_FIELDS)
    event_ext._hash(envelope["source_event_hash"])
    event_ext._id(envelope["source_device_id"])
    event_ext.NS(envelope["previous_event_id"])
    event_ext._hash(envelope["portable_event_digest"])
    event = envelope["event"]
    _fields(event, EVENT_FIELDS - {"event_hash"})
    if envelope["portable_event_digest"] != portable_event_digest(envelope):
        _fail("portable_digest")
    for field in ("event_id", "owner_id", "aggregate_type", "aggregate_id", "command_id", "actor_id", "idempotency_key"):
        event_ext._id(event[field])
    event_ext._i(event["aggregate_version"])
    event_ext._i(event["event_version"], 1, 1)
    event_ext._i(event["projection_version"], 1, 1)
    event_ext._enum("user", "agent", "system")(event["actor_kind"])
    event_ext._enum("private", "metadata")(event["privacy"])
    event_ext._instant(event["occurred_at"])
    event_ext._instant(event["recorded_at"])
    if _json(event["metadata_json"]) != {}:
        _fail("event_metadata")
    event_ext._nullable(event_ext._hash)(event["previous_hash"])
    if (event["aggregate_version"] == 1) != (envelope["previous_event_id"] is None):
        _fail("source_chain")
    payload, kind = _json(event["payload_json"]), event["event_type"]
    if kind in event_ext.SUPPORTED_TYPES:
        event_ext.validate_payload(kind, payload)
        aggregate = next((aggregate for prefix, aggregate in _EVENT_AGGREGATES.items() if kind.startswith(prefix)), "action")
        if kind.startswith("commitment.run_"):
            aggregate = "commitment_run"
        if event["aggregate_type"] != aggregate:
            _fail("event_scope")
        identity = payload.get("run_id") if aggregate == "coach_run" else payload.get("signal_id", payload.get("id")) if aggregate == "coach_signal" else payload.get("candidate_id") if aggregate == "coach_candidate" else payload.get("plan_id") if aggregate == "commitment" else payload.get("id")
        if aggregate not in {"action", "path", "coach_config"} and identity != event["aggregate_id"]:
            _fail("event_scope")
    else:
        # Reuse all base payload/header/scope rules, checking a digest of the
        # portable view solely as an internal validation aid, never provenance.
        shadow = event | {"event_hash": event_digest(event)}
        validate_event(shadow)
    return event


def _command_v2(command):
    name = command.get("command_type") if type(command) is dict else None
    if name not in _V2_COMMAND_EVENTS:
        _fail("unsupported_command")
    if name not in _RESULT_VARIANTS:
        if name in {"RecordVerificationArtifact", "PurgeArtifact"}:
            shadow = command | {"command_type": "SaveTextArtifact"}
            _command(shadow)
        else:
            _command(command)
        return
    _fields(command, _COMMAND_FIELDS)
    for value in command.values():
        _id(value)
    event_ext._hash(command["request_hash"])
    event_ext._instant(command["recorded_at"])
    result = _json(command["result_json"])
    if type(result) is not dict or set(result) not in [set(fields.split()) for fields in _RESULT_VARIANTS[name]]:
        _fail("command_result")
    for key, value in result.items():
        if key in {"revision", "aggregate_version"}:
            _integer(value)
        elif key == "path_anchor":
            event_ext._anchor(value)
        elif key in {"draft_id", "relation_id"} and value is None:
            if name not in {"FinishCommitmentRun", "CancelCommitmentRun", "PurgeCommitmentRun", "ReviewGraphCandidate"}:
                _fail("command_result")
        else:
            _id(value)
    if name == "ReviewGraphCandidate" and result["status"] not in {"accepted", "rejected"}:
        _fail("command_result")


def _private_requirements(envelopes):
    required = []
    for envelope in envelopes:
        event = envelope["event"]
        payload, kind, version = _json(event["payload_json"]), event["event_type"], event["aggregate_version"]
        entries = []
        if kind in {"artifact.created", "artifact.corrected", "verification.artifact_recorded"}:
            entries = [("learning_raw_artifact", None, payload.get("artifact_id", payload["id"]), payload.get("content_version", 1), payload["content_hash"])]
        elif kind.startswith("organization."):
            entries = [("learning_plan_private", ref["kind"], ref["id"], ref["revision"], ref["hash"]) for ref in payload.get("private_refs", [])]
        elif kind == "path.draft_saved":
            entries = [("learning_path_private", None, payload["id"], version, payload["content_hash"])]
        elif kind in {"graph.relation_created", "graph.relation_revised", "graph.run_started"}:
            private_kind = "run" if kind == "graph.run_started" else "relation"
            entries = [("learning_graph_private", private_kind, payload["id"], 1 if private_kind == "run" else version, payload["content_hash"])]
        elif kind == "graph.run_finished":
            entries = [("learning_graph_private", "candidate", candidate["id"], 1, candidate["private_hash"]) for candidate in payload["candidates"]]
        elif kind in {"commitment.draft_saved", "commitment.run_started", "feedback.recorded"}:
            ref = payload["private"]
            if ref["revision"] != version:
                _fail("private_relationship")
            entries = [("learning_commitment_private", ref["kind"], ref["id"], ref["revision"], payload["content_hash"])]
        elif kind in {"coach.run_claimed", "coach.run_finished"} and "content_hash" in payload:
            entries = [("learning_coach_private", None, payload["run_id"], version, payload["content_hash"])]
        for table, private_kind, identifier, revision, digest in entries:
            required.append((event["event_id"], table, private_kind, identifier, revision, digest))
    return required


def _private_identity(table, row):
    if table == "learning_raw_artifact":
        return None, row["artifact_id"], row["content_version"]
    if table == "learning_coach_private":
        return None, row["run_id"], row["revision"]
    return row.get("kind"), row["object_id"], row["revision"]


def _validate_private_v2(envelopes, records, private_dispositions=()):
    if type(records) is not list:
        _fail("private_relationship")
    expected = {item[:5]: item[5] for item in _private_requirements(envelopes)}
    from .sync_history_redaction import _record_requirement
    disposed = {_record_requirement(value) for value in private_dispositions}
    if len(disposed) != len(private_dispositions) or not disposed <= expected.keys():
        _fail('private_relationship')
    expected = {key: value for key, value in expected.items() if key not in disposed}
    seen, decoded = set(), {}
    by_event = {entry["event"]["event_id"]: entry["event"] for entry in envelopes}
    for record in records:
        _fields(record, {"source_table", "source_event_id", "row"})
        table, row, event_id = record["source_table"], record["row"], record["source_event_id"]
        if table not in event_ext.PRIVATE_SOURCES:
            _fail("private_relationship")
        contract = event_ext.PRIVATE_SOURCES[table]
        _fields(row, set(contract["fields"]) - {"owner_id"})
        key = (event_id, table, *_private_identity(table, row))
        if key not in expected or key in seen or row["purged_at"] is not None:
            _fail("private_relationship")
        seen.add(key)
        raw = row["content"] if table == "learning_raw_artifact" else row["content_json"]
        _id(raw)
        if row["content_hash"] != expected[key] or hashlib.sha256(raw.encode("utf-8")).hexdigest() != expected[key]:
            _fail("private_integrity")
        if "event_id" in row and row["event_id"] != event_id:
            _fail("private_relationship")
        event = by_event[event_id]
        if table == "learning_raw_artifact":
            if row["fact_event_id"] != event_id or row["privacy"] != "private" or row["created_at"] != event["occurred_at"]:
                _fail("private_relationship")
            if event["event_type"] == "verification.artifact_recorded":
                event_ext.validate_private("verification_artifact", _json(raw))
        else:
            validator = contract["validator"]
            if type(validator) is dict:
                validator = validator[row["kind"]]
            event_ext.validate_private(validator, _json(raw))
        decoded[key] = raw
    if seen != expected.keys():
        _fail("private_relationship")
    # Event private content is sometimes a canonical map of several row bodies.
    from .core.events import canonical
    for event_id, event in by_event.items():
        kind, payload = event["event_type"], _json(event["payload_json"])
        bodies = {key: _json(raw) for key, raw in decoded.items() if key[0] == event_id and key[1] != 'learning_raw_artifact'}
        combined = None
        if kind.startswith("organization.") and "content_hash" in payload:
            combined = {key[2] + ":" + key[3]: body for key, body in bodies.items()}
        elif kind == "graph.run_finished":
            combined = {key[3]: body for key, body in bodies.items()}
        if combined is not None and not any(key[0] == event_id for key in disposed) and hashlib.sha256(canonical(combined).encode()).hexdigest() != payload["content_hash"]:
            _fail("private_integrity")
    return decoded


def _validate_stream_v2(body, private_dispositions=()):
    _fields(body, _V2_FIELDS)
    if body["history_schema"] != 2 or body["id"] != stream_id(body["aggregate_type"], body["aggregate_id"]):
        _fail("object_identity")
    _id(body["owner_id"])
    _integer(body["through_version"])
    if type(body["events"]) is not list or not body["events"] or type(body["commands"]) is not list:
        _fail("empty_events")
    base = body["base"]
    if base is not None:
        _fields(base, {"event_id", "source_event_hash"})
        _id(base["event_id"])
        event_ext._hash(base["source_event_hash"])
    commands = {}
    for command in body["commands"]:
        _command_v2(command)
        if command["id"] in commands:
            _fail("command_relationship")
        commands[command["id"]] = command
    used, ids, previous, version = set(), set(), None if base is None else base["event_id"], None
    running = set()
    for envelope in body["events"]:
        event = _portable_event(envelope)
        if (event["aggregate_type"], event["aggregate_id"]) != (body["aggregate_type"], body["aggregate_id"]):
            _fail("event_relationship")
        if event["event_id"] in ids or envelope["previous_event_id"] != previous:
            _fail("source_chain")
        ids.add(event["event_id"])
        if version is None:
            version = event["aggregate_version"] - 1
            if (version == 0) != (base is None):
                _fail("base_relationship")
        if event["aggregate_version"] != version + 1:
            _fail("source_chain")
        previous, version = event["event_id"], event["aggregate_version"]
        command = commands.get(event["command_id"])
        if (command is None or command["owner_id"] != event["owner_id"] or command["actor_id"] != event["actor_id"]
                or command["idempotency_key"] != event["idempotency_key"] or command["recorded_at"] != event["recorded_at"]
                or event["event_type"] not in _V2_COMMAND_EVENTS[command["command_type"]]):
            _fail("command_relationship")
        used.add(command["id"])
        payload = _json(event["payload_json"])
        if event["event_type"] == "session.started":
            running.add(payload["id"])
        elif event["event_type"] == "session.ended":
            running.discard(payload["session_id"])
    if version != body["through_version"] or used != commands.keys():
        _fail("event_relationship")
    _validate_private_v2(body["events"], body["private_content"], private_dispositions)


def _dependencies_v2(body):
    refs = set()
    disposed_events = {item['source_event_id'] for item in body.get('private_dispositions', [])}
    inline_plans={item['source_event_id']:item['lineage_path'][0]['object_id'] for item in body.get('inline_dispositions',[])}
    for envelope in body["events"]:
        event = _portable_event(envelope)
        payload, kind = _json(event["payload_json"]), event["event_type"]
        values = (event_ext.dependencies(kind, payload) if kind in event_ext.SUPPORTED_TYPES else
                  event_dependencies(event | {"event_hash": event_digest(event)}))
        if event['event_id'] in inline_plans:
            values=[ref|dict(role='organization') if ref['kind']=='learning_plan' and ref['object_id']==inline_plans[event['event_id']] else ref for ref in values]
        # Cleared copies retain their typed historical source IDs. Those IDs
        # no longer request the body which the fence has permanently removed.
        refs.update((ref["kind"], ref["object_id"], 'organization' if kind.endswith('purged') else ref["role"]) for ref in values
            if event['event_id'] not in disposed_events or ref['role'] != 'content')
        if event['event_id'] in disposed_events and kind=='verification.artifact_recorded':
            # The cleared artifact still records which immutable submission
            # produced it. Its identity must exist before replaying this fact.
            refs.add(('learning_verification_submission',payload['submission_id'],'organization'))
        if event["aggregate_type"] in {"path", "commitment"}:
            refs.add(("learning_plan", event["aggregate_id"], "organization"))
        if kind == 'coach.signal_recorded' and payload['answer_kind'] == 'conversation':
            refs.update(('message', payload[field], 'content') for field in ('answer_id','source_id'))
        if kind.startswith('path.'):
            for field in ('checkpoint','old_checkpoint','new_checkpoint'):
                checkpoint = payload.get(field)
                if checkpoint:
                    anchor = _json(checkpoint['anchor_json'])
                    if anchor:
                        refs.add(('conversation',anchor['conversation_id'],'organization'))
                        if anchor['leaf_id']:
                            refs.add(('message',anchor['leaf_id'],'organization'))
                        refs.update(('message',identifier,'organization') for identifier in (*anchor['paths'],*anchor['paths'].values()))
    # Private references are explicitly typed in each content family. The host
    # resolves these logical IDs to their registered objects before publication.
    sources = {"feedback": "learning_session_feedback", "artifact": "learning_artifact",
        "submission": "learning_verification_submission", "delayed_attempt": "learning_delayed_attempt",
        "completion": "learning_completion", "path_version": "learning_path_version", "action": "learning_action",
        "outcome": "learning_outcome", "plan_content": "learning_plan", "run": "learning_commitment_run",
        "criterion": "learning_criterion_version", "event": "learning_event", "answer": "learning_coach_signal",
        "claim": "learning_evidence_claim", "delayed_follow_up": "learning_delayed_follow_up",
        "revisit": "learning_revisit_item", "permission": "learning_agent_permission_request"}
    for record in body["private_content"]:
        table, row = record["source_table"], record["row"]
        if table == "learning_raw_artifact":
            continue
        value = _json(row["content_json"])
        declared = list(value.get("source_refs", []))
        if table == "learning_coach_private":
            declared.extend(value["inputs"]["refs"])
            for action in value['inputs']['actions']:
                refs.add(('learning_action',action['id'],'content'))
                if action['plan_id']:
                    refs.add(('learning_plan',action['plan_id'],'content'))
            for route in value['inputs']['routes']:
                if route['adopted_version_id']:
                    refs.add(('learning_path_version',route['adopted_version_id'],'content'))
            for item in value['inputs']['arrangements']:
                refs.add(('learning_commitment_item',item['id'],'content'))
            for artifact in value["inputs"].get("authorization", {}).get("artifacts", []):
                refs.add(("learning_artifact", artifact["id"], "content"))
                refs.add(("learning_session", artifact["session_id"], "organization"))
        if table == "learning_graph_private" and row["kind"] == "run":
            declared.extend({"kind": "outcome", "id": item["id"]} for item in value["inputs"])
        if table == 'learning_commitment_private' and row['kind'] == 'run':
            refs.add(('learning_plan',value['inputs']['plan_id'],'content'))
            for item in value['inputs']['current_items']:
                refs.add(('learning_commitment_item',item['id'],'content'))
        for reference in declared:
            if reference["kind"] not in {"external", "permission"}:
                refs.add((sources[reference["kind"]], reference["id"], "content"))
    return [dict(kind=kind, object_id=identifier, role=role) for kind, identifier, role in sorted(refs)]


def _represented_v2(body):
    flat = body | {"events": [entry["event"] for entry in body["events"]]}
    flat.pop("history_schema")
    result = represented_objects(flat)
    for envelope in body["events"]:
        event = envelope["event"]
        kind, payload = event["event_type"], _json(event["payload_json"])
        result.add(("learning_event", event["event_id"]))
        if kind == "organization.initialized":
            if "new_plan" in payload:
                result.add(("learning_plan", payload["id"]))
            result.update(("learning_module", item["id"]) for item in payload["modules"])
        elif kind == "organization.module_created":
            result.add(("learning_module", payload["module_id"]))
        created = {"path.draft_saved": "learning_path_draft", "path.decision_confirmed": "learning_path_version",
            "commitment.draft_saved": "learning_commitment_draft", "commitment.confirmed": "learning_commitment_version",
            "commitment.run_started": "learning_commitment_run", "feedback.recorded": "learning_session_feedback",
            "graph.relation_created": "learning_outcome_relation", "graph.run_started": "learning_graph_run",
            "coach.signal_recorded": "learning_coach_signal", "verification.artifact_recorded": "learning_artifact"}
        if kind in created:
            result.add((created[kind], payload["id"]))
        if kind == "coach.run_claimed":
            result.add(("learning_coach_run", payload["run_id"]))
        if kind == "graph.run_finished":
            result.update(("learning_graph_candidate", item["id"]) for item in payload["candidates"])
        if kind == "coach.run_finished":
            result.update(("learning_coach_candidate", item["id"]) for item in payload["candidates"])
        if kind == "commitment.confirmed":
            result.update(("learning_commitment_item", change["item_id"]) for change in payload["changes"] if change.get("reason_code") == "new_promise")
    return result


def _archive(runtime, c, event_id, *, with_version=False):
    from .sync_history_redaction import archived_event, known_fences, _scope, _matching_path, private_key
    def replacement():
        result = archived_event(runtime, c, event_id)
        return result if result is None or with_version else result[:2]
    origin = _row(c, "SELECT * FROM sync_event_origin WHERE event_id=?", (event_id,))
    if origin is None:
        return replacement()
    store = runtime.stores[PARTITION]
    row = _row(c, "SELECT revision_cipher FROM sync_revision WHERE revision_id=?", (origin["revision_id"],))
    if row is None:
        result = replacement()
        if result is not None:
            return result
        _fail('history_unavailable')
    revision = parse(store.cipher.open(row["revision_cipher"]))
    if revision_id(revision) != origin["revision_id"]:
        _fail("history_unavailable")
    row = _row(c, "SELECT content_cipher FROM sync_payload WHERE sha256=?", (revision["payload"]["sha256"],))
    if row is None:
        result = replacement()
        if result is not None:
            return result
        _fail('history_unavailable')
    body = parse(store.cipher.open(row["content_cipher"]))
    validate_payload(revision, body)
    # Even an archive which has not yet been physically deleted cannot make
    # fenced plaintext available for forwarding or replay.
    for fence in known_fences(runtime).values():
        from .sync_inline_history import affected_inline_roots
        if revision['schema_version']!=5 and affected_inline_roots(fence,body):
            result=replacement()
            if result is not None:return result
            _fail('history_requires_replacement')
        scope = _scope(runtime, fence)
        records = body['private_content'] if revision['schema_version'] in {2, 3, 5} else [dict(source_table='learning_raw_artifact', row=row) for row in body['private_content']]
        if any(_matching_path(item['source_table'], private_key(item['source_table'], item['row']), fence, scope) for item in records):
            result = replacement()
            if result is not None:
                return result
            _fail('history_requires_replacement')
    for index, entry in enumerate(body["events"]):
        event = entry["event"] if revision["schema_version"] in {2, 3, 5} else entry
        if event["event_id"] == event_id:
            if revision["schema_version"] in {2, 3, 5}:
                envelope = entry
            else:
                prior = body["events"][index - 1]["event_id"] if index else None if body["base"] is None else body["base"]["event_id"]
                envelope = dict(event={key: value for key, value in event.items() if key != "event_hash"},
                    source_event_hash=event["event_hash"], source_device_id=revision["origin_device_id"], previous_event_id=prior)
                envelope["portable_event_digest"] = portable_event_digest(envelope)
            if envelope["source_event_hash"] != origin["source_event_hash"]:
                _fail("history_unavailable")
            command = next((row for row in body["commands"] if row["id"] == event["command_id"]), None)
            if command is None:
                _fail("history_unavailable")
            return (envelope, command, revision['schema_version']) if with_version else (envelope, command)
    _fail("history_unavailable")


def _capture_private_v2(c, owner, envelopes):
    records = []
    for event_id, table, kind, identifier, version, digest in _private_requirements(envelopes):
        if table == "learning_raw_artifact":
            sql, args = "artifact_id=? AND content_version=? AND fact_event_id=?", (identifier, version, event_id)
        elif table == "learning_coach_private":
            sql, args = "run_id=? AND revision=? AND event_id=?", (identifier, version, event_id)
        elif table == "learning_path_private":
            sql, args = "object_id=? AND revision=? AND event_id=?", (identifier, version, event_id)
        else:
            sql, args = "kind=? AND object_id=? AND revision=? AND event_id=?", (kind, identifier, version, event_id)
        row = _row(c, "SELECT * FROM " + table + " WHERE owner_id=? AND " + sql, (owner, *args))
        if row is None:
            _fail("private_unavailable")
        if row["purged_at"] is not None:
            _fail("purge_requires_fence")
        row.pop("owner_id")
        records.append(dict(source_table=table, source_event_id=event_id, row=row))
    return records


def _capture_stream_v2(runtime, c, group, owner, aggregate_type, aggregate_id, parent, prior, all_events):
    from .core.events import canonical
    through = 0 if prior is None else prior["through_version"]
    if through > len(all_events):
        _fail("history_unavailable")
    envelopes, commands, previous = [], {}, None
    for position, source in enumerate(all_events, 1):
        source = {key: value for key, value in source.items() if key != "position"}
        if source["aggregate_version"] != position or source["event_hash"] != event_digest(source):
            _fail("source_chain")
        archived = _archive(runtime, c, source["event_id"])
        if archived is None:
            payload, kind = _json(source["payload_json"]), source["event_type"]
            if kind in event_ext.SUPPORTED_TYPES:
                payload = event_ext.portable_payload(kind, payload)
            else:
                validate_event(source)
            event = {key: value for key, value in source.items() if key != "event_hash"}
            event["payload_json"] = canonical(payload)
            envelope = dict(event=event, source_event_hash=source["event_hash"], source_device_id=runtime.source_device(owner) if hasattr(runtime,'source_device') else runtime.device,
                previous_event_id=previous)
            envelope["portable_event_digest"] = portable_event_digest(envelope)
            command = _owned(c, "learning_command", source["command_id"], owner)
        else:
            envelope, command = archived
            if envelope["event"]["event_id"] != source["event_id"] or envelope["previous_event_id"] != previous:
                _fail("source_chain")
        _portable_event(envelope)
        envelopes.append(envelope)
        commands[command["id"]] = command
        previous = source["event_id"]
    if through and prior is not None:
        old = prior["events"][-1]
        old_id = old["event"]["event_id"] if prior.get("history_schema") in {2, 3, 5} else old["event_id"]
        if old_id != envelopes[through - 1]["event"]["event_id"]:
            _fail("parent_relationship")
    selected = envelopes[through:]
    if not selected:
        return None
    from .sync_purge_domains import authorize_events
    authorize_events(c,owner,selected,runtime.purges.all_fences() if hasattr(runtime,'purges') else [])
    used = {entry["event"]["command_id"] for entry in selected}
    try:
        private = _capture_private_v2(c, owner, selected)
    except SyncStorageError as error:
        if str(error) != "sync_learning_stream_purge_requires_fence":
            raise
        private = None
    object_id = stream_id(aggregate_type, aggregate_id)
    body = dict(history_schema=2, id=object_id, aggregate_type=aggregate_type, aggregate_id=aggregate_id,
        through_version=selected[-1]["event"]["aggregate_version"],
        base=None if through == 0 else dict(event_id=envelopes[through - 1]["event"]["event_id"], source_event_hash=envelopes[through - 1]["source_event_hash"]),
        events=selected, commands=[commands[key] for key in sorted(used)], private_content=private)
    schema = 2
    from .sync_inline_history import affected_inline_roots
    inline_clear = any(affected_inline_roots(fence,body) for fence in runtime.purges.all_fences()) if hasattr(runtime,'purges') else False
    if private is None or inline_clear:
        from .sync_baseline_history import build as build_baseline
        body = build_baseline(runtime, c, owner, body['base'], selected, body['commands'], aggregate_type, aggregate_id)
        schema = 5
    else:
        _validate_stream_v2(body | dict(owner_id=runtime.owner_mapping[owner]))
    represented, references = represented_objects(body), {}
    from .sync_domain_links import artifact_pins
    pins=artifact_pins(KIND,body,connection=c,owner=owner,runtime=runtime)
    roots = {(root["kind"], root["object_id"]) for root in (parent or {}).get("lineage", [])}
    for dependency in logical_dependencies(body):
        if (dependency["kind"], dependency["object_id"]) in represented:
            continue
        if hasattr(runtime, 'logical_reference'):
            facts=sorted(pins.get(dependency['object_id'],())) if dependency['kind']=='learning_artifact' else []
            for fact in facts or [None]:
                options=dict(fact_event_id=fact) if fact else {}
                reference, inherited = runtime.logical_reference(dependency['kind'], dependency['object_id'], dependency['role'], owner,
                    skip=(KIND, object_id),**options)
                if reference is None:
                    continue
                kind, identifier = reference['kind'], reference['object_id']
                references[(kind,identifier,dependency['role'],reference['revision_id'])]=reference
                if dependency['role']=='content':
                    roots.add((kind,identifier));roots.update((root['kind'],root['object_id']) for root in inherited)
            continue
        else:
            kind, identifier = _resolve(c, owner, dependency["kind"], dependency["object_id"])
            if (kind, identifier) == (KIND, object_id):
                continue
            reference, inherited = runtime._reference(PARTITION, kind, identifier, dependency["role"], owner)
        references[(kind, identifier, dependency["role"])] = reference
        if dependency["role"] == "content":
            roots.add((kind, identifier))
            roots.update((root["kind"], root["object_id"]) for root in inherited)
    from .sync_history_redaction import private_roots
    roots.update(private_roots(body))
    roots.update(('path_content', _json(entry['event']['payload_json'])['id']) for entry in selected
        if entry['event']['event_type'] == 'path.decision_confirmed' and not c.execute(
            'SELECT 1 FROM learning_path_version WHERE owner_id=? AND id=? AND purged_at IS NOT NULL',
            (owner, _json(entry['event']['payload_json'])['id'])).fetchone())
    return runtime._record(PARTITION, c, group, owner, KIND, object_id, body, refs=list(references.values()),
        lineage=[dict(kind=kind, object_id=identifier) for kind, identifier in sorted(roots)], at=selected[-1]["event"]["occurred_at"], schema_version=schema)


def _source_hash(c, event):
    row = _row(c, "SELECT source_event_hash FROM sync_event_origin WHERE event_id=?", (event["event_id"],))
    return event["event_hash"] if row is None else row["source_event_hash"]


def _scope_v2(c, event, owner, device):
    kind, payload, aggregate = event["event_type"], _json(event["payload_json"]), event["aggregate_id"]
    if kind == "verification.artifact_recorded":
        session = _owned(c, "learning_session", payload["session_id"], owner)
        delegation = _owned(c, "learning_delegation", session["delegation_id"], owner)
        submission = _owned(c, "learning_verification_submission", payload["submission_id"], owner)
        verification = _owned(c, "learning_verification", submission["verification_id"], owner)
        if (delegation["action_id"] != aggregate or verification["session_id"] != payload["session_id"]
                or verification["delegation_id"] != delegation["id"]):
            _fail("event_scope")
    else:
        _scope(c, event, owner)
    if kind == 'session.ended':
        session = _owned(c,'learning_session',payload['session_id'],owner)
        if session['execution_device_id'] != device:
            _fail('execution_device_mismatch')
    if event["aggregate_type"] in {"path", "commitment"}:
        _owned(c, "learning_plan", aggregate, owner)
    if kind.startswith("organization.") and not (kind == "organization.initialized" and "new_plan" in payload):
        _owned(c, "learning_plan", aggregate, owner)
    for field, table in (("source_outcome_id", "learning_outcome"), ("target_outcome_id", "learning_outcome")):
        if field in payload:
            _owned(c, table, payload[field], owner)
    run_table = {"graph_run": "learning_graph_run", "commitment_run": "learning_commitment_run", "coach_run": "learning_coach_run"}.get(event["aggregate_type"])
    if run_table and kind not in {"graph.run_started", "commitment.run_started", "coach.run_claimed"}:
        row = _owned(c, run_table, aggregate, owner)
        if row["execution_device_id"] != device:
            _fail("execution_device_mismatch")


def _private_text_v2(event, records):
    from .core.events import canonical
    selected = [record for record in records if record["source_event_id"] == event["event_id"]]
    kind = event["event_type"]
    if kind.startswith("organization.") and selected:
        return canonical({record["row"]["kind"] + ":" + record["row"]["object_id"]: _json(record["row"]["content_json"]) for record in selected})
    if kind == "graph.run_finished":
        return canonical({record["row"]["object_id"]: _json(record["row"]["content_json"]) for record in selected})
    if selected:
        row = selected[0]["row"]
        return row["content"] if selected[0]["source_table"] == "learning_raw_artifact" else row["content_json"]
    return None


def _verify_private_rows_v2(c, records, owner):
    for record in records:
        table, source = record["source_table"], record["row"]
        keys = [key for key in event_ext.PRIVATE_SOURCES[table]["key"] if key != "owner_id"]
        condition = " AND ".join(key + "=?" for key in keys)
        stored = _row(c, "SELECT * FROM " + table + " WHERE owner_id=? AND " + condition,
            (owner, *[source[key] for key in keys]))
        if stored != source | dict(owner_id=owner):
            _fail("private_collision")


def _project_stream_v2(c, revision, body, owner, *, private_dispositions=(), purge_fences=()):
    from .core.events import canonical
    from .sync_purge_domains import authorize_events
    authorize_events(c,owner,body['events'],purge_fences,private_dispositions=private_dispositions)
    present = [_row(c, "SELECT * FROM learning_event WHERE event_id=?", (entry["event"]["event_id"],)) for entry in body["events"]]
    if any(present) and not all(present):
        _fail("partial_history")
    if all(present):
        for envelope, local in zip(body["events"], present):
            source = envelope["event"]
            origin = _row(c, "SELECT * FROM sync_event_origin WHERE event_id=?", (source["event_id"],))
            if (local["owner_id"] != owner or origin is None or origin["source_event_hash"] != envelope["source_event_hash"]
                    or local["event_hash"] != origin["local_event_hash"] or event_digest(local) != local["event_hash"]):
                _fail("event_collision")
            comparable = {key: local[key] for key in source}
            if source["event_type"] == "coach.settings_saved":
                comparable["payload_json"] = canonical(event_ext.portable_payload("coach.settings_saved", _json(local["payload_json"])))
            if source["event_type"] == "organization.initialized":
                comparable["payload_json"] = canonical(_json(local["payload_json"]) | {
                    "cutoff_position": _json(source["payload_json"])["cutoff_position"]})
            if any(comparable[key] != source[key] for key in source if key not in {"owner_id", "actor_id", "previous_hash"}):
                _fail("event_collision")
        for command in body["commands"]:
            _mapped_command(c, command, owner, revision["origin_device_id"])
        if private_dispositions:
            from .sync_history_redaction import seed_private, finish_dispositions
            for envelope in body['events']:
                seed_private(c, envelope['event'], body, owner)
            finish_dispositions(c, body, owner)
        _verify_private_rows_v2(c, body["private_content"], owner)
        return
    last = _row(c, """SELECT e.* FROM learning_event e JOIN learning_event_selection s ON s.owner_id=e.owner_id AND s.event_id=e.event_id
        WHERE e.owner_id=? AND e.aggregate_type=? AND e.aggregate_id=? ORDER BY e.aggregate_version DESC LIMIT 1""", (owner, body["aggregate_type"], body["aggregate_id"]))
    base = body["base"]
    if ((base is None) != (last is None) or last is not None and (
            last["event_id"] != base["event_id"] or last["aggregate_version"] + 1 != body["events"][0]["event"]["aggregate_version"]
            or _source_hash(c, last) != base["source_event_hash"])):
        _fail("local_history_conflict")
    previous = None if last is None else last["event_hash"]
    with historical_sessions(c):
        commands = {command["id"]: _mapped_command(c, command, owner, revision["origin_device_id"]) for command in body["commands"]}
        for envelope in body["events"]:
            source, device = envelope["event"], envelope["source_device_id"]
            _scope_v2(c, source, owner, device)
            local = source | dict(owner_id=owner, actor_id=commands[source["command_id"]]["actor_id"], previous_hash=previous)
            if source["event_type"] == "organization.initialized":
                cutoff = c.execute("SELECT COALESCE(MAX(position),0) FROM learning_event").fetchone()[0]
                local["payload_json"] = canonical(_json(source["payload_json"]) | {"cutoff_position": cutoff})
            if source["event_type"] == "coach.settings_saved":
                config = _row(c, "SELECT enabled,enabled_position FROM learning_coach_settings WHERE owner_id=?", (owner,))
                settings = _json(source["payload_json"])
                local["payload_json"] = canonical(settings | dict(enabled=bool(config["enabled"]) if config else False,
                    enabled_position=config["enabled_position"] if config else 0))
            local["event_hash"] = event_digest(local)
            _insert(c, "learning_event", local)
            if private_dispositions:
                from .sync_history_redaction import seed_private
                seed_private(c, source, body, owner)
            private = None if private_dispositions else _private_text_v2(source, body["private_content"])
            actual = local | {"_execution_device_id": device}
            if private is not None:
                actual["_private_content"] = private
            apply_event(c, actual)
            upsert_stream_head(c, local)
            c.execute("INSERT INTO sync_event_origin VALUES (?,?,?,?)", (source["event_id"], revision_id(revision), envelope["source_event_hash"], local["event_hash"]))
            previous = local["event_hash"]
        if private_dispositions:
            from .sync_history_redaction import finish_dispositions
            finish_dispositions(c, body, owner)
        _verify_private_rows_v2(c, body["private_content"], owner)


def execution_device_for_replay(runtime, c, event):
    """Recover inert run ownership from its immutable origin archive.

    An absent sync namespace means ordinary local replay. A known imported
    start with unavailable archive/decryption authority fails closed; it never
    becomes local work merely because its original portable payload is missing.
    """
    run = event['event_type'] in {"coach.run_claimed", "graph.run_started", "commitment.run_started"}
    session = event['event_type'] in {'session.started','session.ended','action.completed','delegation.completed','action.removed'}
    if not run and not session:
        return None
    if not c.execute("SELECT 1 FROM sqlite_master WHERE name='sync_event_origin'").fetchone():
        return None
    origin = _row(c, "SELECT * FROM sync_event_origin WHERE event_id=?", (event["event_id"],))
    if origin is None:
        return None
    if runtime is None:
        # The v1 adapter accepted completed session history only and did not
        # retain device attribution. Preserve that legacy replay contract when
        # no archive was installed by a legacy projection-only host. A v2
        # remote session always has nonempty attribution and cannot enter this
        # compatibility case, including after it has ended.
        if session:
            remote = c.execute('''SELECT 1 FROM learning_session s JOIN learning_delegation d
                ON d.owner_id=s.owner_id AND d.id=s.delegation_id
                WHERE s.owner_id=? AND d.action_id=? AND s.execution_device_id<>'' LIMIT 1''',
                (event['owner_id'],event['aggregate_id'])).fetchone()
            archive = c.execute('SELECT 1 FROM sync_revision WHERE revision_id=?',(origin['revision_id'],)).fetchone()
            if remote is None and archive is None:
                return None
        _fail("history_unavailable")
    archived = _archive(runtime, c, event["event_id"],with_version=True)
    if archived is None or origin["local_event_hash"] != event["event_hash"]:
        _fail("history_unavailable")
    if session and archived[2] == 1:
        return None
    return archived[0]["source_device_id"]
