"""H1 bridge: a frozen application context and one wire-faithful ToolSession.

No route exposes this class. The caller supplies an owned provider, authorized
tools, and a live scope check. The original loop can append this turn's results;
context editing/compaction requires a later explicit reconstruction contract.
"""
from __future__ import annotations

import asyncio
import copy
from dataclasses import dataclass
import json
from typing import Any, AsyncIterator, Awaitable, Callable
from uuid import uuid4

from .content_resources import ensure_capacity
from .function_tools import ToolSession, ToolTurn
from .harness_usage import deepseek_usage, finalize_observation, usage_observation
from .provider_network import ProviderDiagnostics
from .providers import ProviderError


class HarnessToolError(Exception):
    """A known, safe-to-display tool refusal/failure supplied by its owner."""


@dataclass(frozen=True)
class HarnessTool:
    schema: dict[str, Any]
    validate: Callable[[dict[str, Any]], None]
    execute: Callable[[dict[str, Any]], Awaitable[str]]


def _protocol(message: str) -> ProviderError:
    return ProviderError(message, kind="harness_protocol")


class _UsageDiagnostics:
    """Observe counters without changing the existing diagnostic/check owner."""

    def __init__(self, target, protocol):
        object.__setattr__(self, "target", target)
        object.__setattr__(self, "protocol", protocol)
        self.reset()

    def __getattr__(self, name):
        return getattr(self.target, name)

    def __setattr__(self, name, value):
        if name in {"values", "invalid"}:
            object.__setattr__(self, name, value)
        else:
            setattr(self.target, name, value)

    def reset(self):
        self.values = {}
        self.invalid = False

    def capture_usage(self, event):
        self.target.capture_usage(event)
        if not self.invalid:
            try:
                self.values.update(usage_observation(event, self.protocol))
            except ValueError:
                self.values = {}
                self.invalid = True


class HarnessModelSession:
    """Python retains provider secrets, native history, authority and outcomes."""

    def __init__(self, provider, messages: list[dict], tools: list[HarnessTool], *,
                 check: Callable[[], None], max_model_steps: int):
        if type(max_model_steps) is not int or max_model_steps < 1:
            raise ValueError("A positive host-owned model-step budget is required")
        users = [message for message in messages if message.get("role") == "user"]
        if not users or not isinstance(users[-1].get("content"), str):
            raise ValueError("The frozen application context needs a current user input")
        self.input = users[-1]["content"]
        self.provider = provider
        self.session = ToolSession(provider, messages)
        self.tools = {tool.schema["name"]: tool for tool in tools}
        if len(self.tools) != len(tools):
            raise ValueError("Duplicate tool names")
        self.schemas = copy.deepcopy([tool.schema for tool in tools])
        self.check_scope = check
        self.max_model_steps = max_model_steps
        self.steps = 0
        self.tool_executions = 0
        self.closed = False
        self.completed = False
        self.prefix = None
        self.pending: ToolTurn | None = None
        self.step_ref = None
        self.blocks: list[dict] = []
        self.outcomes: dict[str, dict] = {}
        self.executing: set[str] = set()
        self.usage: list[dict | None] = []
        self._original_diagnostics = getattr(provider, "diagnostics", None)
        target = self._original_diagnostics or ProviderDiagnostics(
            None, "harness", str(uuid4()), "harness", provider.config.provider_kind)
        self._original_check = target.check
        def check_request():
            self.check()
            if self._original_check is not None and self._original_check is not self.check_scope:
                self._original_check()
        target.check = check_request
        self.diagnostics = _UsageDiagnostics(target, provider.config.provider_kind)
        provider.diagnostics = self.diagnostics

    def seed(self) -> dict:
        return {"model": self.provider.config.model, "input": self.input,
                "tools": copy.deepcopy(self.schemas)}

    def check(self):
        if self.closed:
            raise asyncio.CancelledError()
        self.check_scope()

    def _usage_snapshot(self):
        if self.diagnostics.invalid:
            return None
        try:
            return finalize_observation(self.diagnostics.values)
        except ValueError:
            return None

    def _validate_request(self, request: dict):
        self.check()
        if self.completed:
            raise _protocol("本轮模型已经结束，不能追加模型请求")
        if request.get("provider") != "nautilus" or request.get("model") != self.provider.config.model:
            raise _protocol("模型请求与冻结配置不一致")
        if request.get("tools", []) != self.schemas:
            raise _protocol("本阶段不支持更改运行中的工具清单")
        messages = request.get("messages")
        if not isinstance(messages, list):
            raise _protocol("模型上下文格式无效")
        if self.prefix is None:
            if len(messages) != 1 or messages[0].get("role") != "user" or messages[0].get("content") != [
                    {"type": "text", "text": self.input}]:
                raise _protocol("模型初始上下文与冻结输入不一致")
        else:
            if messages[:len(self.prefix)] != self.prefix:
                raise _protocol("本阶段不支持编辑或压缩运行中的上下文")
            suffix = messages[len(self.prefix):]
            if self.pending is None or len(suffix) != 1 + len(self.pending.calls):
                raise _protocol("工具续传上下文不完整")
            assistant = suffix[0]
            source = assistant.get("source", {})
            if (assistant.get("role") != "assistant" or assistant.get("content") != self.blocks
                    or source.get("provider") != "nautilus" or source.get("model") != self.provider.config.model
                    or source.get("replayState", {}).get("response") != {"step_ref": self.step_ref}):
                raise _protocol("模型续传记录与实际响应不一致")
            results = []
            for call, message in zip(self.pending.calls, suffix[1:], strict=True):
                if message.get("role") != "tool" or message.get("toolCallId") != call.id:
                    raise _protocol("工具结果与调用不匹配")
                content = message.get("content")
                if not (isinstance(content, list) and len(content) == 1
                        and content[0].get("type") == "text" and isinstance(content[0].get("text"), str)):
                    raise _protocol("工具结果格式无效")
                expected = self.outcomes.get(call.id)
                if expected is not None:
                    if content[0]["text"] != expected["content"] or bool(message.get("isError")) != expected["is_error"]:
                        raise _protocol("工具结果与宿主执行回执不一致")
                else:
                    # Original core may reject a call before it reaches execute().
                    # Independently confirm rejection, and never accept a fabricated success.
                    rejected = call.name not in self.tools
                    if not rejected:
                        try:
                            self.tools[call.name].validate(json.loads(call.arguments))
                        except HarnessToolError:
                            rejected = True
                    if not rejected or message.get("isError") is not True:
                        raise _protocol("工具没有有效执行回执")
                results.append({"call_id": call.id, "content": content[0]["text"]})
            self.check()
            self.session.append_results(self.pending, results)
            self.pending = None
            self.outcomes.clear()
        self.prefix = copy.deepcopy(messages)

    async def model_events(self, request: dict) -> AsyncIterator[dict]:
        self._validate_request(request)
        if self.steps >= self.max_model_steps:
            raise ProviderError("本轮已达到模型步骤预算", kind="tool_limit")
        self.steps += 1
        self.step_ref = str(uuid4())
        self.blocks = []
        self.diagnostics.reset()
        stream = self.session.stream_turn(self.schemas, allow_tools=self.steps < self.max_model_steps)
        turn = None
        try:
            async for item in stream:
                self.check()
                if isinstance(item, ToolTurn):
                    turn = item
                    continue
                if item.kind not in {"content", "reasoning"}:
                    raise _protocol("提供方返回了未支持的模型步骤事件")
                if not item.text:
                    continue
                kind = "text" if item.kind == "content" else "reasoning"
                if not self.blocks or self.blocks[-1]["type"] != kind:
                    if self.blocks:
                        yield {"type": "block-end", "index": len(self.blocks) - 1, "block": copy.deepcopy(self.blocks[-1])}
                    self.blocks.append({"type": kind, "text": ""})
                    yield {"type": "block-start", "index": len(self.blocks) - 1, "blockType": kind}
                self.blocks[-1]["text"] += item.text
                yield {"type": "text-delta" if kind == "text" else "reasoning-delta",
                       "index": len(self.blocks) - 1, "text": item.text}
            if self.blocks:
                yield {"type": "block-end", "index": len(self.blocks) - 1, "block": copy.deepcopy(self.blocks[-1])}
            if turn is None or turn.completion != "complete":
                raise ProviderError("提供方没有明确确认本轮响应结束", kind="invalid_response")
            if turn.calls and self.steps >= self.max_model_steps:
                raise ProviderError("模型未遵守工具步骤预算", kind="tool_limit")
            self.check()
            self.pending = turn if turn.calls else None
            for call in turn.calls:
                index = len(self.blocks)
                block = {"type": "tool-call", "id": call.id, "name": call.name, "arguments": call.arguments}
                self.blocks.append(block)
                yield {"type": "block-start", "index": index, "blockType": "tool-call"}
                yield {"type": "block-end", "index": index, "block": copy.deepcopy(block)}
            known = self._usage_snapshot()
            usage = deepseek_usage(known or {})
            if usage is not None:
                yield {"type": "usage", "usage": usage}
            self.completed = not bool(turn.calls)
            yield {"type": "finish", "reason": {"kind": "tool-calls" if turn.calls else "stop"},
                   "replayState": {"response": {"step_ref": self.step_ref}}}
        finally:
            await stream.aclose()
            # Failed/canceled attempts still cost time and may have known usage.
            self.usage.append(self._usage_snapshot())

    async def execute_tool(self, request: dict) -> dict:
        self.check()
        call_id = request.get("call_id")
        call = next((call for call in (self.pending.calls if self.pending else []) if call.id == call_id), None)
        if call is None or request.get("name") != call.name or request.get("arguments") != json.loads(call.arguments):
            raise _protocol("工具执行请求不属于当前模型步骤")
        if call_id in self.outcomes or call_id in self.executing:
            raise _protocol("工具调用不能重复执行")
        tool = self.tools.get(call.name)
        if tool is None:
            raise _protocol("工具没有在当前宿主授权清单中")
        self.executing.add(call_id)
        try:
            tool.validate(request["arguments"])
            self.check()
            self.tool_executions += 1
            content = await tool.execute(copy.deepcopy(request["arguments"]))
            self.check()
            if not isinstance(content, str):
                raise _protocol("工具宿主必须返回完整字符串结果")
            ensure_capacity(len(content.encode("utf-8")))
            self.outcomes[call_id] = {"content": content, "is_error": False}
            return {"content": content}
        except HarnessToolError as error:
            self.check()
            message = str(error)
            self.outcomes[call_id] = {"content": "Error: " + message, "is_error": True}
            return {"error": message}
        finally:
            self.executing.discard(call_id)

    def close(self):
        self.closed = True
        self.diagnostics.target.check = self._original_check
        self.provider.diagnostics = self._original_diagnostics
