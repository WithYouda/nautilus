from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, StrictBool, ConfigDict, Field

from ..ai_runtime import AiRunManager
from ..conversations import ConversationConflict, ConversationError
from ..study_tool_client import study_tool_client
from ..dependencies import ai_run_manager, conversation_service, current_identity
from ..providers import ProviderError, ProviderConfig, build_provider, normalize_base_url
from ..harness_journal import HarnessJournalError
from ..schemas import (
    ConversationConfigRequest,
    ConversationCreateRequest,
    ConversationBranchRequest,
    ConversationUpdateRequest,
    ModelManualRequest,
    MessageSendRequest,
    HelpDisplayRequest,
    TeachingAttemptCorrectionRequest,
    LearningObservationCorrectionRequest,
    ProviderModelsRequest,
    ProviderCreateRequest,
    ProviderSaveRequest,
    ProviderTestRequest,
    ProviderUpdateRequest,
)

router = APIRouter(prefix="/api/ai")


class ReasoningSupportSave(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_revision: str = Field(min_length=1, max_length=100)
    profile_id: str | None
    default_choice: dict | None = None


class ReasoningPreview(ProviderTestRequest):
    provider_id: str | None = None
    profile_id: str | None = None
    default_choice: dict | None = None


def _prepare_reasoning(request, owner, values, provider_id=None, settings=None):
    from ..reasoning_control import prepare_configuration
    service = conversation_service(request)
    profile = service._provider_by_id(owner, provider_id) if provider_id else {}
    name = (values.get('model') or profile.get('model') or '').strip()
    if not name:
        raise ConversationError('请先选择模型')
    protocol = values.get('api_protocol') or service._protocol(profile if profile else None, name)
    try:
        base = normalize_base_url(values.get('base_url') or profile.get('base_url') or '')
    except ValueError as error:
        raise ConversationError(str(error)) from error
    draft_profile = {**profile, 'base_url': base}
    row = service.database.fetchone('SELECT * FROM provider_model WHERE provider_profile_id=? AND model_id=?',
                                   (provider_id, name)) if provider_id else None
    model = dict(row) if row else {'model_id': name, 'capabilities_json': '{}', 'overrides_json': '{}'}
    key = values.get('api_key') or (service._read_key(profile['credential_key']) if profile else None)
    metadata = {}
    if key:
        config = ProviderConfig(base_url=base, model=name, api_key=key, provider_kind=protocol)
        metadata = request.app.state.model_discovery.peek_metadata(owner, config)
    prepared, view = prepare_configuration(draft_profile, model, protocol, settings, metadata.get(name))
    return prepared, view, protocol


@router.post('/provider/reasoning-preview')
def preview_reasoning(body: ReasoningPreview, request: Request, response: Response, identity=Depends(current_identity)):
    response.headers['Cache-Control'] = 'no-store'
    settings = {key: getattr(body, key) for key in ('profile_id', 'default_choice') if key in body.model_fields_set}
    try:
        return _prepare_reasoning(request, identity['id'], body.model_dump(), body.provider_id, settings)[1]
    except ConversationError as error:
        _raise(error)


@router.get('/providers/{provider_id}/models/{model_id}/reasoning-support')
def reasoning_support(provider_id: str, model_id: str, request: Request, response: Response,
                      identity=Depends(current_identity)):
    from ..reasoning_control import status as support_status
    response.headers['Cache-Control'] = 'no-store'
    try:
        return support_status(conversation_service(request), identity['id'], provider_id, model_id)
    except ConversationError as error:
        _raise(error)


@router.put('/providers/{provider_id}/models/{model_id}/reasoning-support')
def save_reasoning_support(provider_id: str, model_id: str, body: ReasoningSupportSave,
                           request: Request, response: Response, identity=Depends(current_identity)):
    from ..reasoning_control import save_support
    response.headers['Cache-Control'] = 'no-store'
    try:
        return save_support(conversation_service(request), identity['id'], provider_id, model_id,
                            body.profile_id, body.expected_revision,
                            **({'default_choice': body.default_choice} if 'default_choice' in body.model_fields_set else {}))
    except ConversationError as error:
        _raise(error)

# SSE 经过 vite preview 代理时必须禁用缓冲，否则增量会被攒着一次性吐出。
SSE_HEADERS = {
    "Cache-Control": "no-cache, no-transform",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}


def _raise(error: ConversationError) -> None:
    detail = str(error)
    if isinstance(error, ConversationConflict):
        code = status.HTTP_409_CONFLICT
    elif detail.endswith("不存在"):
        code = status.HTTP_404_NOT_FOUND
    else:
        code = status.HTTP_400_BAD_REQUEST
    raise HTTPException(status_code=code, detail=detail) from error


# ======================================================================
# 提供方配置：只进出非敏感信息，密钥仅由 CredentialStore 保存
# ======================================================================
@router.get("/providers")
def list_providers(request: Request, identity: dict[str, Any] = Depends(current_identity)) -> list[dict[str, Any]]:
    return conversation_service(request).list_providers(identity["id"])


@router.post("/providers", status_code=status.HTTP_201_CREATED)
def create_provider(
    payload: ProviderCreateRequest,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    try:
        from ..reasoning_control import validate_configuration
        service = conversation_service(request)
        with service._provider_lock:
            prepared, view, protocol = _prepare_reasoning(request, identity['id'], payload.model_dump(), settings=payload.reasoning_settings)
            validate_configuration(view, protocol)
            if payload.balance_settings is not None:
                validate_balance_settings(payload.balance_settings)
            provider = service.create_provider(
                identity["id"], display_name=payload.display_name, base_url=payload.base_url,
                model=payload.model, api_key=payload.api_key, enabled=payload.enabled,
                is_default=payload.is_default, request_timeout_seconds=payload.request_timeout_seconds,
                api_protocol=payload.api_protocol,
                reasoning_config=prepared, connection_settings=payload.connection_settings, model_ids=payload.model_ids,
                balance_settings=payload.balance_settings,
            )
    except ConversationError as error:
        _raise(error)
    return {"provider": provider}


@router.patch("/providers/{provider_id}")
def update_provider(
    provider_id: str,
    payload: ProviderUpdateRequest,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    try:
        from ..reasoning_control import validate_configuration
        service = conversation_service(request)
        with service._provider_lock:
            changes = payload.model_dump(exclude_unset=True)
            if payload.balance_settings is not None:
                validate_balance_settings(payload.balance_settings)
                changes['balance_settings'] = payload.balance_settings
            settings = changes.pop('reasoning_settings', None)
            prepared, view, protocol = _prepare_reasoning(request, identity['id'], changes, provider_id, settings)
            if settings is not None or {'model', 'base_url', 'api_protocol'} & changes.keys():
                validate_configuration(view, protocol)
            changes['api_protocol'] = protocol
            provider = service.update_provider(identity["id"], provider_id, **changes, reasoning_config=prepared)
    except ConversationError as error:
        _raise(error)
    return {"provider": provider}


@router.post("/providers/{provider_id}/default")
def make_default_provider(
    provider_id: str,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    try:
        return {"provider": conversation_service(request).set_default_provider(identity["id"], provider_id)}
    except ConversationError as error:
        _raise(error)


def _tests_saved_profile(service, owner, profile, config, payload):
    if not profile or (payload and payload.api_key):
        return False
    _, saved = service.provider_profile_form_runtime(owner, profile["id"])
    return (saved.base_url, saved.model, saved.provider_kind, saved.timeout_seconds, saved.custom_headers, saved.custom_body, saved.api_key) == (
        config.base_url, config.model, config.provider_kind, config.timeout_seconds, config.custom_headers, config.custom_body, config.api_key)


@router.post("/providers/{provider_id}/test")
async def test_provider_profile(
    provider_id: str,
    request: Request,
    payload: ProviderTestRequest | None = None,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    service = conversation_service(request)
    try:
        profile, config = service.provider_profile_form_runtime(
            identity["id"], provider_id,
            base_url=payload.base_url if payload else None,
            model=payload.model if payload else None,
            api_key=payload.api_key if payload else None,
            request_timeout_seconds=payload.request_timeout_seconds if payload else None,
            api_protocol=payload.api_protocol if payload else None,
            connection_settings=payload.connection_settings if payload else None,
        )
    except ConversationError as error:
        _raise(error)
    manager: AiRunManager = ai_run_manager(request)
    provider = build_provider(config, transport=manager.transport)
    record_result = _tests_saved_profile(service, identity["id"], profile, config, payload)
    try:
        result = await provider.test_connection()
    except ProviderError as error:
        if record_result:
            service.record_provider_test(profile["id"], "failed", str(error))
        return {"ok": False, "kind": error.kind, "message": str(error), "provider": service.provider_public_by_id(identity["id"], provider_id)}
    if record_result:
        service.record_provider_test(profile["id"], "succeeded", None)
    return {
        "ok": True,
        "model": result["model"],
        "latency_ms": result["latency_ms"],
        "provider": service.provider_public_by_id(identity["id"], provider_id),
    }


@router.delete("/providers/{provider_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_provider_by_id(
    provider_id: str,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> Response:
    try:
        conversation_service(request).delete_provider_by_id(identity["id"], provider_id)
    except ConversationError as error:
        _raise(error)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/providers/{provider_id}/connection")
def provider_connection_options(provider_id: str, request: Request, identity=Depends(current_identity)):
    from ..provider_connection import public_connection
    service = conversation_service(request)
    try:
        profile = service._provider_by_id(identity["id"], provider_id)
        return public_connection(service.connection_settings(profile))
    except ConversationError as error:
        _raise(error)


@router.post("/providers/{provider_id}/share")
def share_provider(provider_id: str, request: Request, response: Response, identity=Depends(current_identity)):
    service = conversation_service(request)
    response.headers["Cache-Control"] = "no-store"
    try:
        with service._provider_lock:
            profile = service._provider_by_id(identity["id"], provider_id)
            return {"provider": service.provider_public_by_id(identity["id"], provider_id),
                    "api_key": service._read_key(profile["credential_key"]),
                    "connection": service.connection_settings(profile)}
    except ConversationError as error:
        _raise(error)


@router.get("/providers/{provider_id}/models")
def list_provider_models(
    provider_id: str,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> list[dict[str, Any]]:
    try:
        return conversation_service(request).list_models(identity["id"], provider_id)
    except ConversationError as error:
        _raise(error)


class ImageCapabilityRequest(BaseModel):
    supports_image_input: StrictBool | None


@router.get('/providers/{provider_id}/models/{model_id}/teaching-support')
def teaching_support(provider_id: str, model_id: str, request: Request, identity=Depends(current_identity)):
    from ..teaching_capability import status as teaching_status
    try:
        return teaching_status(conversation_service(request), identity['id'], provider_id, model_id)
    except ConversationError as error:
        _raise(error)


@router.post('/providers/{provider_id}/models/{model_id}/teaching-support/check')
async def check_teaching_support(provider_id: str, model_id: str, request: Request, identity=Depends(current_identity)):
    from ..teaching_capability import check
    try:
        return await check(conversation_service(request), identity['id'], provider_id, model_id,
                           transport=ai_run_manager(request).transport)
    except ConversationError as error:
        _raise(error)


@router.put('/providers/{provider_id}/models/{model_id}/image-capability')
def set_image_capability(provider_id: str, model_id: str, payload: ImageCapabilityRequest,
                         request: Request, identity=Depends(current_identity)):
    try:
        return {'model': conversation_service(request).set_image_capability(
            identity['id'], provider_id, model_id, payload.supports_image_input)}
    except ConversationError as error:
        _raise(error)


@router.post("/providers/{provider_id}/models/manual", status_code=status.HTTP_201_CREATED)
def add_provider_model(
    provider_id: str,
    payload: ModelManualRequest,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    try:
        model = conversation_service(request).add_manual_model(
            identity["id"], provider_id, model_id=payload.model_id, display_name=payload.display_name
        )
    except ConversationError as error:
        _raise(error)
    return {"model": model}


@router.put("/provider")
def save_provider(
    payload: ProviderSaveRequest,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    try:
        provider = conversation_service(request).save_provider(
            identity["id"],
            display_name=payload.display_name,
            base_url=payload.base_url,
            model=payload.model,
            api_key=payload.api_key,
            enabled=payload.enabled,
            request_timeout_seconds=payload.request_timeout_seconds,
            api_protocol=payload.api_protocol,
        )
    except ConversationError as error:
        _raise(error)
    return {"provider": provider}


@router.delete("/provider", status_code=status.HTTP_204_NO_CONTENT)
def delete_provider(
    request: Request, identity: dict[str, Any] = Depends(current_identity)
) -> Response:
    try:
        conversation_service(request).delete_provider(identity["id"])
    except ConversationError as error:
        _raise(error)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/provider/test")
async def test_provider(
    request: Request,
    payload: ProviderTestRequest | None = None,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    service = conversation_service(request)
    try:
        if payload is None:
            profile, config = service.provider_runtime(identity["id"])
        else:
            profile, config = service.provider_form_runtime(
                identity["id"],
                base_url=payload.base_url,
                model=payload.model,
                api_key=payload.api_key,
                request_timeout_seconds=payload.request_timeout_seconds,
                api_protocol=payload.api_protocol, connection_settings=payload.connection_settings,
            )
            if not config.model:
                raise ConversationError("模型名称不能为空")
    except ConversationError as error:
        _raise(error)
    manager: AiRunManager = ai_run_manager(request)
    provider = build_provider(config, transport=manager.transport)
    record_result = _tests_saved_profile(service, identity["id"], profile, config, payload)
    try:
        result = await provider.test_connection()
    except ProviderError as error:
        if record_result:
            service.record_provider_test(profile["id"], "failed", str(error))
        return {
            "ok": False,
            "kind": error.kind,
            "message": str(error),
            "provider": service.provider_public(identity["id"]),
        }
    if record_result:
        service.record_provider_test(profile["id"], "succeeded", None)
    return {
        "ok": True,
        "model": result["model"],
        "latency_ms": result["latency_ms"],
        "provider": service.provider_public(identity["id"]),
    }


@router.post("/provider/models")
async def discover_provider_models(
    payload: ProviderModelsRequest,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    service = conversation_service(request)
    try:
        values = dict(base_url=payload.base_url, api_key=payload.api_key,
                      request_timeout_seconds=payload.request_timeout_seconds, api_protocol=payload.api_protocol,
                      connection_settings=payload.connection_settings, catalog=True)
        if payload.provider_id:
            _profile, config = service.provider_profile_form_runtime(identity['id'], payload.provider_id, **values)
        else:
            _profile, config = service.provider_form_runtime(identity['id'], **values)
        discovery = request.app.state.model_discovery
        if payload.prefer_saved:
            models, metadata, cached = await discovery.saved_catalog(
                service.credentials, identity["id"], payload.provider_id, config, force_refresh=payload.force_refresh)
        else:
            models, metadata, cached = await discovery.discover_details(
                identity["id"], config, force_refresh=payload.force_refresh)
    except ConversationError as error:
        _raise(error)
    except ProviderError as error:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={"kind": error.kind, "message": str(error)},
        ) from error
    return {"models": models, "reasoning_metadata": metadata, "cached": cached, "ttl_seconds": 600}


@router.post("/providers/{provider_id}/models/discover")
async def discover_provider_profile_models(
    provider_id: str,
    payload: ProviderModelsRequest,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    service = conversation_service(request)
    try:
        profile, config = service.provider_profile_form_runtime(
            identity["id"], provider_id, base_url=payload.base_url,
            api_key=payload.api_key, request_timeout_seconds=payload.request_timeout_seconds,
            api_protocol=payload.api_protocol, connection_settings=payload.connection_settings, catalog=True,
        )
        models, metadata, cached = await request.app.state.model_discovery.discover_details(
            identity["id"], config, force_refresh=payload.force_refresh
        )
        with service._provider_lock:
            service.discover_models(identity["id"], provider_id, models)
            if normalize_base_url(profile['base_url']) == normalize_base_url(config.base_url):
                from ..reasoning_control import prepare_configuration, persist_configuration
                for model in service.list_models(identity['id'], provider_id):
                    if model['model_id'] not in metadata or service._protocol(profile, model['model_id']) != config.provider_kind:
                        continue
                    row = service.database.fetchone('SELECT * FROM provider_model WHERE id=?', (model['id'],))
                    prepared, _ = prepare_configuration(profile, dict(row), config.provider_kind, metadata=metadata[model['model_id']])
                    persist_configuration(service, identity['id'], provider_id, model['id'], prepared)
        return {"models": service.list_models(identity["id"], provider_id), "reasoning_metadata": metadata, "cached": cached, "ttl_seconds": 600}
    except ConversationError as error:
        _raise(error)
    except ProviderError as error:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={"kind": error.kind, "message": str(error)},
        ) from error


# ======================================================================
# 对话
# ======================================================================
@router.get("/context")
def context_preview(
    request: Request,
    scope: str = Query(pattern="^(independent|global|plan|task)$"),
    target_id: str | None = Query(default=None, max_length=64),
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any] | None:
    try:
        return conversation_service(request).context_preview(
            identity["id"], scope, target_id
        )
    except ConversationError as error:
        _raise(error)


@router.get("/conversations")
def list_conversations(
    request: Request, identity: dict[str, Any] = Depends(current_identity)
) -> list[dict[str, Any]]:
    return conversation_service(request).list_conversations(identity["id"])


@router.post("/conversations", status_code=status.HTTP_201_CREATED)
def create_conversation(
    payload: ConversationCreateRequest,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    try:
        return conversation_service(request).create_conversation(
            identity["id"],
            title=payload.title,
            task_id=payload.task_id,
            context_scope=payload.context_scope,
            target_id=payload.target_id,
        )
    except ConversationError as error:
        _raise(error)


class CompactRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    leaf_id: str | None = None
    focus_hint: str | None = Field(default=None, max_length=2000)


class CheckpointEdit(BaseModel):
    model_config = ConfigDict(extra='forbid')
    leaf_id: str | None = None
    summary: str = Field(min_length=1, max_length=32000)


class CompactLimit(BaseModel):
    model_config = ConfigDict(extra='forbid')
    leaf_id: str | None = None
    mode: Literal['inherit', 'fixed', 'off']
    tokens: int | None = Field(default=None, strict=True, ge=10000, le=2147483647)


@router.get('/conversations/{conversation_id}/context')
def conversation_context_status(conversation_id: str, request: Request, response: Response,
                                leaf_id: str | None = None, identity=Depends(current_identity)):
    response.headers['Cache-Control'] = 'no-store'
    try:
        return conversation_service(request).context_compaction.status(identity['id'], conversation_id, leaf_id)
    except ConversationError as error:
        _raise(error)


@router.post('/conversations/{conversation_id}/context/compact')
async def compact_conversation(conversation_id: str, payload: CompactRequest, request: Request, response: Response,
                               identity=Depends(current_identity)):
    response.headers['Cache-Control'] = 'no-store'
    service = conversation_service(request).context_compaction
    owner = identity['id']
    try:
        async with ai_run_manager(request)._provider_slots:
            await service.compact(owner, conversation_id, payload.leaf_id, focus_hint=payload.focus_hint)
        return service.status(owner, conversation_id, payload.leaf_id)
    except ConversationError as error:
        _raise(error)


@router.put('/conversations/{conversation_id}/context/checkpoint/{checkpoint_id}')
def edit_context_checkpoint(conversation_id: str, checkpoint_id: str, payload: CheckpointEdit, request: Request,
                            response: Response, identity=Depends(current_identity)):
    response.headers['Cache-Control'] = 'no-store'
    try:
        return conversation_service(request).context_compaction.change_checkpoint(
            identity['id'], conversation_id, checkpoint_id, payload.leaf_id, payload.summary)
    except ConversationError as error:
        _raise(error)


@router.delete('/conversations/{conversation_id}/context/checkpoint/{checkpoint_id}')
def undo_context_checkpoint(conversation_id: str, checkpoint_id: str, request: Request, response: Response,
                            leaf_id: str | None = None, identity=Depends(current_identity)):
    response.headers['Cache-Control'] = 'no-store'
    try:
        return conversation_service(request).context_compaction.change_checkpoint(
            identity['id'], conversation_id, checkpoint_id, leaf_id, None)
    except ConversationError as error:
        _raise(error)


@router.put('/conversations/{conversation_id}/context/limit')
def change_compaction_limit(conversation_id: str, payload: CompactLimit, request: Request, response: Response,
                            identity=Depends(current_identity)):
    response.headers['Cache-Control'] = 'no-store'
    try:
        return conversation_service(request).context_compaction.set_limit(
            identity['id'], conversation_id, payload.mode, payload.tokens, payload.leaf_id)
    except ConversationError as error:
        _raise(error)


@router.get("/conversations/{conversation_id}")
def get_conversation(
    conversation_id: str,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    try:
        return conversation_service(request).conversation_detail(identity["id"], conversation_id)
    except ConversationError as error:
        _raise(error)


@router.patch("/conversations/{conversation_id}")
def rename_conversation(
    conversation_id: str,
    payload: ConversationUpdateRequest,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    try:
        return conversation_service(request).rename_conversation(
            identity["id"], conversation_id, payload.title
        )
    except ConversationError as error:
        _raise(error)


@router.delete("/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_conversation(
    conversation_id: str,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> Response:
    try:
        conversation_service(request).delete_conversation(identity["id"], conversation_id)
        request.app.state.material_ocr.forget_purged()
    except ConversationError as error:
        _raise(error)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/conversations/{conversation_id}/config")
def get_conversation_config(
    conversation_id: str,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    try:
        return {"config": conversation_service(request).conversation_config_public(identity["id"], conversation_id)}
    except ConversationError as error:
        _raise(error)


@router.put("/conversations/{conversation_id}/config")
def set_conversation_config(
    conversation_id: str,
    payload: ConversationConfigRequest,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    try:
        config = conversation_service(request).set_conversation_config(
            identity["id"], conversation_id,
            provider_id=payload.provider_profile_id,
            model_id=payload.provider_model_id,
            timeout_override_seconds=payload.timeout_override_seconds,
        )
    except ConversationError as error:
        _raise(error)
    return {"config": config}


@router.delete("/conversations/{conversation_id}/config", status_code=status.HTTP_204_NO_CONTENT)
def clear_conversation_config(
    conversation_id: str,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> Response:
    try:
        conversation_service(request).clear_conversation_config(identity["id"], conversation_id)
    except ConversationError as error:
        _raise(error)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/conversations/{conversation_id}/title/regenerate",
    status_code=status.HTTP_202_ACCEPTED,
)
async def regenerate_conversation_title(
    conversation_id: str,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    manager: AiRunManager = ai_run_manager(request)
    try:
        title_run = await manager.start_title_regeneration(identity["id"], conversation_id)
    except ConversationError as error:
        _raise(error)
    return {"title_run": title_run}


@router.get("/conversations/{conversation_id}/title-run")
def get_conversation_title_run(
    conversation_id: str,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    try:
        title_run = conversation_service(request).latest_title_run(identity["id"], conversation_id)
    except ConversationError as error:
        _raise(error)
    return {"title_run": title_run}


@router.get("/tasks/{task_id}/context")
def task_context(
    task_id: str,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    try:
        return conversation_service(request).task_context(identity["id"], task_id)
    except ConversationError as error:
        _raise(error)


# ======================================================================
# 发送、流式与取消
# ======================================================================
def _public_run(run):
    # Protocol continuations contain opaque reasoning/signatures for the provider,
    # not a public response field. Keep the existing run metadata contract.
    clean = dict(run)
    if clean.get('config_snapshot_json'):
        import json
        snapshot = json.loads(clean['config_snapshot_json'])
        snapshot.pop('model_turn', None)
        clean['config_snapshot_json'] = json.dumps(snapshot, ensure_ascii=False)
    return clean


@router.post("/conversations/{conversation_id}/messages", status_code=status.HTTP_202_ACCEPTED, dependencies=[Depends(study_tool_client)])
async def send_message(
    conversation_id: str,
    payload: MessageSendRequest,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    """写入用户消息并在后台启动生成。重复的 client_message_id 只会命中已有运行。"""
    manager: AiRunManager = ai_run_manager(request)
    try:
        started = await manager.start(
            identity["id"],
            conversation_id,
            content=payload.content,
            client_message_id=payload.client_message_id,
            regenerate_message_id=payload.regenerate_message_id,
            parent_message_id=payload.parent_message_id,
            edit_message_id=payload.edit_message_id,
            search=payload.search,
            public_search_query=payload.public_search_query,
            help_request=payload.help_request,
            teaching_mode=payload.teaching_mode, teaching_action=payload.teaching_action,
            interactive_attempt=payload.interactive_attempt,
            source_scope=payload.source_scope,
            attachment_version_ids=payload.attachment_version_ids,
            current_state_revision=payload.current_state_revision,
            model_override=payload.model_override, model_config_token=payload.model_config_token,
        )
    except ConversationError as error:
        _raise(error)
    service = conversation_service(request)
    return {
        "run": _public_run(started["run"]),
        "created": started["created"],
        "messages": service.list_messages(identity["id"], conversation_id),
    }


@router.post("/conversations/{conversation_id}/messages/{message_id}/continue", status_code=status.HTTP_202_ACCEPTED, dependencies=[Depends(study_tool_client)])
async def continue_message(conversation_id: str, message_id: str, request: Request,
                          identity: dict[str, Any] = Depends(current_identity)) -> dict[str, Any]:
    manager: AiRunManager = ai_run_manager(request)
    try:
        started = await manager.continue_interrupted(identity['id'], conversation_id, message_id)
    except ConversationError as error:
        _raise(error)
    except HarnessJournalError as error:
        messages = {
            'source_unavailable': '本轮引用的内容已变化或不可用，无法继续。请重新确认资料后提问。',
            'source_scope_changed': '当前资料范围已变化，无法继续原请求。请核对资料后重新提问。',
            'configuration_changed': '提供方或搜索配置已变化，无法继续原请求。请核对设置后重新提问。',
            'content_purged': '这次执行内容已清除，无法续接。',
            'not_resumable': '这次回复目前无法续接，请重新提问。',
        }
        raise HTTPException(status_code=409, detail=messages.get(str(error), '这次回复无法继续，请重新提问。')) from error
    service = conversation_service(request)
    return {'run': _public_run(started['run']), 'created': started['created'],
            'messages': service.list_messages(identity['id'], conversation_id)}


@router.post("/conversations/{conversation_id}/messages/{message_id}/help-display")
def record_help_display(
    conversation_id: str,
    message_id: str,
    payload: HelpDisplayRequest,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    try:
        return conversation_service(request).record_help_display(identity["id"], conversation_id, message_id, payload.characters)
    except ConversationError as error:
        _raise(error)


@router.post('/conversations/{conversation_id}/messages/{message_id}/teaching-attempt')
def correct_teaching_attempt(conversation_id: str, message_id: str,
                             payload: TeachingAttemptCorrectionRequest, request: Request,
                             identity: dict[str, Any] = Depends(current_identity)):
    try:
        return conversation_service(request).correct_teaching_attempt(
            identity['id'], conversation_id, message_id, **payload.model_dump(exclude_unset=True))
    except ConversationError as error:
        _raise(error)


@router.post('/conversations/{conversation_id}/messages/{message_id}/learning-observation')
def correct_learning_observation(conversation_id: str, message_id: str,
                                 payload: LearningObservationCorrectionRequest, request: Request,
                                 identity: dict[str, Any] = Depends(current_identity)):
    try:
        return conversation_service(request).correct_learning_observation(
            identity['id'], conversation_id, message_id, **payload.model_dump())
    except ConversationError as error:
        _raise(error)


@router.get("/runs/{run_id}/stream")
async def stream_run(
    run_id: str,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> StreamingResponse:
    """订阅一次生成。断开或刷新只是退订，后台生成继续跑完，重连可重放。"""
    manager: AiRunManager = ai_run_manager(request)
    try:
        manager.conversations.owned_run(identity["id"], run_id)
    except ConversationError as error:
        _raise(error)
    return StreamingResponse(
        manager.stream(identity["id"], run_id),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


@router.post("/runs/{run_id}/cancel")
async def cancel_run(
    run_id: str,
    request: Request,
    identity: dict[str, Any] = Depends(current_identity),
) -> dict[str, Any]:
    manager: AiRunManager = ai_run_manager(request)
    try:
        run = await manager.cancel(identity["id"], run_id)
    except ConversationError as error:
        _raise(error)
    return {"run": _public_run(run)}


@router.post("/conversations/{conversation_id}/branches", status_code=201)
def branch_conversation(conversation_id: str, payload: ConversationBranchRequest, request: Request,
                        identity=Depends(current_identity)):
    from ..conversation_branches import create_branch
    try:
        return create_branch(conversation_service(request), identity['id'], conversation_id,
                             payload.message_id, payload.request_key)
    except ConversationError as error:
        _raise(error)


@router.get('/conversations/{conversation_id}/branch-map')
def get_conversation_branch_map(conversation_id: str, request: Request, identity=Depends(current_identity)):
    from ..branch_maps import conversation_map
    try:
        return conversation_map(conversation_service(request), identity['id'], conversation_id)
    except ConversationError as error:
        _raise(error)


class ClientDisplayTiming(BaseModel):
    model_config = ConfigDict(extra='forbid')
    phase: Literal['preparing','queued','reviewing','waiting','reasoning','content']
    elapsed_ms: float = Field(ge=0, le=86400000)
    accepted_ms: float = Field(ge=0, le=86400000)
    subscription_delay_ms: float = Field(ge=0, le=86400000)


@router.post('/runs/{run_id}/display-timing')
def display_timing(run_id: str, payload: ClientDisplayTiming, request: Request,
                   identity: dict[str, Any] = Depends(current_identity)):
    try:
        conversation_service(request).owned_run(identity['id'], run_id)
    except ConversationError as error:
        _raise(error)
    request.app.state.diagnostics.record(identity['id'], module='ai', event='stream.first_visible',
        run_id=run_id, phase=payload.phase, duration_ms=payload.elapsed_ms,
        accepted_ms=payload.accepted_ms, subscription_delay_ms=payload.subscription_delay_ms)
    return {'recorded': True}


from ..model_extras import HostedTools, BalanceSettings, validate_balance_settings, get_balance_settings, hosted_settings
from ..harness_image import ImageModelSelection, image_model_selection, save_image_model_selection


@router.get("/image-generation-model")
def get_image_generation_model(request: Request, identity=Depends(current_identity)):
    try:
        return image_model_selection(conversation_service(request), identity["id"])
    except ConversationError as error:
        _raise(error)


@router.put("/image-generation-model")
def put_image_generation_model(payload: ImageModelSelection, request: Request, identity=Depends(current_identity)):
    try:
        return save_image_model_selection(conversation_service(request), identity["id"], payload)
    except ConversationError as error:
        _raise(error)


@router.get("/model-ability-specs")
def model_ability_specs(identity=Depends(current_identity)):
    from ..reasoning_control import MODEL_PROFILES, PROFILES
    # Function calling confirmed in the OpenAI model pages and DeepSeek model details.
    specs = {model: {'reasoning': True, 'protocols': PROFILES[profile]['protocols']}
             for model, profile in MODEL_PROFILES.items()}
    for model in ('o3', 'o4-mini', 'gpt-4o', 'gpt-4o-mini', 'gpt-4.1', 'gpt-4.1-mini',
                  'gpt-5', 'gpt-5-mini', 'gpt-5.4', 'gpt-5.5', 'gpt-6-sol', 'gpt-6-luna',
                  'gpt-6-astra', 'gpt-6.1-sol', 'deepseek-flash', 'deepseek-v4-pro'):
        specs.setdefault(model, {'protocols': ['openai_compatible', 'openai_responses']})['tools'] = True
    for model in ('gemini-2.5-pro', 'gemini-2.5-flash', 'gemini-4-hydrogen'):
        specs.setdefault(model, {'protocols': ['google']})['tools'] = True
    return specs


@router.get("/hosted-tools")
def get_hosted_tools(request: Request, response: Response, provider_profile_id: str | None = None,
                     provider_model_id: str | None = None, identity=Depends(current_identity)):
    response.headers['Cache-Control'] = 'no-store'
    try:
        return hosted_settings(conversation_service(request), identity['id'], provider_profile_id, provider_model_id)
    except ConversationError as error:
        _raise(error)


@router.put("/hosted-tools")
def put_hosted_tools(payload: HostedTools, request: Request, provider_profile_id: str | None = None,
                     provider_model_id: str | None = None, identity=Depends(current_identity)):
    try:
        return hosted_settings(conversation_service(request), identity['id'], provider_profile_id, provider_model_id, payload)
    except ConversationError as error:
        _raise(error)


@router.get("/providers/{provider_id}/balance-settings")
def read_balance_settings(provider_id: str, request: Request, response: Response, identity=Depends(current_identity)):
    service = conversation_service(request)
    response.headers["Cache-Control"] = "no-store"
    try:
        profile = service._provider_by_id(identity["id"], provider_id)
        settings = get_balance_settings(service.credentials, profile)
        return {**settings.model_dump(), 'last_balance': service.balances.last(profile, settings)}
    except ConversationError as error:
        _raise(error)


@router.put("/providers/{provider_id}/balance-settings")
def put_balance_settings(provider_id: str, payload: BalanceSettings, request: Request, identity=Depends(current_identity)):
    service = conversation_service(request)
    try:
        with service._provider_lock:
            profile = service._provider_by_id(identity["id"], provider_id)
            validate_balance_settings(payload)
            service.credentials.set('balance:' + provider_id, payload.for_provider(profile['base_url']))
        return {"ok": True}
    except ConversationError as error:
        _raise(error)


@router.post("/providers/{provider_id}/balance")
async def provider_balance(provider_id: str, request: Request, response: Response, identity=Depends(current_identity)):
    service = conversation_service(request)
    response.headers["Cache-Control"] = "no-store"
    try:
        return await service.balances.refresh(identity['id'], provider_id, 'manual')
    except ConversationError as error:
        _raise(error)


@router.get("/providers/{provider_id}/balance-last")
def last_balance(provider_id: str, request: Request, response: Response, identity=Depends(current_identity)):
    service = conversation_service(request)
    response.headers['Cache-Control'] = 'no-store'
    try:
        with service._provider_lock:
            profile = service._provider_by_id(identity['id'], provider_id)
            return service.balances.last(profile, get_balance_settings(service.credentials, profile))
    except ConversationError as error:
        _raise(error)


@router.post("/provider/connection-probe/{mode}")
async def connection_probe(mode: Literal['plain', 'stream', 'tools'], payload: ReasoningPreview, request: Request,
                           identity=Depends(current_identity)):
    from ..function_tools import ToolSession, ToolTurn
    service = conversation_service(request)
    values = dict(base_url=payload.base_url, model=payload.model, api_key=payload.api_key,
                  request_timeout_seconds=payload.request_timeout_seconds, api_protocol=payload.api_protocol,
                  connection_settings=payload.connection_settings)
    try:
        if payload.provider_id:
            _, config = service.provider_profile_form_runtime(identity['id'], payload.provider_id, **values)
        else:
            _, config = service.provider_form_runtime(identity['id'], **values)
        if not config.model:
            raise ConversationError('请选择要测试的模型')
        provider = build_provider(config, transport=ai_run_manager(request).transport)
        messages = [{'role': 'user', 'content': 'Say hello briefly.'}]
        if mode == 'plain':
            text = await provider.generate_text(messages)
        elif mode == 'stream':
            text = ''
            async for chunk in provider.stream_chat(messages):
                if chunk.kind == 'content':
                    text = (text + chunk.text)[:320]
        else:
            session = ToolSession(provider, [{'role': 'user', 'content': 'Call the connection_test function once.'}])
            tool = {'name':'connection_test','description':'Confirm this connection test.',
                    'parameters':{'type':'object','properties':{},'required':[]}}
            text = ''
            async for item in session.stream_turn([tool]):
                if isinstance(item, ToolTurn) and any(call.name == 'connection_test' for call in item.calls):
                    text = 'connection_test()'
        if not text:
            return {'ok':False, 'text':'模型未返回工具调用' if mode == 'tools' else '模型未返回正文'}
        return {'ok':True, 'text':text[:320]}
    except ConversationError as error:
        _raise(error)
    except ProviderError as error:
        return {'ok':False, 'text':str(error)}
