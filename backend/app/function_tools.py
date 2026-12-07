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

from .artifact_code_preview import CodePreview
from .providers import ProviderChunk, ProviderError, _ThinkStreamParser, _teaching_opening
from .native_providers import NativeSearchStream
from .providers import CONTEXT_LIMIT_MESSAGE, context_limit_error, deepseek_flash_web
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
        self.web = bool(getattr(provider.config, "web_search", False))
        self._history: list[dict] | None = None
        self._initial_history_length = 0
        self._system = ""
        self.on_code_preview = None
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

    def remove_final_response(self, turn: ToolTurn) -> None:
        """Undo only the native history entries appended by _finish for this stop."""
        count = len(turn.continuation) if self.kind == 'openai_responses' else 1
        if (turn.calls or self._history is None or self._pending is not None
                or count > len(self._history) - self._initial_history_length):
            raise _bad('无法定位待纠正的模型回复')
        if count:
            del self._history[-count:]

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
        self.preview = CodePreview(self.on_code_preview if allow_tools else None, tools)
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
        failures = {result["call_id"] for result in results if result.get("structured_error")}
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
                field = "error" if call.id in failures else "result"
                response: dict[str, Any] = {"name": call.name, "response": {field: by_id[call.id]}}
                if native.get('id'):
                    if native['id'] != call.id:
                        raise _bad('Google 工具调用标识与原始协议历史不一致')
                    response["id"] = call.id
                parts.append({"functionResponse": response})
            self._history.extend([copy.deepcopy(turn.continuation), {"role": "user", "parts": parts}])
        else:
            self._history.append({"role": "assistant", "content": copy.deepcopy(turn.continuation)})
            self._history.append({"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": call.id, "content": by_id[call.id],
                 **({"is_error": True} if call.id in failures else {})} for call in turn.calls]})
        self._pending = None

    async def _chat_events(self, payload: dict) -> AsyncIterator[dict | None]:
        provider = self.provider
        try:
            async with provider._client() as client:
                async with client.stream("POST", provider.endpoint, headers=provider._headers(), json={**(getattr(provider.config, "custom_body", None) or {}), **payload}) as response:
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
        search = NativeSearchStream(self.kind) if self.web else None
        if search:
            if deepseek_flash_web(self.provider.config):
                payload['tools'].append({'type': 'deepseek_web_search'})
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
                if context_limit_error(event):
                    raise ProviderError(CONTEXT_LIMIT_MESSAGE, kind='context_limit')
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
            if search:
                for chunk in search.chat(choice):
                    yield chunk
            thought = delta.get("reasoning_content")
            if not thought and isinstance(alternate := delta.get("reasoning"), str):
                thought = alternate
            for kind, value in (("reasoning", thought), ("content", delta.get("content"))):
                if kind == "reasoning" and isinstance(value, str):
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
                self.preview.sample(index, current['name'], lambda: current['arguments'])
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
        for index, value in indexed.items():
            self.preview.sample(index, value["name"], lambda: value["arguments"], final=True)
            self.preview.bind(index, value["id"])
        calls = [_call(value["id"], value["name"], value["arguments"]) for _, value in sorted(indexed.items())]
        assistant: dict[str, Any] = {"role": "assistant", "content": content or None}
        if reasoning_seen:
            assistant["reasoning_content"] = reasoning
        if calls:
            assistant["tool_calls"] = [{"id": call.id, "type": "function", "function": {"name": call.name, "arguments": call.arguments}} for call in calls]
        if search:
            for chunk in search.finish():
                yield chunk
        yield self._finish(calls, assistant,
                           completion="complete" if finish is not None else "unknown")

    async def _responses(self, tools: list[dict], allow_tools: bool, history) -> AsyncIterator[ProviderChunk | ToolTurn]:
        payload = {"model": self.provider.config.model, "input": history, "stream": True, "store": False,
                   "tools": [{"type": "function", **t, "strict": False} for t in tools],
                   "tool_choice": "auto" if allow_tools else "none",
                   "include": ["reasoning.encrypted_content"]}
        search = NativeSearchStream(self.kind) if self.web else None
        if search:
            flash = deepseek_flash_web(self.provider.config)
            payload['tools'].append({'type': 'deepseek_web_search' if flash else 'web_search'})
            if not flash:
                payload['include'].append('web_search_call.action.sources')
        apply_json_output(payload, self.kind, self.messages)
        apply_reasoning_parameters(payload, self.provider.config)
        indexed: dict[int, dict] = {}
        identified: dict[str, dict] = {}
        records: list[dict] = []
        event_bytes = 0

        def invalid(field: str, stage: str, problem: str) -> ProviderError:
            # Report protocol locations, never provider-supplied names, IDs or arguments.
            return _bad(f"Responses 工具响应在 {stage} {problem} {field}，本次工具未执行。")

        def record(index, item_id, stage: str) -> dict:
            if index is not None and (type(index) is not int or index < 0):
                raise invalid("output_index", stage, "返回了无效的")
            if item_id is not None and (not isinstance(item_id, str) or not item_id):
                raise invalid("item_id / item.id", stage, "返回了无效的")
            if index is None and item_id is None:
                raise invalid("output_index 或 item_id / item.id", stage, "缺少")
            by_index, by_id = indexed.get(index), identified.get(item_id)
            matches = [value for value in (by_index, by_id) if value is not None]
            for value in matches:
                if index is not None and value['index'] is not None and index != value['index']:
                    raise invalid("output_index", stage, "存在冲突的")
                if item_id is not None and value['id'] is not None and item_id != value['id']:
                    raise invalid("item_id / item.id", stage, "存在冲突的")
            current = matches[0] if matches else {'index': None, 'id': None, 'events': []}
            if not matches:
                records.append(current)
            elif by_index is not None and by_id is not None and by_index is not by_id:
                # A later event can explicitly bind earlier index-only and ID-only events.
                current['events'].extend(by_id['events'])
                records.remove(by_id)
            if index is not None:
                current['index'] = index
                indexed[index] = current
            if item_id is not None:
                current['id'] = item_id
                identified[item_id] = current
            return current

        def remember(index, item_id, stage: str, item: dict, delta: str | None = None) -> None:
            nonlocal event_bytes
            current = record(index, item_id, stage)
            current['events'].append((event_bytes, stage, copy.deepcopy(item), delta))
            event_bytes += len(json.dumps(item, ensure_ascii=False).encode('utf-8')) + len((delta or '').encode('utf-8'))
            ensure_capacity(event_bytes)
            if self.preview.publish:
                if item.get('name'):
                    current['preview_name'] = item['name']
                def arguments():
                    if item.get('arguments'):
                        return item['arguments']
                    return ''.join(fragment for _, _, _, fragment in current['events'] if fragment)
                key = current.setdefault('preview_key', current['index'] if current['index'] is not None else current['id'])
                final = stage.endswith(('.done', '.completed'))
                if delta or item.get('arguments') or final:
                    self.preview.sample(key, current.get('preview_name'), arguments, final=final)


        completed = False
        completion: Literal["complete", "unknown"] = "unknown"
        async for event, body in self.provider._events(self.provider.endpoint, payload):
            kind = body.get("type") or event
            if search:
                for chunk in search.responses(kind, body):
                    yield chunk
            if kind == "response.output_text.delta":
                value = body.get("delta")
                if isinstance(value, str) and value:
                    yield ProviderChunk("content", value)
            elif kind in {"response.reasoning_text.delta", "response.reasoning_summary_text.delta"}:
                value = body.get("delta")
                if isinstance(value, str) and value:
                    yield ProviderChunk("reasoning", value)
            elif kind in {"response.output_item.added", "response.output_item.done"}:
                index, item = body.get("output_index"), body.get("item")
                if not isinstance(item, dict):
                    raise invalid("item", kind, "缺少有效的")
                if index is not None or item.get('id') or item.get('type') not in {'web_search_call', 'deepseek_web_search'}:
                    remember(index, item.get('id'), kind, item)
            elif kind in {"response.function_call_arguments.delta", "response.function_call_arguments.done"}:
                field = 'delta' if kind.endswith('.delta') else 'arguments'
                value = body.get(field)
                if not isinstance(value, str):
                    raise invalid(field, kind, "缺少字符串形式的")
                remember(body.get('output_index'), body.get('item_id'), kind,
                         {'type': 'function_call',
                          **{key: body[key] for key in ('name', 'call_id') if key in body},
                          **({'arguments': value} if field == 'arguments' else {})},
                         value if field == 'delta' else None)
            elif kind == "response.completed":
                response = body.get("response") or {}
                if not isinstance(response, dict):
                    raise _bad()
                status = response.get("status")
                if status is not None and status != "completed":
                    raise _bad("提供方回复未正常完成")
                completed = True
                completion = "complete" if status == "completed" else "unknown"
                output = response.get('output')
                if output is not None:
                    if not isinstance(output, list):
                        raise invalid("response.output", kind, "返回了无效的")
                    for index, item in enumerate(output):
                        if not isinstance(item, dict):
                            raise invalid("response.output item", kind, "返回了无效的")
                        remember(index, item.get('id'), kind, item)
            elif kind in {"response.refusal.delta", "response.refusal.done"}:
                raise ProviderError("提供方拒绝生成本次内容", kind="content_filtered")
        if not completed:
            raise invalid("response.completed 结束事件", "流式响应结束时", "缺少")
        output, calls = [], []
        # Indices define wire order; ID-only items retain their observed order.
        for current in sorted(records, key=lambda value: (value['index'] is None, value['index'] or 0)):
            item: dict[str, Any] = {}
            sources: dict[str, str] = {}
            arguments, arguments_stage, delta = None, '', ''
            for _, stage, snapshot, fragment in sorted(current['events'], key=lambda value: value[0]):
                if fragment is not None:
                    delta += fragment
                for field, value in snapshot.items():
                    if value is None or value == '' and field in {'id', 'type', 'call_id', 'name', 'arguments', 'encrypted_content'}:
                        continue  # Empty added/done placeholders cannot erase known fields.
                    if field == 'arguments':
                        if not isinstance(value, str):
                            raise invalid(field, stage, "返回了非字符串形式的")
                        if arguments is not None and arguments != value:
                            raise invalid(field, f"{arguments_stage} 与 {stage}", "存在冲突的")
                        arguments, arguments_stage = value, stage
                        continue
                    if field == 'encrypted_content' and (snapshot.get('type') or item.get('type')) == 'reasoning':
                        # Opaque continuation data can change as the provider finalizes the item.
                        if not isinstance(value, str):
                            raise invalid(field, stage, "返回了非字符串形式的")
                    elif field in {'id', 'type', 'call_id', 'name', 'encrypted_content'} and field in item and item[field] != value:
                        raise invalid(field, f"{sources[field]} 与 {stage}", "存在冲突的")
                    item[field], sources[field] = copy.deepcopy(value), stage
            if current['id'] is not None:
                item['id'] = current['id']
            if delta:
                if arguments is not None and not arguments.startswith(delta):
                    raise invalid('arguments', f"response.function_call_arguments.delta 与 {arguments_stage}", "存在冲突的")
                if arguments is None:
                    arguments, arguments_stage = delta, 'response.function_call_arguments.delta'
                # A gateway may omit suffix deltas. A matching complete snapshot
                # supplies those bytes; JSON validation below still gates execution.
            if not isinstance(item.get('type'), str) or not item['type']:
                raise invalid('item.type', 'response.completed 合并后', '仍缺少有效的')
            if any(isinstance(part, dict) and part.get("type") == "refusal"
                   for part in (item.get("content") or [])):
                raise ProviderError("提供方拒绝生成本次内容", kind="content_filtered")
            if item.get("type") == "function_call":
                missing = [field for field in ('call_id', 'name') if field not in item]
                if arguments is None:
                    missing.append('arguments')
                if missing:
                    raise invalid(' / '.join(missing), 'response.completed 合并后', '仍缺少')
                for field in ('call_id', 'name'):
                    if not isinstance(item[field], str) or not 0 < len(item[field]) <= MAX_NAME:
                        raise invalid(field, sources[field], '返回了无效的')
                try:
                    item['arguments'] = _args(arguments)
                except ProviderError as error:
                    if error.kind != 'protocol_error':
                        raise
                    raise _bad(f"Responses 工具响应在 {arguments_stage} 的 arguments 无效：{error}") from error
                self.preview.bind(current.get('preview_key'), item['call_id'])
                calls.append(ToolCall(item['call_id'], item['name'], item['arguments']))
            output.append(item)
        if len({call.id for call in calls}) != len(calls):
            raise invalid('call_id', 'response.completed 合并后', '返回了重复的')
        if search:
            for chunk in search.finish():
                yield chunk
        yield self._finish(calls, copy.deepcopy(output), completion=completion)

    async def _google(self, tools: list[dict], allow_tools: bool, history) -> AsyncIterator[ProviderChunk | ToolTurn]:
        payload: dict[str, Any] = {"contents": history,
            "tools": [{"functionDeclarations": [{"name": t["name"], "description": t["description"], "parameters": t["parameters"]} for t in tools]}],
            "toolConfig": {"functionCallingConfig": {"mode": "AUTO" if allow_tools else "NONE"}}}
        if self._system:
            payload["systemInstruction"] = {"parts": [{"text": self._system}]}
        search = NativeSearchStream(self.kind) if self.web else None
        if search:
            payload['tools'].append({'googleSearch': {}})
            payload['toolConfig']['includeServerSideToolInvocations'] = True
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
            if search:
                for chunk in search.google(candidate):
                    yield chunk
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
                self.preview.sample(index, fc.get("name"), lambda: fc.get("args"), final=True)
                raw = json.dumps(fc.get("args", {}), ensure_ascii=False, separators=(",", ":"))
                calls.append(_call(fc.get("id") or f"google-local-{index}", fc.get("name"), raw))
                self.preview.bind(index, calls[-1].id)
        if search:
            for chunk in search.finish():
                yield chunk
        yield self._finish(calls, {"role": "model", "parts": parts})

    async def _anthropic(self, tools: list[dict], allow_tools: bool, history) -> AsyncIterator[ProviderChunk | ToolTurn]:
        maximum = await self.provider._model_output_limit()
        payload: dict[str, Any] = {"model": self.provider.config.model, "messages": history,
            "max_tokens": maximum, "stream": True,
            "tools": [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]} for t in tools],
            "tool_choice": {"type": "auto" if allow_tools else "none"}}
        if self._system:
            payload["system"] = self._system
        search = NativeSearchStream(self.kind) if self.web else None
        if search:
            payload['tools'].append({'type': 'deepseek_web_search', 'name': 'deepseek_web_search'}
                                    if deepseek_flash_web(self.provider.config) else
                                    {'type': 'web_search_20250305', 'name': 'web_search', 'max_uses': 5})
        apply_json_output(payload, self.kind, self.messages)
        apply_reasoning_parameters(payload, self.provider.config)
        self.provider._use_model_maximum(payload, maximum)
        blocks: dict[int, dict] = {}
        raw_inputs: dict[int, str] = {}
        stopped = False
        reason = None
        async for event, body in self.provider._events(self.provider.endpoint, payload):
            kind = body.get("type") or event
            if search:
                for chunk in search.anthropic(kind, body):
                    yield chunk
            if kind == "content_block_start":
                index, block = body.get("index"), body.get("content_block")
                if not isinstance(index, int) or not isinstance(block, dict) or index < 0:
                    raise _bad()
                blocks[index] = copy.deepcopy(block)
                self.preview.sample(index, block.get("name"), lambda: block.get("input"), final=True)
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
                elif dtype == 'citations_delta' and isinstance(delta.get('citation'), dict):
                    block.setdefault('citations', []).append(copy.deepcopy(delta['citation']))
                elif dtype == "signature_delta":
                    value = delta.get("signature")
                    if isinstance(value, str):
                        block["signature"] = block.get("signature", "") + value
                elif dtype == "input_json_delta":
                    value = delta.get("partial_json")
                    if not isinstance(value, str):
                        raise _bad()
                    raw_inputs[index] = raw_inputs.get(index, "") + value
                    self.preview.sample(index, block.get("name"), lambda: raw_inputs[index])
                    ensure_capacity(len(raw_inputs[index].encode("utf-8")))
                ensure_capacity(len(json.dumps(block, ensure_ascii=False).encode("utf-8")))
            elif kind == "content_block_stop" and body.get("index") in raw_inputs:
                index = body["index"]
                self.preview.sample(index, blocks[index].get("name"), lambda: raw_inputs[index], final=True)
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
            if block.get('type') == 'server_tool_use' and index in raw_inputs:
                block['input'] = json.loads(_args(raw_inputs[index]))
            if block.get("type") == "tool_use":
                raw = raw_inputs.get(index)
                if raw is None:
                    raw = json.dumps(block.get("input", {}), ensure_ascii=False, separators=(",", ":"))
                _args(raw)
                block["input"] = json.loads(raw)
                calls.append(_call(block.get("id"), block.get("name"), raw))
                self.preview.bind(index, calls[-1].id)
        if bool(calls) != (reason == "tool_use"):
            raise _bad()
        if search:
            for chunk in search.finish():
                yield chunk
        yield self._finish(calls, ordered, completion="complete" if reason is not None else "unknown")
