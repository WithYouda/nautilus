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
    if aggregate_type not in {"action", "outcome", "setup", "goal"}:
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
        if revision["kind"] not in {KIND, STANDARD_KIND} or revision["schema_version"] != 1 or revision["operation"] != "put":
            _fail("unsupported")
        (_validate_stream if revision["kind"] == KIND else _validate_standard)(body)
        if body["id"] != revision["object_id"]:
            _fail("object_identity")
        if revision["kind"] == KIND and ((body["base"] is None and revision["parents"]) or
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
    references = set()
    if "events" in body:
        for event in body["events"]:
            references.update((ref["kind"], ref["object_id"], ref["role"]) for ref in event_dependencies(event))
    return [dict(kind=kind, object_id=object_id, role=role) for kind, object_id, role in sorted(references)]


def represented_objects(body):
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
            row = _row(c, "SELECT * FROM learning_raw_artifact WHERE artifact_id=? ORDER BY content_version DESC LIMIT 1", (identifier,))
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
        if kind == "learning_goal" and c.execute("SELECT 1 FROM learning_event WHERE owner_id=? AND aggregate_type='goal' AND aggregate_id=?", (owner, identifier)).fetchone():
            return KIND, stream_id("goal", identifier)
        path = "$.goal.id" if kind == "learning_goal" else "$.plan.id"
        event = _row(c, "SELECT aggregate_id FROM learning_event WHERE owner_id=? AND event_type='setup.confirmed' AND json_extract(payload_json,?)=? ORDER BY position LIMIT 1", (owner, path, identifier))
        if event is None:
            _fail("dependency_unavailable")
        return KIND, stream_id("setup", event["aggregate_id"])
    if kind == "learning_completion":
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
    all_events = _rows(c, "SELECT * FROM learning_event WHERE owner_id=? AND aggregate_type=? AND aggregate_id=? ORDER BY aggregate_version", tuple(identity))
    if not all_events:
        _fail("history_unavailable")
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
        if c.execute("SELECT 1 FROM learning_criterion_availability WHERE owner_id=? AND criterion_id=?", (owner, criterion["id"])).fetchone():
            _fail("unsupported_standard_availability")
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
        _owned(c, "learning_artifact", payload["artifact_id"], owner)
        raw = _row(c, "SELECT session_id FROM learning_raw_artifact WHERE owner_id=? AND artifact_id=? ORDER BY content_version DESC LIMIT 1", (owner, payload["artifact_id"]))
        if raw is None:
            _fail("dependency_unavailable")
        session(raw["session_id"])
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
    last = _row(c, "SELECT * FROM learning_event WHERE owner_id=? AND aggregate_type=? AND aggregate_id=? ORDER BY aggregate_version DESC LIMIT 1", (owner, body["aggregate_type"], body["aggregate_id"]))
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


def project(c, revision, body, local_owner, read_blob):
    validate_payload(revision, body)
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
            _project_stream(c, revision, body, local_owner)
        else:
            _project_standard(c, body, local_owner)
    except SyncStorageError:
        raise
    except (sqlite3.Error, DomainError, ValueError, TypeError, KeyError):
        raise SyncStorageError("sync_learning_stream_projection_failed") from None
