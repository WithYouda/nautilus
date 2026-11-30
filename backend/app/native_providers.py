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

import httpx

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


def _source(title: Any, url: Any) -> dict[str, str] | None:
    if not isinstance(url, str) or len(url) > 4096:
        return None
    try:
        parsed = urlsplit(url)
        hostname = parsed.hostname
    except ValueError:
        return None
    if parsed.scheme not in {"http", "https"} or not hostname or parsed.username or parsed.password:
        return None
    return {"title": str(title or parsed.netloc)[:300], "url": url}


def collect_web_call(call, sources):
    if call.get("type") not in {"web_search_call", "deepseek_web_search"}:
        return None
    if call.get("status") == "completed":
        action = _object(call.get("action"))
        for entry in [*_array(action.get("sources")), *_array(call.get("sources")), call.get("page")]:
            entry = _object(entry)
            source = _source(entry.get("title"), entry.get("url"))
            if source:
                sources[source["url"]] = source
    return call.get("status")


class NativeSearchCalls:
    """Publish only provider-observed calls and their own returned pages."""

    def __init__(self, provider):
        self.provider = provider
        self.started = set()
        self.ended = set()

    def event(self, key, *, query=None, status=None, items=None):
        if key in self.ended:
            return
        call_id = f'native-search/{key}'
        if key not in self.started:
            self.started.add(key)
            yield ProviderChunk('tool_start', json.dumps({'call_id': call_id, 'name': 'native_search',
                'service_name': self.provider, 'query': query}, ensure_ascii=False))
            yield _status(self.provider, 'running')
        if status in {'completed', 'failed'}:
            self.ended.add(key)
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
        action = _object(call.get('action'))
        query = action.get('query') or call.get('query') or '、'.join(
            q for q in _array(action.get('queries')) if isinstance(q, str))
        yield from self.event(call.get('id') or index, query=query or None, status=status, items=list(pages.values()))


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
            async for event in hosted_events(self, payload, stream):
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
                    if error_code == "context_length_exceeded":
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
        searched = failed = False
        completed = False
        calls = NativeSearchCalls(self.kind)
        completion = "unknown"
        sources: dict[str, dict[str, str]] = {}
        async for event, body in self._events(self.endpoint, self._payload(messages, stream=True)):
            event = str(body.get("type") or event)
            if enabled:
                if event in {"response.output_item.added", "response.output_item.done"}:
                    for chunk in calls.observe(_object(body.get("item")), body.get("output_index", 0)):
                        yield chunk
                elif event == "response.completed":
                    for index, item in enumerate(_array(_object(body.get("response")).get("output"))):
                        for chunk in calls.observe(_object(item), index):
                            yield chunk
            if event == "response.output_text.delta":
                delta = body.get("delta")
                if isinstance(delta, str) and delta:
                    seen = True
                    yield ProviderChunk("content", delta)
            elif event in {"response.output_text.annotation.added", "response.output_item.done", "response.completed"}:
                annotation = _object(body.get("annotation"))
                item = _object(body.get("item"))
                candidates = [annotation]
                for content in _array(item.get("content")):
                    candidates.extend(_array(_object(content).get("annotations")))
                for output in _array(_object(body.get("response")).get("output")):
                    for content in _array(_object(output).get("content")):
                        candidates.extend(_array(_object(content).get("annotations")))
                for candidate in candidates:
                    candidate = _object(candidate)
                    if candidate.get("type") == "url_citation":
                        citation = _object(candidate.get("url_citation")) or candidate
                        source = _source(citation.get("title"), citation.get("url"))
                        if source:
                            sources[source["url"]] = source
                for call in [item, *_array(_object(body.get("response")).get("output"))]:
                    outcome = collect_web_call(_object(call), sources)
                    searched |= outcome == "completed"
                    failed |= outcome == "failed"
                if event == "response.completed":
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
            if sources:
                yield _sources(list(sources.values()))
            yield _status(self.kind, "succeeded" if searched else "failed" if failed else "not_used")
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
        value = "".join(part for part in parts if isinstance(part, str))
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
        grounded = False
        queries = []
        sources: dict[str, dict[str, str]] = {}
        search_suggestions_html: str | None = None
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
            grounding = _object(candidate.get("groundingMetadata"))
            for query in _array(grounding.get("webSearchQueries")):
                if isinstance(query, str) and query not in queries:
                    queries.append(query)
            suggestion = _object(grounding.get("searchEntryPoint")).get("renderedContent")
            if isinstance(suggestion, str) and len(suggestion.encode("utf-8")) <= 64 * 1024:
                search_suggestions_html = suggestion
            if grounding.get("webSearchQueries") or grounding.get("groundingChunks") or search_suggestions_html:
                grounded = True
            for chunk in _array(grounding.get("groundingChunks")):
                web = _object(_object(chunk).get("web"))
                source = _source(web.get("title"), web.get("uri"))
                if source:
                    sources[source["url"]] = source
        if not got_event or not finished:
            raise ProviderError("提供方流式响应未正常结束", kind="protocol_error")
        if not saw:
            raise ProviderError("提供方流式响应没有正文", kind="protocol_error")
        if enabled:
            if sources or search_suggestions_html is not None:
                yield _sources(list(sources.values()), search_suggestions_html=search_suggestions_html)
            yield ProviderChunk("search_status", json.dumps({"status": "succeeded" if grounded else "not_used",
                "provider": self.kind, **({"query": "、".join(queries)} if queries else {})}, ensure_ascii=False))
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
        searched = False
        sources: dict[str, dict[str, str]] = {}
        calls = NativeSearchCalls(self.kind)
        inputs = {}
        maximum = await self._model_output_limit()
        payload = self._payload(messages, stream=True, max_tokens=maximum)
        self._use_model_maximum(payload, maximum)
        async for event, body in self._events(self.endpoint, payload):
            kind = str(body.get("type") or event)
            if kind == "error":
                raise ProviderError("提供方流式请求失败", kind="upstream_error")
            if kind == "content_block_start":
                block = _object(body.get("content_block"))
                if enabled and block.get("type") == "server_tool_use" and block.get("name") in {"web_search", "deepseek_web_search"}:
                    key = block.get("id") or body.get("index")
                    query = _object(block.get("input")).get("query")
                    inputs[body.get("index")] = {"key": key, "query": query, "json": ""}
                    for chunk in calls.event(key, query=query):
                        yield chunk
                if block.get("type") == "web_search_tool_result":
                    result = block.get("content")
                    key = block.get("tool_use_id") or body.get("index")
                    request = next((v for v in inputs.values() if v["key"] == key), {})
                    query = request.get("query")
                    if not query and request.get("json"):
                        try:
                            query = _object(json.loads(request["json"])).get("query")
                        except ValueError:
                            pass
                    if isinstance(result, dict) and result.get("type") == "web_search_tool_result_error":
                        if enabled:
                            for chunk in calls.event(key, query=query, status='failed'):
                                yield chunk
                        raise ProviderError("提供方网络搜索失败", kind="upstream_error")
                    if isinstance(result, list):
                        searched = True
                        pages = []
                        for item in result:
                            item = _object(item)
                            if item.get("type") == "web_search_result":
                                source = _source(item.get("title"), item.get("url"))
                                if source:
                                    sources[source["url"]] = source
                                    pages.append(source)
                        if enabled:
                            for chunk in calls.event(key, query=query, status='completed', items=pages):
                                yield chunk
                for citation in _array(block.get("citations")):
                    citation = _object(citation)
                    if citation.get("type") == "web_search_result_location":
                        source = _source(citation.get("title"), citation.get("url"))
                        if source:
                            sources[source["url"]] = source
            elif kind == "content_block_delta":
                delta = _object(body.get("delta"))
                if delta.get("type") == "input_json_delta" and body.get("index") in inputs and isinstance(delta.get("partial_json"), str):
                    inputs[body["index"]]["json"] += delta["partial_json"]
                if delta.get("type") == "text_delta" and isinstance(delta.get("text"), str) and delta["text"]:
                    saw = True
                    yield ProviderChunk("content", delta["text"])
                elif delta.get("type") == "thinking_delta" and isinstance(delta.get("thinking"), str):
                    yield ProviderChunk("reasoning", delta["thinking"])
                elif delta.get("type") == "citations_delta":
                    citation = _object(delta.get("citation"))
                    if citation.get("type") == "web_search_result_location":
                        source = _source(citation.get("title"), citation.get("url"))
                        if source:
                            sources[source["url"]] = source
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
            if sources:
                yield _sources(list(sources.values()))
            yield _status(self.kind, "succeeded" if searched else "not_used")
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
