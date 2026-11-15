"""Client-executed function calls for the four configured model protocols.

This module transports calls and results only. The application owns tool authorization,
execution, and per-run budgets.
"""
from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from typing import Any, AsyncIterator, Literal

import httpx

from .providers import ProviderChunk, ProviderError, _ThinkStreamParser, _teaching_opening
from .provider_network import timeout_message
from .provider_messages import encode_message, message_images
from .teaching_wire import apply_json_output, output_kind, uses_json
from .reasoning_wire import apply_reasoning_parameters
from .content_resources import ensure_capacity

MAX_NAME = 128


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str


@dataclass(frozen=True)
class ToolTurn:
    calls: list[ToolCall]
    continuation: Any
    completion: Literal["complete", "unknown"] = "complete"


def _bad(message: str = "提供方工具响应格式不正确") -> ProviderError:
    return ProviderError(message, kind="protocol_error")


def _args(value: str) -> str:
    if not isinstance(value, str):
        raise _bad("模型没有返回 JSON 字符串形式的工具参数，本次工具未执行。")
    ensure_capacity(len(value.encode("utf-8")))
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError as error:
        raise _bad(f"模型返回的工具参数不是完整有效的 JSON（第 {error.lineno} 行，第 {error.colno} 列），本次工具未执行。") from error
    except ValueError as error:
        raise _bad("提供方工具参数无法解析") from error
    if not isinstance(parsed, dict):
        raise _bad("提供方工具参数格式不正确")
    return value


def _call(id: Any, name: Any, arguments: str) -> ToolCall:
    if not isinstance(id, str) or not 0 < len(id) <= MAX_NAME:
        raise _bad()
    if not isinstance(name, str) or not 0 < len(name) <= MAX_NAME:
        raise _bad()
    return ToolCall(id, name, _args(arguments))


def _bounded(calls: list[ToolCall]) -> list[ToolCall]:
    if len({call.id for call in calls}) != len(calls):
        raise _bad("提供方工具调用数量或标识无效")
    return calls


class ToolSession:
    """One conversation's wire-faithful function-call history."""

    def __init__(self, provider: Any, messages: list[dict]) -> None:
        self.provider = provider
        self.kind = provider.config.provider_kind
        if self.kind not in {"openai_compatible", "openai_responses", "google", "anthropic"}:
            raise ProviderError("暂不支持提供方类型", kind="config_error")
        self.messages = copy.deepcopy(messages)
        self._history: list[dict] | None = None
        self._initial_history_length = 0
        self._system = ""
        self._pending: ToolTurn | None = None
        self._image_data: set[str] = set()

    @property
    def request_history(self):
        """Full wire history, including the original results of shortened requests."""
        return self._history if self._history is not None else []

    def checkpoint(self, *, referenced_images=False) -> dict:
        """Internal replay snapshot; the owner separately authorizes body retention.

        Raw input images require the caller's source-reference encoding before
        storage; the default body-copy route must continue rejecting them.
        Provider credentials are deliberately absent.
        """
        if not referenced_images and (self._image_data or any(message.get('_images') for message in self.messages)):
            raise ProviderError('本轮图片输入不能复制到执行日志', kind='harness_ephemeral_context')
        pending = None if self._pending is None else {
            'calls': [dict(id=call.id, name=call.name, arguments=call.arguments) for call in self._pending.calls],
            'continuation': copy.deepcopy(self._pending.continuation), 'completion': self._pending.completion,
        }
        value = {'version': 1, 'provider_kind': self.kind, 'model': self.provider.config.model,
                 'base_url': self.provider.config.base_url, 'messages': copy.deepcopy(self.messages),
                 'history': copy.deepcopy(self._history), 'initial_history_length': self._initial_history_length,
                 'system': self._system, 'pending': pending}
        ensure_capacity(len(json.dumps(value, ensure_ascii=False, allow_nan=False).encode('utf-8')))
        return value

    def replay_basis(self) -> dict:
        """Pure initial wire projection for host-owned prompt references.

        It uses the same encoder as the first model request; no model request,
        tool execution or generated history is created here.
        """
        self.checkpoint(referenced_images=True)  # Pure projection; the caller admits owned references before storage.
        history = self._initial()
        return {'messages': copy.deepcopy(self.messages), 'history': history, 'system': self._system,
                'input': next(message['content'] for message in reversed(self.messages) if message.get('role') == 'user')}

    @property
    def pending_turn(self) -> ToolTurn | None:
        return self._pending

    def append_recovery_notice(self, content: str) -> None:
        """Append an explicit host recovery notice after resolving any tool calls."""
        if self._pending is not None:
            raise _bad('工具结果尚未核对，不能继续本轮')
        if self._history is None:
            self._history = self._initial()
            self._initial_history_length = len(self._history)
        message = {'role': 'user', 'content': content}
        self._history.append(encode_message(message, self.kind))

    def discard_unaccepted_turn(self) -> None:
        """A response never admitted by the host grants no tool execution rights."""
        self._pending = None

    @classmethod
    def from_checkpoint(cls, provider, value: dict, *, referenced_images=False) -> 'ToolSession':
        """Restore only the same wire route; never reconstruct opaque vendor blocks."""
        if (not isinstance(value, dict) or value.get('version') != 1
                or value.get('provider_kind') != provider.config.provider_kind
                or value.get('model') != provider.config.model or value.get('base_url') != provider.config.base_url):
            raise _bad('执行日志与当前模型配置不一致')
        messages, history = value.get('messages'), value.get('history')
        initial = value.get('initial_history_length')
        if (not isinstance(messages, list) or not all(isinstance(message, dict) for message in messages)
                or history is not None and (not isinstance(history, list) or not all(isinstance(item, dict) for item in history))
                or type(initial) is not int or not 0 <= initial <= len(history or [])
                or not isinstance(value.get('system'), str)):
            raise _bad('执行日志中的模型历史无效')
        restored = cls(provider, messages)
        for message in messages:
            restored._image_data.update(image['data'] for image in message_images(message))
        restored._history = copy.deepcopy(history)
        restored._initial_history_length = initial
        restored._system = value['system']
        pending = value.get('pending')
        if pending is not None:
            if history is None or not isinstance(pending, dict) or pending.get('completion') not in {'complete', 'unknown'}:
                raise _bad('执行日志中的工具轮次无效')
            raw_calls = pending.get('calls')
            if not isinstance(raw_calls, list) or not all(isinstance(item, dict) and isinstance(item.get('arguments'), str) for item in raw_calls):
                raise _bad('执行日志中的工具调用无效')
            continuation = pending.get('continuation')
            expected = list if provider.config.provider_kind in {'anthropic', 'openai_responses'} else dict
            if not isinstance(continuation, expected):
                raise _bad('执行日志中的模型续传记录无效')
            calls = [_call(item.get('id'), item.get('name'), item.get('arguments')) for item in raw_calls]
            if not calls:
                raise _bad('执行日志中的工具轮次无效')
            restored._pending = ToolTurn(_bounded(calls), copy.deepcopy(pending.get('continuation')), pending['completion'])
        restored.checkpoint(referenced_images=referenced_images)
        return restored

    def prior_assistant_positions(self) -> list[int]:
        positions = []
        frozen = self._initial(positions)
        if self._history is None:
            self._history = frozen
            self._initial_history_length = len(frozen)
        elif frozen != self._history[:self._initial_history_length]:
            raise _bad('冻结的历史与原始模型上下文不一致')
        return positions

    def _initial(self, assistant_positions=None) -> list[dict]:
        for message in self.messages:
            self._image_data.update(image["data"] for image in message_images(message))
        self._system = "\n".join(str(m.get("content", "")) for m in self.messages if m.get("role") == "system")
        # Replay all permitted protocol turns intact; never cut a tool exchange.
        selected: dict[int, list[dict]] = {}
        replay_bytes = 0
        for index in range(len(self.messages) - 1, -1, -1):
            message = self.messages[index]
            if message.get("role") != "assistant":
                continue
            saved = message.get("_model_turn")
            if not (isinstance(saved, dict) and saved.get("provider_kind") == self.kind
                    and saved.get("model") == self.provider.config.model
                    and saved.get("base_url") == self.provider.config.base_url
                    and isinstance(saved.get("messages"), list)):
                continue
            saved_output = saved.get('teaching_output', 'legacy' if saved.get('teaching_input') else 'plain')
            if saved_output != output_kind(self.messages):
                # Reuse public reply text at a format boundary. In particular,
                # do not put an old JSON envelope into a plain-chat history.
                # The saved native blocks/signatures themselves stay untouched.
                continue
            native = saved["messages"]
            size = len(json.dumps(native, ensure_ascii=False).encode("utf-8"))
            if saved.get('teaching_input'):
                size += len(json.dumps(saved['teaching_input'], ensure_ascii=False).encode('utf-8'))
            ensure_capacity(replay_bytes + size)
            selected[index] = native
            replay_bytes += size
        history: list[dict] = []
        for index, message in enumerate(self.messages):
            role = message.get("role")
            if index in selected:
                # C1's per-run user context preceded this answer's original
                # question. Preserve it when replaying signed native history;
                # do not reconstruct it from revised/current teaching state.
                runtime = message.get('_model_turn', {}).get('teaching_input')
                if (isinstance(runtime, dict) and runtime.get('role') == 'user'
                        and isinstance(runtime.get('content'), str) and history
                        and history[-1].get('role') == 'user'):
                    history.insert(len(history) - 1, encode_message(runtime, self.kind))
                if assistant_positions is not None and len(selected[index]) == 1:
                    assistant_positions.append(len(history))
                history.extend(copy.deepcopy(selected[index]))
                continue
            if role == 'assistant' and assistant_positions is not None:
                assistant_positions.append(len(history))
            if self.kind in {"openai_compatible", "openai_responses"}:
                clean = {"role": role, "content": str(message.get("content", ""))}
                if "_images" in message:
                    clean["_images"] = message["_images"]
                if self.kind == "openai_compatible" and role == "assistant" and "reasoning_content" in message:
                    clean["reasoning_content"] = message["reasoning_content"]
                history.append(encode_message(clean, self.kind))
            elif role != "system":
                history.append(encode_message(message, self.kind))
        return history

    def export_turn(self) -> dict:
        """Private, protocol-native outputs generated by this session only."""
        if self._history is None or self._pending is not None:
            raise ProviderError("模型轮次尚未完成", kind="protocol_error")
        generated = self._history[self._initial_history_length:]
        serialized = json.dumps(generated, ensure_ascii=False)
        # Only generated messages are persisted. Refuse a vendor/tool echo of
        # transient input bytes, even when it appears inside a text field.
        if any(data in serialized for data in self._image_data):
            raise _bad("模型轮次记录包含图片输入")
        ensure_capacity(len(serialized.encode("utf-8")))
        runtime = next(({'role': 'user', 'content': m['content']} for m in reversed(self.messages)
                        if m.get('_teaching_runtime') is True), None)
        if runtime:
            ensure_capacity(len(serialized.encode('utf-8')) + len(json.dumps(runtime, ensure_ascii=False).encode('utf-8')))
        return {"provider_kind": self.kind, "model": self.provider.config.model,
                "base_url": self.provider.config.base_url, "messages": copy.deepcopy(generated),
                'teaching_output': output_kind(self.messages),
                **({'teaching_input': runtime} if runtime else {})}

    async def stream_turn(self, tools: list[dict], *, allow_tools: bool = True, projected=None) -> AsyncIterator[ProviderChunk | ToolTurn]:
        if self._pending is not None:
            raise ProviderError("上一轮工具结果尚未回填", kind="protocol_error")
        if self._history is None:
            self._history = self._initial()
            self._initial_history_length = len(self._history)
        ensure_capacity(len(json.dumps(tools).encode("utf-8")))
        history = self._history if projected is None else projected
        if self.kind == "openai_compatible":
            async for item in self._chat(tools, allow_tools, history):
                yield item
        elif self.kind == "openai_responses":
            async for item in self._responses(tools, allow_tools, history):
                yield item
        elif self.kind == "google":
            async for item in self._google(tools, allow_tools, history):
                yield item
        else:
            async for item in self._anthropic(tools, allow_tools, history):
                yield item

    def _finish(self, calls: list[ToolCall], continuation: Any, *,
                completion: Literal["complete", "unknown"] = "complete") -> ToolTurn:
        ensure_capacity(len(json.dumps(continuation, ensure_ascii=False).encode("utf-8")))
        turn = ToolTurn(_bounded(calls), continuation, completion)
        if turn.calls:
            self._pending = turn
        else:
            assert self._history is not None
            if self.kind == "openai_responses":
                self._history.extend(copy.deepcopy(continuation))
            elif self.kind == "anthropic":
                self._history.append({"role": "assistant", "content": copy.deepcopy(continuation)})
            else:
                self._history.append(copy.deepcopy(continuation))
        return turn

    def append_results(self, turn: ToolTurn, results: list[dict]) -> None:
        if self._history is None or self._pending is not turn:
            raise ProviderError("工具调用轮次无效", kind="protocol_error")
        expected = {call.id for call in turn.calls}
        supplied = [result.get("call_id") for result in results]
        if len(supplied) != len(expected) or set(supplied) != expected:
            raise ProviderError("工具结果与调用不匹配", kind="protocol_error")
        if any(not isinstance(result.get("content"), str) for result in results):
            raise ProviderError("工具结果格式不正确", kind="protocol_error")
        ensure_capacity(sum(len(result["content"].encode("utf-8")) for result in results))
        by_id = {result["call_id"]: result["content"] for result in results}
        if self.kind == "openai_compatible":
            self._history.append(copy.deepcopy(turn.continuation))
            self._history.extend({"role": "tool", "tool_call_id": call.id, "content": by_id[call.id]} for call in turn.calls)
        elif self.kind == "openai_responses":
            self._history.extend(copy.deepcopy(turn.continuation))
            self._history.extend({"type": "function_call_output", "call_id": call.id, "output": by_id[call.id]} for call in turn.calls)
        elif self.kind == "google":
            native_calls = [p['functionCall'] for p in turn.continuation.get('parts', []) if 'functionCall' in p]
            if len(native_calls) != len(turn.calls):
                raise _bad('Google 工具调用与原始协议历史不一致')
            parts = []
            for call, native in zip(turn.calls, native_calls, strict=True):
                response: dict[str, Any] = {"name": call.name, "response": {"result": by_id[call.id]}}
                if native.get('id'):
                    if native['id'] != call.id:
                        raise _bad('Google 工具调用标识与原始协议历史不一致')
                    response["id"] = call.id
                parts.append({"functionResponse": response})
            self._history.extend([copy.deepcopy(turn.continuation), {"role": "user", "parts": parts}])
        else:
            self._history.append({"role": "assistant", "content": copy.deepcopy(turn.continuation)})
            self._history.append({"role": "user", "content": [{"type": "tool_result", "tool_use_id": call.id, "content": by_id[call.id]} for call in turn.calls]})
        self._pending = None

    async def _chat_events(self, payload: dict) -> AsyncIterator[dict | None]:
        provider = self.provider
        try:
            async with provider._client() as client:
                async with client.stream("POST", provider.endpoint, headers=provider._headers(), json=payload) as response:
                    if not response.is_success:
                        raise provider._http_error(response.status_code, await provider._read_limited(response),
                                                   include_detail=False)
                    async for line in response.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            yield None  # Keep transport completion separate from finish_reason.
                            break
                        if len(data.encode("utf-8")) > 256_000:
                            raise _bad("提供方流式事件过大")
                        try:
                            event = json.loads(data)
                        except ValueError as error:
                            raise _bad("提供方流式事件无法解析") from error
                        if not isinstance(event, dict):
                            raise _bad()
                        # Providers choose their own delta granularity. A long
                        # valid answer must not fail because it uses more events;
                        # byte-capacity and request deadlines remain enforced.
                        diagnostic = getattr(provider, 'diagnostics', None)
                        if diagnostic:
                            diagnostic.capture_usage(event)
                        yield event
        except httpx.TimeoutException as error:
            raise ProviderError(timeout_message(error), kind="timeout") from error
        except httpx.HTTPError as error:
            raise ProviderError(f"无法连接提供方：{type(error).__name__}", kind="network_error") from error

    async def _chat(self, tools: list[dict], allow_tools: bool, history) -> AsyncIterator[ProviderChunk | ToolTurn]:
        payload = {"model": self.provider.config.model, "messages": history, "stream": True, "stream_options": {"include_usage": True},
                   "tools": [{"type": "function", "function": t} for t in tools],
                   "tool_choice": "auto" if allow_tools else "none"}
        apply_json_output(payload, self.kind, self.messages)
        apply_reasoning_parameters(payload, self.provider.config)
        json_output = uses_json(self.messages)
        indexed: dict[int, dict[str, str]] = {}
        content, reasoning = "", ""
        reasoning_seen = False
        finish = None
        terminal = False
        think_parser = _ThinkStreamParser(_teaching_opening(self.messages))
        async for event in self._chat_events(payload):
            if event is None:
                terminal = True
                continue
            if "error" in event:
                raise ProviderError("提供方流式请求失败", kind="upstream_error")
            choices = event.get("choices")
            if not isinstance(choices, list) or not choices:
                continue
            choice = choices[0]
            if not isinstance(choice, dict):
                raise _bad()
            delta = choice.get("delta") or {}
            if not isinstance(delta, dict):
                raise _bad()
            for field, kind in (("reasoning_content", "reasoning"), ("content", "content")):
                value = delta.get(field)
                if field == "reasoning_content" and isinstance(value, str):
                    reasoning_seen = True
                if isinstance(value, str) and value:
                    if kind == "content":
                        content += value
                    else:
                        reasoning += value
                    ensure_capacity((len(content) + len(reasoning)) * 4)
                    if kind == "content" and not json_output:
                        for chunk in think_parser.feed(value):
                            yield chunk
                    else:
                        yield ProviderChunk(kind, value)
            if delta.get("refusal"):
                raise ProviderError("提供方拒绝生成本次内容", kind="content_filtered")
            for item in delta.get("tool_calls") or []:
                if not isinstance(item, dict) or not isinstance(item.get("index"), int):
                    raise _bad()
                index = item["index"]
                if index < 0:
                    raise _bad("提供方工具调用数量过多")
                current = indexed.setdefault(index, {"id": "", "name": "", "arguments": ""})
                for key, value in (("id", item.get("id")), ("name", (item.get("function") or {}).get("name")), ("arguments", (item.get("function") or {}).get("arguments"))):
                    if value is not None:
                        if not isinstance(value, str):
                            raise _bad()
                        current[key] += value
                if len(current["name"]) > MAX_NAME or len(current["id"]) > MAX_NAME:
                    raise _bad("提供方工具调用过大")
            if choice.get("finish_reason") is not None:
                finish = choice["finish_reason"]
        if finish == "length":
            raise ProviderError("提供方输出达到长度上限，结果不完整", kind="output_truncated")
        if finish == "content_filter":
            raise ProviderError("提供方未返回可用内容", kind="content_filtered")
        if not terminal:
            raise _bad("提供方流式响应未正常结束")
        if finish not in {None, "stop", "tool_calls"}:
            raise _bad("提供方流式响应未正常结束")
        if bool(indexed) != (finish == "tool_calls"):
            raise _bad()
        for chunk in think_parser.finish():
            yield chunk
        calls = [_call(value["id"], value["name"], value["arguments"]) for _, value in sorted(indexed.items())]
        assistant: dict[str, Any] = {"role": "assistant", "content": content or None}
        if reasoning_seen:
            assistant["reasoning_content"] = reasoning
        if calls:
            assistant["tool_calls"] = [{"id": call.id, "type": "function", "function": {"name": call.name, "arguments": call.arguments}} for call in calls]
        yield self._finish(calls, assistant,
                           completion="complete" if finish is not None else "unknown")

    async def _responses(self, tools: list[dict], allow_tools: bool, history) -> AsyncIterator[ProviderChunk | ToolTurn]:
        payload = {"model": self.provider.config.model, "input": history, "stream": True, "store": False,
                   "tools": [{"type": "function", **t, "strict": False} for t in tools],
                   "tool_choice": "auto" if allow_tools else "none",
                   "include": ["reasoning.encrypted_content"]}
        apply_json_output(payload, self.kind, self.messages)
        apply_reasoning_parameters(payload, self.provider.config)
        items: dict[int, dict] = {}
        calls_delta: dict[str, str] = {}
        completed = False
        completion: Literal["complete", "unknown"] = "unknown"
        response_output: list[dict] | None = None
        async for event, body in self.provider._events(self.provider.endpoint, payload):
            kind = body.get("type") or event
            if kind == "response.output_text.delta":
                value = body.get("delta")
                if isinstance(value, str) and value:
                    yield ProviderChunk("content", value)
            elif kind in {"response.reasoning_text.delta", "response.reasoning_summary_text.delta"}:
                value = body.get("delta")
                if isinstance(value, str) and value:
                    yield ProviderChunk("reasoning", value)
            elif kind == "response.output_item.added":
                index, item = body.get("output_index"), body.get("item")
                if isinstance(index, int) and isinstance(item, dict):
                    items[index] = copy.deepcopy(item)
            elif kind == "response.function_call_arguments.delta":
                index, delta = body.get("output_index"), body.get("delta")
                if not isinstance(index, int) or not isinstance(delta, str):
                    raise _bad()
                key = str(index)
                calls_delta[key] = calls_delta.get(key, "") + delta
                ensure_capacity(len(calls_delta[key].encode("utf-8")))
            elif kind == "response.output_item.done":
                index, item = body.get("output_index"), body.get("item")
                if isinstance(index, int) and isinstance(item, dict):
                    items[index] = copy.deepcopy(item)
            elif kind == "response.completed":
                response = body.get("response") or {}
                if not isinstance(response, dict):
                    raise _bad()
                status = response.get("status")
                if status is not None and status != "completed":
                    raise _bad("提供方回复未正常完成")
                completed = True
                completion = "complete" if status == "completed" else "unknown"
                if isinstance(response.get("output"), list):
                    response_output = response["output"]
            elif kind in {"response.refusal.delta", "response.refusal.done"}:
                raise ProviderError("提供方拒绝生成本次内容", kind="content_filtered")
        if not completed:
            raise _bad("提供方流式响应未正常结束")
        output = copy.deepcopy(response_output) if response_output is not None else [items[i] for i in sorted(items)]
        if not isinstance(output, list):
            raise _bad()
        # Some gateways omit encrypted reasoning from the terminal snapshot even
        # though it was present in the completed output item event.
        for index, item in items.items():
            if index < len(output) and item.get("type") == "reasoning" and isinstance(output[index], dict):
                if "encrypted_content" in item and "encrypted_content" not in output[index]:
                    output[index]["encrypted_content"] = item["encrypted_content"]
        calls = []
        for index, item in enumerate(output):
            if not isinstance(item, dict):
                raise _bad()
            if any(isinstance(part, dict) and part.get("type") == "refusal"
                   for part in (item.get("content") or [])):
                raise ProviderError("提供方拒绝生成本次内容", kind="content_filtered")
            if item.get("type") == "function_call":
                arguments = item.get("arguments")
                if not isinstance(arguments, str) or not arguments:
                    arguments = calls_delta.get(str(index), "")
                calls.append(_call(item.get("call_id"), item.get("name"), arguments))
        yield self._finish(calls, copy.deepcopy(output), completion=completion)

    async def _google(self, tools: list[dict], allow_tools: bool, history) -> AsyncIterator[ProviderChunk | ToolTurn]:
        payload: dict[str, Any] = {"contents": history,
            "tools": [{"functionDeclarations": [{"name": t["name"], "description": t["description"], "parameters": t["parameters"]} for t in tools]}],
            "toolConfig": {"functionCallingConfig": {"mode": "AUTO" if allow_tools else "NONE"}}}
        if self._system:
            payload["systemInstruction"] = {"parts": [{"text": self._system}]}
        apply_json_output(payload, self.kind, self.messages)
        apply_reasoning_parameters(payload, self.provider.config)
        parts: list[dict] = []
        finished = False
        async for event, body in self.provider._events(self.provider._endpoint(True), payload):
            if "error" in body:
                raise ProviderError("提供方流式请求失败", kind="upstream_error")
            candidates = body.get("candidates") or []
            if not candidates:
                continue
            candidate = candidates[0]
            if not isinstance(candidate, dict):
                raise _bad()
            reason = candidate.get("finishReason")
            if reason not in {None, "STOP", "MAX_TOKENS"}:
                raise _bad("提供方未完成回复")
            finished = finished or reason == "STOP"
            for part in (candidate.get("content") or {}).get("parts") or []:
                if not isinstance(part, dict):
                    raise _bad()
                parts.append(copy.deepcopy(part))
                ensure_capacity(len(json.dumps(parts, ensure_ascii=False).encode("utf-8")))
                value = part.get("text")
                if isinstance(value, str) and value:
                    yield ProviderChunk("reasoning" if part.get("thought") else "content", value)
            if reason == "MAX_TOKENS":
                raise ProviderError("提供方输出达到长度上限，结果不完整", kind="output_truncated")
        if not finished:
            raise _bad("提供方流式响应未正常结束")
        calls = []
        for index, part in enumerate(parts):
            fc = part.get("functionCall")
            if isinstance(fc, dict):
                raw = json.dumps(fc.get("args", {}), ensure_ascii=False, separators=(",", ":"))
                calls.append(_call(fc.get("id") or f"google-local-{index}", fc.get("name"), raw))
        yield self._finish(calls, {"role": "model", "parts": parts})

    async def _anthropic(self, tools: list[dict], allow_tools: bool, history) -> AsyncIterator[ProviderChunk | ToolTurn]:
        maximum = await self.provider._model_output_limit()
        payload: dict[str, Any] = {"model": self.provider.config.model, "messages": history,
            "max_tokens": maximum, "stream": True,
            "tools": [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]} for t in tools],
            "tool_choice": {"type": "auto" if allow_tools else "none"}}
        if self._system:
            payload["system"] = self._system
        apply_json_output(payload, self.kind, self.messages)
        apply_reasoning_parameters(payload, self.provider.config)
        self.provider._use_model_maximum(payload, maximum)
        blocks: dict[int, dict] = {}
        raw_inputs: dict[int, str] = {}
        stopped = False
        reason = None
        async for event, body in self.provider._events(self.provider.endpoint, payload):
            kind = body.get("type") or event
            if kind == "content_block_start":
                index, block = body.get("index"), body.get("content_block")
                if not isinstance(index, int) or not isinstance(block, dict) or index < 0:
                    raise _bad()
                blocks[index] = copy.deepcopy(block)
            elif kind == "content_block_delta":
                index, delta = body.get("index"), body.get("delta")
                if not isinstance(index, int) or index not in blocks or not isinstance(delta, dict):
                    raise _bad()
                block = blocks[index]
                dtype = delta.get("type")
                if dtype == "text_delta":
                    value = delta.get("text")
                    if isinstance(value, str):
                        block["text"] = block.get("text", "") + value
                        if value:
                            yield ProviderChunk("content", value)
                elif dtype == "thinking_delta":
                    value = delta.get("thinking")
                    if isinstance(value, str):
                        block["thinking"] = block.get("thinking", "") + value
                        if value:
                            yield ProviderChunk("reasoning", value)
                elif dtype == "signature_delta":
                    value = delta.get("signature")
                    if isinstance(value, str):
                        block["signature"] = block.get("signature", "") + value
                elif dtype == "input_json_delta":
                    value = delta.get("partial_json")
                    if not isinstance(value, str):
                        raise _bad()
                    raw_inputs[index] = raw_inputs.get(index, "") + value
                    ensure_capacity(len(raw_inputs[index].encode("utf-8")))
                ensure_capacity(len(json.dumps(block, ensure_ascii=False).encode("utf-8")))
            elif kind == "message_delta":
                current_reason = (body.get("delta") or {}).get("stop_reason")
                if current_reason is not None:
                    if not isinstance(current_reason, str):
                        raise _bad("提供方返回了无效的结束原因")
                    reason = current_reason
                if reason in {"max_tokens", "model_context_window_exceeded"}:
                    raise ProviderError("提供方输出达到长度上限，结果不完整", kind="output_truncated")
                if reason == "refusal":
                    raise ProviderError("提供方拒绝生成本次内容", kind="content_filtered")
                if reason == "pause_turn":
                    raise ProviderError("提供方工具执行暂停，回复尚未完成", kind="upstream_error")
            elif kind == "message_stop":
                stopped = True
            elif kind == "error":
                raise ProviderError("提供方流式请求失败", kind="upstream_error")
        if not stopped or reason not in {None, "end_turn", "tool_use"}:
            raise _bad("提供方流式响应未正常结束")
        ordered = [blocks[i] for i in sorted(blocks)]
        calls = []
        for index in sorted(blocks):
            block = blocks[index]
            if block.get("type") == "tool_use":
                raw = raw_inputs.get(index)
                if raw is None:
                    raw = json.dumps(block.get("input", {}), ensure_ascii=False, separators=(",", ":"))
                _args(raw)
                block["input"] = json.loads(raw)
                calls.append(_call(block.get("id"), block.get("name"), raw))
        if bool(calls) != (reason == "tool_use"):
            raise _bad()
        yield self._finish(calls, ordered, completion="complete" if reason is not None else "unknown")
