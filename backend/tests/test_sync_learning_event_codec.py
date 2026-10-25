"""Real isolated Core facts and their strict, nonexecuting portable boundary."""
import copy
import json

import pytest

from app.core.commands import (
    ChangeGoalStatus, CompleteLearningAction, CorrectArtifact, CreateDelegation, CreateLearningAction,
    CreateOutcome, EndSession, RestoreArtifact, SaveTextArtifact, SoftDeleteArtifact, StartSession, WithdrawArtifact,
)
from app.core.events import SUPPORTED_EVENT_TYPES, canonical, event_digest
from app.core.learning import LearningCore
from app.core.organization_commands import RemovePlanTask
from app.goal_lifecycle import goal_review
from app.learning_domain import Principal
from app.sync_learning_event_codec import SUPPORTED_TYPES, event_dependencies, validate_event
from app.sync_storage import SyncStorageError
from test_learning_domain_schema import domain_rows, learning_database  # noqa: F401
from test_learning_setup import setup_command


OWNER = Principal.user("owner-a")
PRIVATE = "合成原始依据私密正文😀"
CANARY = "synthetic-secret-canary"


@pytest.fixture
def source_events(domain_rows):
    core = LearningCore(domain_rows)
    first = core.execute(OWNER, setup_command(), "setup-first")
    second = core.execute(OWNER, setup_command(plan_id=first["plan_id"]), "setup-next-step")

    def version(action_id=first["action_id"]):
        return domain_rows.fetchone("SELECT version FROM learning_action WHERE id=?", (action_id,))[0]

    other = core.execute(OWNER, CreateDelegation(
        action_id=first["action_id"], outcome_id=first["outcome_id"], boundaries="", stop_conditions="完成后停止",
        time_budget_minutes=None, expected_version=version()), "other-delegation")
    session = core.execute(OWNER, StartSession(delegation_id=first["delegation_id"], expected_version=version()), "start")
    artifact = core.execute(OWNER, SaveTextArtifact(session_id=session["id"], content=PRIVATE,
                                                 expected_version=version()), "artifact")
    core.execute(OWNER, CorrectArtifact(artifact_id=artifact["id"], content=PRIVATE + "修订",
                                        expected_version=version()), "correct")
    for command, key in ((SoftDeleteArtifact, "soft-delete"), (RestoreArtifact, "restore"), (WithdrawArtifact, "withdraw")):
        core.execute(OWNER, command(artifact_id=artifact["id"], expected_version=version()), key)
    core.execute(OWNER, EndSession(session_id=session["id"], disposition="ended", expected_version=version()), "end")
    core.execute(OWNER, StartSession(delegation_id=first["delegation_id"], expected_version=version()), "restart")
    for status in ("paused", "active"):
        with domain_rows.transaction() as connection:
            review = goal_review(connection, OWNER.owner_id, first["goal_id"])
        core.execute(OWNER, ChangeGoalStatus(goal_id=first["goal_id"], status=status,
            expected_version=review["goal"]["version"], review_key=review["review_key"]), "goal-" + status)
    for delegation_id in (first["delegation_id"], other["id"]):
        core.execute(OWNER, CompleteLearningAction(action_id=first["action_id"], delegation_id=delegation_id,
                     expected_version=version()), "complete-" + delegation_id)
    core.execute(OWNER, RemovePlanTask(plan_id=first["plan_id"], action_id=second["action_id"],
        expected_revision=0, expected_action_version=version(second["action_id"])), "remove")

    # Also obtain the current explicit outcome kind and a non-null criterion
    # binding from genuine commands (guided setup can omit kind in its event).
    core.execute(OWNER, CreateOutcome(kind="composite", object_description="合成组合成果", behavior="能解释",
                                     context_key="synthetic-context"), "composite")
    action = core.execute(OWNER, CreateLearningAction(title="合成标准行动", context_key="synthetic-context"), "standard-action")
    core.execute(OWNER, CreateDelegation(action_id=action["id"], outcome_id="outcome-a", criterion_id="criterion-a-approved",
        boundaries="合成边界", stop_conditions="停止", time_budget_minutes=20, expected_version=1), "standard-delegation")
    events = [{key: value for key, value in dict(row).items() if key != "position"}
              for row in domain_rows.fetchall("SELECT * FROM learning_event ORDER BY position")]
    return events


def first_event(events, event_type):
    return copy.deepcopy(next(event for event in events if event["event_type"] == event_type))


def with_payload(event, payload):
    event = copy.deepcopy(event)
    event["payload_json"] = canonical(payload)
    event["event_hash"] = event_digest(event)
    return event


def test_all_supported_types_come_from_real_commands_and_validation_has_no_effects(source_events, domain_rows):
    supported = [event for event in source_events if event["event_type"] in SUPPORTED_TYPES]
    assert {event["event_type"] for event in supported} == SUPPORTED_TYPES
    before_events = [tuple(row) for row in domain_rows.fetchall("SELECT * FROM learning_event ORDER BY position")]
    before_raw = [tuple(row) for row in domain_rows.fetchall("SELECT * FROM learning_raw_artifact ORDER BY artifact_id,content_version")]
    original = copy.deepcopy(supported)
    for event in supported:
        assert validate_event(event) is None
        dependencies = event_dependencies(event)
        assert dependencies == sorted(dependencies, key=lambda ref: (ref["kind"], ref["object_id"], ref["role"]))
        assert all(set(ref) == {"kind", "object_id", "role"} for ref in dependencies)
        assert all(ref["role"] in {"content", "organization"} for ref in dependencies)
        assert PRIVATE not in json.dumps(json.loads(event["payload_json"]), ensure_ascii=False)
    assert supported == original
    assert [tuple(row) for row in domain_rows.fetchall("SELECT * FROM learning_event ORDER BY position")] == before_events
    assert [tuple(row) for row in domain_rows.fetchall("SELECT * FROM learning_raw_artifact ORDER BY artifact_id,content_version")] == before_raw


@pytest.mark.parametrize("event_type", sorted(SUPPORTED_TYPES))
def test_each_payload_rejects_unknown_fields_even_with_a_valid_hash(source_events, event_type):
    event = first_event(source_events, event_type)
    payload = json.loads(event["payload_json"])
    payload["api_key"] = CANARY
    with pytest.raises(SyncStorageError) as caught:
        validate_event(with_payload(event, payload))
    assert CANARY not in str(caught.value) and "api_key" not in str(caught.value)


@pytest.mark.parametrize("event_type", sorted(SUPPORTED_TYPES))
def test_each_type_checks_its_original_hash(source_events, event_type):
    event = first_event(source_events, event_type)
    event["event_hash"] = "0" * 64
    with pytest.raises(SyncStorageError, match="^sync_learning_event_integrity$"):
        validate_event(event)
    with pytest.raises(SyncStorageError, match="^sync_learning_event_integrity$"):
        event_dependencies(event)


_WRONG_TYPES = {
    "action.created": ("title", []),
    "outcome.created": ("kind", True),
    "delegation.created": ("time_budget_minutes", True),
    "session.started": ("contract_version", True),
    "session.ended": ("disposition", []),
    "action.completed": ("completion_id", {"secret": CANARY}),
    "delegation.completed": ("delegation_id", 1),
    "artifact.created": ("content_hash", False),
    "artifact.corrected": ("content_version", True),
    "artifact.soft_deleted": ("artifact_id", []),
    "artifact.restored": ("id", False),
    "artifact.withdrawn": ("artifact_id", None),
    "setup.confirmed": ("goal", CANARY),
    "plan.step_added": ("action_link", []),
    "goal.status_changed": ("previous_status", False),
    "action.removed": ("plan_id", {"secret": CANARY}),
}


@pytest.mark.parametrize("event_type", sorted(SUPPORTED_TYPES))
def test_each_payload_rejects_wrong_types_without_coercion(source_events, event_type):
    event = first_event(source_events, event_type)
    payload = json.loads(event["payload_json"])
    key, value = _WRONG_TYPES[event_type]
    payload[key] = value
    with pytest.raises(SyncStorageError):
        validate_event(with_payload(event, payload))


def test_legacy_optional_fields_and_goal_interruption_preserve_source_hashes(source_events):
    cases = [
        ("outcome.created", "kind", "omit"),
        ("artifact.created", "content_version", "omit"),
        ("session.ended", "id", "omit"),
        ("action.completed", "completion_id", None),
    ]
    for event_type, field, replacement in cases:
        event = first_event(source_events, event_type)
        payload = json.loads(event["payload_json"])
        if replacement == "omit":
            payload.pop(field, None)
        else:
            payload[field] = replacement
        legacy = with_payload(event, payload)
        before = copy.deepcopy(legacy)
        validate_event(legacy)
        assert legacy == before
    event = first_event(source_events, "setup.confirmed")
    payload = json.loads(event["payload_json"])
    payload["setup"].pop("original_intent")
    validate_event(with_payload(event, payload))
    interrupted = [event for event in source_events if event["event_type"] == "session.ended"
                   and "id" not in json.loads(event["payload_json"])]
    assert len(interrupted) == 1
    validate_event(interrupted[0])


@pytest.mark.parametrize("event_type", ["setup.confirmed", "plan.step_added"])
@pytest.mark.parametrize("section", ["goal", "plan", "action_link", "setup"])
def test_setup_rejects_unknown_nested_fields(source_events, event_type, section):
    event = first_event(source_events, event_type)
    payload = json.loads(event["payload_json"])
    payload[section]["execution_permission"] = CANARY
    with pytest.raises(SyncStorageError):
        validate_event(with_payload(event, payload))


@pytest.mark.parametrize("change", ["aggregate", "setup_id", "action_link", "plan_link", "module", "empty_intent"])
def test_setup_cross_references_are_checked_locally(source_events, change):
    event = first_event(source_events, "setup.confirmed")
    payload = json.loads(event["payload_json"])
    if change == "aggregate":
        payload["id"] = "other-setup"
    elif change == "setup_id":
        payload["setup"]["id"] = "other-setup"
    elif change == "action_link":
        payload["action_link"]["action_id"] = "other-action"
    elif change == "plan_link":
        payload["action_link"]["plan_id"] = "other-plan"
    elif change == "module":
        payload["action_link"]["module_id"] = "unclassified-module"
    else:
        payload["goal"]["original_intent"] = " "
    with pytest.raises(SyncStorageError):
        validate_event(with_payload(event, payload))


@pytest.mark.parametrize("field,value", [
    ("position", 1), ("_private_content", PRIVATE), ("api_key", CANARY),
    ("event_version", True), ("projection_version", 2), ("aggregate_version", True),
    ("actor_kind", "remote_authority"), ("privacy", "public"), ("recorded_at", "2026-10-25"),
    ("previous_hash", "f" * 64), ("metadata_json", '{"api_key":"' + CANARY + '"}'),
])
def test_top_level_is_exact_and_typed(source_events, field, value):
    event = first_event(source_events, "action.created")
    event[field] = value
    event["event_hash"] = event_digest(event)
    with pytest.raises(SyncStorageError) as caught:
        validate_event(event)
    assert CANARY not in str(caught.value) and PRIVATE not in str(caught.value)


@pytest.mark.parametrize("value", ['{"id":"one","id":"two"}', '{"id":NaN}', '[]'])
def test_payload_json_is_strict(source_events, value):
    event = first_event(source_events, "action.created")
    event["payload_json"] = value
    event["event_hash"] = event_digest(event)
    with pytest.raises(SyncStorageError):
        validate_event(event)


def test_metadata_empty_object_semantics_and_historical_authorship_are_preserved(source_events):
    event = first_event(source_events, "action.created")
    event.update(owner_id="historical-owner", actor_id="historical-system", actor_kind="system", metadata_json=" { } ")
    event["event_hash"] = event_digest(event)
    before = copy.deepcopy(event)
    validate_event(event)
    assert event == before
    assert event_dependencies(event) == []


def test_goal_status_changes_do_not_allow_unconfirmed_transitions(source_events):
    event = first_event(source_events, "goal.status_changed")
    for previous, status in (("active", "active"), ("paused", "completed"), ("hypothesis", "hypothesis")):
        payload = json.loads(event["payload_json"]) | {"previous_status": previous, "status": status}
        with pytest.raises(SyncStorageError):
            validate_event(with_payload(event, payload))


def test_dependencies_distinguish_organization_from_copied_content(source_events):
    event = next(event for event in source_events if event["event_type"] == "delegation.created"
                 and json.loads(event["payload_json"])["criterion_id"] is not None)
    payload = json.loads(event["payload_json"])
    assert event_dependencies(event) == sorted([
        {"kind": "learning_action", "object_id": payload["action_id"], "role": "organization"},
        {"kind": "learning_outcome", "object_id": payload["outcome_id"], "role": "organization"},
        {"kind": "learning_criterion_version", "object_id": payload["criterion_id"], "role": "organization"},
    ], key=lambda ref: (ref["kind"], ref["object_id"], ref["role"]))
    corrected = first_event(source_events, "artifact.corrected")
    payload = json.loads(corrected["payload_json"])
    assert {"kind": "learning_artifact", "object_id": payload["artifact_id"], "role": "content"} in event_dependencies(corrected)
    step = first_event(source_events, "plan.step_added")
    payload = json.loads(step["payload_json"])
    assert {"kind": "learning_goal", "object_id": payload["goal"]["id"], "role": "content"} in event_dependencies(step)
    assert {"kind": "learning_plan", "object_id": payload["plan"]["id"], "role": "content"} in event_dependencies(step)
    completion = first_event(source_events, "action.completed")
    payload = json.loads(completion["payload_json"]) | {"completion_id": "existing-completion"}
    assert {"kind": "learning_completion", "object_id": "existing-completion", "role": "content"} in event_dependencies(with_payload(completion, payload))


def test_all_other_event_types_and_permanent_purge_are_explicitly_unsupported(source_events):
    unsupported = SUPPORTED_EVENT_TYPES - SUPPORTED_TYPES
    assert "verification.artifact_recorded" in unsupported and "artifact.purged" in unsupported
    base = first_event(source_events, "action.created")
    for event_type in unsupported | {"future.unknown"}:
        event = copy.deepcopy(base)
        event["event_type"] = event_type
        event["event_hash"] = event_digest(event)
        for operation in (validate_event, event_dependencies):
            with pytest.raises(SyncStorageError, match="^sync_learning_event_unsupported$"):
                operation(event)
