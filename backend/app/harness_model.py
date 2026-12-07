"""A frozen application context and one wire-faithful ToolSession.

The application supplies an owned provider, authorized tools, and a live scope
check. The original loop appends actual results; explicit recovery uses host
receipts, while general context editing/compaction requires reconstruction.
"""
from __future__ import annotations

import asyncio
import copy
from contextlib import aclosing
from contextvars import ContextVar
from dataclasses import dataclass
import json
import time
from typing import Any, AsyncIterator, Awaitable, Callable
from uuid import uuid4

from .content_resources import ensure_capacity
from .function_tools import ToolSession, ToolTurn
from .harness_window import RECALL, ResultWindow
from .harness_usage import deepseek_usage, finalize_observation, usage_observation
from .harness_journal import canonical, digest, HarnessJournalError
from .provider_network import ProviderDiagnostics
from .providers import ProviderError


# Progress is displayed under the provider call while storage uses a scoped receipt key.
active_tool_call = ContextVar('active_tool_call', default=None)


class _CorrectRevisionStop(Exception):
    """The premature reply was discarded and the corrected request is checkpointed."""


class HarnessToolError(Exception):
    """A known, safe-to-display tool refusal/failure supplied by its owner."""


class StructuredToolError(HarnessToolError):
    def __init__(self, code, message, *, outcome_unknown=False):
        super().__init__(message)
        self.content = canonical({'ok': False, 'code': code, 'message': message})
        self.outcome_unknown = outcome_unknown

    def outcome(self):
        return {'content': 'Error: ' + str(self), 'is_error': True, 'wire_content': self.content}


@dataclass(frozen=True)
class StopCorrection:
    tools: tuple[str, ...]
    min_steps: int
    error_kind: str
    error_message: str
    notice: str


@dataclass(frozen=True)
class HarnessTool:
    schema: dict[str, Any]
    validate: Callable[[dict[str, Any]], None]
    execute: Callable[[dict[str, Any]], Awaitable[str]]
    effect: str = 'read'
    version: str = '1'
    operation_key: Callable[[dict[str, Any]], str] | None = None
    execute_transactional: Callable[[Any, dict[str, Any], str], str] | None = None
    concurrent_safe: bool = False
    execute_scoped: Callable[[dict[str, Any], str], Awaitable[str]] | None = None
    recover_result: Callable[[dict[str, Any], str], tuple[str, bool] | None] | None = None
    step_receipt: bool = False
    check_dispatch: Callable[[], None] | None = None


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
                 check: Callable[[], None], max_model_steps: int, journal=None, binding=None,
                 max_parallel_tools: int = 4, available_tools: Callable[[], list[dict]] | None = None,
                 runtime_checkpoint=None, restore_runtime=None, state_contract=None, retry_interrupted_read=None, window_bytes=None,
                 pressure_only=False, context_tokens=None, resume_state=None, scoped_receipts=False, whole_steps=False,
                 search_sources=False, pending_delivery=None, pressure_policy=None, recover_prompt=None):
        if type(max_model_steps) is not int or max_model_steps < 1:
            raise ValueError("A positive host-owned model-step budget is required")
        if type(max_parallel_tools) is not int or max_parallel_tools < 1:
            raise ValueError('A positive host-owned tool concurrency budget is required')
        users = [message for message in messages if message.get("role") == "user"]
        if not users or not isinstance(users[-1].get("content"), str):
            raise ValueError("The frozen application context needs a current user input")
        self.input = users[-1]["content"]
        self.provider = provider
        self.journal = journal
        self.binding = copy.deepcopy(binding or {})
        self.phase = 'ready'
        self.resuming = False
        self.recovery_bootstrap = False
        self.on_provider_event = None
        self.partial = []
        self.partial_bytes = 0
        self.last_partial_flush = -float('inf')
        self.pending_delivery = pending_delivery
        self.corrected_stop = False
        self.resume_state = resume_state
        self.recover_prompt = recover_prompt
        self.scoped_receipts = scoped_receipts
        self.session = ToolSession(provider, messages)
        self.window = (ResultWindow(window_bytes, journal.references if journal else None,
                                    pressure_only=pressure_only, context_tokens=context_tokens, whole_steps=whole_steps,
                                    search_sources=search_sources, pressure_policy=pressure_policy)
                       if window_bytes is not None else None)
        if self.window:
            tools = [*tools,self.recall_tool()]
        self.tools = {tool.schema["name"]: tool for tool in tools}
        if len(self.tools) != len(tools):
            raise ValueError("Duplicate tool names")
        for tool in tools:
            if tool.effect not in {'read', 'transactional', 'external'}:
                raise ValueError('Unknown tool effect policy')
            if tool.effect != 'read' and (journal is None or tool.operation_key is None):
                raise ValueError('Effectful tools require a journal and a stable operation key')
            if tool.effect == 'transactional' and tool.execute_transactional is None:
                raise ValueError('Transactional tools require a domain transaction callback')
            if type(tool.concurrent_safe) is not bool or tool.concurrent_safe and tool.effect != 'read':
                raise ValueError('Only explicitly safe read tools may overlap')
        self.schemas = copy.deepcopy([tool.schema for tool in tools])
        self.available_tools = available_tools
        self.runtime_checkpoint, self.restore_runtime, self.state_contract = runtime_checkpoint, restore_runtime, state_contract
        self.retry_interrupted_read = retry_interrupted_read
        if bool(runtime_checkpoint) != bool(restore_runtime) or bool(runtime_checkpoint) != bool(state_contract):
            raise ValueError('Runtime checkpoints require a matching restore contract')
        self.check_scope = check
        self.max_model_steps = max_model_steps
        self.max_parallel_tools = max_parallel_tools
        self.invalid_calls = {}
        self.tools_exhausted = False
        self.steps = 0
        self.retry_credits = 0
        self.provider_retries = 0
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

    def recall_tool(self):
        whole = self.window.archive is not None
        properties = {'step':{'type':'string'},'call_id':{'type':'string'},'match':{'type':'string'}}
        description = '读取本轮已缩短的工具结果，不重新执行原操作。可给 match 查找原文片段，省略则取回全文。'
        if whole:
            description = ('取回本轮已缩短的原文。part 为 result 或 arguments 时需 call_id，assistant 取该步骤正文。'
                           'match 查找原文片段，offset 按字符分页；均省略则取回全文。')
            properties.update(part={'type':'string','enum':['result','arguments','assistant']},
                              offset={'type':'integer','minimum':0})

        def validate(args):
            if whole:
                if (not isinstance(args,dict) or not args.keys() <= properties.keys()
                        or not isinstance(args.get('step'),str) or not 0 < len(args['step']) <= 128
                        or args.get('part','result') not in ('result','arguments','assistant')
                        or ('call_id' in args) != (args.get('part') != 'assistant')
                        or any(not isinstance(args[k],str) or not 0 < len(args[k]) <= 128 for k in ('match','call_id') if k in args)
                        or 'offset' in args and ('match' in args or type(args['offset']) is not int or args['offset'] < 0)):
                    raise HarnessToolError('请使用检查点中的 step、原文字段与调用编号')
                return
            if (type(args) is not dict or set(args) not in ({'step','call_id'},{'step','call_id','match'})
                    or not all(isinstance(v,str) and 0 < len(v) <= 128 for v in args.values())):
                raise HarnessToolError('请输入本轮结果中的 step 与 call_id')

        async def read(args):
            self.check()
            content = self.window.recall(self.session, args['step'], args.get('call_id'), args.get('part','result'))
            if content is None:
                raise HarnessToolError('本轮没有这份已缩短的结果')
            if 'offset' in args:
                start = args['offset']
                return canonical({'text':content[start:start+2048],
                                  'next_offset':start+2048 if start+2048 < len(content) else None})
            if not args.get('match'):
                return content
            needle = args['match']
            matches = []
            start = 0
            while (at := content.find(needle,start)) != -1 and len(matches) < 5:
                matches.append(content[max(0,at-160):at+len(needle)+160])
                start = at + len(needle)
            return canonical({'excerpts':matches,'more':at != -1})

        return HarnessTool({'name':RECALL,'description':description,
            'parameters':{'type':'object','properties':properties,
                          'required':['step'] if whole else ['step','call_id'],'additionalProperties':False}},validate,read,concurrent_safe=True)

    def seed(self) -> dict:
        return {"model": self.provider.config.model, "input": self.input,
                "tools": copy.deepcopy(self.schemas),
                'parallel_tools': [name for name, tool in self.tools.items() if tool.concurrent_safe],
                'max_parallel_tools': self.max_parallel_tools,
                **({'result_window': True} if self.window else {}),
                **({'persistent': True, 'session_id': self.journal.run_id,
                    'resume': self.resuming, 'recovered_complete': self.completed} if self.journal else {})}

    def configuration(self):
        config = self.provider.config
        return {'version': 2, 'provider': {name: getattr(config, name, None) for name in (
            'provider_kind', 'model', 'base_url', 'reasoning_parameters_json', 'max_output_tokens',
            'timeout_seconds', 'idle_timeout_seconds', 'web_search')},
            'tools': [{'schema': tool.schema, 'effect': tool.effect, 'version': tool.version,
                       'concurrent_safe': tool.concurrent_safe} for tool in self.tools.values()],
            'max_model_steps': self.max_model_steps, 'max_parallel_tools': self.max_parallel_tools,
            'binding': self.binding, **({'result_window_bytes':self.window.threshold} if self.window else {}),
            **({'pressure_policy': self.window.pressure_policy} if self.window and self.window.pressure_only else {}),
            **({'revision_stop_correction': 1} if self.pending_delivery else {}),
            **({'resume_state_contract':'artifact-progress/1'} if self.resume_state else {}),
            **({'artifact_receipt_ids':'step-and-call/1'} if self.scoped_receipts else {}),
            **({'state_contract': self.state_contract} if self.state_contract else {})}

    def snapshot(self):
        state = {'version': 1, 'phase': self.phase, 'input': self.input, 'prefix': self.prefix,
                 'step_ref': self.step_ref, 'blocks': self.blocks, 'outcomes': self.outcomes,
                 'steps': self.steps, 'tool_executions': self.tool_executions, 'usage': self.usage,
                 'retry_credits': self.retry_credits,
                 'max_model_steps': self.max_model_steps, 'completed': self.completed,
                 'invalid_calls': self.invalid_calls, 'tools_exhausted': self.tools_exhausted,
                 'binding': self.binding, 'wire': self.session.checkpoint(
                     referenced_images=bool(self.journal and self.journal.references))}
        if self.pending_delivery:
            state['corrected_stop'] = self.corrected_stop
        if self.window:
            state['result_window'] = self.window.snapshot()
        if self.runtime_checkpoint:
            state['runtime'] = self.runtime_checkpoint()
        images = [image['data'] for message in self.session.messages for image in message.get('_images', [])]
        if images:
            stored = canonical(self.journal.references.encode(state))
            if any(data in stored for data in images):
                raise _protocol('图片输入缺少可恢复的原件引用')
        encoded = canonical(state)
        if self.provider.config.api_key and self.provider.config.api_key in encoded:
            raise _protocol('执行日志不能包含提供方密钥')
        return state

    def begin_journal(self, *, scope_kind, scope_id, sources=()):
        if self.journal is None:
            raise ValueError('No journal attached')
        self.journal.begin(scope_kind=scope_kind, scope_id=scope_id, configuration=self.configuration(),
                           sources=list(sources), host_state=self.snapshot())

    def resume_journal(self, *, continue_authorized=False, read_completed=False):
        """Explicit continuation only; native history and receipts remain authoritative.

        Upstream repairs its interrupted event tail, without executing tools. The
        Python wire history independently resolves pending calls from host receipts;
        synthetic upstream 'unknown' results never replace a committed domain fact.
        """
        if continue_authorized is not True:
            raise HarnessJournalError('explicit_continue_required')
        self.check_scope()
        saved = self.journal.inspect(configuration=self.configuration())
        state = saved['host_state']
        finished = (read_completed and saved['state']=='succeeded' and state.get('phase')=='complete'
                    and state.get('completed') is True and not state.get('retired'))
        if not finished and saved['state'] not in {'interrupted', 'failed'}:
            raise HarnessJournalError('not_resumable')
        if state.get('version') != 1 or state.get('binding') != self.binding:
            raise HarnessJournalError('configuration_changed')
        if self.restore_runtime:
            self.restore_runtime(state.get('runtime'))
        self.session = ToolSession.from_checkpoint(self.provider, state['wire'],
            referenced_images=bool(self.journal and self.journal.references))
        for name in ('phase', 'input', 'prefix', 'step_ref', 'blocks', 'outcomes',
                     'steps', 'tool_executions', 'usage', 'completed', 'invalid_calls', 'tools_exhausted'):
            setattr(self, name, copy.deepcopy(state[name]))
        self.corrected_stop = state.get('corrected_stop', False)
        self.retry_credits = state.get('retry_credits', 0)
        if self.window:
            self.window.restore(state['result_window'])
        self.pending = self.session.pending_turn
        if self.phase in {'model_pending', 'model_incomplete', 'model_failed'}:
            # Only a complete admitted response can authorize tools. A killed
            # request consumes its step budget even when its usage is unknown.
            self.session.discard_unaccepted_turn()
            self.pending = None
            while len(self.usage) < self.steps:
                self.usage.append(None)
            if self.phase != 'model_failed':
                # One explicit continuation may replace its unfinished model
                # attempt. Keep every attempt/usage entry; do not reset tool
                # quotas or add automatic retries to a completed failed step.
                self.retry_credits += 1
        elif self.pending:
            results = []
            for index,call in enumerate(self.pending.calls):
                outcome = self.outcomes.get(call.id)
                tool = self.tools.get(call.name)
                if outcome is None and tool:
                    args = json.loads(call.arguments)
                    if tool.effect != 'read':
                        receipt = self._receipt_id(tool, call.id, index)
                        outcome = self.journal.applied_effect(self._operation_key(tool, call.name, args, receipt),call.name,args)
                        if outcome is None and tool.effect == 'external':
                            outcome = StructuredToolError('external_outcome_unconfirmed',
                                '此前操作没有已确认的结果，请勿重复执行。').outcome()
                    elif tool.recover_result is not None:
                        try:
                            tool.validate(args)
                        except HarnessToolError:
                            pass
                        else:
                            recovered = tool.recover_result(args,self._receipt_id(tool,call.id,index))
                            if recovered is not None:
                                text, is_error = recovered
                                outcome = {'content':text,'is_error':is_error}
                    if outcome is None and tool.effect == 'read' and self.retry_interrupted_read:
                        try:
                            tool.validate(args)
                        except HarnessToolError:
                            pass
                        else:
                            self.retry_interrupted_read(call.name, args)
                content = outcome.get('wire_content', outcome['content']) if outcome else (
                    'Error: Execution interrupted; no confirmed result. Read-only or '
                    'transactional operations may be requested again. External writes '
                    'with an unknown outcome must be verified before retrying.')
                results.append({'call_id': call.id, 'content': content,
                                'structured_error': bool(outcome and 'wire_content' in outcome)})
            self.session.append_results(self.pending, results)
            if self.window:
                self.window.index_search_results(self.step_ref,self.pending,results,self.outcomes,len(self.session.request_history))
            self.pending = None
        self.outcomes.clear()
        self.resuming = True
        if finished:
            return True
        if not self.completed:
            self.input = ('Continue the interrupted task using the recorded tool results. '
                          'Completed writes must not be repeated; unknown external effects '
                          'require verification. Preserve the original task and constraints.')
            progress = self.resume_state() if self.resume_state else None
            if progress:
                self.input += '\n本轮已持久化并通过当前权限核对的作品进度：' + canonical(progress)
            self.session.append_recovery_notice(self.input)
            self.recovery_bootstrap = True

    def _receipt_id(self, tool, call_id, index):
        # The wire ID may recur in a different provider step. It remains
        # untouched in native history, tracing, and normal tool results.
        return f's{self.steps}-c{index+1}' if self.scoped_receipts and tool.step_receipt else call_id

    def _operation_key(self, tool, name, args, receipt_id):
        parts = [self.journal.run_id, name, tool.version, tool.operation_key(args)]
        # A repeated device gesture needs fresh confirmation even if its arguments match.
        if tool.step_receipt:
            parts.append(receipt_id)
        return 'harness:' + digest(parts)

    def save_checkpoint(self, phase, *, clear_partial=False):
        self.phase = phase
        if self.journal:
            self.journal.checkpoint(self.snapshot(), clear_partial=clear_partial)
        if clear_partial:
            self.partial.clear()
            self.partial_bytes = 0

    def flush_partial(self, *, force=False):
        if self.journal and self.partial and (force or self.partial_bytes >= 65536 or time.monotonic() - self.last_partial_flush >= 0.2):
            self.journal.append_partial(self.partial)
            self.partial.clear()
            self.partial_bytes = 0
            self.last_partial_flush = time.monotonic()

    def check(self):
        if self.closed:
            raise asyncio.CancelledError()
        self.check_scope()
        if self.journal:
            self.journal.assert_live()

    def _usage_snapshot(self):
        if self.diagnostics.invalid:
            return None
        try:
            return finalize_observation(self.diagnostics.values) or None
        except ValueError:
            return None

    def _validate_request(self, request: dict):
        self.check()
        if self.executing:
            raise _protocol('工具执行尚未结束，不能派发下一模型步骤')
        if self.completed:
            raise _protocol("本轮模型已经结束，不能追加模型请求")
        if request.get("provider") != "nautilus" or request.get("model") != self.provider.config.model:
            raise _protocol("模型请求与冻结配置不一致")
        if request.get("tools", []) != self.schemas:
            raise _protocol("本阶段不支持更改运行中的工具清单")
        messages = request.get("messages")
        if not isinstance(messages, list):
            raise _protocol("模型上下文格式无效")
        if self.recovery_bootstrap:
            # The restored native wire history is already authoritative. The
            # repaired core prefix is used only for subsequent sequence checks;
            # none of its text/signatures is copied into a provider request.
            if not messages or messages[-1].get('role') != 'user' or messages[-1].get('content') != [
                    {'type': 'text', 'text': self.input}]:
                raise _protocol('恢复输入与明确继续请求不一致')
            self.recovery_bootstrap = False
        elif self.prefix is None:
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
            by_id = {message.get('toolCallId'):message for message in suffix[1:] if message.get('role')=='tool'}
            if set(by_id) != {call.id for call in self.pending.calls}:
                raise _protocol("工具结果与调用不匹配")
            for call in self.pending.calls:
                message = by_id[call.id]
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
                    fingerprint = digest([call.name, json.loads(call.arguments)])
                    self.invalid_calls[fingerprint] = self.invalid_calls.get(fingerprint, 0) + 1
                    if self.invalid_calls[fingerprint] >= 2:
                        self.tools_exhausted = True
                wire_content = expected.get('wire_content', content[0]['text']) if expected else content[0]['text']
                results.append({"call_id": call.id, "content": wire_content,
                                "structured_error": bool(expected and 'wire_content' in expected)})
            self.check()
            start = len(self.session.request_history)
            self.session.append_results(self.pending, results)
            if self.window:
                self.window.admit(self.step_ref,request.get('closed_group'),self.pending,results,self.outcomes,
                                  len(self.session.request_history), session=self.session, start=start)
            self.pending = None
            self.outcomes.clear()
        self.prefix = copy.deepcopy(messages)

    async def model_events(self, request: dict) -> AsyncIterator[dict]:
        self._validate_request(request)
        try:
            async with aclosing(self._model_events()) as events:
                async for event in events:
                    yield event
        except _CorrectRevisionStop:
            self.check()
            yield {'type': 'correction-start', 'audience': 'host'}
            async with aclosing(self._model_events()) as events:
                async for event in events:
                    yield event

    async def _model_events(self):
        if self.steps - self.retry_credits >= self.max_model_steps:
            raise ProviderError("本轮已达到模型步骤预算", kind="tool_limit")
        projected = self.window.project(self.session,self.usage,resume_state=self.resume_state) if self.window else None
        try:
            async with aclosing(self._model_attempt(projected)) as attempt:
                async for event in attempt:
                    yield event
        except ProviderError as error:
            if error.kind == 'context_limit' and self.recover_prompt and self.steps == 1:
                if self.blocks or self.partial or self.pending or self.tool_executions or self.resuming:
                    raise
                self.check()
                messages = await self.recover_prompt()
                if messages is None:
                    raise
                previous = self.session
                self.session = ToolSession(self.provider, messages)
                self.session.on_code_preview = previous.on_code_preview
                self.session.web = previous.web
                self.retry_credits += 1
                async with aclosing(self._model_attempt(None)) as attempt:
                    async for event in attempt:
                        yield event
                return
            # A stream can disappear after the provider has sent reasoning but
            # before the model turn is admitted.  No tool call has been
            # accepted at this point, so replaying this exact turn is safe.
            # The host tells the UI to discard only the current model attempt;
            # earlier completed model/tool steps remain intact.
            if (error.kind == 'network_error' and self.provider_retries < 2
                    and self.pending is None and not self.closed):
                self.provider_retries += 1
                self.retry_credits += 1
                self.partial.clear()
                self.partial_bytes = 0
                self.blocks = []
                self.check()
                yield {'type': 'model-reset', 'reason': 'provider_disconnect', 'attempt': self.provider_retries + 1}
                async with aclosing(self._model_attempt(projected)) as attempt:
                    async for event in attempt:
                        yield event
                return
            # Retry only an explicit capacity rejection, before any output, if
            # a smaller request exists and fits the original attempt budget.
            if (error.kind != 'context_limit' or self.blocks or projected is not None or not self.window
                    or not self.window.pressure_only or self.steps - self.retry_credits >= self.max_model_steps):
                raise
            self.check()
            smaller = self.window.project(self.session,self.usage,overflow=True,resume_state=self.resume_state)
            if smaller is None:
                raise
            async with aclosing(self._model_attempt(smaller)) as attempt:
                async for event in attempt:
                    yield event

    async def _model_attempt(self, projected):
        self.steps += 1
        self.step_ref = str(uuid4())
        self.blocks = []
        self.diagnostics.reset()
        self.save_checkpoint('model_pending', clear_partial=True)
        available = self.available_tools() if self.available_tools else self.schemas
        if self.window:
            available = [schema for schema in available if schema['name'] != RECALL]
            if self.window.has_recall:
                available.append(self.tools[RECALL].schema)
        if any(schema not in self.schemas for schema in available):
            raise _protocol('本轮工具策略不能扩大冻结的工具清单')
        allow_tools = self.steps - self.retry_credits < self.max_model_steps and not self.tools_exhausted and bool(available)
        delivery = self.pending_delivery() if self.pending_delivery else None
        defer_core = self.pending_delivery is not None
        stream = self.session.stream_turn(available, allow_tools=allow_tools, projected=projected)
        turn = None
        usage_recorded = False
        try:
            async for item in stream:
                self.check()
                if isinstance(item, ToolTurn):
                    turn = item
                    continue
                if item.kind in {'search_status', 'search_sources', 'tool_start', 'tool_end'}:
                    if self.on_provider_event:
                        self.on_provider_event(item)
                    continue
                if item.kind not in {"content", "reasoning"}:
                    raise _protocol("提供方返回了未支持的模型步骤事件")
                if not item.text:
                    continue
                kind = "text" if item.kind == "content" else "reasoning"
                if not self.blocks or self.blocks[-1]["type"] != kind:
                    if self.blocks and not defer_core:
                        yield {"type": "block-end", "index": len(self.blocks) - 1, "block": copy.deepcopy(self.blocks[-1])}
                    self.blocks.append({"type": kind, "text": ""})
                    if not defer_core:
                        yield {"type": "block-start", "index": len(self.blocks) - 1, "blockType": kind}
                self.blocks[-1]["text"] += item.text
                if self.journal:
                    self.partial.append({'step_ref': self.step_ref, 'kind': item.kind, 'text': item.text})
                    self.partial_bytes += len(item.text.encode('utf-8'))
                    self.flush_partial()
                if not delivery or kind == "reasoning":
                    yield {"type": "text-delta" if kind == "text" else "reasoning-delta",
                           "index": len(self.blocks) - 1, "text": item.text,
                           **({"audience": "host"} if defer_core else {})}
            if self.blocks and not defer_core:
                yield {"type": "block-end", "index": len(self.blocks) - 1, "block": copy.deepcopy(self.blocks[-1])}
            if turn is None or turn.completion != "complete":
                raise ProviderError("提供方没有明确确认本轮响应结束", kind="invalid_response")
            if turn.calls and not allow_tools:
                raise ProviderError("模型未遵守工具步骤预算", kind="tool_limit")
            self.check()
            if defer_core and not delivery and not turn.calls:
                final_text = ''.join(block['text'] for block in self.blocks if block['type'] == 'text')
                delivery = self.pending_delivery(final_text, self.step_ref)
                if delivery:
                    yield {'type': 'model-reset', 'reason': 'unsubmitted_output'}
            if delivery and not turn.calls:
                remaining = self.max_model_steps - (self.steps - self.retry_credits)
                if (self.corrected_stop or not allow_tools or remaining < delivery.min_steps
                        or not any(schema['name'] in delivery.tools for schema in available)):
                    raise ProviderError(delivery.error_message, kind=delivery.error_kind)
                self.session.remove_final_response(turn)
                self.blocks = []
                self.session.append_recovery_notice(delivery.notice)
                self.corrected_stop = True
                self.usage.append(self._usage_snapshot())
                usage_recorded = True
                self.save_checkpoint('ready', clear_partial=True)
                raise _CorrectRevisionStop()
            if defer_core:
                # Only an admitted tool turn reaches the core. The live UI already
                # received its reasoning. Premature answer text never reaches either.
                for index, block in enumerate(self.blocks):
                    kind = block['type']
                    yield {"type": "block-start", "index": index, "blockType": kind}
                    yield {"type": kind + "-delta", "index": index, "text": block['text'],
                           **({"audience": "core"} if not delivery or kind == "reasoning" else {})}
                    yield {"type": "block-end", "index": index, "block": block}
            self.pending = turn if turn.calls else None
            for call in turn.calls:
                index = len(self.blocks)
                block = {"type": "tool-call", "id": call.id, "name": call.name, "arguments": call.arguments}
                self.blocks.append(block)
                yield {"type": "block-start", "index": index, "blockType": "tool-call"}
                yield {"type": "block-end", "index": index, "block": copy.deepcopy(block)}
            known = self._usage_snapshot()
            self.usage.append(known)
            usage_recorded = True
            usage = deepseek_usage(known or {})
            if usage is not None:
                yield {"type": "usage", "usage": usage}
            self.completed = not bool(turn.calls)
            self.save_checkpoint('complete' if self.completed else 'awaiting_tools', clear_partial=True)
            yield {"type": "finish", "reason": {"kind": "tool-calls" if turn.calls else "stop"},
                   "replayState": {"response": {"step_ref": self.step_ref}}}
        finally:
            await stream.aclose()
            # Failed/canceled attempts still cost time and may have known usage.
            if not usage_recorded:
                self.usage.append(self._usage_snapshot())
                self.flush_partial(force=True)
                self.save_checkpoint('model_incomplete' if turn is None or turn.completion != 'complete' else 'model_failed')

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
        if self.executing and (not tool.concurrent_safe or any(
                not self.tools[item.name].concurrent_safe for item in self.pending.calls if item.id in self.executing)):
            raise _protocol('存在冲突的工具执行，不能并行派发')
        if len(self.executing) >= self.max_parallel_tools:
            raise _protocol('工具并发超过宿主预算')
        self.executing.add(call_id)
        active_call = active_tool_call.set(call_id)
        try:
            if tool.check_dispatch is not None:
                tool.check_dispatch()
            tool.validate(request["arguments"])
            self.check()
            args = copy.deepcopy(request['arguments'])
            receipt_id = self._receipt_id(tool,call_id,self.pending.calls.index(call))
            if tool.effect == 'transactional':
                key = self._operation_key(tool, call.name, args, receipt_id)
                receipt = self.journal.prepare_effect(key, call.name, args)
                if receipt['state'] != 'applied':
                    self.tool_executions += 1
                    self.save_checkpoint('awaiting_tools')
                def apply(connection, values, operation_key):
                    self.check()
                    content = tool.execute_transactional(connection, values, operation_key)
                    return self._tool_outcome(content)
                outcome = self.journal.apply_transactional(key, call.name, args, apply)
            elif tool.effect == 'external':
                key = self._operation_key(tool, call.name, args, receipt_id)
                if any(row['tool_name'] == call.name and row['state'] in {'started', 'unknown'}
                       for row in self.journal.effects(results_for='')):
                    raise StructuredToolError('external_outcome_unconfirmed', '此前操作的结果尚未确认，不能再次执行')
                receipt = self.journal.prepare_effect(key, call.name, args)
                if receipt['state'] == 'applied':
                    outcome = receipt['result']
                elif receipt['state'] == 'new':
                    self.tool_executions += 1
                    self.save_checkpoint('awaiting_tools')
                    try:
                        outcome = self._tool_outcome(await (tool.execute_scoped(args, receipt_id)
                            if tool.execute_scoped else tool.execute(args)))
                        self.journal.record_effect(key, outcome)
                    except StructuredToolError as error:
                        outcome = error.outcome()
                        self.journal.record_effect(key, outcome, unknown=error.outcome_unknown)
                    except BaseException:
                        self.journal.record_effect(key, None, unknown=True)
                        raise
                else:
                    raise StructuredToolError('external_outcome_unconfirmed', '此前操作的结果尚未确认，不能再次执行')
            else:
                self.tool_executions += 1
                self.save_checkpoint('awaiting_tools')
                outcome = self._tool_outcome(await (tool.execute_scoped(args, receipt_id)
                    if tool.execute_scoped else tool.execute(args)))
            self.check()
            self.outcomes[call_id] = outcome
            self.save_checkpoint('awaiting_tools')
            if outcome['is_error']:
                return {'error': outcome['content'].removeprefix('Error: ')}
            return {'content': outcome['content']}
        except HarnessToolError as error:
            self.check()
            message = str(error)
            self.outcomes[call_id] = (error.outcome() if isinstance(error, StructuredToolError)
                                      else {"content": "Error: " + message, "is_error": True})
            self.save_checkpoint('awaiting_tools')
            return {"error": message}
        finally:
            active_tool_call.reset(active_call)
            self.executing.discard(call_id)

    def _tool_outcome(self, content):
        if not isinstance(content, str):
            raise _protocol('工具宿主必须返回完整字符串结果')
        ensure_capacity(len(content.encode('utf-8')))
        if self.journal and self.provider.config.api_key and self.provider.config.api_key in content:
            raise _protocol('工具结果不能包含提供方密钥')
        return {'content': content, 'is_error': False}

    def close(self):
        self.closed = True
        self.diagnostics.target.check = self._original_check
        self.provider.diagnostics = self._original_diagnostics
