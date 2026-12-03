"""Local model-tool preferences, generated images and provider balance lookups."""
import base64
import json
import re
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, Field

from .conversations import ConversationError
from .learning_domain import DomainError
from .material_files import prepare_material_file
from .providers import ProviderError
from .schemas import BalanceSettings


class HostedTools(BaseModel):
    image_generation: bool = False
    url_context: bool = False
    # Empty delegates image-model selection to the Responses provider.
    image_model: str = Field(default='', max_length=160, pattern=r'^[a-zA-Z0-9._:/-]*$')


def hosted_target(service, owner, profile_id=None, record_id=None):
    if (profile_id is None) != (record_id is None):
        raise ConversationError('请选择已登记的提供方和模型。')
    if profile_id is None:
        row = service._provider_row(owner)
        if row is None or not row['default_model_id']:
            return None, []
        profile, record_id = dict(row), row['default_model_id']
    else:
        profile = service._provider_by_id(owner, profile_id)
    model = service.database.fetchone(
        'SELECT model_id FROM provider_model WHERE id=? AND provider_profile_id=?',
        (record_id, profile['id']))
    if model is None:
        raise ConversationError('所选模型已不可用。')
    name = model['model_id']
    options = service.connection_settings(profile).get('model_options', {}).get(name, {})
    model_type = options.get('type')
    if not model_type:
        model_type = ('image' if re.match(r'^(gpt-image|dall-e)', name, re.I)
                      else 'embedding' if 'embedding' in name.lower() else 'chat')
    if model_type != 'chat':
        return record_id, []
    route = options.get('route') or {}
    protocol = route.get('protocol') or service._protocol(profile, name)
    allowed = {'openai_responses': ['image_generation'], 'google': ['url_context']}
    return record_id, allowed.get(protocol, [])


def read_tools(store, owner, record_id):
    raw = store.get(f'hosted-model:{owner}:{record_id}') if record_id else None
    return HostedTools.model_validate_json(raw) if raw else HostedTools()


def hosted_settings(service, owner, profile_id=None, record_id=None, update=None):
    with service._provider_lock:
        record_id, available = hosted_target(service, owner, profile_id, record_id)
        if update is None:
            prefs = read_tools(service.credentials, owner, record_id)
        else:
            if not record_id or (update.image_generation and 'image_generation' not in available
                                 or update.url_context and 'url_context' not in available):
                raise ConversationError('此连接无法使用所选工具。')
            prefs = update
            service.credentials.set(f'hosted-model:{owner}:{record_id}', prefs.model_dump_json())
        return {**prefs.model_dump(), 'image_generation': prefs.image_generation and 'image_generation' in available,
                'url_context': prefs.url_context and 'url_context' in available, 'available': available}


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


def attach_hosted_tools(provider, conversations, owner, scope_id, check, messages, *, binding=None, scope_kind='conversation'):
    config = provider.config
    record_id = binding[1] if binding else None
    prefs = read_tools(conversations.credentials, owner, record_id)
    if not (prefs.image_generation or prefs.url_context):
        return
    _, available = hosted_target(conversations, owner, *binding)
    if 'image_generation' in available and prefs.image_generation and config.provider_kind == 'openai_responses':
        provider.hosted_image_enabled = True
        provider.image_tool_model = prefs.image_model

        def save(encoded):
            check()
            identity = conversations.database.fetchone('SELECT * FROM local_identity WHERE id=?', (owner,))
            _, link = store_generated_image(conversations.materials, dict(identity), scope_kind, scope_id, encoded)
            return f'\n\n{link}\n\n'

        provider.save_hosted_image = save
    if 'url_context' in available and prefs.url_context and config.provider_kind == 'google':
        latest = next((m for m in reversed(messages) if m.get('role') == 'user'), {})
        provider.url_context = bool(re.search(r'https?://', str(latest.get('content', ''))))


def attach_discussion_tools(provider, chats, owner, discussion_id, snapshot, scope, check, messages, decoder):
    if (scope or {}).get('mode') == 'only' or not snapshot.get('provider_model_id'):
        return
    if decoder and decoder.output == 'json':
        provider.structured_images = []
    attach_hosted_tools(provider, chats, owner, discussion_id, check, messages,
                        binding=(snapshot.get('provider_profile_id'), snapshot['provider_model_id']),
                        scope_kind='discussion')


async def visible_hosted_chunks(provider, chunks):
    from .providers import ProviderChunk
    async for chunk in chunks:
        yield chunk
    for image in getattr(provider, 'structured_images', ()):
        yield ProviderChunk('content', image)


async def hosted_events(provider, payload, events):
    """Convert a final image to a local material once, including completion-only streams."""
    image_model = getattr(provider, 'image_tool_model', None)
    image_enabled = getattr(provider, 'hosted_image_enabled', bool(image_model))
    google_url = getattr(provider, 'url_context', False)
    enabled = payload.get('tool_choice') != 'none' and payload.get('toolConfig', {}).get('functionCallingConfig', {}).get('mode') != 'NONE'
    if enabled and image_enabled:
        payload.setdefault('tools', []).append({'type':'image_generation', **({'model':image_model} if image_model else {}), 'output_format':'png'})
    if enabled and google_url:
        payload.setdefault('tools', []).append({'urlContext':{}})
        if any('functionDeclarations' in tool for tool in payload['tools']):
            payload.setdefault('toolConfig', {})['includeServerSideToolInvocations'] = True
    from .providers import ProviderChunk
    from uuid import uuid4
    delivered = {}
    image_calls = {}
    finished = set()
    publish = getattr(provider, 'hosted_image_event', None)

    from .tool_trace_args import safe_call_args
    image_args = {}
    image_options = next((t for t in payload.get('tools', []) if t.get('type') == 'image_generation'), {})
    indexed_calls = {}
    identified_calls = {}

    def call_reference(item_id, output_index):
        # Gateways may omit the ID on progress frames or first provide it at completion.
        reference = identified_calls.get(item_id, indexed_calls.get(output_index, item_id or output_index))
        if item_id:
            identified_calls[item_id] = reference
        if output_index is not None:
            indexed_calls[output_index] = reference
        return reference

    def record_args(reference, *sources):
        previous = image_args.get(reference, {})
        args = {**image_options, **previous, 'tool': 'image_generation'}
        for source in sources:
            args.update({k: v for k, v in source.items() if k not in {'result', 'type'} and v is not None and v != ''})
        image_args[reference] = safe_call_args(args, image=True,
            secrets=(getattr(getattr(provider, 'config', None), 'api_key', None),))
        return previous != image_args[reference]

    def image_event(reference, status=None, *, updated=False):
        if not publish or reference in finished and not updated:
            return
        if reference not in image_calls:
            image_calls[reference] = f'hosted-image/{uuid4()}'
            publish(ProviderChunk('tool_start', json.dumps({'call_id': image_calls[reference], 'name': 'generate_image',
                'label': '内置工具生成图片', 'call_args': image_args[reference]}, ensure_ascii=False)))
        if status:
            finished.add(reference)
            message = ('未取得生成图片' if status == 'failed' else image_model or '已生成图片')
            publish(ProviderChunk('tool_end', json.dumps({'call_id': image_calls[reference], 'status': status,
                'message': message, 'call_args': image_args[reference]}, ensure_ascii=False)))
    async for event, body in events:
        kind = body.get('type', event)
        if enabled and image_enabled and kind in ('response.image_generation_call.in_progress',
                'response.image_generation_call.generating', 'response.image_generation_call.partial_image'):
            item = body.get('item') if isinstance(body.get('item'), dict) else {}
            reference = call_reference(body.get('item_id') or item.get('id'), body.get('output_index'))
            if reference is not None:
                changed = record_args(reference, body, item)
                image_event(reference)
                if (publish and changed and reference not in finished
                        and ('prompt' in image_args[reference] or 'revised_prompt' in image_args[reference])):
                    publish(ProviderChunk('tool_progress', json.dumps({'call_id': image_calls[reference],
                        'call_args': image_args[reference]}, ensure_ascii=False)))
            continue
        if enabled and image_enabled and kind in ('response.output_item.added','response.output_item.done','response.completed'):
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
                reference = call_reference(item.get('id'), body.get('output_index', index if kind == 'response.completed' else None))
                if reference is None:
                    reference = index
                changed = record_args(reference, item)
                image_event(reference)
                if reference in delivered and changed:
                    image_event(reference, 'succeeded', updated=True)
                encoded = item.pop('result', None)
                if encoded and reference not in delivered:
                    # Keep large image payloads out of text history, tool records and journal entries.
                    try:
                        delivered[reference] = provider.save_hosted_image(encoded)
                    except Exception:
                        image_event(reference, 'failed')
                        raise
                    image_event(reference, 'succeeded')
                    if hasattr(provider, 'structured_images'):
                        provider.structured_images.append(delivered[reference])
                    else:
                        yield 'response.output_text.delta', {'type':'response.output_text.delta','delta':delivered[reference]}
                if item.get('status') == 'failed' or kind == 'response.completed' and reference not in delivered:
                    image_event(reference, 'failed')
                link = delivered.get(reference)
                item_id = item.get('id') or reference
                item.clear()
                item.update(type='message', role='assistant', content=[{'type':'output_text','text':link}] if link else [])
                # Some gateways send identity without output_index. Preserve it across stream events.
                if isinstance(item_id,str):
                    item['id'] = item_id
        if kind == 'response.completed':
            for reference in image_calls.keys() - finished:
                image_event(reference, 'failed')
        yield event, body
