"""Assessment transfer uses real service-generated private records, SQL only."""
import copy
import hashlib
import json

import pytest

from app.core.learning import LearningCore
from app.discussion_branches import create_branch
from app.learning_records import LearningRecords
from app.learning_storage import open_learning_database
from app.practice import PracticeAnswer, PracticeCreate, PracticeRun, PracticeService
from app.question_discussion import QuestionDiscussionService
from app.sync_assessment import (dependencies, project, represented_objects, required_blobs,
                                  snapshot, validate_payload, _provider_snapshot)
from app.sync_canonical import encode
from app.sync_storage import SyncStorageError, install_sync_schema
from app.verification_help import record_solution_display
from test_learning_verifications import (CHALLENGE, IDENTITY, PASS, create_context,
                                         for_material, response_transport, verification_service)
from test_practice import proposal


PORTABLE = "portable-owner"
TARGET = "receiver-owner"
NOW = "2026-10-25T09:00:00Z"


def test_discussion_preparation_checkpoint_is_device_local():
    exported = _provider_snapshot({
        'source_digest': 'a' * 64,
        'current_state_revision': 4,
        'preparation': {'version': 1, 'history_selection_completed': True,
            'sources_registered': True, 'presentation_decision_completed': True, 'response_ready': True},
    })
    assert exported == {}


@pytest.fixture
def worlds(tmp_path):
    source = open_learning_database(tmp_path / "assessment-source.sqlite3")
    target = open_learning_database(tmp_path / "assessment-target.sqlite3")
    for db, owner in ((source, IDENTITY["id"]), (target, TARGET)):
        install_sync_schema(db)
        with db.transaction() as c:
            for identifier in (owner, "unrelated-owner"):
                c.execute("INSERT INTO local_identity VALUES (?,?,?,?,?,?)", (identifier, identifier + "-device", "Synthetic", "UTC", NOW, NOW))
            c.execute("INSERT INTO sync_owner_map VALUES (?,?)", (owner, PORTABLE))
    yield source, target
    source.close()
    target.close()


def packet(kind, body):
    raw = encode(body)
    return dict(workspace_id="synthetic-workspace", kind=kind, object_id=body["id"], schema_version=1,
                parents=[], operation="put", payload=dict(sha256=hashlib.sha256(raw).hexdigest(), byte_length=len(raw), codec="json"),
                refs=[], lineage=[], origin_device_id="synthetic-source", created_at=NOW)


def capture(db, kind, identifier):
    with db.transaction() as c:
        body = snapshot(c, kind, identifier, PORTABLE)
    assert body is not None
    return packet(kind, body), body


def apply(db, revision, body):
    with db.transaction() as c:
        project(c, revision, body, TARGET, lambda _: pytest.fail("Typed assessment content is inline"))


def seed_dependencies(source, target):
    """Fixture only: stand in for previously synchronized Core dependencies.

    Real foreign keys remain enabled. These are never assessment wire rows and
    are not part of the adapter's ownership or production projection scope.
    """
    with target.transaction() as c:
        for table in ("learning_outcome", "learning_action", "learning_delegation", "learning_contract_version",
                      "learning_session", "learning_command", "learning_event", "learning_stream_head",
                      "learning_projection_position", "learning_raw_artifact", "learning_artifact"):
            for row in source.fetchall(f"SELECT * FROM {table}"):
                values = dict(row)
                if "position" in values:
                    values.pop("position")
                if "owner_id" in values:
                    values["owner_id"] = TARGET
                c.execute(f"INSERT INTO {table} ({','.join(values)}) VALUES ({','.join('?' for _ in values)})", tuple(values.values()))


async def verification(db, *, linked=False):
    context = create_context(db, start=linked)
    service = verification_service(db, [CHALLENGE, PASS])
    current = await service.start(IDENTITY, {**context, "mode": "ai_challenge"}, "assessment-start")
    current = await service.submit(IDENTITY, current["id"], dict(responses={"q1": "合成原始作答"}, request_key="answer", evidence_condition="independent"))
    current = await service.evaluate(IDENTITY, current["id"], current["latest_submission_id"], "evaluate")
    return service, current


@pytest.mark.asyncio
async def test_service_history_projects_between_owners_idempotently_without_execution(worlds, monkeypatch):
    source, target = worlds
    service, current = await verification(source, linked=True)
    record_solution_display(service, IDENTITY, current["id"], current["evaluation"]["id"], "q1")
    service.confirm(IDENTITY, current["id"], current["latest_submission_id"], current["evaluation"]["id"])
    discussions = QuestionDiscussionService(service)
    discussion = discussions.create(IDENTITY, current["id"], current["latest_submission_id"], "q1", "discussion")
    service.transport = response_transport(['{"history_query":null}', "合成讨论正文"])
    discussion = await discussions.send(IDENTITY, discussion["id"], "合成追问", "turn")
    discussions.record_help_display(IDENTITY, discussion["id"], discussion["turns"][0]["id"], 3)
    branch = create_branch(discussions, IDENTITY, discussion["id"], discussion["turns"][0]["id"], "branch")
    practice = PracticeService(service)
    service.transport = response_transport([proposal("", "合成原始作答")])
    row = await practice.create(IDENTITY, current["id"], PracticeCreate(submission_id=current["latest_submission_id"], evaluation_id=current["evaluation"]["id"], question_id="q1", request_key="practice"))
    practice.choose(IDENTITY, row["id"], "start")
    row = practice.submit(IDENTITY, row["id"], PracticeAnswer(answer="合成练习答案", request_key="attempt", evidence_condition="independent"))
    service.transport = response_transport([json.dumps(dict(text="合成提示")), json.dumps(dict(assessment="meets", feedback="合成意见", answer_quote="练习答案", remaining=[], next_step="保留本次结果"))])
    row = await practice.run(IDENTITY, row["id"], PracticeRun(kind="hint", request_key="hint"))
    row = practice.display(IDENTITY, row["id"], row["runs"][0]["id"])
    row = await practice.run(IDENTITY, row["id"], PracticeRun(kind="evaluation", attempt_id=row["attempts"][0]["id"], request_key="opinion"))
    packets = [capture(source, kind, identifier) for kind, identifier in (
        ("verification", current["id"]), ("question_discussion", discussion["id"]),
        ("question_discussion", branch["id"]), ("targeted_practice", row["id"]))]
    seed_dependencies(source, target)
    original = copy.deepcopy(packets)
    before = [tuple(row) for row in target.fetchall("SELECT * FROM learning_event")]
    monkeypatch.setattr(LearningCore, "execute", lambda *_: pytest.fail("No commands on reception"))
    monkeypatch.setattr("app.providers.build_provider", lambda *_args, **_kwargs: pytest.fail("No model on reception"))
    monkeypatch.setattr("app.verification.build_provider", lambda *_args, **_kwargs: pytest.fail("No model on reception"))
    monkeypatch.setattr("app.practice.build_provider", lambda *_args, **_kwargs: pytest.fail("No model on reception"))
    monkeypatch.setattr("app.question_discussion.build_provider", lambda *_args, **_kwargs: pytest.fail("No model on reception"))
    for revision, body in packets:
        validate_payload(revision, body)
        assert required_blobs(revision, body) == []
        apply(target, revision, body)
        apply(target, revision, body)
        assert capture(target, revision["kind"], body["id"])[1] == body
    assert packets == original
    assert [tuple(row) for row in target.fetchall("SELECT * FROM learning_event")] == before
    assert target.fetchone("PRAGMA foreign_key_check") is None
    verification_body = packets[0][1]
    assert "服务端评估依据" in json.dumps(verification_body, ensure_ascii=False)
    assert verification_body["submissions"][0]["content"]["responses"] == {"q1": "合成原始作答"}
    stored = target.fetchone("SELECT content_json FROM learning_verification_submission")[0]
    assert stored == "{}"
    target_service = verification_service(target, [])
    detail = LearningRecords(target_service).detail({**IDENTITY, "id": TARGET}, current["id"])
    assert detail["content"]["responses"]["q1"] == "合成原始作答"
    assert "服务端评估依据" not in json.dumps(detail, ensure_ascii=False)
    assert "SYNTHETIC_HIDDEN_GUIDANCE" in json.dumps(packets[-1][1])
    assert target.fetchone("SELECT status FROM learning_action")[0] == "completed"
    assert target.fetchone("SELECT status FROM learning_practice")[0] == "started"
    assert ("learning_artifact", verification_body["submissions"][0]["artifact_id"], "content") in dependencies("verification", verification_body)
    branch_refs = dependencies("question_discussion", packets[2][1])
    assert ("learning_question_discussion", discussion["id"], "content") in branch_refs
    assert ("learning_discussion_turn", discussion["turns"][0]["id"], "content") in branch_refs
    assert ("learning_verification_submission", current["latest_submission_id"]) in represented_objects("verification", verification_body)


@pytest.mark.asyncio
async def test_explicit_provider_filters_and_unknown_fields_fail_closed(worlds):
    source, _ = worlds
    service, current = await verification(source)
    row = source.fetchone("SELECT provider_snapshot_json FROM learning_verification_evaluation")
    provider = json.loads(row[0])
    provider.update(provider_profile_id="LOCAL_PROVIDER", provider_config_version=5, timeout_seconds=77,
                    credential={"ref": "LOCAL_SECRET_REF", "version": 1},
                    model_override={"model": {"provider_profile_id": "LOCAL_PROVIDER", "provider_model_id": "LOCAL_MODEL"}},
                    model_control={"provider_profile_id": "LOCAL_PROVIDER", "provider_model_id": "LOCAL_MODEL",
                                   "timeout_seconds": 77, "sources": {"model": {"kind": "conversation", "id": "LOCAL_INHERITANCE"}}, "layers": []})
    provider["next_suggestion"] = dict(job_id="LOCAL_JOB", context_key="synthetic", status="ready", created_at=NOW,
        finished_at=NOW, content="合成后续建议", model_config=copy.deepcopy(provider["model_control"]))
    with source.transaction() as c:
        c.execute("UPDATE learning_verification_evaluation SET provider_snapshot_json=?", (json.dumps(provider),))
    revision, body = capture(source, "verification", current["id"])
    wire = encode(body)
    assert all(value not in wire for value in (b"LOCAL_PROVIDER", b"LOCAL_MODEL", b"LOCAL_SECRET_REF", b"LOCAL_INHERITANCE", b"LOCAL_JOB", b"timeout_seconds"))
    assert body["evaluations"][0]["provider_snapshot"]["model"] == "verification-model"
    for mutate in (
        lambda value: value["state"].update(api_key="FORBIDDEN_SECRET"),
        lambda value: value["submissions"][0]["content"].update(cookie="FORBIDDEN_SECRET"),
        lambda value: value["evaluations"][0]["provider_snapshot"].update(provider_profile_id="LOCAL_PROVIDER"),
        lambda value: value["evaluations"][0]["provider_snapshot"].update(api_key="FORBIDDEN_SECRET"),
        lambda value: value["evaluations"][0]["provider_snapshot"].update(provider={"id": "LOCAL_PROVIDER"}),
    ):
        altered = copy.deepcopy(body)
        mutate(altered)
        with pytest.raises(SyncStorageError) as error:
            validate_payload(packet("verification", altered), altered)
        assert "FORBIDDEN_SECRET" not in str(error.value)
    provider["new_unclassified_field"] = {"content": "PRIVATE"}
    with source.transaction() as c:
        c.execute("UPDATE learning_verification_evaluation SET provider_snapshot_json=?", (json.dumps(provider),))
    with pytest.raises(SyncStorageError, match="snapshot"):
        capture(source, "verification", current["id"])


def test_historical_source_message_ids_are_content_dependencies():
    from app.sync_assessment import _snapshot_dependencies
    assert ("message", "synthetic-main-message", "content") in _snapshot_dependencies({"source_history_message_ids": ["synthetic-main-message"]})


@pytest.mark.asyncio
async def test_user_material_private_fields_and_schema_columns_are_explicit(worlds):
    source, target = worlds
    context = create_context(source, start=False)
    service = verification_service(source, [for_material(PASS)])
    current = await service.start(IDENTITY, {**context, "mode": "user_material"}, "material")
    current = await service.submit(IDENTITY, current["id"], dict(material="合成参考材料", learner_work="合成学习者过程", request_key="material-answer"))
    current = await service.evaluate(IDENTITY, current["id"], current["latest_submission_id"], "material-eval")
    revision, body = capture(source, "verification", current["id"])
    seed_dependencies(source, target)
    apply(target, revision, body)
    assert capture(target, "verification", current["id"])[1] == body
    assert body["submissions"][0]["content"]["material"] == "合成参考材料"
    assert body["submissions"][0]["content"]["learner_work"] == "合成学习者过程"
    with source.transaction() as c:
        c.execute("ALTER TABLE learning_verification ADD COLUMN unclassified_future_field TEXT")
    with pytest.raises(SyncStorageError, match="unclassified_columns"):
        capture(source, "verification", current["id"])


@pytest.mark.asyncio
async def test_active_execution_is_deferred_and_received_active_state_rejected(worlds):
    source, _ = worlds
    _, current = await verification(source)
    revision, body = capture(source, "verification", current["id"])
    with source.transaction() as c:
        c.execute("UPDATE learning_verification_evaluation SET status='running',result_json=NULL,finished_at=NULL")
        assert snapshot(c, "verification", current["id"], PORTABLE) is None
    altered = copy.deepcopy(body)
    altered["evaluations"][0]["status"] = "running"
    with pytest.raises(SyncStorageError):
        validate_payload(packet("verification", altered), altered)
    with pytest.raises(SyncStorageError, match="payload_digest"):
        changed = copy.deepcopy(body)
        changed["state"]["request_key"] += "changed"
        validate_payload(revision, changed)


@pytest.mark.asyncio
async def test_owner_dependency_immutability_and_purge_boundaries(worlds):
    source, target = worlds
    service, current = await verification(source, linked=True)
    service.confirm(IDENTITY, current["id"], current["latest_submission_id"], current["evaluation"]["id"])
    revision, body = capture(source, "verification", current["id"])
    with pytest.raises(SyncStorageError, match="dependency_missing"):
        apply(target, revision, body)
    assert target.fetchone("SELECT 1 FROM learning_verification") is None
    seed_dependencies(source, target)
    altered = copy.deepcopy(body)
    altered["owner_id"] = "other-workspace-owner"
    with pytest.raises(SyncStorageError, match="owner_mismatch"):
        apply(target, packet("verification", altered), altered)
    # Historical 022/023 rows can acquire an artifact binding later. The
    # submitted answer stays immutable while its original storage is linked.
    unlinked = copy.deepcopy(body)
    unlinked["submissions"][0]["artifact_id"] = None
    apply(target, packet("verification", unlinked), unlinked)
    apply(target, revision, body)
    altered = copy.deepcopy(body)
    altered["evaluations"][0]["result"]["feedback"] = "rewrite historical judgment"
    with pytest.raises(SyncStorageError, match="immutable_content"):
        apply(target, packet("verification", altered), altered)
    assert json.loads(target.fetchone("SELECT result_json FROM learning_verification_evaluation")[0])["feedback"] != "rewrite historical judgment"
    target_service = verification_service(target, [])
    target_service.purge({**IDENTITY, "id": TARGET}, current["id"])
    with pytest.raises(SyncStorageError, match="purged_content"):
        apply(target, revision, body)
    service.purge(IDENTITY, current["id"])
    with pytest.raises(SyncStorageError, match="purged_content"):
        capture(source, "verification", current["id"])


@pytest.mark.asyncio
@pytest.mark.parametrize("policy", [
    {"policy_time": None, "policy_query": None},
    {"policy_time": "LOCAL_POLICY_TIME", "policy_query": "LOCAL_POLICY_QUERY"},
])
async def test_discussion_executor_is_local_across_export_import_and_reimport(worlds, policy):
    source, target = worlds
    service, current = await verification(source)
    discussions = QuestionDiscussionService(service)
    discussion = discussions.create(IDENTITY, current["id"], current["latest_submission_id"], "q1", "discussion")
    service.transport = response_transport(['{"history_query":null}', "portable discussion answer"])
    discussion = await discussions.send(IDENTITY, discussion["id"], "portable question", "turn")
    turn_id = discussion["turns"][0]["id"]
    legacy = capture(source, "question_discussion", discussion["id"])[1]
    executor = {"kind": "deepseek_core", "version": 1, **policy}
    saved = json.loads(source.fetchone("SELECT provider_snapshot_json FROM learning_discussion_turn WHERE id=?", (turn_id,))[0])
    saved.update(attempt_id="LOCAL_ATTEMPT", executor=executor)
    with source.transaction() as c:
        c.execute("UPDATE learning_discussion_turn SET provider_snapshot_json=? WHERE id=?", (json.dumps(saved), turn_id))

    revision, body = capture(source, "question_discussion", discussion["id"])
    assert body == legacy  # Snapshots predating durable discussion remain portable.
    wire = encode(body)
    assert all(value not in wire for value in (b'"executor"', b'"attempt_id"', b"LOCAL_", b"policy_time", b"policy_query"))
    assert json.loads(source.fetchone("SELECT provider_snapshot_json FROM learning_discussion_turn WHERE id=?", (turn_id,))[0]) == saved
    seed_dependencies(source, target)
    apply(target, *capture(source, "verification", current["id"]))
    apply(target, revision, body)
    apply(target, revision, body)
    imported = json.loads(target.fetchone("SELECT provider_snapshot_json FROM learning_discussion_turn WHERE id=?", (turn_id,))[0])
    assert imported == body["turns"][0]["provider_snapshot"]
    for local_fields in ({"executor": executor}, {"attempt_id": "FOREIGN_ATTEMPT"}, {"policy_query": "FOREIGN_POLICY"}):
        altered = copy.deepcopy(body)
        altered["turns"][0]["provider_snapshot"].update(local_fields)
        with pytest.raises(SyncStorageError, match="private_snapshot|snapshot"):
            apply(target, packet("question_discussion", altered), altered)
    assert json.loads(target.fetchone("SELECT provider_snapshot_json FROM learning_discussion_turn WHERE id=?", (turn_id,))[0]) == imported
    with source.transaction() as c:
        project(c, revision, body, IDENTITY["id"], lambda _: pytest.fail("No execution on reimport"))
    assert json.loads(source.fetchone("SELECT provider_snapshot_json FROM learning_discussion_turn WHERE id=?", (turn_id,))[0]) == imported
    assert capture(source, "question_discussion", discussion["id"])[1] == legacy
    assert source.fetchone("PRAGMA foreign_key_check") is None
    assert target.fetchone("PRAGMA foreign_key_check") is None


@pytest.mark.asyncio
async def test_discussion_executor_requires_exact_supported_local_shape(worlds):
    source, _ = worlds
    service, current = await verification(source)
    discussions = QuestionDiscussionService(service)
    discussion = discussions.create(IDENTITY, current["id"], current["latest_submission_id"], "q1", "discussion")
    service.transport = response_transport(['{"history_query":null}', "answer"])
    discussion = await discussions.send(IDENTITY, discussion["id"], "question", "turn")
    turn_id = discussion["turns"][0]["id"]
    saved = json.loads(source.fetchone("SELECT provider_snapshot_json FROM learning_discussion_turn WHERE id=?", (turn_id,))[0])
    executor = {"kind": "deepseek_core", "version": 1, "policy_time": None, "policy_query": None}
    invalid = [None, [], {}, executor | {"kind": "foreign"}, executor | {"version": 2},
               executor | {"version": True}, executor | {"version": "1"},
               executor | {"policy_time": 1}, executor | {"policy_query": []},
               executor | {"credential": "FORBIDDEN_SECRET"},
               {key: value for key, value in executor.items() if key != "policy_query"}]
    for value in invalid:
        with source.transaction() as c:
            c.execute("UPDATE learning_discussion_turn SET provider_snapshot_json=? WHERE id=?",
                      (json.dumps(saved | {"executor": value}), turn_id))
        with pytest.raises(SyncStorageError) as error:
            capture(source, "question_discussion", discussion["id"])
        assert "FORBIDDEN_SECRET" not in str(error.value)
