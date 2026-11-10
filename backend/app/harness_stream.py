"""Project the original loop into the application's existing ProviderChunk stream.

The application continues to own run state, SSE subscribers, outbound approvals,
and durable answer versions. This adapter supplies execution events, not a second
conversation manager.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import json
from pathlib import Path

from typing import Protocol
from .function_tools import ToolCall
from .harness_model import HarnessModelSession, HarnessTool, HarnessToolError
from .harness_search import WEB_TOOLS, SearchLookup, public_parameters, search_schema
from .harness_process import run_harness
from .harness_journal import HarnessJournalError
from .providers import ProviderChunk, ProviderError
from .search_adapters import SearchError
from .search_service import SearchService
from .teaching_wire import uses_json


class ArtifactChecker(Protocol):
    async def check(self, request, parent_digest, candidate_digest): ...


@dataclass(frozen=True)
class HarnessRuntime:
    """Host bindings for the original core and the device-local artifact checker."""
    executable: Path
    script: Path
    checker: ArtifactChecker | None = None
    adapter_version: int = 17

    def stream(self, provider, messages, *, check, toolset=None, conversation=None, continue_authorized=False, read_completed=False):
        durable = {}
        if conversation is not None:
            from .harness_conversation import prepare
            chats, state = conversation
            durable = prepare(chats, state, provider, messages, toolset, check, self.checker)
        if continue_authorized and not durable.get('journal'):
            raise HarnessJournalError('not_resumable')
        messages = durable.pop('messages', messages)
        steps = self.step_budget(durable.get('tools', []), toolset)
        if steps == 1 and durable.get('whole_steps') and any(m.get('role') == 'assistant' for m in messages):
            # Plain chat can recover from a capacity rejection and read archived text once.
            steps = 3
        return harness_stream(provider, messages, executable=self.executable, script=self.script,
                              check=check, max_model_steps=steps,
                              toolset=toolset, continue_authorized=continue_authorized, read_completed=read_completed, **durable)

    @staticmethod
    def _continuation_guard(provider, conversation, check, contracts):
        chats,state = conversation
        def active():
            check()
            run = chats.owned_run(state.identity_id,state.run_id)
            snapshot = json.loads(run['config_snapshot_json'])
            executor = snapshot.get('executor') or {}
            if (run['conversation_id'] != state.conversation_id or run['status'] != 'failed'
                    or run['error_kind'] != 'interrupted' or executor.get('persistence') != 'references'
                    or not any(executor.get(name) for name in contracts)
                    or (snapshot.get('source_scope') or {}).get('purged')):
                raise HarnessJournalError('not_resumable')
            chats.owned_conversation(state.identity_id,state.conversation_id)
            return snapshot
        snapshot = active()
        _, current_config, current = chats.runtime_for_conversation(state.identity_id,state.conversation_id,
                                                                     snapshot.get('model_override'))
        if (any(snapshot.get(k) != current.get(k) for k in ('provider','credential','model'))
                or provider.config.provider_kind != current_config.provider_kind
                or provider.config.model != current_config.model or provider.config.base_url != current_config.base_url
                or provider.config.api_key != current_config.api_key):
            raise HarnessJournalError('configuration_changed')
        return active, snapshot

    async def checked_continuation(self, provider, messages, *, conversation, check, continue_authorized=False, toolset=None):
        """Return a verified artifact from an authorized interrupted run, without changing its answer.

        The caller supplies the normal scope/provider checks and owns the choice
        of answer version. A previously finished model turn needs no new request.
        """
        if continue_authorized is not True:
            raise HarnessJournalError('explicit_continue_required')
        chats,state = conversation
        active, _ = self._continuation_guard(provider, conversation, check, ('artifact_contract','creation_contract'))
        parts = []
        async for chunk in self.stream(provider,messages,check=active,toolset=toolset,conversation=conversation,
                                       continue_authorized=True,read_completed=True):
            if chunk.kind == 'content':
                parts.append(chunk.text)
        reply = ''.join(parts)
        publication = await state.artifact_revision.publication(reply)
        if not publication or not publication[0]:
            raise ProviderError('本次继续没有可交付的已检查作品。','artifact_unverified')
        meta,suffix = publication
        content = reply + suffix
        snapshot = active()
        if 'parent_answer_id' in meta:
            from .artifact_revision import validate_publication
            validate_publication(chats.database,state.conversation_id,snapshot,content,meta)
        else:
            from .artifact_creation import validate_creation
            validate_creation(snapshot,content,meta)
        return content,meta

    async def checked_coach_continuation(self, provider, messages, *, conversation, check, continue_authorized=False):
        """Read or finish the interrupted reply using the coach's normal decoder and navigation rules."""
        from .coach_conversation import CoachStream
        if continue_authorized is not True:
            raise HarnessJournalError('explicit_continue_required')
        chats, state = conversation
        current, snapshot = self._continuation_guard(provider, conversation, check, ('coach_contract',))
        frozen = snapshot.get('coach')
        if not frozen or snapshot['executor']['coach_contract'] != 1:
            raise HarnessJournalError('not_resumable')
        guard = chats.coach_conversations.send_guard(state.identity_id, state.conversation_id, frozen['source_revision'])
        def active():
            saved = current()
            if (saved.get('coach') or {}).get('source_revision') != frozen['source_revision']:
                raise HarnessJournalError('configuration_changed')
            guard()
            return saved
        active()
        decoder = CoachStream(frozen)
        stream = self.stream(provider, messages, conversation=conversation, check=active,
                             continue_authorized=True, read_completed=True)
        parts = []
        async for chunk in decoder.filter(stream):
            if chunk.kind == 'content':
                parts.append(chunk.text)
        reply = ''.join(parts)
        if not decoder.completed or not reply.strip():
            raise ProviderError('未取得完整的教练回答。', 'empty_response')
        finished = chats.coach_conversations.finish(state.identity_id, state.conversation_id, active()['coach'], decoder.proposal())
        return reply, chats.coach_conversations.public(state.identity_id, state.conversation_id, finished)

    @staticmethod
    def step_budget(tools, toolset):
        from .artifact_revision import MAX_CANDIDATES, MAX_CHECKS, MAX_INSPECTIONS
        names = {tool.schema['name'] for tool in tools}
        if 'artifact_commit' in names:
            work_steps = 2 + MAX_CANDIDATES + MAX_CHECKS + (MAX_INSPECTIONS if 'artifact_inspect' in names else 0)
        elif 'artifact_create' in names:
            # Two incorrect plan/argument attempts need not consume a browser check.
            work_steps = MAX_CHECKS + 2 + int('artifact_repair' in names)
        else:
            work_steps = len(tools)
        return 1 + work_steps + (toolset.budget if toolset else 0)


async def harness_stream(provider, messages, *, executable, script, check, max_model_steps,
                         tools=(), available_work_tools=None, result_window=False, pressure_only=False, context_tokens=None, toolset=None, journal=None, scope_kind=None, scope_id=None,
                         sources=(), binding=None, continue_authorized=False,
                         prompt_reference=None, restore_trace=None, resume_state=None, read_completed=False, scoped_receipts=False,
                         whole_steps=False, search_tool_version='2'):
    if journal and toolset and (journal.references is None or prompt_reference is None or not callable(restore_trace)):
        raise ValueError('Durable source-backed tools require prompt references and an owned trace resolver')
    queue = asyncio.Queue()
    cancel = asyncio.Event()
    published_starts, published_ends = set(), set()
    pending_starts = {}
    host_activity_names = {tool['name'] for tool in toolset.tools} if toolset else set()
    search_sources = bool(search_tool_version in {'3', '4'} and journal and result_window and
                          'search_web' in host_activity_names)
    readable_at_dispatch = set()
    structured = uses_json(messages)
    any_content = False
    step_content = False

    def publish(chunk):
        if chunk.kind in {'tool_start', 'tool_end'}:
            info = json.loads(chunk.text)
            (published_starts if chunk.kind == 'tool_start' else published_ends).add(info['call_id'])
        queue.put_nowait(('chunk', chunk))

    def activity(value):
        if session.closed:
            return
        kind = value['kind']
        if kind == 'model_start':
            if structured:
                publish(ProviderChunk(kind, ''))
            return
        call_id = value['call_id']
        data = {key: item for key, item in value.items() if key != 'kind'}
        if kind == 'tool_start':
            pending_starts[call_id] = data
            if toolset:
                tool = session.tools.get(data['name'])
                call = next((item for item in session.pending.calls if item.id == call_id), None) if session.pending else None
                invalid = tool is None
                if tool and data['name'] in host_activity_names and call:
                    try:
                        tool.validate(json.loads(call.arguments))
                    except HarnessToolError:
                        invalid = True
                if invalid:
                    # Upstream may reject a call before its Python body. It
                    # still consumes the existing toolset's global attempt.
                    toolset.attempts = min(toolset.budget, toolset.attempts + 1)
                    if toolset.on_change:
                        toolset.on_change()
            # Search/knowledge own their safe metadata and emit their existing
            # activity. If schema validation prevents invocation, core's end
            # event below still displays the actual rejected call once.
            if data['name'] not in host_activity_names:
                publish(ProviderChunk(kind, json.dumps(data, ensure_ascii=False)))
        elif call_id not in published_ends:
            if call_id not in published_starts:
                start = pending_starts.get(call_id)
                if start:
                    publish(ProviderChunk('tool_start', json.dumps(start, ensure_ascii=False)))
            publish(ProviderChunk(kind, json.dumps(data, ensure_ascii=False)))

    def model_chunk(value):
        nonlocal any_content, step_content
        kind = value.get('type')
        if kind == 'text-delta':
            if any_content and not step_content:
                publish(ProviderChunk('content', '\n\n'))
            step_content = True
            any_content = True
            publish(ProviderChunk('content', value['text']))
        elif kind == 'reasoning-delta':
            publish(ProviderChunk('reasoning', value['text']))
        elif kind == 'finish':
            publish(ProviderChunk('turn_end', ''))
            step_content = False

    def scoped_check():
        check()
        if toolset:
            toolset.check()

    def adapt(schema):
        if search_sources:
            schema = search_schema(schema, version=search_tool_version)
        def validate(args):
            try:
                SearchService._validate_parameters(schema['parameters'], args)
                if any(key not in args for key in schema['parameters'].get('required', [])):
                    raise SearchError('模型工具参数缺少必填字段', 'invalid_parameters')
            except SearchError as error:
                raise HarnessToolError(str(error)) from error

        async def execute(args, call_id):
            outcome = None
            lookup = None
            if search_sources and schema['name'] in WEB_TOOLS:
                calls = session.pending.calls
                position = next(i for i,c in enumerate(calls,1) if c.id == call_id)
                lookup = SearchLookup(session.steps, f'{session.step_ref}:{position}', len(calls), readable_at_dispatch,
                    session.window, session.session, args.get('source_ref'), args.get('source_term'))
                args = public_parameters(args)
            call = ToolCall(call_id, schema['name'], json.dumps(args, ensure_ascii=False))
            async for event in toolset.invoke(call, lookup=lookup):
                if isinstance(event, ProviderChunk):
                    publish(event)
                else:
                    outcome = event
            if outcome is None:
                raise ProviderError('工具没有返回执行结果', kind='harness_protocol')
            if outcome.get('is_error'):
                if search_tool_version != '1':
                    raise HarnessToolError(outcome['content'])
            elif journal and toolset.knowledge and schema['name'] in {item['name'] for item in toolset.knowledge.tools}:
                reference = outcome.get('replay_reference')
                if reference is None:
                    raise HarnessJournalError('source_reference_required')
                journal.references.admit(outcome['content'], reference, sources=[
                    {'kind': toolset.knowledge.kind, 'id': toolset.knowledge.scope_id},
                    *({'kind': 'material', 'id': ref['material_id']} for ref in reference['references'])])
            return outcome['content']

        async def unscoped(args):
            raise ProviderError('工具缺少本轮调用标识', kind='harness_protocol')

        # Approval waits and knowledge registration retain their existing
        # serial ownership. Only separately declared pure reads opt into overlap.
        return HarnessTool(schema, validate, unscoped, execute_scoped=execute,
                           version=search_tool_version)

    def runtime_checkpoint():
        return {'version': 1, 'toolset': toolset.checkpoint(),
                'knowledge': toolset.knowledge.checkpoint() if toolset.knowledge else None}

    def restore_runtime(value):
        if (not isinstance(value, dict) or set(value) != {'version', 'toolset', 'knowledge'}
                or type(value['version']) is not int or value['version'] != 1):
            raise HarnessJournalError('runtime_checkpoint_invalid')
        toolset.restore_checkpoint(value['toolset'], trace=restore_trace())
        if toolset.knowledge:
            toolset.knowledge.restore_checkpoint(value['knowledge'])
        elif value['knowledge'] is not None:
            raise HarnessJournalError('runtime_checkpoint_invalid')

    durable_tools = journal is not None and toolset is not None
    def available():
        nonlocal readable_at_dispatch
        work = available_work_tools() if available_work_tools else [tool.schema for tool in tools]
        if not toolset or toolset.attempts >= toolset.budget:
            return work
        if search_sources:
            readable_at_dispatch = toolset.readable_urls()
        names = toolset.available_tools(require_readable_url=search_tool_version != '1')
        return [*work, *(session.tools[item['name']].schema for item in names)]

    def retry_read(name, params):
        toolset.allow_interrupted_read_retry(name, public_parameters(params) if search_sources and name in WEB_TOOLS else params)

    frozen_binding = {**(binding or {}), **({'tool_policy_time': toolset.policy_time} if durable_tools else {})}
    from .harness_window import WINDOW_BYTES
    session = HarnessModelSession(provider, toolset.messages if toolset else messages,
        [*tools, *(adapt(schema) for schema in toolset.tools)] if toolset else list(tools),
        check=scoped_check, max_model_steps=max_model_steps, journal=journal, binding=frozen_binding,
        window_bytes=WINDOW_BYTES if result_window and journal else None,
        pressure_only=pressure_only, context_tokens=context_tokens, resume_state=resume_state, scoped_receipts=scoped_receipts,
        whole_steps=whole_steps,
        search_sources=search_sources,
        available_tools=available if toolset or available_work_tools else None,
        runtime_checkpoint=runtime_checkpoint if durable_tools else None,
        restore_runtime=restore_runtime if durable_tools else None,
        retry_interrupted_read=retry_read if durable_tools else None,
        state_contract=('knowledge-sources/2' if toolset.knowledge else 'search-sources/1') if durable_tools else None)
    try:
        if journal:
            if prompt_reference:
                prompt_reference.admit(journal.references)
            if continue_authorized:
                if session.resume_journal(continue_authorized=True,read_completed=read_completed):
                    # The original core and provider have both finished. No
                    # writer lease or Node process is necessary to read this turn.
                    text = ''.join(block['text'] for block in session.blocks if block['type']=='text')
                    session.close()
                    if text:
                        yield ProviderChunk('content',text)
                    yield ProviderChunk('completion','complete')
                    return
            else:
                session.begin_journal(scope_kind=scope_kind, scope_id=scope_id, sources=sources)
    except BaseException:
        session.close()
        raise

    previous_change = toolset.on_change if durable_tools else None
    if durable_tools:
        def persist_runtime():
            if previous_change:
                previous_change()
            # Resume-time restoration owns no writer yet and cannot dispatch.
            # The first original-core request checkpoints it after ownership.
            if journal.epoch is not None:
                session.save_checkpoint(session.phase)
        toolset.on_change = persist_runtime

    async def drive():
        try:
            result = await run_harness(session, executable=executable, script=script, cancel=cancel,
                                       on_chunk=model_chunk, on_activity=activity)
            queue.put_nowait(('done', result))
        except BaseException as error:
            queue.put_nowait(('error', error))

    task = asyncio.create_task(drive())
    try:
        while True:
            kind, value = await queue.get()
            if kind == 'chunk':
                yield value
            elif kind == 'error':
                raise value
            else:
                if value['status'] == 'canceled':
                    raise asyncio.CancelledError()
                if value['status'] != 'succeeded':
                    errors = value.get('host_errors') or value.get('errors') or [{}]
                    code = errors[-1].get('code') or 'harness_failed'
                    message = ('本轮已达到工具或模型步骤预算。' if code == 'tool_limit' else
                               '执行记录未能保存，已停止后续操作。' if code.startswith('journal_') else
                               '模型执行未能完成，已收到的内容保留。')
                    raise ProviderError(message, kind=code)
                if session.resuming and not any_content:
                    yield ProviderChunk('content', value.get('text', ''))
                if toolset:
                    toolset.finish()
                artifact_called = (any(item.get('name', '').startswith('artifact_') for item in pending_starts.values())
                                   or session.resuming and 'artifact_read' in session.tools)
                if not artifact_called and (not toolset or not toolset.knowledge or not toolset.knowledge.used):
                    yield ProviderChunk('model_turn', json.dumps(session.session.export_turn(), ensure_ascii=False))
                yield ProviderChunk('completion', 'complete')
                break
    finally:
        if not task.done():
            cancel.set()
        try:
            await task
        finally:
            if durable_tools:
                toolset.on_change = previous_change
