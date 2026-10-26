"""Isolated historical payloads, typed references, and device-secret boundaries."""
import copy
import json

import pytest

from app.core.events import SUPPORTED_EVENT_TYPES
from app.sync_event_ext import (
    PRIVATE_SOURCES, SUPPORTED_TYPES, dependencies, portable_payload, validate_payload, validate_private,
)
from app.sync_learning_event_codec import SUPPORTED_TYPES as BASE_TYPES
from app.sync_storage import SyncStorageError
from test_learning_domain_schema import domain_rows, learning_database  # noqa: F401


H = "0" * 64
NOW = "2026-10-25T00:00:00Z"
CANARY = "synthetic-api-secret-canary"
TARGET = dict(kind="task", plan_id="p", action_id="a", delegation_id="d", object_id=None,
              href="?view=plans&plan=p&plan_view=tasks&action=a", label="查看任务")
DATA = dict(nodes=[dict(id="n", action_ids=["a"], outcome_ids=["o"])], edges=[], entry_node_id="n", current_node_id="n")
ITEM = dict(id="i", node_id="n", action_id="a", delegation_id="d", estimate_min_minutes=10,
            estimate_max_minutes=20, due_at=None, timezone=None, source_refs=[])
CP = dict(node_id="n", action_id="a", delegation_id="d", session_id="s", anchor_json="{}")


def payloads():
    child = dict(kind="task", id="a", parent_module_id=None, position=0)
    private = dict(kind="draft", id="draft", revision=1)
    feedback = dict(actual_min_minutes=None, actual_max_minutes=None, purpose="unknown", grain="unknown",
        pace="unknown", method_feedback="unknown", progress="uncertain", activity="learning", artifact_id=None,
        artifact_version=None, submission_id=None, delayed_attempt_id=None, origin_basis="user_report",
        known_origin=None, source_refs=[])
    result = {
        "organization.initialized": dict(id="p", cutoff_position=0, modules=[], tasks=[], children=[],
            new_plan=dict(goal_id=None, status="active")),
        "organization.module_created": dict(id="p", module_id="m", parent_module_id=None,
            children=[dict(kind="module", id="m", parent_module_id=None, position=0)],
            private_refs=[dict(kind="module", id="m", revision=2, hash=H)], content_hash=H),
        "organization.module_revised": dict(id="p", module_id="m", parent_module_id=None,
            children=[dict(kind="module", id="m", parent_module_id=None, position=0)]),
        "organization.task_added": dict(id="p", existing_link=False,
            task=dict(id="a", delegation_id="d", outcome_id="o", created_at=NOW), children=[child]),
        "organization.task_placed": dict(id="p", action_id="a", children=[child]),
        "organization.task_removed": dict(id="p", action_id="a", children=[]),
        "organization.children_ordered": dict(id="p", children=[child]),
        "organization.content_purged": dict(id="p", kind="plan", object_id="p"),
        "path.draft_saved": dict(id="draft", intent="create", base_version_id=None, base_node_id=None,
            organization_revision=0, reference_hash=H, data=DATA, source_version_id=None, restore_version_id=None, content_hash=H),
        "path.decision_confirmed": dict(id="v", route_id="r", decision_id="decision", draft_id="draft", private_revision=1,
            data=DATA, intent="create", previous_version_id=None, parent_version_id=None, branch_node_id=None,
            previous_node_id=None, old_checkpoint=None, new_checkpoint=CP),
        "path.position_selected": dict(version_id="v", node_id="n", previous_node_id="n", checkpoint=CP),
        "path.transfer_departed": dict(version_id="v", node_id="n", checkpoint=dict(version_id="v", **CP),
            destination_plan_id="p2", destination_version_id="v2", pause_original=True),
        "path.content_purged": dict(object_ids=["draft"]),
        "commitment.draft_saved": dict(id="draft", plan_id="p", route_version_id="v", base_version_id=None,
            source="manual", run_id=None, input_hash=H, items=[ITEM], private=private, content_hash=H),
        "commitment.confirmed": dict(id="cv", plan_id="p", draft_id="draft", private_revision=1,
            route_version_id="v", source="manual", items=[ITEM], changes=[dict(kind="replace", item_id="i", executed=False, reason_code="new_promise")]),
        "commitment.item_started": dict(plan_id="p", item_id="i", session_id="s", version_id="cv",
            estimate_min_minutes=10, estimate_max_minutes=20, due_at=None, availability_revision=0),
        "commitment.item_changed": dict(plan_id="p", item_id="i", status="skipped", due_at=None, timezone=None),
        "commitment.route_changed": dict(plan_id="p", route_version_id="v", changes=[dict(item_id="i", kind="keep",
            from_node_id="n", to_node_id="n", completed=False, skip_preserved=False, executed=False, reason_code="same_task_position")]),
        "commitment.availability_saved": dict(plan_id="p", data=dict(timezone="UTC", slots=[],
            weekly_budget_minutes=None, block_max_minutes=None, preferred_days=7)),
        "commitment.content_purged": dict(plan_id="p", draft_id="draft"),
        "commitment.run_started": dict(id="run", plan_id="p", input_hash=H, base_revision=0,
            provider_snapshot={}, private=dict(kind="run", id="run", revision=1), content_hash=H),
        "commitment.run_finished": dict(id="run", status="failed", reason="failed", draft_id=None),
        "feedback.recorded": dict(id="s", plan_id="p", data=feedback,
            private=dict(kind="feedback", id="s", revision=1), content_hash=H),
        "feedback.purged": dict(id="s", plan_id="p"),
        "graph.run_started": dict(id="g", outcome_ids=["o", "o2"], provider_snapshot={}, content_hash=H),
        "graph.run_finished": dict(id="g", status="succeeded", reason=None,
            candidates=[dict(id="gc", source_outcome_id="o", target_outcome_id="o2", relation_type="overlap", private_hash=H)], content_hash=H),
        "graph.candidate_reviewed": dict(id="gc", status="accepted", relation_id="relation", run_id="g"),
        "coach.settings_saved": dict(enabled=True, enabled_position=3, timezone="UTC", max_calls_per_session=1,
            max_calls_per_day=3, cooldown_minutes=30),
        "coach.signal_recorded": dict(id="sig", kind="cannot_continue", plan_id="p", action_id="a", delegation_id="d",
            session_id="s", answer_kind="discussion", answer_id="turn", source_id="turn", source_revision=1,
            start_offset=0, end_offset=3),
        "coach.signal_corrected": dict(signal_id="sig", operation="exclude"),
        "coach.run_claimed": dict(run_id="cr", scope="global", plan_id=None, trigger="manual", automatic=False,
            batch_key=H, input_hash=H, settings_revision=1, provider_snapshot={}, session_ids=["s"], reserved_day="2026-10-25",
            retry_run_id=None, permission_candidate_id=None, permission_request_id=None, refs=[dict(kind="event", id="event",
                revision=1, action_id="a", session_id="s", delegation_id="d", plan_id="p")], content_hash=H),
        "coach.run_finished": dict(run_id="cr", status="succeeded", reason=None,
            candidates=[dict(id="cc", kind="task", source_keys=[H], target=TARGET)], content_hash=H),
        "coach.run_canceled": dict(run_id="cr", reason="interrupted"),
        "coach.candidate_decided": dict(candidate_id="cc", operation="accept"),
        "verification.artifact_recorded": dict(id="artifact", session_id="s", content_version=1,
            content_hash=H, submission_id="submission", submitted_at=NOW),
        "artifact.purged": dict(id="artifact", artifact_id="artifact", confirmation="PURGE"),
    }
    for event in ("graph.relation_created", "graph.relation_revised"):
        result[event] = dict(id="relation", source_outcome_id="o", target_outcome_id="o2", relation_type="overlap",
            source_kind="manual", candidate_id=None, content_hash=H)
    for event in ("graph.relation_revoked", "graph.relation_purged", "graph.run_canceled", "graph.run_purged",
                  "commitment.run_canceled", "commitment.run_purged"):
        result[event] = dict(id="object")
    for event in ("coach.run_sent", "coach.run_purged"):
        result[event] = dict(run_id="cr")
    return copy.deepcopy(result)


def test_exact_remaining_core_coverage():
    assert SUPPORTED_TYPES == SUPPORTED_EVENT_TYPES - BASE_TYPES
    assert set(payloads()) == SUPPORTED_TYPES


@pytest.mark.parametrize("event", sorted(SUPPORTED_TYPES))
def test_all_historical_shapes_and_unknown_fields_fail_closed(event):
    source = payloads()[event]
    original = copy.deepcopy(source)
    portable = portable_payload(event, source)
    assert source == original
    assert validate_payload(event, portable) == portable
    refs = dependencies(event, portable)
    assert refs == sorted(refs, key=lambda ref: (ref["kind"], ref["object_id"], ref["role"]))
    assert all(ref["kind"].startswith("learning_") and ref["role"] in {"organization", "content"} for ref in refs)
    with pytest.raises(SyncStorageError):
        portable_payload(event, {**source, "api_key": CANARY})
    with pytest.raises(SyncStorageError):
        validate_payload(event, {**portable, "directory_grant": CANARY})


def test_provider_and_local_coach_switch_are_explicit_export_only():
    source = payloads()["coach.run_claimed"]
    source["provider_snapshot"] = dict(provider_profile_id="provider", provider_model_id="model", model_id="history-model",
        layers=[dict(kind="global", id="default", revision="1", override=dict(model=None, timeout_seconds=30, reasoning=None))],
        reasoning_parameters={"reasoning": {"effort": "high"}}, persona={"profile_id": "persona", "version": 1}, max_tokens=None)
    portable = portable_payload("coach.run_claimed", source)
    assert "layers" not in portable["provider_snapshot"]
    assert portable["provider_snapshot"]["model_id"] == "history-model"
    with pytest.raises(SyncStorageError):
        validate_payload("coach.run_claimed", source)
    for section in ("api_key", "credential", "directory_grant", "request_handle"):
        bad = copy.deepcopy(source)
        bad["provider_snapshot"][section] = CANARY
        with pytest.raises(SyncStorageError):
            portable_payload("coach.run_claimed", bad)
    bad = copy.deepcopy(source)
    bad["provider_snapshot"]["layers"][0]["override"]["api_key"] = CANARY
    with pytest.raises(SyncStorageError):
        portable_payload("coach.run_claimed", bad)
    settings = portable_payload("coach.settings_saved", payloads()["coach.settings_saved"])
    assert set(settings) == {"timezone", "max_calls_per_session", "max_calls_per_day", "cooldown_minutes"}
    with pytest.raises(SyncStorageError):
        validate_payload("coach.settings_saved", payloads()["coach.settings_saved"])


@pytest.mark.parametrize("event,path,value", [
    ("organization.task_added", ("task", "api_key"), CANARY),
    ("path.draft_saved", ("data", "nodes", 0, "raw_row"), {"credential": CANARY}),
    ("path.position_selected", ("checkpoint", "anchor_json"), '{"kind":"conversation","api_key":"secret"}'),
    ("commitment.draft_saved", ("items", 0, "source_refs"), [{"kind": "api_key", "id": CANARY, "revision": 1}]),
    ("commitment.draft_saved", ("items", 0, "estimate_min_minutes"), True),
    ("feedback.recorded", ("data", "artifact_version"), True),
    ("coach.run_claimed", ("refs", 0, "kind"), "provider_profile"),
    ("coach.run_finished", ("candidates", 0, "target", "href"), "https://secret.example/?token=" + CANARY),
    ("graph.run_finished", ("candidates", 0, "private_hash"), CANARY),
    ("verification.artifact_recorded", ("content_version",), 2),
    ("artifact.purged", ("content",), CANARY),
])
def test_typed_nested_boundary(event, path, value):
    payload = portable_payload(event, payloads()[event])
    parent = payload
    for key in path[:-1]:
        parent = parent[key]
    parent[path[-1]] = value
    with pytest.raises(SyncStorageError):
        validate_payload(event, payload)


def test_content_dependencies_are_typed_and_new_objects_are_not_self_dependencies():
    payload = payloads()["commitment.draft_saved"]
    payload["items"][0]["source_refs"] = [dict(kind="artifact", id="private-artifact", revision=2)]
    refs = dependencies("commitment.draft_saved", payload)
    assert {"kind": "learning_artifact", "object_id": "private-artifact", "role": "content"} in refs
    assert {"kind": "learning_action", "object_id": "a", "role": "organization"} in refs
    assert not any(ref["kind"] == "learning_commitment_draft" for ref in refs)
    assert dependencies("organization.initialized", payloads()["organization.initialized"]) == []
    refs = dependencies("coach.signal_recorded", payloads()["coach.signal_recorded"])
    assert {"kind": "learning_discussion_turn", "object_id": "turn", "role": "content"} in refs
    assert not any(ref["kind"] == "learning_question_discussion" for ref in refs)


def test_private_content_contracts_reject_unknown_json():
    examples = {
        "plan": dict(title="合成标题", description="合成说明"),
        "path": dict(title="合成路线", node_titles={"n": "合成阶段"}, reason="合成原因"),
        "graph_relation": dict(context_key="context", rationale="reason", uncertainty="", source_refs=[]),
        "graph_candidate": dict(context_key="context", rationale="reason", uncertainty="", source_refs=[]),
        "graph_run": dict(inputs=[dict(id="o", object_description="对象", behavior="行为", context_key="context", kind="atomic", version=1)]),
        "commitment_draft": dict(reason="原因", item_reasons={"i": "原因"}, source_refs=[]),
        "feedback": dict(notes="合成反馈", source_refs=[]),
        "coach_run": dict(inputs=dict(schema_version=1, scope="global", plan_id=None, refs=[], signals=[], actions=[],
            routes=[], arrangements=[], feedback=[], targets=[])),
        "verification_artifact": dict(responses={"q": "合成回答"}, evidence_condition="with_materials",
            help_context=dict(captured_at=NOW, user_report="independent", coverage="same_verification", records=[], independence="not_inferred")),
    }
    for source, body in examples.items():
        assert validate_private(source, body) == body
        with pytest.raises(SyncStorageError):
            validate_private(source, {**body, "raw_row": {"api_key": CANARY}})
    assert set(PRIVATE_SOURCES) == {"learning_plan_private", "learning_path_private", "learning_graph_private",
        "learning_commitment_private", "learning_coach_private", "learning_raw_artifact"}
    for contract in PRIVATE_SOURCES.values():
        assert contract["key"] and contract["fields"] and contract["events"] and contract["tombstone"]


def test_real_commands_generate_portable_events_and_typed_private_bodies(domain_rows):
    from app.core.learning import LearningCore
    from app.core.organization_commands import CreatePlan, CreatePlanTask, CreateModule
    from app.core.path_commands import SavePathDraft, ConfirmPathDecision
    from app.core.learning_paths import review as review_path
    from app.core.commitment_commands import (SaveCommitmentDraft, ConfirmCommitments, StartCommitmentItem,
        RecordSessionFeedback, StartCommitmentRun, FinishCommitmentRun)
    from app.core.commitments import review as review_commitment, input_context
    from app.core.graph_commands import CreateRelation, StartGraphRun
    from app.core.outcome_graph import outcome_input
    from app.core.coach_commands import SaveCoachSettings, ClaimCoachRun, FinishCoachRun
    from app.coach_sources import collect, input_state
    from app.learning_domain import Principal

    core, principal = LearningCore(domain_rows), Principal.user("owner-a")
    plan = core.execute(principal, CreatePlan(title="合成计划"), "plan")["plan_id"]
    core.execute(principal, CreateModule(plan_id=plan, expected_revision=1, title="合成模块"), "module")
    task = core.execute(principal, CreatePlanTask(plan_id=plan, expected_revision=2, action_title="合成任务",
        context_key="context", object_description="合成对象", behavior="合成行为", outcome_context_key="context",
        stop_conditions="合成停止条件"), "task")
    draft = core.execute(principal, SavePathDraft(plan_id=plan, expected_revision=0, expected_organization_revision=3,
        title="合成路线", nodes=[dict(id="n", title="合成阶段", action_ids=[task["action_id"]], outcome_ids=[task["outcome_id"]])],
        entry_node_id="n", current_node_id="n"), "path")
    with domain_rows.transaction() as connection:
        reviewed = review_path(connection, principal.owner_id, plan, draft["draft_id"])
    route = core.execute(principal, ConfirmPathDecision(plan_id=plan, draft_id=draft["draft_id"], expected_draft_revision=reviewed["draft_revision"],
        expected_revision=reviewed["revision"], review_key=reviewed["review_key"]), "path-confirm")
    promise = core.execute(principal, SaveCommitmentDraft(plan_id=plan, expected_revision=0, route_version_id=route["version_id"],
        items=[dict(node_id="n", action_id=task["action_id"], delegation_id=task["delegation_id"])]), "promise")
    with domain_rows.transaction() as connection:
        reviewed = review_commitment(connection, principal.owner_id, plan, promise["draft_id"])
    core.execute(principal, ConfirmCommitments(plan_id=plan, expected_revision=reviewed["revision"], draft_id=promise["draft_id"],
        expected_draft_revision=reviewed["draft_revision"], review_key=reviewed["review_key"]), "promise-confirm")
    item = domain_rows.fetchone("SELECT id FROM learning_commitment_item WHERE plan_id=?", (plan,))[0]
    action_version = domain_rows.fetchone("SELECT version FROM learning_action WHERE id=?", (task["action_id"],))[0]
    session = core.execute(principal, StartCommitmentItem(plan_id=plan, expected_revision=2, item_id=item, expected_action_version=action_version), "start")
    core.execute(principal, RecordSessionFeedback(session_id=session["session_id"], expected_revision=0, notes="合成反馈"), "feedback")
    with domain_rows.transaction() as connection:
        inputs = input_context(connection, principal.owner_id, plan)
    run = core.execute(principal, StartCommitmentRun(plan_id=plan, expected_revision=3, input_hash=inputs["input_hash"], inputs=inputs,
        provider_snapshot={}), "commitment-run")
    core.execute(principal, FinishCommitmentRun(run_id=run["run_id"], expected_revision=1, status="failed", reason="synthetic"), "commitment-finish")
    core.execute(principal, CreateRelation(source_outcome_id="outcome-a", target_outcome_id=task["outcome_id"], relation_type="overlap",
        context_key="context"), "relation")
    with domain_rows.transaction() as connection:
        inputs = [outcome_input(connection, principal.owner_id, identifier) for identifier in ("outcome-a", task["outcome_id"])]
    core.execute(principal, StartGraphRun(outcome_ids=["outcome-a", task["outcome_id"]], inputs=inputs, provider_snapshot={}), "graph")
    core.execute(principal, SaveCoachSettings(enabled=True, timezone="UTC", max_calls_per_session=1, max_calls_per_day=3,
        cooldown_minutes=30, expected_revision=0), "coach-settings")
    with domain_rows.transaction() as connection:
        refs = collect(connection, principal.owner_id, "plan", plan, NOW)
        inputs = input_state(connection, principal.owner_id, "plan", plan, refs)
    core.execute(principal, ClaimCoachRun(run_id="coach-synthetic", scope="plan", plan_id=plan, trigger="manual",
        inputs=inputs, provider_snapshot={}), "coach-run")
    target = inputs["targets"][0]
    core.execute(principal, FinishCoachRun(run_id="coach-synthetic", expected_revision=1, status="succeeded",
        candidates=[dict(title="合成建议", explanation="合成解释", source_refs=inputs["refs"][:1],
            target={name: target[name] for name in ("kind", "plan_id", "action_id", "delegation_id", "object_id")})]), "coach-finish")

    checked = set()
    for event in domain_rows.fetchall("SELECT * FROM learning_event ORDER BY position"):
        if event["event_type"] in SUPPORTED_TYPES:
            portable = portable_payload(event["event_type"], json.loads(event["payload_json"]))
            validate_payload(event["event_type"], portable)
            dependencies(event["event_type"], portable)
            checked.add(event["event_type"])
    assert {"organization.initialized", "path.draft_saved", "commitment.run_started", "feedback.recorded",
            "graph.relation_created", "graph.run_started", "coach.settings_saved", "coach.run_claimed", "coach.run_finished"} <= checked
    for table, by_kind in (("learning_plan_private", {"plan": "plan", "module": "plan"}),
        ("learning_graph_private", {"relation": "graph_relation", "run": "graph_run", "candidate": "graph_candidate"}),
        ("learning_commitment_private", {"draft": "commitment_draft", "run": "commitment_run", "feedback": "feedback"})):
        for row in domain_rows.fetchall("SELECT * FROM " + table):
            validate_private(by_kind[row["kind"]], json.loads(row["content_json"]))
    for row in domain_rows.fetchall("SELECT * FROM learning_path_private"):
        validate_private("path", json.loads(row["content_json"]))
    for row in domain_rows.fetchall("SELECT * FROM learning_coach_private"):
        validate_private("coach_run", json.loads(row["content_json"]))
