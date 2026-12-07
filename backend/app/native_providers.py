"""Explicit native API adapters. Web search is opt-in for chat runs only.

Protocol references:
https://developers.openai.com/api/docs/guides/tools-web-search
https://ai.google.dev/api/generate-content
https://platform.claude.com/docs/en/agents-and-tools/tool-use/web-search-tool
"""
from __future__ import annotations

from contextlib import aclosing
import json
import time
from typing import Any, AsyncIterator
from urllib.parse import quote, urlsplit
from uuid import uuid4

import httpx

from .search_preview import fallback_icon
from .response_text_clean import clean_response_events, clean_text
from .response_summaries import PublicSummaries
from .provider_connection import request_headers
from .providers import ProviderChunk, ProviderConfig, ProviderError, deepseek_flash_web, normalize_base_url
from .providers import context_limit_error, CONTEXT_LIMIT_MESSAGE
from .provider_network import ProviderHTTPClient, timeout_message
from .provider_messages import encode_messages
from .teaching_wire import apply_json_output
from .reasoning_wire import apply_reasoning_parameters
from .model_metadata import add_catalog_entry
from .content_resources import ensure_capacity
from tempfile import SpooledTemporaryFile



def _object(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _array(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _status(kind: str, status: str) -> ProviderChunk:
    return ProviderChunk("search_status", json.dumps({"status": status, "provider": kind}))


def _sources(items: list[dict[str, str]], *, search_suggestions_html: str | None = None) -> ProviderChunk:
    payload: dict[str, Any] = {"items": items}
    if search_suggestions_html is not None:
        payload["search_suggestions_html"] = search_suggestions_html
    return ProviderChunk("search_sources", json.dumps(payload, ensure_ascii=False))


def _source(title: Any, url: Any, metadata=None) -> dict[str, str] | None:
    if not isinstance(url, str) or len(url) > 4096:
        return None
    try:
        parsed = urlsplit(url)
        hostname = parsed.hostname
    except ValueError:
        return None
    if parsed.scheme not in {"http", "https"} or not hostname or parsed.username or parsed.password:
        return None
    icon = fallback_icon(url)
    if not icon:
        return None
    metadata = metadata or {}
    page = {"title": str(title or parsed.netloc)[:300], "url": url, "favicon_url": icon}
    for key in ('favicon_url', 'thumbnail_url'):
        if fallback_icon(metadata.get(key)):
            page[key] = metadata[key]
    if isinstance(metadata.get('site_name'), str):
        page['site_name'] = metadata['site_name'][:300]
    return page


def collect_web_call(call, sources):
    if call.get("type") not in {"web_search_call", "deepseek_web_search"}:
        return None
    if call.get("status") == "completed":
        action = _object(call.get("action"))
        for entry in [*_array(action.get("sources")), *_array(call.get("sources")), call.get("page")]:
            entry = _object(entry)
            source = _source(entry.get("title"), entry.get("url"), entry)
            if source:
                sources[source["url"]] = source
    return call.get("status")


class NativeSearchCalls:
    """Publish only provider-observed calls and their own returned pages."""

    def __init__(self, provider):
        self.provider = provider
        self.started = set()
        self.ended = {}
        self.queries = {}
        self.scope = uuid4().hex
        self.indices = {}
        self.ids = {}

    def event(self, key, *, query=None, status=None, items=None):
        prior = self.queries.get(key)
        if query:
            self.queries[key] = query
        query = self.queries.get(key)
        if key in self.ended:
            # An authoritative final snapshot can enrich the initial receipt.
            prior_status, prior_items = self.ended[key]
            status = status or prior_status
            items = items or prior_items
            if query == prior and (status, items) == self.ended[key]:
                return
        call_id = f'native-search/{self.scope}/{key}'
        if key not in self.started:
            self.started.add(key)
            yield ProviderChunk('tool_start', json.dumps({'call_id': call_id, 'name': 'native_search',
                'service_name': self.provider, 'query': query}, ensure_ascii=False))
            yield _status(self.provider, 'running')
        if status in {'completed', 'failed'}:
            self.ended[key] = status, items
            outcome = 'succeeded' if status == 'completed' else 'failed'
            result = {'mode': 'native', 'status': outcome, 'service_name': self.provider, 'items': items or []}
            if query:
                result['query'] = query
            yield ProviderChunk('tool_end', json.dumps({'call_id': call_id, 'status': outcome,
                'result': result, **({'query': query} if query else {})}, ensure_ascii=False))

    def observe(self, call, index):
        if call.get("type") not in {"web_search_call", "deepseek_web_search"}:
            return
        pages = {}
        status = collect_web_call(call, pages)
        query = search_query(call)
        call_id = call.get('id')
        key = self.indices.get(index, call_id or index)
        if isinstance(call_id, str):
            key = self.ids.setdefault(call_id, key if isinstance(key, int) else call_id)
        self.indices[index] = key
        yield from self.event(key, query=query, status=status, items=list(pages.values()))


def search_query(call):
    for value in (call.get('action'), call, call.get('input'), call.get('arguments')):
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                continue
        for key in ('query', 'queries', 'url', 'pattern'):
            field = _object(value).get(key)
            if isinstance(field, list):
                field = '、'.join(q for q in field if isinstance(q, str))
            if isinstance(field, str) and field.strip():
                return field.strip()[:2000]


class NativeSearchStream:
    """Observe server-side activity separately from locally executable function calls."""

    def __init__(self, kind):
        self.kind = kind
        self.calls = NativeSearchCalls(kind)
        self.sources = {}
        self.searched = self.failed = False
        self.queries = []
        self.suggestion = None
        self.inputs = {}

    def collect(self, item, index):
        yield from self.calls.observe(item, index)
        outcome = collect_web_call(item, self.sources)
        self.searched |= outcome == 'completed'
        self.failed |= outcome == 'failed'

    def source(self, item):
        page = _source(item.get('title'), item.get('url') or item.get('uri'), item)
        if page:
            self.sources[page['url']] = page
        return page

    def chat(self, choice):
        delta = _object(choice.get('delta'))
        event = _object(choice.get('server_tool_event'))
        calls = [event['call']] if isinstance(event.get('call'), dict) else []
        for step in _array(delta.get('server_tool_calls')):
            calls.extend(_array(_object(step).get('calls')))
        for index, call in enumerate(calls):
            yield from self.collect(_object(call), index)
        for note in _array(delta.get('annotations')):
            self.source(_object(_object(note).get('url_citation')))

    def responses(self, event, body):
        if event not in {'response.output_item.added', 'response.output_item.done',
                         'response.output_text.annotation.added', 'response.completed'}:
            return
        annotations = [_object(body.get('annotation'))]
        output = (_array(_object(body.get('response')).get('output')) if event == 'response.completed'
                  else [_object(body.get('item'))])
        for index, item in enumerate(output):
            item = _object(item)
            if not item.get('status') and event in {'response.output_item.done', 'response.completed'}:
                item = {**item, 'status': 'completed'}
            yield from self.collect(item, body.get('output_index', index))
            for part in _array(item.get('content')):
                annotations.extend(_array(_object(part).get('annotations')))
        for note in annotations:
            if _object(note).get('type') == 'url_citation':
                self.source(_object(note.get('url_citation')) or note)

    def google(self, candidate):
        grounding = _object(candidate.get('groundingMetadata'))
        for query in _array(grounding.get('webSearchQueries')):
            if isinstance(query, str) and query not in self.queries:
                self.queries.append(query)
        suggestion = _object(grounding.get('searchEntryPoint')).get('renderedContent')
        if isinstance(suggestion, str) and len(suggestion.encode()) <= 65536:
            self.suggestion = suggestion
        self.searched |= bool(self.queries or grounding.get('groundingChunks') or self.suggestion)
        for part in _array(_object(candidate.get('content')).get('parts')):
            for field in ('toolCall', 'toolResponse'):
                item = _object(_object(part).get(field))
                if item.get('toolType') not in {'GOOGLE_SEARCH_WEB', 'GOOGLE_SEARCH_IMAGE'}:
                    continue
                key = item.get('id') or item['toolType']
                query = search_query(_object(item.get('args')))
                status = None
                if field == 'toolResponse':
                    failed = bool(_object(item.get('response')).get('error'))
                    status = 'failed' if failed else 'completed'
                    self.failed |= failed
                    self.searched |= not failed
                yield from self.calls.event(key, query=query, status=status)
        for item in _array(grounding.get('groundingChunks')):
            self.source(_object(_object(item).get('web')))

    def anthropic(self, kind, body):
        index = body.get('index')
        block = _object(body.get('content_block'))
        delta = _object(body.get('delta'))
        if kind == 'content_block_start':
            if block.get('type') == 'server_tool_use' and block.get('name') in {'web_search', 'deepseek_web_search'}:
                key = block.get('id') or index
                self.inputs[index] = {'key': key, 'json': ''}
                yield from self.calls.event(key, query=search_query(block))
            if block.get('type') == 'web_search_tool_result':
                key = block.get('tool_use_id') or index
                result = block.get('content')
                if _object(result).get('type') == 'web_search_tool_result_error':
                    yield from self.calls.event(key, status='failed')
                    raise ProviderError("提供方网络搜索失败", kind="upstream_error")
                if isinstance(result, list):
                    self.searched = True
                    pages = [self.source(item) for item in result if _object(item).get('type') == 'web_search_result']
                    yield from self.calls.event(key, status='completed', items=[p for p in pages if p])
        if delta.get('type') == 'input_json_delta' and index in self.inputs:
            self.inputs[index]['json'] += str(delta.get('partial_json') or '')
        if kind == 'content_block_stop' and index in self.inputs:
            entry = self.inputs.pop(index)
            yield from self.calls.event(entry['key'], query=search_query({'arguments': entry['json']}))
        for note in [*_array(block.get('citations')), _object(delta.get('citation'))]:
            if _object(note).get('type') == 'web_search_result_location':
                self.source(note)

    def finish(self):
        if self.sources or self.suggestion is not None:
            yield _sources(list(self.sources.values()), search_suggestions_html=self.suggestion)
        queries = list(dict.fromkeys([*self.queries, *self.calls.queries.values()]))
        yield ProviderChunk('search_status', json.dumps({
            'status': 'succeeded' if self.searched else 'failed' if self.failed else 'not_used',
            'provider': self.kind, **({'query': '、'.join(queries)} if queries else {})
        }, ensure_ascii=False))


class _NativeProvider:
    kind = ""
    endpoint_suffix = ""

    def __init__(self, config: ProviderConfig, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.config = config
        self._transport = transport

    @property
    def base(self) -> str:
        try:
            return normalize_base_url(self.config.base_url)
        except ValueError as error:
            raise ProviderError(str(error), kind="config_error") from error

    def _client(self) -> httpx.AsyncClient:
        return ProviderHTTPClient(
            timeout=httpx.Timeout(float(self.config.idle_timeout_seconds), connect=10.0),
            total_timeout=float(self.config.timeout_seconds),
            transport=self._transport,
            diagnostics=getattr(self, 'diagnostics', None),
        )

    def _headers(self) -> dict[str, str]:
        raise NotImplementedError

    def _error(self, response: httpx.Response) -> ProviderError:
        status = response.status_code
        if status in (401, 403):
            return ProviderError("提供方拒绝了当前 API 密钥", kind="auth_error")
        if status == 429:
            return ProviderError("提供方限流，请稍后重试", kind="rate_limited")
        if status == 404:
            return ProviderError("提供方接口路径不存在，请核对 Base URL", kind="endpoint_not_found")
        return ProviderError(
            f"提供方服务异常（HTTP {status}）" if status >= 500 else f"提供方拒绝了请求（HTTP {status}）",
            kind="upstream_error" if status >= 500 else "request_error",
        )

    async def _response_error(self, response):
        if response.status_code in (400, 413, 422):
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body.extend(chunk[:max(0, 65536 - len(body))])
                if len(body) >= 65536:
                    break
            if context_limit_error(bytes(body)):
                return ProviderError(CONTEXT_LIMIT_MESSAGE, kind='context_limit')
        return self._error(response)

    async def _post_json(self, url: str, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            async with self._client() as client:
                async with client.stream("POST", url, headers=self._headers(), json={**(getattr(self.config, "custom_body", None) or {}), **payload}) as response:
                    if not response.is_success:
                        raise await self._response_error(response)
                    body = await _read_bounded(response)
        except httpx.TimeoutException as error:
            raise ProviderError(timeout_message(error), kind="timeout") from error
        except httpx.HTTPError as error:
            raise ProviderError(f"无法连接提供方：{type(error).__name__}", kind="network_error") from error
        try:
            parsed = json.loads(body)
        except (ValueError, UnicodeDecodeError) as error:
            raise ProviderError("提供方响应无法解析", kind="protocol_error") from error
        if not isinstance(parsed, dict):
            raise ProviderError("提供方响应格式不正确", kind="protocol_error")
        return parsed

    async def _events(self, url: str, payload: dict[str, Any]) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        from .model_extras import hosted_events
        stream = self._wire_events(url, payload)
        try:
            async with aclosing(hosted_events(self, payload, stream)) as hosted:
                events = clean_response_events(hosted) if self.kind == "openai_responses" else hosted
                async for event in events:
                    yield event
        finally:
            await stream.aclose()

    async def _wire_events(self, url: str, payload: dict[str, Any]) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        try:
            async with self._client() as client:
                async with client.stream("POST", url, headers=self._headers(), json={**(getattr(self.config, "custom_body", None) or {}), **payload}) as response:
                    if not response.is_success:
                        raise await self._response_error(response)
                    event_name = ""
                    data_lines: list[str] = []
                    size = 0
                    count = 0
                    async for line in response.aiter_lines():
                        size += len(line.encode("utf-8"))
                        ensure_capacity(size)
                        if not line:
                            if data_lines:
                                data = "\n".join(data_lines)
                                if data == "[DONE]":
                                    yield "[DONE]", {}
                                else:
                                    try:
                                        parsed = json.loads(data)
                                    except ValueError as error:
                                        raise ProviderError("提供方流式事件无法解析", kind="protocol_error") from error
                                    if not isinstance(parsed, dict):
                                        raise ProviderError("提供方流式事件格式不正确", kind="protocol_error")
                                    if 'error' in parsed and context_limit_error(parsed):
                                        raise ProviderError(CONTEXT_LIMIT_MESSAGE, kind='context_limit')
                                    diagnostic = getattr(self, 'diagnostics', None)
                                    if diagnostic:
                                        diagnostic.capture_usage(parsed)
                                    yield event_name, parsed
                                count += 1
                            event_name, data_lines, size = "", [], 0
                        elif line.startswith("event:"):
                            event_name = line[6:].strip()
                        elif line.startswith("data:"):
                            data_lines.append(line[5:].strip())
                    if data_lines:
                        raise ProviderError("提供方流式响应未正常结束", kind="protocol_error")
        except httpx.TimeoutException as error:
            raise ProviderError(timeout_message(error), kind="timeout") from error
        except httpx.HTTPError as error:
            raise ProviderError(f"无法连接提供方：{type(error).__name__}", kind="network_error") from error

    async def list_models(self) -> list[str]:
        return [entry['id'] for entry in await self.list_model_catalog()]

    async def list_model_catalog(self) -> list[dict[str, Any]]:
        raise NotImplementedError

    async def _model_catalog(self, url: str, *, key: str = "data") -> list[dict[str, Any]]:
        try:
            async with self._client() as client:
                async with client.stream("GET", url, headers=self._headers()) as response:
                    if not response.is_success:
                        raise await self._response_error(response)
                    body = await _read_bounded(response)
        except httpx.TimeoutException as error:
            raise ProviderError("获取模型列表超时", kind="timeout") from error
        except httpx.HTTPError as error:
            raise ProviderError(f"无法获取模型列表：{type(error).__name__}", kind="network_error") from error
        try:
            parsed = json.loads(body)
        except (ValueError, UnicodeDecodeError) as error:
            raise ProviderError("提供方模型列表无法解析", kind="protocol_error") from error
        values = _object(parsed).get(key)
        if not isinstance(values, list):
            raise ProviderError("提供方模型列表格式不正确", kind="protocol_error")
        result = {}
        metadata_conflicts = {}
        for value in values[:500]:
            model = (_object(value).get("name") if self.kind == "google" else _object(value).get("id")) if isinstance(value, dict) else value
            if isinstance(model, str) and 0 < len(model.strip()) <= 120:
                candidate = model.strip().removeprefix("models/") if self.kind == "google" else model.strip()
                add_catalog_entry(result, candidate, value, self.kind, metadata_conflicts)
        return [result[model] for model in sorted(result, key=str.casefold)]

    async def test_connection(self) -> dict[str, Any]:
        started = time.monotonic()
        await self.generate_text([{"role": "user", "content": "只回复 OK。"}], max_tokens=None)
        return {"model": self.config.model, "latency_ms": int((time.monotonic() - started) * 1000)}


async def _read_bounded(response: httpx.Response) -> bytes:
    size = 0
    # The spool threshold controls buffering, not document length. The shared
    # HTTP client enforces a total deadline and current memory capacity.
    with SpooledTemporaryFile(max_size=1024 * 1024) as buffer:
        async for chunk in response.aiter_bytes():
            size += len(chunk)
            ensure_capacity(size)
            buffer.write(chunk)
        buffer.seek(0)
        return buffer.read()


class OpenAIResponsesProvider(_NativeProvider):
    kind = "openai_responses"

    @property
    def endpoint(self) -> str:
        base = self.base
        return base if base.endswith("/responses") else f"{base}/responses"

    def _headers(self) -> dict[str, str]:
        return request_headers(self.config, {"Authorization": f"Bearer {self.config.api_key}", "Content-Type": "application/json"})

    async def _wire_events(self, url: str, payload: dict[str, Any]) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        # A terminal Responses event completes the request even if the transport
        # stays open. Some services send the answer in item/response snapshots.
        emitted = []
        done_items = {}
        summaries = PublicSummaries()
        async with aclosing(super()._wire_events(url, payload)) as events:
            async for event, body in events:
                kind = body.get("type") or event
                response = _object(body.get("response"))
                if kind in {"response.incomplete", "response.failed", "error"} or (
                        kind == "response.completed" and response.get("status") in ("incomplete", "failed")):
                    reason = _object(response.get("incomplete_details")).get("reason")
                    error_code = _object(response.get("error") or body.get("error")).get("code") or body.get("code")
                    if reason == "max_output_tokens":
                        raise ProviderError("模型服务报告已达到输出长度上限，回答没有生成完整。", kind="output_truncated")
                    if reason == "content_filter":
                        raise ProviderError("模型服务停止了本次内容输出。", kind="content_filtered")
                    if context_limit_error(response.get('error') or body):
                        raise ProviderError(CONTEXT_LIMIT_MESSAGE, kind="context_limit")
                    if error_code == "rate_limit_exceeded":
                        raise ProviderError("模型服务限制了请求频率，请稍后重试。", kind="rate_limited")
                    if kind != "response.completed":
                        raise ProviderError(f"模型服务返回 {kind} 事件，本轮未完成。", kind="upstream_error")
                for tail in summaries.observe(kind, body):
                    yield "response.reasoning_summary_text.delta", {"type": "response.reasoning_summary_text.delta", "delta": tail}
                if kind == "response.output_text.delta" and isinstance(body.get("delta"), str):
                    emitted.append(body["delta"])
                elif kind == "response.output_item.done" and isinstance(body.get("output_index"), int):
                    item = _object(body.get("item"))
                    if item.get("type") == "message":
                        done_items[body["output_index"]] = item
                elif kind == "response.completed":
                    response = _object(body.get("response"))
                    output = _array(response.get("output")) or [done_items[i] for i in sorted(done_items)]
                    parts = [p for item in output if _object(item).get("type") == "message"
                             for p in _array(item.get("content")) if isinstance(p, dict)]
                    if response.get("status") == "completed" and not any(p.get("type") == "refusal" for p in parts):
                        final = "".join(p["text"] for p in parts if p.get("type") == "output_text" and isinstance(p.get("text"), str))
                        final = final or (response.get("output_text") if isinstance(response.get("output_text"), str) else "")
                        prior = "".join(emitted)
                        if final.startswith(prior) and len(final) > len(prior):
                            yield "response.output_text.delta", {"type": "response.output_text.delta", "delta": final[len(prior):]}
                yield event, body
                if kind in {"response.completed", "response.failed", "response.incomplete", "error", "[DONE]"}:
                    return

    def _payload(self, messages: list[dict[str, Any]], *, stream: bool, max_tokens: int | None = None, json_mode: bool = False) -> dict[str, Any]:
        payload: dict[str, Any] = {"model": self.config.model, "input": encode_messages(messages, self.kind), "stream": stream, "store": False}
        if max_tokens is not None:
            payload["max_output_tokens"] = max_tokens
        if json_mode:
            payload["text"] = {"format": {"type": "json_object"}}
        if stream and getattr(self.config, "web_search", False):
            payload["tools"] = [{"type": "deepseek_web_search" if deepseek_flash_web(self.config) else "web_search"}]
            if not deepseek_flash_web(self.config):
                payload["include"] = ["web_search_call.action.sources"]
        apply_json_output(payload, self.kind, messages)
        apply_reasoning_parameters(payload, self.config)
        return payload

    async def stream_chat(self, messages: list[dict[str, Any]]) -> AsyncIterator[ProviderChunk]:
        enabled = bool(getattr(self.config, "web_search", False))
        seen = False
        search = NativeSearchStream(self.kind)
        completed = False
        completion = "unknown"
        async for event, body in self._events(self.endpoint, self._payload(messages, stream=True)):
            event = str(body.get("type") or event)
            if enabled:
                for chunk in search.responses(event, body):
                    yield chunk
            if event == "response.output_text.delta":
                delta = body.get("delta")
                if isinstance(delta, str) and delta:
                    seen = True
                    yield ProviderChunk("content", delta)
            elif event == "response.completed":
                response = _object(body.get("response"))
                if response.get("status") not in {None, "completed"}:
                    raise ProviderError("提供方回复未正常完成", kind="protocol_error")
                if any(_object(part).get("type") == "refusal"
                       for output in _array(response.get("output"))
                       for part in _array(_object(output).get("content"))):
                    raise ProviderError("提供方拒绝生成本次内容", kind="content_filtered")
                completed = True
                completion = "complete" if response.get("status") == "completed" else "unknown"
            elif event in {"response.reasoning_text.delta", "response.reasoning_summary_text.delta"}:
                delta = body.get("delta")
                if isinstance(delta, str) and delta:
                    yield ProviderChunk("reasoning", delta)
            elif event in {"response.refusal.delta", "response.refusal.done"}:
                raise ProviderError("提供方拒绝生成本次内容", kind="content_filtered")
            elif event == "[DONE]":
                break
        if not completed:
            raise ProviderError("提供方流式响应未正常结束", kind="protocol_error")
        if not seen:
            raise ProviderError("提供方流式响应没有正文", kind="protocol_error")
        if enabled:
            for chunk in search.finish():
                yield chunk
        yield ProviderChunk("completion", completion)

    async def generate_text(self, messages: list[dict[str, Any]], *, max_tokens: int | None = None, json_mode: bool = False) -> str:
        # Responses JSON mode requires an explicit JSON instruction in the input.
        inputs = ([{"role": "system", "content": "Return only a valid JSON object."}] + messages) if json_mode else messages
        body = await self._post_json(self.endpoint, self._payload(inputs, stream=False, max_tokens=max_tokens, json_mode=json_mode))
        if body.get("status") == "incomplete":
            raise ProviderError("提供方输出达到长度上限，结果不完整", kind="output_truncated")
        if body.get("status") != "completed":
            raise ProviderError("提供方未完成回复", kind="protocol_error")
        parts = [p.get("text") for item in _array(body.get("output")) if _object(item).get("type") == "message" for p in _array(_object(item).get("content")) if _object(p).get("type") == "output_text"]
        value = clean_text("".join(part for part in parts if isinstance(part, str)))
        if not value.strip():
            raise ProviderError("提供方没有返回最终文本", kind="protocol_error")
        return value

    async def list_model_catalog(self) -> list[dict[str, Any]]:
        base = self.base.removesuffix("/responses")
        return await self._model_catalog(f"{base}/models")


class GoogleProvider(_NativeProvider):
    kind = "google"

    def _headers(self) -> dict[str, str]:
        return request_headers(self.config, {"x-goog-api-key": self.config.api_key, "Content-Type": "application/json"})

    def _endpoint(self, stream: bool) -> str:
        base = self.base
        model = quote(self.config.model.removeprefix("models/"), safe="")
        action = "streamGenerateContent?alt=sse" if stream else "generateContent"
        return f"{base}/models/{model}:{action}"

    def _payload(self, messages: list[dict[str, Any]], *, stream: bool, max_tokens: int | None = None, json_mode: bool = False) -> dict[str, Any]:
        system = "\n".join(str(m.get("content", "")) for m in messages if m.get("role") == "system")
        contents = encode_messages(messages, self.kind)
        payload: dict[str, Any] = {"contents": contents}
        if system:
            payload["systemInstruction"] = {"parts": [{"text": system}]}
        generation: dict[str, Any] = {}
        if max_tokens is not None:
            generation["maxOutputTokens"] = max_tokens
        if json_mode:
            generation["responseMimeType"] = "application/json"
        if generation:
            payload["generationConfig"] = generation
        if stream and getattr(self.config, "web_search", False):
            payload["tools"] = [{"googleSearch": {}}]
        apply_json_output(payload, self.kind, messages)
        apply_reasoning_parameters(payload, self.config)
        return payload

    @staticmethod
    def _candidate(body: dict[str, Any]) -> dict[str, Any]:
        candidates = _array(body.get("candidates"))
        return _object(candidates[0]) if candidates else {}

    async def stream_chat(self, messages: list[dict[str, Any]]) -> AsyncIterator[ProviderChunk]:
        enabled = bool(getattr(self.config, "web_search", False))
        saw = False
        got_event = False
        finished = False
        search = NativeSearchStream(self.kind)
        async for event, body in self._events(self._endpoint(True), self._payload(messages, stream=True)):
            if event == "[DONE]":
                break
            got_event = True
            if "error" in body:
                raise ProviderError("提供方流式请求失败", kind="upstream_error")
            candidate = self._candidate(body)
            if not candidate:
                if body.get("promptFeedback"):
                    raise ProviderError("提供方未返回可用内容", kind="content_filtered")
                continue
            finish_reason = candidate.get("finishReason")
            if finish_reason is not None and not isinstance(finish_reason, str):
                raise ProviderError("提供方返回了无效的结束原因", kind="protocol_error")
            if finish_reason in {"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT"}:
                raise ProviderError("提供方未返回可用内容", kind="content_filtered")
            if finish_reason not in {None, "STOP", "MAX_TOKENS"}:
                raise ProviderError("提供方未完成回复", kind="protocol_error")
            if candidate.get("finishReason") == "STOP":
                finished = True
            for part in _array(_object(candidate.get("content")).get("parts")):
                part = _object(part)
                value = part.get("text")
                if not isinstance(value, str) or not value:
                    continue
                if part.get("thought") is True:
                    yield ProviderChunk("reasoning", value)
                else:
                    saw = True
                    yield ProviderChunk("content", value)
            if finish_reason == "MAX_TOKENS":
                raise ProviderError("提供方输出达到长度上限，结果不完整", kind="output_truncated")
            if enabled:
                for chunk in search.google(candidate):
                    yield chunk
        if not got_event or not finished:
            raise ProviderError("提供方流式响应未正常结束", kind="protocol_error")
        if not saw:
            raise ProviderError("提供方流式响应没有正文", kind="protocol_error")
        if enabled:
            for chunk in search.finish():
                yield chunk
        yield ProviderChunk("completion", "complete")

    async def generate_text(self, messages: list[dict[str, Any]], *, max_tokens: int | None = None, json_mode: bool = False) -> str:
        body = await self._post_json(self._endpoint(False), self._payload(messages, stream=False, max_tokens=max_tokens, json_mode=json_mode))
        candidate = self._candidate(body)
        if candidate.get("finishReason") == "MAX_TOKENS":
            raise ProviderError("提供方输出达到长度上限，结果不完整", kind="output_truncated")
        if candidate.get("finishReason") not in {"STOP", None}:
            raise ProviderError("提供方未完成回复", kind="content_filtered")
        value = "".join(str(part.get("text", "")) for part in _array(_object(candidate.get("content")).get("parts")) if isinstance(part, dict) and not part.get("thought"))
        if not value.strip():
            raise ProviderError("提供方没有返回最终文本", kind="protocol_error")
        return value

    async def list_model_catalog(self) -> list[dict[str, Any]]:
        return await self._model_catalog(f"{self.base}/models", key="models")


class AnthropicProvider(_NativeProvider):
    kind = "anthropic"

    @property
    def endpoint(self) -> str:
        base = self.base
        return base if base.endswith("/messages") else f"{base}/messages"

    def _headers(self) -> dict[str, str]:
        return request_headers(self.config, {"x-api-key": self.config.api_key, "anthropic-version": "2023-06-01", "Content-Type": "application/json"})

    def _payload(self, messages: list[dict[str, Any]], *, stream: bool, max_tokens: int, json_mode: bool = False) -> dict[str, Any]:
        system = "\n".join(str(m.get("content", "")) for m in messages if m.get("role") == "system")
        converted = encode_messages(messages, self.kind)
        payload: dict[str, Any] = {"model": self.config.model, "messages": converted, "max_tokens": max_tokens, "stream": stream}
        if json_mode:
            system += "\nReturn only a valid JSON object." if system else "Return only a valid JSON object."
        if system:
            payload["system"] = system
        if stream and getattr(self.config, "web_search", False):
            payload["tools"] = ([{"type": "deepseek_web_search", "name": "deepseek_web_search"}]
                                if deepseek_flash_web(self.config) else
                                [{"type": "web_search_20250305", "name": "web_search", "max_uses": 5}])
        apply_json_output(payload, self.kind, messages)
        apply_reasoning_parameters(payload, self.config)
        return payload

    async def stream_chat(self, messages: list[dict[str, Any]]) -> AsyncIterator[ProviderChunk]:
        enabled = bool(getattr(self.config, "web_search", False))
        saw = False
        completed = False
        stop_reason = None
        search = NativeSearchStream(self.kind)
        maximum = await self._model_output_limit()
        payload = self._payload(messages, stream=True, max_tokens=maximum)
        self._use_model_maximum(payload, maximum)
        async for event, body in self._events(self.endpoint, payload):
            kind = str(body.get("type") or event)
            if kind == "error":
                raise ProviderError("提供方流式请求失败", kind="upstream_error")
            if enabled:
                for chunk in search.anthropic(kind, body):
                    yield chunk
            if kind == "content_block_delta":
                delta = _object(body.get("delta"))
                if delta.get("type") == "text_delta" and isinstance(delta.get("text"), str) and delta["text"]:
                    saw = True
                    yield ProviderChunk("content", delta["text"])
                elif delta.get("type") == "thinking_delta" and isinstance(delta.get("thinking"), str):
                    yield ProviderChunk("reasoning", delta["thinking"])
            elif kind == "message_delta":
                reason = _object(body.get("delta")).get("stop_reason")
                if reason is not None:
                    if not isinstance(reason, str):
                        raise ProviderError("提供方返回了无效的结束原因", kind="protocol_error")
                    stop_reason = reason
                if stop_reason in {"max_tokens", "model_context_window_exceeded"}:
                    raise ProviderError("提供方输出达到长度上限，结果不完整", kind="output_truncated")
                if stop_reason == "refusal":
                    raise ProviderError("提供方拒绝生成本次内容", kind="content_filtered")
                if stop_reason == "pause_turn":
                    raise ProviderError("提供方工具执行暂停，回复尚未完成", kind="upstream_error")
                if stop_reason not in {None, "end_turn"}:
                    raise ProviderError("提供方回复未正常完成", kind="protocol_error")
            elif kind == "message_stop":
                completed = True
            elif kind == "[DONE]":
                break
        if not completed:
            raise ProviderError("提供方流式响应未正常结束", kind="protocol_error")
        if not saw:
            raise ProviderError("提供方流式响应没有正文", kind="protocol_error")
        if enabled:
            for chunk in search.finish():
                yield chunk
        yield ProviderChunk("completion", "complete" if stop_reason == "end_turn" else "unknown")

    async def _model_output_limit(self) -> int:
        known = getattr(self, 'model_output_limit', None) or getattr(self.config, 'max_output_tokens', None)
        if type(known) is int and known > 0:
            return known
        # Messages requires max_tokens. Use the model's declared maximum,
        # never another application constant when its caller requests no cap.
        url = f"{self.base.removesuffix('/messages')}/models/{quote(self.config.model, safe='')}"
        try:
            async with self._client() as client:
                async with client.stream('GET', url, headers=self._headers()) as response:
                    if not response.is_success:
                        raise await self._response_error(response)
                    raw = await _read_bounded(response)
        except httpx.TimeoutException as error:
            raise ProviderError('获取模型输出能力超时', kind='timeout') from error
        except httpx.HTTPError as error:
            raise ProviderError('无法获取模型输出能力', kind='network_error') from error
        try:
            maximum = json.loads(raw).get('max_tokens')
        except (ValueError, AttributeError):
            maximum = None
        if type(maximum) is not int or maximum <= 0:
            raise ProviderError('Claude接口要求max_tokens，但未返回模型输出上限；无法无损省略，未退回固定额度。', kind='config_error')
        self.model_output_limit = maximum
        return maximum

    @staticmethod
    def _use_model_maximum(payload, maximum):
        # The declared maximum includes thinking as well as the final answer.
        payload['max_tokens'] = maximum
        budget = _object(payload.get('thinking')).get('budget_tokens')
        if type(budget) is int and budget >= maximum:
            raise ProviderError('思考预算已达到模型总输出上限，请调整当前思考设置。', kind='config_error')

    async def generate_text(self, messages: list[dict[str, Any]], *, max_tokens: int | None = None, json_mode: bool = False) -> str:
        no_app_cap = max_tokens is None
        maximum = await self._model_output_limit() if no_app_cap else max_tokens
        payload = self._payload(messages, stream=False, max_tokens=maximum, json_mode=json_mode)
        if no_app_cap:
            self._use_model_maximum(payload, maximum)
        body = await self._post_json(self.endpoint, payload)
        if body.get("stop_reason") == "max_tokens":
            raise ProviderError("提供方输出达到长度上限，结果不完整", kind="output_truncated")
        value = "".join(str(item.get("text", "")) for item in _array(body.get("content")) if isinstance(item, dict) and item.get("type") == "text")
        if not value.strip():
            raise ProviderError("提供方没有返回最终文本", kind="protocol_error")
        if json_mode:
            try:
                parsed = json.loads(value)
            except ValueError as error:
                raise ProviderError("提供方未返回有效 JSON", kind="protocol_error") from error
            if not isinstance(parsed, dict):
                raise ProviderError("提供方未返回 JSON 对象", kind="protocol_error")
        return value

    async def list_model_catalog(self) -> list[dict[str, Any]]:
        return await self._model_catalog(f"{self.base.removesuffix('/messages')}/models")
