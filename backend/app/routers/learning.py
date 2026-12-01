from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field

from fastapi.responses import StreamingResponse

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status

from ..conversations import ConversationError
from ..verification import VERIFICATION_FAILURE_MESSAGES
from ..learning_setup import SETUP_FAILURE_MESSAGES
from ..study_tool_client import study_tool_client
from ..dependencies import (
    agent_runtime,
    current_identity,
    evidence_event_service,
    evidence_provider_service,
    evidence_service,
    measurement_service,
    learning_service,
    learning_setup_service,
    review_service,
    state_derivation_service,
    verification_service,
)
from ..learning_domain import DomainError
from ..goal_lifecycle import goal_review
from ..core.commands import ChangeGoalStatus
from ..learning_room import LearningRoomService
from ..learning_position import LearningPositionService
from ..learning_records import LearningRecords
from ..outcome_review import OutcomeReview
from ..completion import CompletionService, CompletionRequest, CompletionReviewRequest, CompletionResponseRequest
from ..managed_purge import ManagedPurge
from ..question_discussion import QuestionDiscussionService
from ..schemas import QuestionDiscussionCreateRequest, QuestionDiscussionMessageRequest, DiscussionBranchRequest
from ..schemas import HelpDisplayRequest, TeachingAttemptCorrectionRequest, LearningObservationCorrectionRequest
from ..verification_help import record_solution_display
from ..schemas import (
    AgentPermissionDenyRequest,
    EvidenceAnalysisRequest,
    EvidenceHumanReviewRequest,
    EvidenceSupplementalVerificationRequest,
    EvidenceProviderSelectionRequest,
    EvidenceClaimReviewRequest,
    EvidenceBatchReviewRequest,
    DerivedStateRecalculateRequest,
    AgentPermissionRequestCreate,
    AgentPermissionRevokeRequest,
    ArtifactLifecycleRequest,
    ArtifactPurgeRequest,
    LearningActionCreateRequest,
    LearningArtifactCorrectRequest,
    LearningArtifactSaveRequest,
    LearningDelegationCreateRequest,
    LearningOutcomeCreateRequest,
    LearningSetupConfirmRequest,
    LearningSetupDraftRequest,
    LearningSessionEndRequest,
    LearningSessionStartRequest,
    LearningVerificationStartRequest,
    LearningVerificationSubmitRequest,
    LearningVerificationEvaluateRequest,
    LearningVerificationConfirmRequest,
    LearningVerificationPurgeRequest,
    LearningRoomConversationRequest,
    LearningPositionRequest,
    LearningPositionCorrectionRequest,
)

def _private_response(response: Response):
    response.headers['Cache-Control'] = 'no-store'


router = APIRouter(prefix="/api/learning", dependencies=[Depends(_private_response)])


def _raise_learning_error(error: DomainError) -> None:
    messages = {
        "goal_not_active": "这个目标已收尾或暂停，请先在学习计划中重新开启目标。",
        "goal_review_changed": "目标下的任务或会话已变化，请刷新收尾信息后重新确认。",
        "goal_invalid_transition": "目标状态已变化，请刷新后选择可用操作。",
        "delayed_invalid_time": "请选择有效的日期、时间和时区。",
        "delayed_standard_unavailable": "这份回访标准当前不可用，请保留答案后联系维护者。",
        "delayed_source_unavailable": "关联的产出或已批准标准当前不可用。",
        "delayed_stale_answer": "作答已保存或已在另一处更新，请刷新后继续。",
        "delayed_not_started": "请先开始这次回访，再保存作答。",
        "delayed_incomplete_answer": "请完成本组所有匹配判断后提交。",
        "delayed_not_submitted": "请先保存完整作答，再检查或查看结果。",
        "delayed_schedule_unavailable": "请先保存并检查初次作答；已完成的回访不能再次安排。",
        "delayed_too_early": "回访时间须晚于现在，且距初次作答至少24小时。",
        "delayed_not_due": "这次回访尚未到期，请在安排的时间开始。",
        "practice_source_unavailable": "原题、作答或复核依据当前不可用，暂不能继续这项补练。",
        "practice_objection_required": "请先说明你对原反馈的具体疑问。",
        "practice_recheck_required": "请先复核有争议的反馈，再选择是否出练习。",
        "practice_state_conflict": "请先开始这项练习；刷新可查看已保存进度。",
        "practice_busy": "这项练习正在处理，请等待已有结果。",
        "position_answer_pending": "等这次回答结束后再整理位置。",
        "position_changed": "位置记录已更新，请重新打开学习安排后再试。",
        "position_provider_unavailable": "当前对话模型不可用，可以先手动记录位置。",
        "position_generation_failed": "AI整理失败，请稍后重试；也可以直接手动记录。",
        "position_format_invalid": "AI未返回可用的位置概括，可以重试或手动记录。",
        "position_canceled": "已取消整理。",
        "discussion_busy": "这段讨论正在回答，请等待结果或稍后回来。问题已保存。",
        "permission_denied": "当前身份无权访问或修改这条学习事实",
        "permission_request_not_pending": "权限申请已过期或已处理",
        "not_found": "学习事实不存在",
        "version_conflict": "学习事实已更新，请刷新后重试",
        "session_not_running": "学习会话不在进行中",
        "session_already_running": "已有进行中的学习会话",
        "event_integrity_failed": "事实事件校验失败",
        "event_chain_invalid": "事实事件链校验失败",
        "event_gap": "事实事件存在缺口",
        "event_version_unsupported": "事实事件版本不受支持",
        "projection_version_unsupported": "投影版本不受支持",
        "projection_rebuild_incomplete": "事实投影重建不完整",
        "artifact_source_missing": "缺少不可变原始产出",
        "artifact_not_eligible": "原始产出不可用于证据分析",
        "claim_not_candidate": "只有候选主张可以执行该复核动作",
        "claim_not_qualifying": "该主张不满足标准的证据配方",
        "claim_review_invalid_transition": "当前主张状态不支持该复核动作",
        "claim_review_conflict": "主张状态已变化，请刷新后重试",
        "replacement_claim_required": "替代主张必须指定替代关系",
        "replacement_claim_invalid": "替代主张必须属于同一标准和维度",
        "batch_claims_not_homogeneous": "批量采纳的主张必须属于同一标准",
        "artifact_not_visible": "产出当前不可见，不能执行该操作",
        "artifact_not_soft_deleted": "只有普通删除的产出可以恢复",
        "artifact_not_eligible": "产出当前不可撤回",
        "artifact_already_purged": "产出已彻底删除",
        "evidence_event_chain_invalid": "证据事件链校验失败",
        "evidence_event_version_unsupported": "证据事件版本不受支持",
        "evidence_event_integrity_failed": "证据事件完整性校验失败",
        "evidence_event_type_unsupported": "证据事件类型不受支持",
        "evidence_event_payload_invalid": "证据事件内容结构无效",
        "idempotency_conflict": "同一幂等键对应了不同请求",
        "discussion_regeneration_required": "请刷新页面，使用回答下方的重新生成按钮。",
        "invalid_idempotency_key": "幂等键不合法",
        "criterion_not_approved": "达成标准未通过审核",
        "criterion_out_of_scope": "达成标准不适用于当前成果",
        "criterion_unavailable": "达成标准已失效",
        "criterion_invalid_recipe": "达成标准配方不合法",
        "plan_not_active": "这个计划当前不可添加任务，请选择活动计划。",
        "action_not_open": "学习行动不在待执行状态",
        "delegation_not_startable": "学习委托当前不能开始新的学习会话",
        "command_unsupported": "不支持的学习命令",
        "criterion_outcome_required": "选择达成标准时必须使用对应的标准成果",
        "criterion_outcome_mismatch": "所选成果与达成标准不匹配",
        "verification_provider_unavailable": "当前没有可用的 AI 验证提供方",
        "verification_generation_failed": "AI 验证题目生成失败，请稍后重试",
        "verification_evaluation_failed": "AI 验证评估失败，答案已保留，请稍后重试",
        "verification_invalid": "AI 返回的验证结构不完整，请重试",
        "verification_response_required": "请完成所有验证题目后再提交",
        "verification_material_required": "请先粘贴或上传本次验证材料",
        "verification_scope_invalid": "验证对象与学习任务不匹配",
        "verification_state_conflict": "验证状态已经被另一项提交更新，请刷新后重试",
        "verification_contract_changed": "本次验证的学习约定已变更，请按新约定重新开始验证",
        "verification_already_completed": "本次验证已完成，请先复核下一步学习安排",
        "verification_not_ready": "验证与停止条件尚未全部通过，暂时不能确认完成",
        "completion_already_recorded": "本次委托已记录完成，请刷新查看；原验证记录仍保留",
        "completion_content_deleted": "完成记录的内容已删除，不能继续审查或写入回应",
        "completion_material_required": "请先在完成记录中附上需要审阅的材料",
        "verification_learner_work_required": "请单独提交自己的过程、理解或项目结果；参考材料不作为能力证据",
        "verification_session_required": "缺少真实学习会话关联，当前记录不能接入证据链",
        "verification_submission_immutable": "验证提交不可更正，请在验证页提交新的作答",
        "verification_independent_evidence_required": "当前已审核标准要求独立作答；本次有资料或提示帮助的产出保留，但不作为独立能力证据",
    }
    messages.update(VERIFICATION_FAILURE_MESSAGES)
    messages.update({
        'image_model_unverified': '当前模型的图片输入能力尚未确认，请在「默认模型和提示词」配置可用的默认 OCR 模型，或切换到支持图片的模型。',
        'image_model_unsupported': '当前模型不支持图片，请在「默认模型和提示词」配置可用的默认 OCR 模型，或切换到支持图片的模型。',
    })
    messages.update(SETUP_FAILURE_MESSAGES)
    raise HTTPException(
        status_code=error.status,
        detail={
            "kind": error.code,
            "message": messages.get(error.code, "学习事实操作失败"),
        },
    ) from error


@router.get("/state")
def learning_state(
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    return learning_service(request).overview(identity)


class GoalStatusRequest(BaseModel):
    status: Literal['completed', 'paused', 'archived', 'active']
    expected_version: int = Field(ge=1)
    review_key: str
    idempotency_key: str


@router.get('/goals/{goal_id}/review')
def review_learning_goal(goal_id: str, request: Request, identity=Depends(current_identity)):
    service = learning_service(request)
    principal = service.principal(identity)
    try:
        with service.database.transaction() as connection:
            return goal_review(connection, principal.owner_id, goal_id)
    except DomainError as error:
        _raise_learning_error(error)


@router.post('/goals/{goal_id}/status')
def change_learning_goal_status(goal_id: str, payload: GoalStatusRequest, request: Request,
                                identity=Depends(current_identity)):
    service = learning_service(request)
    try:
        return service.core.execute(service.principal(identity), ChangeGoalStatus(
            goal_id=goal_id, **payload.model_dump(exclude={'idempotency_key'})), payload.idempotency_key)
    except DomainError as error:
        _raise_learning_error(error)


@router.post("/setup/draft")
async def learning_setup_draft(
    payload: LearningSetupDraftRequest,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    try:
        return await learning_setup_service(request).draft(identity, payload.intent)
    except DomainError as error:
        _raise_learning_error(error)


@router.post("/setup/confirm", status_code=status.HTTP_201_CREATED)
def confirm_learning_setup(
    payload: LearningSetupConfirmRequest,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    try:
        return learning_setup_service(request).confirm(
            identity,
            payload.model_dump(exclude={"idempotency_key"}, mode="json"),
            payload.idempotency_key,
        )
    except DomainError as error:
        _raise_learning_error(error)


@router.post("/actions", status_code=status.HTTP_201_CREATED)
def create_learning_action(
    payload: LearningActionCreateRequest,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    service = learning_service(request)
    try:
        return service.create_action(
            identity,
            payload.model_dump(exclude={"idempotency_key"}, mode="json"),
            payload.idempotency_key,
        )
    except DomainError as error:
        _raise_learning_error(error)


@router.post("/outcomes", status_code=status.HTTP_201_CREATED)
def create_learning_outcome(
    payload: LearningOutcomeCreateRequest,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    service = learning_service(request)
    try:
        return service.create_outcome(
            identity,
            payload.model_dump(exclude={"idempotency_key"}, mode="json"),
            payload.idempotency_key,
        )
    except DomainError as error:
        _raise_learning_error(error)


@router.post("/delegations", status_code=status.HTTP_201_CREATED)
def create_learning_delegation(
    payload: LearningDelegationCreateRequest,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    service = learning_service(request)
    try:
        return service.create_delegation(
            identity,
            payload.model_dump(exclude={"idempotency_key"}, mode="json"),
            payload.idempotency_key,
        )
    except DomainError as error:
        _raise_learning_error(error)


@router.post("/sessions", status_code=status.HTTP_201_CREATED)
def start_learning_session(
    payload: LearningSessionStartRequest,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    service = learning_service(request)
    try:
        return service.start_session(
            identity,
            payload.model_dump(exclude={"idempotency_key"}, mode="json"),
            payload.idempotency_key,
        )
    except DomainError as error:
        _raise_learning_error(error)


@router.post("/sessions/{session_id}/end")
def end_learning_session(
    session_id: str,
    payload: LearningSessionEndRequest,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    service = learning_service(request)
    try:
        return service.end_session(
            identity,
            {
                "session_id": session_id,
                **payload.model_dump(exclude={"idempotency_key"}, mode="json"),
            },
            payload.idempotency_key,
        )
    except DomainError as error:
        _raise_learning_error(error)


@router.post("/verifications", status_code=status.HTTP_201_CREATED)
async def start_learning_verification(
    payload: LearningVerificationStartRequest,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    try:
        return await verification_service(request).start(
            identity,
            payload.model_dump(exclude={"request_key"}, mode="json"),
            payload.request_key,
        )
    except DomainError as error:
        _raise_learning_error(error)


@router.get("/sessions/{session_id}/room")
def get_learning_room(session_id: str, request: Request, identity: dict[str, Any] = Depends(current_identity)):
    try:
        return LearningRoomService(learning_service(request), request.app.state.conversations).get(identity, session_id)
    except DomainError as error:
        _raise_learning_error(error)


@router.get("/sessions/{session_id}/room/position")
def get_learning_position(session_id: str, conversation_id: str, message_id: str,
                          request: Request, identity: dict[str, Any] = Depends(current_identity)):
    try:
        return LearningPositionService(learning_service(request), request.app.state.conversations).get(
            identity, session_id, conversation_id, message_id)
    except DomainError as error:
        _raise_learning_error(error)


@router.put("/sessions/{session_id}/room/position")
def correct_learning_position(session_id: str, payload: LearningPositionCorrectionRequest,
                              request: Request, identity: dict[str, Any] = Depends(current_identity)):
    try:
        return LearningPositionService(learning_service(request), request.app.state.conversations).save(
            identity, session_id, payload.conversation_id, payload.message_id, payload.expected_revision,
            {"current": payload.current, "next": payload.next})
    except DomainError as error:
        _raise_learning_error(error)


@router.post("/sessions/{session_id}/room/position/generate")
async def generate_learning_position(session_id: str, payload: LearningPositionRequest,
                                     request: Request, identity: dict[str, Any] = Depends(current_identity)):
    try:
        return await LearningPositionService(
            learning_service(request), request.app.state.conversations,
            transport=request.app.state.learning_setup.transport,
        ).generate(identity, session_id, payload.conversation_id, payload.message_id,
                   payload.expected_revision, request.is_disconnected)
    except DomainError as error:
        _raise_learning_error(error)


@router.post("/sessions/{session_id}/room/entered")
def record_learning_room_entry(session_id: str, request: Request, identity: dict[str, Any] = Depends(current_identity)):
    from ..continuity import record_usage
    service = learning_service(request)
    principal = service.principal(identity)
    with service.database.transaction(immediate=True) as connection:
        session = connection.execute("SELECT s.*, d.action_id FROM learning_session s JOIN learning_delegation d ON d.owner_id=s.owner_id AND d.id=s.delegation_id WHERE s.owner_id=? AND s.id=?", (principal.owner_id, session_id)).fetchone()
        if session is None:
            _raise_learning_error(DomainError('not_found', 404))
        record_usage(connection, principal.owner_id, 'entered', f'room-entered:{session_id}', action_id=session['action_id'], delegation_id=session['delegation_id'], session_id=session_id)
        for setup in connection.execute("SELECT DISTINCT review_id FROM learning_usage_event WHERE owner_id=? AND action_id=? AND kind IN ('setup_ai','setup_manual') AND review_id IS NOT NULL", (principal.owner_id, session['action_id'])).fetchall():
            for kind in ('started', 'entered'):
                record_usage(connection, principal.owner_id, kind, f"setup-{kind}:{setup['review_id']}:{session_id}", review_id=setup['review_id'], action_id=session['action_id'], delegation_id=session['delegation_id'], session_id=session_id)
    return {'recorded': True}


@router.put("/sessions/{session_id}/room")
def select_learning_room_conversation(
    session_id: str, payload: LearningRoomConversationRequest, request: Request,
    identity: dict[str, Any] = Depends(current_identity),
):
    try:
        return LearningRoomService(learning_service(request), request.app.state.conversations).select(identity, session_id, payload.conversation_id)
    except DomainError as error:
        _raise_learning_error(error)


@router.post("/verifications/{verification_id}/submit")
async def submit_learning_verification(
    verification_id: str,
    payload: LearningVerificationSubmitRequest,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    try:
        return await verification_service(request).submit(
            identity,
            verification_id,
            payload.model_dump(mode="json"),
        )
    except DomainError as error:
        _raise_learning_error(error)


@router.get("/verifications")
def list_learning_verifications(
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> list[dict[str, Any]]:
    return verification_service(request).list(identity)


@router.get("/records")
def list_learning_records(request: Request, identity: dict[str, Any] = Depends(current_identity)):
    return LearningRecords(verification_service(request)).list(identity)


@router.get("/delegations/{delegation_id}/completion")
def get_learning_completion(delegation_id: str, request: Request, identity: dict[str, Any] = Depends(current_identity)):
    try:
        return CompletionService(verification_service(request)).get(identity, delegation_id)
    except DomainError as error:
        _raise_learning_error(error)


@router.post("/delegations/{delegation_id}/completion")
def create_learning_completion(delegation_id: str, payload: CompletionRequest, request: Request, identity: dict[str, Any] = Depends(current_identity)):
    try:
        return CompletionService(verification_service(request)).create(identity, delegation_id, payload)
    except DomainError as error:
        _raise_learning_error(error)


@router.post("/completions/{completion_id}/reviews")
async def review_completion_material(completion_id: str, payload: CompletionReviewRequest, request: Request, identity: dict[str, Any] = Depends(current_identity)):
    try:
        return await CompletionService(verification_service(request)).review(identity, completion_id, payload.request_key)
    except DomainError as error:
        _raise_learning_error(error)


@router.put("/completions/{completion_id}/reviews/{review_id}/response")
def respond_completion_review(completion_id: str, review_id: str, payload: CompletionResponseRequest, request: Request, identity: dict[str, Any] = Depends(current_identity)):
    try:
        return CompletionService(verification_service(request)).respond(identity, completion_id, review_id, payload.text)
    except DomainError as error:
        _raise_learning_error(error)


@router.post("/completions/{completion_id}/purge")
def purge_completion_content(completion_id: str, request: Request, identity: dict[str, Any] = Depends(current_identity)):
    try:
        service = CompletionService(verification_service(request))
        return ManagedPurge(service.learning).run(identity, 'completion', completion_id,
            lambda: service.purge(identity, completion_id))
    except DomainError as error:
        _raise_learning_error(error)


@router.get("/outcomes/{outcome_id}/review")
def get_outcome_review(outcome_id: str, request: Request, identity: dict[str, Any] = Depends(current_identity)):
    try:
        return OutcomeReview(verification_service(request)).get(identity, outcome_id)
    except DomainError as error:
        _raise_learning_error(error)


@router.get("/records/{delegation_id}")
def get_learning_record(delegation_id: str, request: Request, identity: dict[str, Any] = Depends(current_identity)):
    try:
        return LearningRecords(verification_service(request)).delegation(identity, delegation_id)
    except DomainError as error:
        _raise_learning_error(error)


@router.get("/verifications/{verification_id}")
def get_verification_detail(verification_id: str, request: Request, submission_id: str | None = None,
                            evaluation_id: str | None = None, identity: dict[str, Any] = Depends(current_identity)):
    try:
        return LearningRecords(verification_service(request)).detail(identity, verification_id, submission_id, evaluation_id)
    except DomainError as error:
        _raise_learning_error(error)


@router.post("/verifications/{verification_id}/discussions", status_code=201)
def create_question_discussion(verification_id: str, payload: QuestionDiscussionCreateRequest, request: Request,
                               identity: dict[str, Any] = Depends(current_identity)):
    try:
        return QuestionDiscussionService(verification_service(request)).create(identity, verification_id, **payload.model_dump())
    except DomainError as error:
        _raise_learning_error(error)


@router.get("/discussions/{discussion_id}")
def get_question_discussion(discussion_id: str, request: Request, identity: dict[str, Any] = Depends(current_identity)):
    try:
        service = request.app.state.discussions
        result = service.get(identity, discussion_id)
        return {**result, 'continuing': discussion_id in service.continuation_busy}
    except DomainError as error:
        _raise_learning_error(error)


@router.post("/discussions/{discussion_id}/messages", dependencies=[Depends(study_tool_client)])
async def send_discussion_message(discussion_id: str, payload: QuestionDiscussionMessageRequest, request: Request,
                                  identity: dict[str, Any] = Depends(current_identity)):
    try:
        return request.app.state.discussions.start(identity, discussion_id, **payload.model_dump())
    except DomainError as error:
        _raise_learning_error(error)
    except ConversationError as error:
        from ..conversations import ConversationConflict
        raise HTTPException(status_code=409 if isinstance(error, ConversationConflict) else 400, detail=str(error)) from error


@router.post("/discussions/{discussion_id}/turns/{turn_id}/continue", dependencies=[Depends(study_tool_client)])
async def continue_discussion_turn(discussion_id: str, turn_id: str, request: Request,
                                   identity: dict[str, Any] = Depends(current_identity)):
    from ..harness_journal import HarnessJournalError
    from ..providers import ProviderError
    try:
        return await request.app.state.discussions.checked_continuation(
            identity, discussion_id, turn_id, continue_authorized=True)
    except HarnessJournalError as error:
        messages = {
            'source_unavailable': '题目或引用的历史来源已变化，无法继续这次回复。',
            'source_scope_changed': '当前资料范围已变化，无法继续这次回复。请核对资料后重新提问。',
            'configuration_changed': '提供方配置已变化，无法继续原请求。请核对配置后重新提问。',
            'content_purged': '这次执行内容已清除，无法续接。',
            'not_resumable': '这次回复目前无法续接，请重新提问。',
        }
        raise HTTPException(status_code=409, detail=messages.get(str(error), '这次回复无法继续，请重新提问。')) from error
    except ProviderError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error


@router.post('/discussions/{discussion_id}/turns/{turn_id}/help-display')
def record_discussion_display(discussion_id: str, turn_id: str, payload: HelpDisplayRequest,
                              request: Request, identity: dict[str, Any] = Depends(current_identity)):
    try:
        return request.app.state.discussions.record_help_display(identity, discussion_id, turn_id, payload.characters)
    except DomainError as error:
        _raise_learning_error(error)


@router.post('/discussions/{discussion_id}/turns/{turn_id}/teaching-attempt')
def correct_teaching_attempt(discussion_id: str, turn_id: str,
                             payload: TeachingAttemptCorrectionRequest, request: Request,
                             identity: dict[str, Any] = Depends(current_identity)):
    try:
        return request.app.state.discussions.correct_teaching_attempt(
            identity, discussion_id, turn_id, **payload.model_dump(exclude_unset=True))
    except DomainError as error:
        _raise_learning_error(error)


@router.post('/discussions/{discussion_id}/turns/{turn_id}/learning-observation')
def correct_learning_observation(discussion_id: str, turn_id: str,
                                 payload: LearningObservationCorrectionRequest, request: Request,
                                 identity: dict[str, Any] = Depends(current_identity)):
    try:
        return request.app.state.discussions.correct_learning_observation(
            identity, discussion_id, turn_id, **payload.model_dump())
    except DomainError as error:
        _raise_learning_error(error)


@router.post('/verifications/{verification_id}/evaluations/{evaluation_id}/questions/{question_id}/help-display')
def record_reference_display(verification_id: str, evaluation_id: str, question_id: str,
                             request: Request, identity: dict[str, Any] = Depends(current_identity)):
    try:
        return record_solution_display(verification_service(request), identity, verification_id, evaluation_id, question_id)
    except DomainError as error:
        _raise_learning_error(error)


@router.get("/discussions/{discussion_id}/turns/{turn_id}/stream")
async def stream_discussion_turn(discussion_id: str, turn_id: str, request: Request,
                                 identity: dict[str, Any] = Depends(current_identity)):
    service = request.app.state.discussions
    try:
        service.turn_snapshot(identity, discussion_id, turn_id)
        return StreamingResponse(service.stream(identity, discussion_id, turn_id), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
    except DomainError as error:
        _raise_learning_error(error)


@router.post("/discussions/{discussion_id}/turns/{turn_id}/cancel")
async def cancel_discussion_turn(discussion_id: str, turn_id: str, request: Request,
                                 identity: dict[str, Any] = Depends(current_identity)):
    try:
        return await request.app.state.discussions.cancel(identity, discussion_id, turn_id)
    except DomainError as error:
        _raise_learning_error(error)


@router.post("/verifications/{verification_id}/evaluate")
async def evaluate_learning_verification(
    verification_id: str, payload: LearningVerificationEvaluateRequest, request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    try:
        return await verification_service(request).evaluate(identity, verification_id, payload.submission_id, payload.request_key)
    except DomainError as error:
        _raise_learning_error(error)


@router.post("/verifications/{verification_id}/confirm")
def confirm_learning_verification(
    verification_id: str, payload: LearningVerificationConfirmRequest, request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    try:
        return verification_service(request).confirm(identity, verification_id, payload.submission_id, payload.evaluation_id)
    except DomainError as error:
        _raise_learning_error(error)


@router.post("/verifications/{verification_id}/evidence")
async def analyze_verification_evidence(verification_id: str, request: Request, identity: dict[str, Any] = Depends(current_identity)):
    try:
        return await verification_service(request).analyze_evidence(identity, verification_id)
    except DomainError as error:
        _raise_learning_error(error)


@router.post("/verifications/{verification_id}/purge")
def purge_verification(verification_id: str, payload: LearningVerificationPurgeRequest, request: Request, identity: dict[str, Any] = Depends(current_identity)):
    try:
        service = verification_service(request)
        result = ManagedPurge(service.learning).run(identity, 'verification', verification_id,
            lambda: service.purge(identity, verification_id))
        request.app.state.material_ocr.forget_purged()
        return result
    except DomainError as error:
        _raise_learning_error(error)


@router.post("/artifacts", status_code=status.HTTP_201_CREATED)
def save_learning_artifact(
    payload: LearningArtifactSaveRequest,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    service = learning_service(request)
    try:
        return service.save_artifact(
            identity,
            payload.model_dump(exclude={"idempotency_key"}, mode="json"),
            payload.idempotency_key,
        )
    except DomainError as error:
        _raise_learning_error(error)


@router.get("/artifacts/{artifact_id}")
def get_learning_artifact(
    artifact_id: str,
    request: Request,
    content_version: int | None = Query(default=None, ge=1),
    fact_event_id: str | None = Query(default=None, min_length=1),
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    service = learning_service(request)
    try:
        return service.artifact(identity, artifact_id, content_version, fact_event_id=fact_event_id)
    except DomainError as error:
        _raise_learning_error(error)


@router.post("/artifacts/{artifact_id}/corrections")
def correct_learning_artifact(
    artifact_id: str,
    payload: LearningArtifactCorrectRequest,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    service = learning_service(request)
    try:
        result = service.correct_artifact(
            identity,
            {
                "artifact_id": artifact_id,
                **payload.model_dump(exclude={"idempotency_key"}, mode="json"),
            },
            payload.idempotency_key,
        )
        review_service(request).supersede_artifact_versions(identity, artifact_id)
        return result
    except DomainError as error:
        _raise_learning_error(error)


@router.get("/actions/{action_id}/events")
def get_learning_events(
    action_id: str,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> list[dict[str, Any]]:
    service = learning_service(request)
    try:
        return service.events(identity, action_id)
    except DomainError as error:
        _raise_learning_error(error)


@router.post("/artifacts/{artifact_id}/soft-delete")
def soft_delete_learning_artifact(
    artifact_id: str,
    payload: ArtifactLifecycleRequest,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    service = learning_service(request)
    try:
        result = service.soft_delete_artifact(
            identity,
            {"artifact_id": artifact_id, "expected_version": payload.expected_version},
            payload.idempotency_key,
        )
        state_derivation_service(request).recalculate(identity)
        return result
    except DomainError as error:
        _raise_learning_error(error)


@router.post("/artifacts/{artifact_id}/restore")
def restore_learning_artifact(
    artifact_id: str,
    payload: ArtifactLifecycleRequest,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    service = learning_service(request)
    try:
        result = service.restore_artifact(
            identity,
            {"artifact_id": artifact_id, "expected_version": payload.expected_version},
            payload.idempotency_key,
        )
        state_derivation_service(request).recalculate(identity)
        return result
    except DomainError as error:
        _raise_learning_error(error)


@router.post("/artifacts/{artifact_id}/withdraw")
def withdraw_learning_artifact(
    artifact_id: str,
    payload: ArtifactLifecycleRequest,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    service = learning_service(request)
    try:
        result = service.withdraw_artifact(
            identity,
            {"artifact_id": artifact_id, "expected_version": payload.expected_version},
            payload.idempotency_key,
        )
        state_derivation_service(request).recalculate(identity)
        return result
    except DomainError as error:
        _raise_learning_error(error)


@router.post("/artifacts/{artifact_id}/purge")
def purge_learning_artifact(
    artifact_id: str,
    payload: ArtifactPurgeRequest,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    service = learning_service(request)
    try:
        result = ManagedPurge(service).run(identity, 'artifact', artifact_id, lambda: service.purge_artifact(
            identity,
            {
                "artifact_id": artifact_id,
                "expected_version": payload.expected_version,
                "confirmation": payload.confirmation,
            },
            payload.idempotency_key,
        ))
        request.app.state.material_ocr.forget_purged()
        return result
    except DomainError as error:
        _raise_learning_error(error)


@router.get('/purges/{kind}/{object_id}')
def purge_status(kind: str, object_id: str, request: Request, identity: dict[str, Any] = Depends(current_identity)):
    try:
        return ManagedPurge(learning_service(request)).status(identity, kind, object_id)
    except DomainError as error:
        _raise_learning_error(error)


@router.post("/artifacts/{artifact_id}/analysis")
async def analyze_learning_artifact(
    artifact_id: str,
    payload: EvidenceAnalysisRequest,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    service = evidence_service(request)
    try:
        return await service.analyze(
            identity,
            artifact_id,
            payload.request_key,
            payload.content_version,
        )
    except DomainError as error:
        _raise_learning_error(error)


@router.get("/evidence-claims")
def list_learning_evidence_claims(
    request: Request,
    artifact_id: str | None = Query(default=None, min_length=1, max_length=100),
    identity: dict[str, Any] = Depends(current_identity),
) -> list[dict[str, Any]]:
    return evidence_service(request).claims(identity, artifact_id)


@router.post("/evidence-claims/{claim_id}/review", status_code=status.HTTP_201_CREATED)
def review_evidence_claim(
    claim_id: str,
    payload: EvidenceClaimReviewRequest,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    service = review_service(request)
    try:
        return service.review(
            identity,
            claim_id,
            payload.action,
            payload.reason,
            payload.request_key,
            payload.replacement_claim_id,
        )
    except DomainError as error:
        _raise_learning_error(error)


@router.post("/evidence-claims/batch-review", status_code=status.HTTP_201_CREATED)
def batch_review_evidence_claims(
    payload: EvidenceBatchReviewRequest,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    service = review_service(request)
    try:
        return service.batch_review(
            identity,
            payload.claim_ids,
            payload.action,
            payload.reason,
            payload.request_key,
        )
    except DomainError as error:
        _raise_learning_error(error)


@router.get("/evidence-replacements")
def list_evidence_replacements(
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> list[dict[str, Any]]:
    return review_service(request).replacements(identity)


@router.get("/revisit-queue")
def list_revisit_queue(
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> list[dict[str, Any]]:
    return state_derivation_service(request).revisit_queue(identity)


@router.get("/derived-states")
def list_derived_states(
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> list[dict[str, Any]]:
    return state_derivation_service(request).states(identity)


@router.get("/derived-state-history")
def list_derived_state_history(
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> list[dict[str, Any]]:
    return state_derivation_service(request).history(identity)


@router.post("/derived-states/recalculate")
def recalculate_derived_states(
    payload: DerivedStateRecalculateRequest,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> list[dict[str, Any]]:
    service = state_derivation_service(request)
    try:
        return service.recalculate(identity, payload.criterion_id)
    except DomainError as error:
        _raise_learning_error(error)


@router.post("/evidence-claims/{claim_id}/human-review", status_code=status.HTTP_201_CREATED)
def request_evidence_human_review(
    claim_id: str,
    payload: EvidenceHumanReviewRequest,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    service = evidence_service(request)
    try:
        return service.request_human_review(
            identity,
            claim_id,
            payload.request_key,
            payload.note,
        )
    except DomainError as error:
        _raise_learning_error(error)


@router.post(
    "/evidence-claims/{claim_id}/supplemental-verification",
    status_code=status.HTTP_201_CREATED,
)
def schedule_evidence_supplemental_verification(
    claim_id: str,
    payload: EvidenceSupplementalVerificationRequest,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    service = evidence_service(request)
    try:
        due_at = payload.due_at.isoformat().replace("+00:00", "Z") if payload.due_at else None
        return service.schedule_supplemental_verification(
            identity,
            claim_id,
            payload.request_key,
            due_at,
            payload.note,
        )
    except DomainError as error:
        _raise_learning_error(error)


@router.get("/evidence-follow-ups")
def list_evidence_follow_ups(
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> list[dict[str, Any]]:
    return evidence_service(request).follow_ups(identity)


@router.get("/agent/permission-requests")
def list_agent_permission_requests(
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> list[dict[str, Any]]:
    return agent_runtime(request).list_permission_requests(identity)


@router.post("/agent/permission-requests", status_code=status.HTTP_201_CREATED)
def create_agent_permission_request(
    payload: AgentPermissionRequestCreate,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    runtime = agent_runtime(request)
    try:
        return runtime.create_permission_request(
            identity,
            {
                "purpose": payload.purpose,
                "scope": "learning_action",
                "target_id": payload.target_id,
                "content_granularity": payload.content_granularity,
                "ttl_seconds": payload.ttl_seconds,
            },
            payload.request_key,
        )
    except DomainError as error:
        _raise_learning_error(error)


@router.post("/agent/permission-requests/{request_id}/deny")
def deny_agent_permission_request(
    request_id: str,
    payload: AgentPermissionDenyRequest,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    runtime = agent_runtime(request)
    try:
        return runtime.deny_permission_request(identity, request_id, payload.reason)
    except DomainError as error:
        _raise_learning_error(error)


@router.post("/agent/permission-requests/{request_id}/approve")
def approve_agent_permission_request(
    request_id: str,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    runtime = agent_runtime(request)
    try:
        return runtime.approve_permission_request(identity, request_id)
    except DomainError as error:
        _raise_learning_error(error)


@router.post("/agent/permission-requests/{request_id}/revoke")
def revoke_agent_permission_grant(
    request_id: str,
    payload: AgentPermissionRevokeRequest,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    runtime = agent_runtime(request)
    try:
        return runtime.revoke_permission_grant(identity, request_id, payload.reason)
    except DomainError as error:
        _raise_learning_error(error)


@router.get("/agent/context")
def get_agent_context(
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
    target_id: str | None = Query(default=None, min_length=1, max_length=100),
) -> dict[str, Any]:
    runtime = agent_runtime(request)
    try:
        return runtime.agent_context(identity, target_id)
    except DomainError as error:
        _raise_learning_error(error)


@router.get("/evidence-provider")
def get_evidence_provider(
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any] | None:
    return evidence_provider_service(request).selection(identity)


@router.put("/evidence-provider")
def set_evidence_provider(
    payload: EvidenceProviderSelectionRequest,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    try:
        return evidence_provider_service(request).set_selection(
            identity,
            payload.provider_profile_id,
            payload.provider_model_id,
        )
    except ConversationError as error:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error)) from error


@router.delete("/evidence-provider", status_code=status.HTTP_204_NO_CONTENT)
def clear_evidence_provider(
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> Response:
    evidence_provider_service(request).clear_selection(identity)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/metrics")
def learning_metrics(
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    return measurement_service(request).report(identity).model_dump(mode="json")


@router.post("/evidence-replay")
def replay_evidence(
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    principal = learning_service(request).principal(identity)
    try:
        result = evidence_event_service(request).replay(principal.owner_id)
        state_derivation_service(request).refresh_revisit_queues(identity)
        return result
    except DomainError as error:
        _raise_learning_error(error)


@router.post("/replay")
def replay_learning(
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    service = learning_service(request)
    try:
        return service.replay(identity)
    except DomainError as error:
        _raise_learning_error(error)


from typing import Literal
from pydantic import BaseModel, ConfigDict, Field
from ..continuity import ContinuityService


class ReturnChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["review_card_shown", "continue", "choose_other", "choose_new", "stop_for_now", "evidence_viewed", "corrected", "entered"]
    request_key: str = Field(min_length=1, max_length=160)
    delegation_id: str | None = None
    session_id: str | None = None


@router.get("/return-review")
def return_review(request: Request, identity: dict[str, Any] = Depends(current_identity)):
    try:
        return ContinuityService(learning_service(request)).get(identity)
    except DomainError as error:
        _raise_learning_error(error)


@router.post("/return-review/{review_id}/choice")
def return_choice(review_id: str, payload: ReturnChoice, request: Request, identity: dict[str, Any] = Depends(current_identity)):
    try:
        return ContinuityService(learning_service(request)).decide(identity, review_id, **payload.model_dump())
    except DomainError as error:
        _raise_learning_error(error)


@router.post('/discussions/{discussion_id}/branches', status_code=201)
def branch_discussion(discussion_id: str, payload: DiscussionBranchRequest, request: Request,
                      identity=Depends(current_identity)):
    from ..discussion_branches import create_branch
    try:
        return create_branch(request.app.state.discussions, identity, discussion_id,
                             payload.turn_id, payload.request_key)
    except DomainError as error:
        _raise_learning_error(error)


@router.get('/discussions/{discussion_id}/branch-map')
def get_discussion_branch_map(discussion_id: str, request: Request, identity=Depends(current_identity)):
    from ..branch_maps import discussion_map
    try:
        return discussion_map(request.app.state.discussions, identity, discussion_id)
    except DomainError as error:
        _raise_learning_error(error)


class DiscussionTitleRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    title: str = Field(min_length=1)


@router.patch('/discussions/{discussion_id}/title')
def update_discussion_title(discussion_id: str, payload: DiscussionTitleRequest, request: Request,
                            identity=Depends(current_identity)):
    from ..branch_maps import rename_discussion
    try:
        return rename_discussion(request.app.state.discussions, identity, discussion_id, payload.title)
    except DomainError as error:
        _raise_learning_error(error)
