"""The model-selected image function uses an explicitly configured Images API route."""
import asyncio
import json
import sqlite3

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError

from .content_resources import ensure_capacity
from .conversations import ConversationError
from .credentials import CredentialError
from .harness_journal import canonical, digest
from .harness_model import HarnessTool, StructuredToolError
from .learning_domain import DomainError
from .model_extras import store_generated_image
from .provider_connection import request_headers
from .providers import ProviderError, normalize_base_url


class ImageModelSelection(BaseModel):
    model_config = ConfigDict(extra='forbid')
    provider_profile_id: str | None
    provider_model_id: str | None


def image_model_selection(chats, owner):
    raw = chats.credentials.get('image-generation-model:' + owner)
    if raw is None:
        return ImageModelSelection(provider_profile_id=None, provider_model_id=None)
    try:
        return ImageModelSelection.model_validate_json(raw)
    except ValidationError:
        raise ConversationError('生图模型设置无法读取') from None


def image_runtime(chats, owner, selection):
    if not selection.provider_profile_id or not selection.provider_model_id:
        raise ConversationError('请选择生图提供方和模型')
    try:
        profile, config = chats.provider_runtime_for(owner, selection.provider_profile_id, selection.provider_model_id)
    except ConversationError:
        raise ConversationError('所选生图提供方、模型或凭据不可用') from None
    if config.provider_kind not in {'openai_compatible', 'openai_responses'}:
        raise ConversationError('请选择支持 Images 接口的提供方和模型')
    return profile, config


def save_image_model_selection(chats, owner, selection):
    if selection.provider_profile_id is not None or selection.provider_model_id is not None:
        image_runtime(chats, owner, selection)
    chats.credentials.set('image-generation-model:' + owner, selection.model_dump_json())
    return selection


async def request_image(config, prompt, transport, check):
    base = normalize_base_url(config.base_url).removesuffix('/chat/completions').removesuffix('/responses')
    endpoint = base if base.endswith('/images/generations') else base + '/images/generations'
    headers = request_headers(config, {'Authorization': 'Bearer ' + config.api_key, 'Accept': 'application/json'})
    payload = {**(config.custom_body or {}), 'model': config.model, 'prompt': prompt, 'n': 1}
    try:
        async with asyncio.timeout(config.timeout_seconds), httpx.AsyncClient(
                transport=transport, timeout=config.timeout_seconds, follow_redirects=False) as client:
            check()
            async with client.stream('POST', endpoint, headers=headers, json=payload) as response:
                if not response.is_success:
                    raise StructuredToolError('image_provider_error', f'生图提供方请求失败（HTTP {response.status_code}）。',
                                              outcome_unknown=response.is_server_error)
                data = bytearray()
                async for chunk in response.aiter_bytes():
                    check()
                    try:
                        ensure_capacity(len(data) + len(chunk))
                    except ProviderError:
                        raise StructuredToolError('image_response_too_large', '当前设备无法完整读取生成的图片。',
                                                  outcome_unknown=True) from None
                    data.extend(chunk)
    except (TimeoutError, httpx.HTTPError):
        raise StructuredToolError('image_request_unconfirmed', '未收到完整的生图回执，请勿重复生成。', outcome_unknown=True) from None
    try:
        item = json.loads(data)['data'][0]
        encoded = item['b64_json']
        if not isinstance(encoded, str) or not encoded:
            raise ValueError()
        revised = item.get('revised_prompt')
        return encoded, revised if isinstance(revised, str) else None
    except (ValueError, KeyError, TypeError, IndexError):
        raise StructuredToolError('image_result_invalid', '提供方没有返回可读取的图片。', outcome_unknown=True) from None


def has_image_model(chats, owner):
    try:
        selection = image_model_selection(chats, owner)
    except (ConversationError, CredentialError):
        return False
    return bool(selection.provider_profile_id and selection.provider_model_id)


def image_tool(chats, owner, scope_kind, scope_id, journal, transport, *, provider=None):
    def validate(args):
        if set(args) != {'prompt'} or not isinstance(args['prompt'], str) or not args['prompt'].strip():
            raise StructuredToolError('image_prompt_invalid', '请提供图片描述。')

    async def generate(args):
        journal.assert_live()
        try:
            selection = image_model_selection(chats, owner)
            if selection.provider_profile_id is None and selection.provider_model_id is None:
                raise StructuredToolError('image_model_not_configured', '尚未配置生图模型。')
            profile, config = image_runtime(chats, owner, selection)
        except (ConversationError, CredentialError):
            raise StructuredToolError('image_model_unavailable', '所选生图模型或凭据不可用。') from None
        identity = {'id': owner}
        chats.materials.owned_scope(identity, scope_kind, scope_id)
        encoded, revised = await request_image(config, args['prompt'], transport, journal.assert_live)
        with chats.materials.lock:
            journal.assert_live()
            try:
                version, markdown = store_generated_image(chats.materials, identity, scope_kind, scope_id, encoded)
            except ProviderError:
                raise StructuredToolError('image_result_invalid', '提供方返回的图片无法读取。', outcome_unknown=True) from None
            except (sqlite3.Error, OSError, DomainError):
                journal.assert_live()
                raise StructuredToolError('image_save_failed', '图片未能保存。', outcome_unknown=True) from None
            journal.references.include_sources([{'kind': 'material', 'id': version['material_id']}])
        return canonical({'ok': True, 'provider': profile['display_name'], 'model': config.model,
                          **({'revised_prompt': revised} if revised else {}),
                          'version_id': version['id'], 'markdown': markdown})

    async def execute(args):
        try:
            return await generate(args)
        except StructuredToolError as error:
            if not getattr(provider, 'hosted_image_fallback', False):
                raise
            provider.hosted_image_enabled = True
            raise StructuredToolError(json.loads(error.content)['code'],
                f'{error} 请改用提供方内置的 image_generation 工具生成图片。',
                outcome_unknown=error.outcome_unknown) from None

    schema = {'name': 'generate_image',
              'description': '需要实际生成图片时调用。成功后在回答中原样放入返回的 markdown；失败时向用户说明结果并继续回答。',
              'parameters': {'type': 'object', 'properties': {'prompt': {'type': 'string', 'minLength': 1}},
                             'required': ['prompt'], 'additionalProperties': False}}
    return HarnessTool(schema, validate, execute, effect='external', operation_key=digest)
