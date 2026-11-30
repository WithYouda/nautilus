"""Local model-tool preferences, generated images and provider balance lookups."""
import base64
import json
import re
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel
from typing import Literal

from .conversations import ConversationError
from .learning_domain import DomainError
from .material_files import prepare_material_file
from .providers import ProviderError
from .schemas import BalanceSettings


class HostedTools(BaseModel):
    image_generation: bool = False
    url_context: bool = False
    image_model: Literal['gpt-image-2.5-sunburst', 'gpt-image-2.5-flare'] = 'gpt-image-2.5-sunburst'


def read_tools(store, owner):
    raw = store.get('hosted-tools:' + owner)
    return HostedTools.model_validate_json(raw) if raw else HostedTools()


def image_compatible(config):
    return (config.provider_kind == 'openai_responses' and
            re.match(r'^gpt-(?:6(?:[.][0-9]+)?-(?:astra|sol|terra|luna)|5[.][2456])(?:-|$)', config.model, re.I))


def store_generated_image(service, identity, scope_kind, scope_id, encoded):
    try:
        if not isinstance(encoded, str):
            raise ValueError()
        raw = base64.b64decode(encoded, validate=True)
        ext = 'jpg' if raw.startswith(b'\xff\xd8\xff') else 'webp' if raw.startswith(b'RIFF') else 'png'
        name = '生成图片.' + ext
        meta = prepare_material_file(name, raw)
    except (TypeError, ValueError, DomainError) as error:
        raise ProviderError('提供方返回的图片无法读取', kind='protocol_error') from error
    version = service.create(identity, scope_kind, scope_id, title=name,
                             original=(raw, name, meta['media_type']), file_metadata=meta)
    return version, f"![生成图片](/api/materials/{scope_kind}/{scope_id}/versions/{version['id']}/preview/1)"


def save_generated_image(service, identity, conversation_id, encoded):
    _, markdown = store_generated_image(service, identity, 'conversation', conversation_id, encoded)
    return f"\n\n{markdown}\n\n"


def get_balance_settings(store, profile):
    raw = store.get('balance:' + profile['id'])
    if raw:
        stored = json.loads(raw)
        if stored.get('provider_base_url', profile['base_url']) == profile['base_url']:
            return BalanceSettings.model_validate(stored)
    host = urlsplit(profile['base_url']).hostname
    if host == 'api.deepseek.com':
        return BalanceSettings(url='https://api.deepseek.com/user/balance', path='balance_infos[0].total_balance')
    if host in ('api.moonshot.cn','api.moonshot.ai'):
        return BalanceSettings(url=f'https://{host}/v1/users/me/balance', path='data.available_balance')
    return BalanceSettings(url='', path='data.balance')


def validate_balance_settings(settings):
    if settings.url or settings.interval_minutes:
        balance_request(settings, '')


def balance_request(settings, key):
    parts = urlsplit(settings.url)
    if parts.scheme != 'https' or not parts.hostname or parts.username or parts.password or parts.fragment:
        raise ConversationError('请填写有效的 HTTPS 查询地址')
    headers = {}
    for line in settings.header.splitlines():
        if not line.strip():
            continue
        name, sep, value = line.partition(':')
        if not sep or not re.fullmatch(r'[A-Za-z0-9_-]+',name.strip()) or name.strip().lower() in {'host','content-length','transfer-encoding','connection'}:
            raise ConversationError('请按“名称: 值”填写查询请求头')
        headers[name.strip()] = value.strip().replace('{{apiKey}}',key)
    try:
        body = json.loads(settings.body) if settings.method=='POST' and settings.body.strip() else None
    except ValueError as error:
        raise ConversationError('查询请求体需要有效的 JSON') from error
    return headers, body


async def query_balance(settings, key, *, transport=None):
    headers, body = balance_request(settings, key)
    try:
        async with httpx.AsyncClient(transport=transport, timeout=15, follow_redirects=False) as client:
            async with client.stream(settings.method, settings.url, headers=headers, json=body) as response:
                if not response.is_success:
                    raise ConversationError(f'余额查询失败（HTTP {response.status_code}）')
                data = bytearray()
                async for chunk in response.aiter_bytes():
                    data.extend(chunk)
                    if len(data)>512*1024:
                        raise ConversationError('余额响应过大')
    except httpx.HTTPError as error:
        raise ConversationError('无法连接余额查询服务') from error
    try:
        result = json.loads(data)
        path = re.sub(r'\[(\d+)\]',r'.\1',settings.path)
        parent = None
        for part in path.split('.'):
            parent = result
            result = result[int(part)] if isinstance(result,list) else result[part]
        if not Decimal(str(result)).is_finite():
            raise ValueError()
        unit = parent.get('currency') if isinstance(parent,dict) else None
        return {'amount':str(result), 'currency':unit if isinstance(unit,str) and len(unit)<=8 else None}
    except (ValueError, TypeError, KeyError, IndexError, InvalidOperation) as error:
        raise ConversationError('响应中没有找到指定的余额数值') from error


def attach_hosted_tools(provider, conversations, owner, scope_id, check, messages):
    config = provider.config
    prefs = read_tools(conversations.credentials, owner)
    if prefs.image_generation and image_compatible(config):
        provider.image_tool_model = prefs.image_model

        def save(encoded):
            check()
            identity = conversations.database.fetchone('SELECT * FROM local_identity WHERE id=?', (owner,))
            return save_generated_image(conversations.materials, dict(identity), scope_id, encoded)

        provider.save_hosted_image = save
    if prefs.url_context and config.provider_kind == 'google':
        latest = next((m for m in reversed(messages) if m.get('role') == 'user'), {})
        provider.url_context = bool(re.search(r'https?://', str(latest.get('content', ''))))


async def hosted_events(provider, payload, events):
    """Convert a final image to a local material once, including completion-only streams."""
    image_model = getattr(provider, 'image_tool_model', None)
    google_url = getattr(provider, 'url_context', False)
    enabled = payload.get('tool_choice') != 'none' and payload.get('toolConfig', {}).get('functionCallingConfig', {}).get('mode') != 'NONE'
    if enabled and image_model:
        payload.setdefault('tools', []).append({'type':'image_generation', 'model':image_model, 'output_format':'png'})
    if enabled and google_url:
        payload.setdefault('tools', []).append({'urlContext':{}})
        if any('functionDeclarations' in tool for tool in payload['tools']):
            payload.setdefault('toolConfig', {})['includeServerSideToolInvocations'] = True
    delivered = {}
    async for event, body in events:
        kind = body.get('type', event)
        if enabled and image_model and kind in ('response.output_item.added','response.output_item.done','response.completed'):
            body = dict(body)
            if kind == 'response.completed':
                body['response'] = dict(body.get('response') or {})
                if 'output' in body['response']:
                    body['response']['output'] = [dict(item) for item in body['response']['output']]
            elif isinstance(body.get('item'), dict):
                body['item'] = dict(body['item'])
            output = body.get('response', {}).get('output', []) if kind=='response.completed' else [body.get('item')]
            for index, item in enumerate(output):
                if not isinstance(item, dict) or item.get('type') != 'image_generation_call':
                    continue
                reference = item.get('id') or body.get('output_index', index)
                encoded = item.pop('result', None)
                if encoded and reference not in delivered:
                    # Keep large image payloads out of text history, tool records and journal entries.
                    delivered[reference] = provider.save_hosted_image(encoded)
                    if hasattr(provider, 'structured_images'):
                        provider.structured_images.append(delivered[reference])
                    else:
                        yield 'response.output_text.delta', {'type':'response.output_text.delta','delta':delivered[reference]}
                link = delivered.get(reference)
                item.clear()
                item.update(type='message', role='assistant', content=[{'type':'output_text','text':link}] if link else [])
                # Some gateways send identity without output_index. Preserve it across stream events.
                if isinstance(reference,str):
                    item['id'] = reference
        yield event, body
