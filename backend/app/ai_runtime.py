from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import OrderedDict
from contextlib import aclosing, nullcontext, suppress
from dataclasses import dataclass, field, replace
from typing import Any, AsyncIterator

import httpx

from .conversations import ConversationConflict, ConversationError, ConversationService
from .providers import ProviderChunk, ProviderConfig, ProviderError, build_provider
from .learning_domain import DomainError
from .search_runtime import external_stream, apply_native_event
from .generation_trace import GenerationRecorder, interrupt_trace
from .content_resources import ensure_capacity
from .outbound import OutboundApprovals, RunOutbound, ProviderLease
from .provider_network import ProviderDiagnostics
from .material_images import attach_material_images, check_image_sources
from .harness_journal import HarnessJournalError, rejected_output

logger = logging.getLogger("nautilus.ai")

# 已完成的运行在内存中保留一段时间，供刷新后的重放使用。
MAX_RETAINED_RUNS = 64
HEARTBEAT_SECONDS = 15.0
MAX_CONCURRENT_PROVIDER_RUNS = 4
SUBSCRIBER_QUEUE_SIZE = 256
GENERATION_CHECKPOINT_MS = 2000
_SUBSCRIBER_OVERFLOW = object()


def sse_event(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@dataclass
class RunState:
    """一次 AI 运行的内存态。生成在后台 task 上跑，SSE 只是订阅者。"""

    run_id: str
    conversation_id: str
    identity_id: str
    response_message_id: str
    chunks: list[str] = field(default_factory=list)
    reasoning_chunks: list[str] = field(default_factory=list)
    response_chars: int = 0
    subscribers: set[asyncio.Queue] = field(default_factory=set)
    status: str = "queued"
    error_kind: str | None = None
    error_message: str | None = None
    finished: bool = False
    cancel_requested: bool = False
    task: asyncio.Task | None = None
    search_trace: dict = field(default_factory=lambda: {"mode": "off", "status": "off", "items": []})

    generation_trace: dict | None = None
    generation_checkpoint_ms: int = 0
    reasoning_delta_follows: bool = False
    recorder: GenerationRecorder | None = None
    teaching_stream: Any = None
    coach_stream: Any = None
    harness_journal: Any = None
    wait_for_user: Any = nullcontext
    artifact_revision: Any = None
    artifact_publication: dict | None = None
    continuation_source_run_id: str | None = None
    continuation_output_run_id: str | None = None
    recover_context: Any = None
    model_attempt_content_start: int = 0
    model_attempt_reasoning_start: int = 0
    started_at: float = field(default_factory=time.monotonic)
    progress: dict = field(default_factory=lambda: {'phase': 'queued', 'timings': {}})

    def release_harness(self):
        self.recover_context = None
        self.wait_for_user = nullcontext
        self.harness_journal = None
        self.artifact_revision = None
        self.artifact_publication = None

    @property
    def text(self) -> str:
        return "".join(self.chunks)

    @property
    def reasoning_text(self) -> str:
        return "".join(self.reasoning_chunks)


class AiRunManager:
    """把 AI 生成和 SSE 连接解耦。

    浏览器断开或刷新只会移除一个订阅者，不会杀掉生成；重连时先重放
    已经产生的文本，再继续接收增量。重复提交由 message 上
    ``(conversation_id, client_message_id)`` 唯一索引挡住，不会产生第二次运行。
    """

    def __init__(
        self,
        conversations: ConversationService,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.conversations = conversations
        # 测试通过注入 httpx.MockTransport 完成，不调用真实 API。
        self.transport = transport
        self._runs: "OrderedDict[str, RunState]" = OrderedDict()
        self._provider_slots = asyncio.Semaphore(MAX_CONCURRENT_PROVIDER_RUNS)
        self._title_tasks: set[asyncio.Task] = set()
        self.suggestions = None
        self.harness = None
        self.outbound = getattr(conversations, "outbound", None) or OutboundApprovals()

    # ------------------------------------------------------------------
    async def start(
        self,
        identity_id: str,
        conversation_id: str,
        *,
        content: str,
        client_message_id: str,
        regenerate_message_id: str | None = None,
        parent_message_id: str | None = None,
        edit_message_id: str | None = None,
        search: dict | None = None,
        public_search_query: str | None = None,
        help_request: str | None = None,
        teaching_mode: str | None = None,
        teaching_action: str | None = None,
        interactive_attempt: dict | None = None,
        source_scope: dict | None = None,
        attachment_version_ids: list[str] | None = None,
        current_state_revision: int | None = None,
        model_override: dict | None = None,
        model_config_token: str | None = None,
    ) -> dict[str, Any]:
        request_started = time.monotonic()
        prepared = self.conversations.prepare_run(
            identity_id,
            conversation_id,
            content=content,
            client_message_id=client_message_id,
            search=search,
            help_request=help_request,
            teaching_mode=teaching_mode, teaching_action=teaching_action,
            interactive_attempt=interactive_attempt,
            **({"source_scope": source_scope} if source_scope is not None else {}),
            attachment_version_ids=attachment_version_ids,
            current_state_revision=current_state_revision,
            model_override=model_override, model_config_token=model_config_token,
            **({"regenerate_message_id": regenerate_message_id,
                "parent_message_id": parent_message_id,
                "edit_message_id": edit_message_id}
               if regenerate_message_id or parent_message_id or edit_message_id else {}),
        )
        run = prepared["run"]
        if not prepared["created"]:
            # 幂等命中：同一个 client_message_id 只对应一次 AI 运行。
            return {"run": run, "created": False}

        state = RunState(
            started_at=request_started,
            run_id=run["id"],
            conversation_id=conversation_id,
            identity_id=identity_id,
            response_message_id=run["response_message_id"],
            search_trace=json.loads(run.get("config_snapshot_json") or "{}").get("search_trace", {"mode": "off", "status": "off", "items": []}),
        )
        self._runs[state.run_id] = state
        self._evict()
        try:
            from .conversation_prompt import assemble
            messages = assemble(self.conversations, identity_id, prepared)
            coach = json.loads(run.get('config_snapshot_json') or '{}').get('coach')
            if coach:
                from .coach_conversation import CoachStream
                state.coach_stream = CoachStream(coach)
            teaching = json.loads(run.get('config_snapshot_json') or '{}').get('teaching')
            if teaching:
                from .teaching_runtime import TeachingStream
                state.teaching_stream = TeachingStream(teaching)
            state.task = asyncio.create_task(
                self._execute(state, messages, prepared["provider_config"], prepared.get("search_run"),
                              prepared.get('frozen_scope'), prepared=prepared)
            )
        except Exception as error:
            self._finish(
                state,
                "failed",
                kind="startup_error",
                message="无法启动 AI 运行",
            )
            raise ConversationError("无法启动 AI 运行") from error
        return {"run": run, "created": True}

    async def continue_interrupted(self, identity_id, conversation_id, message_id):
        if self.harness is None:
            raise ConversationConflict('这次回复目前无法续接，请重新提问。')

        def validate_source(source_run, snapshot, target_snapshot):
            executor = snapshot.get('executor') or {}
            if executor.get('persistence') != 'references':
                raise HarnessJournalError('not_resumable')
            if snapshot.get('coach'):
                self.conversations.coach_conversations.send_guard(
                    identity_id, conversation_id, snapshot['coach']['source_revision'])()
            _profile, config, _model = self.conversations.runtime_for_conversation(
                identity_id, conversation_id, snapshot.get('model_override'))
            provider = build_provider(config, transport=self.transport)
            source_state = RunState(run_id=source_run['id'], conversation_id=conversation_id,
                identity_id=identity_id, response_message_id=source_run['response_message_id'])
            self.harness._continuation_guard(provider, (self.conversations, source_state),
                                             lambda: None, ('persistence',))
            from .conversation_prompt import reload as reload_prompt
            restored = reload_prompt(self.conversations, identity_id, source_run['id'])
            from .source_runtime import scope_key
            if (scope_key(restored.get('frozen_scope')) != scope_key(snapshot.get('source_scope'))
                    or scope_key(target_snapshot.get('source_scope')) != scope_key(snapshot.get('source_scope'))):
                raise HarnessJournalError('source_scope_changed')
            if restored.get('frozen_scope') is not None:
                restored['frozen_scope']['knowledge_references'] = (
                    target_snapshot.get('source_scope') or {}).get('knowledge_references', [])
            search_request = snapshot.get('search_request') or {'mode': 'off'}
            search_run = None
            if self.conversations.search_service is not None:
                try:
                    search_run = self.conversations.search_service.prepare(identity_id, search_request, config)
                except Exception as error:
                    from .search_adapters import SearchError
                    if isinstance(error, SearchError):
                        raise HarnessJournalError('configuration_changed') from error
                    raise
            elif search_request.get('mode') != 'off':
                raise HarnessJournalError('configuration_changed')
            return {'messages': restored['messages'], 'provider_config': config,
                    'search_run': search_run, 'frozen_scope': restored.get('frozen_scope')}

        prepared = self.conversations.prepare_continuation(identity_id, conversation_id, message_id,
            validate_source=validate_source)
        run = prepared['run']
        if not prepared['created']:
            return {'run': run, 'created': False}
        state = RunState(
            started_at=time.monotonic(), run_id=run['id'], conversation_id=conversation_id,
            identity_id=identity_id, response_message_id=run['response_message_id'],
            search_trace=json.loads(run.get('config_snapshot_json') or '{}').get('search_trace',
                {'mode': 'off', 'status': 'off', 'items': []}),
            continuation_source_run_id=prepared['source_run_id'])
        self._runs[state.run_id] = state
        self._evict()
        try:
            snapshot = json.loads(run['config_snapshot_json'])
            if snapshot.get('coach'):
                from .coach_conversation import CoachStream
                state.coach_stream = CoachStream(snapshot['coach'])
            if snapshot.get('teaching'):
                from .teaching_runtime import TeachingStream
                state.teaching_stream = TeachingStream(snapshot['teaching'])
            state.task = asyncio.create_task(self._execute(state, prepared['messages'], prepared['provider_config'],
                prepared.get('search_run'), prepared.get('frozen_scope'),
                continuation_source_run_id=prepared['source_run_id']))
        except Exception as error:
            self._finish(state, 'failed', kind='startup_error', message='无法启动 AI 运行')
            raise ConversationError('无法启动 AI 运行') from error
        return {'run': run, 'created': True}

    def _evict(self) -> None:
        if len(self._runs) <= MAX_RETAINED_RUNS:
            return
        for run_id in [key for key, value in self._runs.items() if value.finished]:
            if len(self._runs) <= MAX_RETAINED_RUNS:
                break
            self._runs.pop(run_id, None)

    # ------------------------------------------------------------------
    async def _execute(
        self,
        state: RunState,
        messages: list[dict[str, str]],
        config: ProviderConfig,
        search_run=None,
        frozen_scope=None,
        continuation_source_run_id=None,
        prepared=None,
    ) -> None:
        stream: AsyncIterator[ProviderChunk] | None = None
        diagnostic = ProviderDiagnostics(getattr(self.conversations, 'diagnostics', None),
            state.identity_id, state.run_id, 'conversation', config.provider_kind,
            started_at=state.started_at, on_timing=lambda name, elapsed: self._publish_timing(state, name, elapsed))
        failure = None
        try:
            search_enabled = search_run is not None and search_run.selection["mode"] == "native"
            provider = build_provider(replace(config, web_search=search_enabled), transport=self.transport)
            provider.diagnostics = diagnostic
            async with ProviderLease(self._provider_slots) as lease:
                if not self.conversations.mark_run_running(state.run_id):
                    run = self.conversations.owned_run(state.identity_id, state.run_id)
                    state.status = run["status"]
                    state.finished = run["status"] in {"succeeded", "failed", "canceled"}
                    self._broadcast(state, None)
                    return
                state.status = "running"
                diagnostic.mark('generation_started')
                state.recorder = GenerationRecorder(lambda trace: self._publish_generation(state, trace))
                diagnostic.on_generation = state.recorder.record_usage
                async with asyncio.timeout(float(config.timeout_seconds)) as deadline:
                    snapshot = json.loads(self.conversations.owned_run(state.identity_id, state.run_id)['config_snapshot_json'])
                    if not snapshot.get('coach') and continuation_source_run_id is None:
                        from .generative_ui import add_prompt as add_generative_prompt
                        presentation = snapshot.get('presentation') or {'mode': 'model', 'revision': 0}
                        service = getattr(self.conversations, 'generative_ui', None)
                        decision = await service.decide(state.identity_id, presentation, messages) if service else None
                        if state.cancel_requested:
                            raise asyncio.CancelledError()
                        if decision is not None:
                            presentation = {**presentation, 'decision': decision}
                            with self.conversations.database.transaction() as connection:
                                connection.execute("UPDATE ai_run SET config_snapshot_json=json_patch(config_snapshot_json,?) WHERE id=? AND status='running'",
                                                   (json.dumps({'presentation': presentation}), state.run_id))
                        messages = add_generative_prompt(messages, presentation, decision, snapshot.get('interactive_attempt'))
                    def active():
                        if state.finished or state.cancel_requested:
                            return False
                        row = self.conversations.database.fetchone(
                            "SELECT r.status,c.deleted_at FROM ai_run r JOIN conversation c ON c.id=r.conversation_id WHERE r.id=?",
                            (state.run_id,))
                        return bool(row and row['status'] == 'running' and row['deleted_at'] is None)
                    outbound = RunOutbound(self.outbound, owner=state.identity_id, kind='conversation',
                        scope_id=state.conversation_id, run_id=state.run_id, active=active,
                        timeout=deadline, lease=lease)
                    state.wait_for_user = outbound.waiting
                    knowledge = None
                    if frozen_scope and frozen_scope.get('knowledge_base'):
                        from .knowledge import KnowledgeRun
                        knowledge = KnowledgeRun(self.conversations.materials, {'id': state.identity_id},
                            'conversation', state.conversation_id, frozen_scope, active=active,
                            register=lambda version, reference: self.conversations.register_knowledge_reference(
                                state.run_id, version, reference))
                    coach_guard = (self.conversations.coach_conversations.send_guard(
                        state.identity_id, state.conversation_id, snapshot['coach']['source_revision'])
                        if state.coach_stream else None)
                    def check_request():
                        if not active():
                            raise asyncio.CancelledError()
                        if coach_guard:
                            coach_guard()
                        check_image_sources(self.conversations.materials, {'id': state.identity_id},
                            'conversation', state.conversation_id, frozen_scope)
                        if knowledge:
                            knowledge.check()
                    state.recover_context = None
                    if (prepared and getattr(self.conversations, 'context_compaction', None)
                            and not snapshot.get('coach')):
                        from .conversation_prompt import RunCompaction, assemble, reload as reload_prompt
                        compaction = RunCompaction(self.conversations, state, prepared)
                        if compaction.assess(messages, snapshot) and await compaction.attempt('automatic', check_request):
                            messages = add_generative_prompt(assemble(self.conversations, state.identity_id, prepared),
                                presentation, decision, snapshot.get('interactive_attempt'))

                        async def recover_context():
                            if await compaction.attempt('overflow', check_request):
                                return reload_prompt(self.conversations, state.identity_id, state.run_id)['messages']
                            return None
                        state.recover_context = recover_context
                    if not state.coach_stream and (frozen_scope or {}).get('mode') != 'only':
                        from .model_extras import attach_hosted_tools
                        if state.teaching_stream and state.teaching_stream.output == 'json':
                            provider.structured_images = []
                        attach_hosted_tools(provider, self.conversations, state.identity_id, state.conversation_id, check_request, messages,
                            binding=((snapshot.get('provider') or {}).get('id'), (snapshot.get('model') or {}).get('id')))
                        provider.hosted_image_event = state.recorder.observe
                    diagnostic.check = check_request
                    if continuation_source_run_id is None:
                        pages = None
                        if fallback := snapshot.get('auto_ocr_fallback'):
                            pages = await self.conversations.material_ocr.transcribe_run(
                                {'id': state.identity_id}, 'conversation', state.conversation_id, frozen_scope,
                                fallback, state.recorder, check_request, state.run_id)
                            with self.conversations.database.transaction() as connection:
                                updated = connection.execute("""UPDATE ai_run
                                    SET config_snapshot_json=json_set(config_snapshot_json,'$.auto_ocr_pages',json(?))
                                    WHERE id=? AND status='running'""", (json.dumps(pages, ensure_ascii=False), state.run_id))
                                if not updated.rowcount:
                                    raise asyncio.CancelledError()
                        messages = await asyncio.to_thread(attach_material_images, self.conversations.materials,
                            {'id': state.identity_id}, 'conversation', state.conversation_id, frozen_scope, messages, check_request,
                            transcripts=pages)
                    check_request()
                    if self.harness is not None:
                        from .search_runtime import SearchToolset
                        toolset = SearchToolset(self.conversations.search_service, search_run, messages,
                            lambda trace: self._publish_search(state, trace), outbound=outbound, knowledge=knowledge,
                            policy_time=(snapshot.get('executor') or {}).get('policy_time') if continuation_source_run_id else None,
                            policy_public_query=(snapshot.get('executor') or {}).get('policy_query') if continuation_source_run_id else None,
                            strict_only=bool(frozen_scope and frozen_scope['mode'] == 'only' and knowledge)) if (
                                knowledge or search_run is not None and search_run.selection['mode'] == 'external') else None
                        if continuation_source_run_id:
                            source_run = self.conversations.owned_run(state.identity_id, continuation_source_run_id)
                            source_state = RunState(run_id=continuation_source_run_id,
                                conversation_id=state.conversation_id, identity_id=state.identity_id,
                                response_message_id=source_run['response_message_id'],
                                continuation_output_run_id=state.run_id, wait_for_user=outbound.waiting)
                            continuation_check, _ = self.harness._continuation_guard(provider,
                                (self.conversations, source_state), check_request, ('persistence',))
                            continuation_check()
                            stream = self.harness.stream(provider, messages, check=continuation_check,
                                toolset=toolset, conversation=(self.conversations, source_state),
                                continue_authorized=True, read_completed=True)
                            state.harness_journal = source_state.harness_journal
                            state.artifact_revision = source_state.artifact_revision
                        else:
                            with self.conversations.database.transaction() as connection:
                                connection.execute("UPDATE ai_run SET config_snapshot_json=json_patch(config_snapshot_json,?) WHERE id=? AND status='running'",
                                    (json.dumps({'executor': {'kind': 'deepseek_core', 'adapter_version': self.harness.adapter_version,
                                                            'persistence': 'memory',
                                                            **({'coach_contract': 1} if snapshot.get('coach') else {})}}), state.run_id))
                            stream = self.harness.stream(provider, messages, check=check_request, toolset=toolset,
                                                         conversation=(self.conversations, state))
                    else:
                        async def direct_stream(prompt):
                            yield ProviderChunk('model_start', '')
                            async for chunk in provider.stream_chat(prompt):
                                yield chunk

                        def dispatch(prompt):
                            if knowledge or (search_run and search_run.selection['mode'] == 'external'):
                                return external_stream(self.conversations.search_service, search_run, prompt, provider,
                                    lambda trace: self._publish_search(state, trace), outbound=outbound, knowledge=knowledge,
                                    strict_only=bool(frozen_scope and frozen_scope['mode'] == 'only' and knowledge))
                            return direct_stream(prompt)
                        stream = self._stream_with_context_recovery(state, messages, dispatch)
                    chunks = state.coach_stream.filter(stream) if state.coach_stream else state.teaching_stream.filter(stream) if state.teaching_stream else stream
                    async def visible_chunks(source):
                        async for item in source:
                            yield item
                        for image in getattr(provider, 'structured_images', []):
                            yield ProviderChunk('content', image)
                    async for chunk in visible_chunks(chunks):
                        if state.cancel_requested:
                            break
                        if chunk.kind == 'completion':
                            continue
                        if chunk.kind in {"search_status", "search_sources"}:
                            apply_native_event(state.search_trace, chunk)
                            self._publish_search(state, state.search_trace)
                            state.recorder.native_event(state.search_trace, chunk.kind)
                            continue
                        if chunk.kind == "model_turn":
                            self.conversations.save_model_turn(state.run_id, json.loads(chunk.text))
                            continue
                        if chunk.kind == "model_reset":
                            del state.chunks[state.model_attempt_content_start:]
                            keep_reasoning = chunk.text == 'unsubmitted_output'
                            if not keep_reasoning:
                                del state.reasoning_chunks[state.model_attempt_reasoning_start:]
                            state.response_chars = len(''.join(state.chunks)) + len(''.join(state.reasoning_chunks))
                            state.recorder.reset_model(keep_reasoning=keep_reasoning)
                            continue
                        if chunk.kind == "model_start":
                            state.model_attempt_content_start = len(state.chunks)
                            state.model_attempt_reasoning_start = len(state.reasoning_chunks)
                            state.recorder.observe(chunk)
                            continue
                        if chunk.kind in {"artifact_code", "tool_start", "tool_progress", "tool_end", "turn_end"}:
                            state.recorder.observe(chunk)
                            continue
                        ensure_capacity((state.response_chars + len(chunk.text)) * 4)
                        accepted = chunk.text
                        if accepted:
                            diagnostic.mark('first_reasoning' if chunk.kind == 'reasoning' else 'first_content')
                            if chunk.kind == "reasoning":
                                state.reasoning_chunks.append(accepted)
                            else:
                                state.chunks.append(accepted)
                            state.response_chars += len(accepted)
                            # Synchronous process frames include this chunk. A deferred flush has no following delta.
                            state.reasoning_delta_follows = chunk.kind == "reasoning"
                            try:
                                state.recorder.observe(ProviderChunk(chunk.kind, accepted))
                            finally:
                                state.reasoning_delta_follows = False
                            self._broadcast(
                                state,
                                sse_event(
                                    "delta",
                                    {"kind": chunk.kind, "text": accepted},
                                ),
                            )
            if state.artifact_revision and not state.cancel_requested:
                publication = await state.artifact_revision.publication(state.text,
                    final_text=''.join(state.chunks[state.model_attempt_content_start:]))
                if publication:
                    state.artifact_publication, suffix = publication
                    if suffix:
                        ensure_capacity((state.response_chars + len(suffix)) * 4)
                        state.chunks.append(suffix)
                        state.response_chars += len(suffix)
                        state.recorder.observe(ProviderChunk('content', suffix))
            if not state.cancel_requested and not state.text.strip():
                raise ProviderError('提供方没有返回回答正文', kind='empty_response')
            self._finish(state, "canceled" if state.cancel_requested else "succeeded")
            if state.status == "succeeded":
                if balances := getattr(self.conversations, 'balances', None):
                    balances.after_reply(state.identity_id, snapshot['provider']['id'])
                self._schedule_automatic_title(state, config)
                if self.suggestions:
                    self.suggestions.schedule(state.identity_id, 'conversation', state.conversation_id, state.response_message_id)
        except asyncio.CancelledError as error:
            failure = error
            self._finish(state, "canceled")
            raise
        except TimeoutError as error:
            failure = error
            self._finish(state, "failed", kind="timeout", message=f"本轮已达到总等待时间（{config.timeout_seconds}秒），已收到的内容保留。")
        except ProviderError as error:
            failure = error
            self._finish(state, "failed", kind=error.kind, message=str(error))
        except ConversationError as error:
            failure = error
            self._finish(state, 'failed', kind='context_compaction', message=str(error))
        except HarnessJournalError as error:
            failure = error
            self._finish(state, 'failed', kind='journal_' + error.code,
                         message='本轮执行记录或上下文无法保存，已停止后续操作。')
        except DomainError as error:
            failure = error
            self._finish(state, 'failed', kind=error.code,
                         message='本轮知识库选择已失效，请读取最新状态并重新选择后重试。')
        except Exception as error:  # noqa: BLE001 - 兜底，错误详情不外泄
            failure = error
            logger.exception("AI 运行失败：%s", state.run_id)
            self._finish(state, "failed", kind="internal_error", message="AI 运行内部错误")
        finally:
            if stream is not None:
                with suppress(Exception, asyncio.CancelledError):
                    await stream.aclose()
            if state.status in {'succeeded', 'failed', 'canceled'}:
                diagnostic.finish(state.status, failure, state.error_kind)

    @staticmethod
    async def _stream_with_context_recovery(state, messages, dispatch):
        can_retry = True
        try:
            async with aclosing(dispatch(messages)) as source:
                async for chunk in source:
                    if chunk.kind != 'model_start':
                        can_retry = False
                    yield chunk
        except ProviderError as error:
            if error.kind != 'context_limit' or not can_retry or not state.recover_context:
                raise
            # Hosted tools can publish receipts directly, outside this iterator.
            if any(part['type'] == 'tool' for part in state.recorder.trace['parts']):
                raise
            smaller = await state.recover_context()
            if smaller is None:
                raise
            async with aclosing(dispatch(smaller)) as retry:
                async for chunk in retry:
                    yield chunk

    def _publish_timing(self, state, name, elapsed):
        if state.finished:
            return
        state.progress['timings'][name] = elapsed
        phase = {'generation_started':'preparing','provider_requested':'waiting',
                 'first_reasoning':'reasoning','first_content':'content'}.get(name)
        if phase and not (phase == 'reasoning' and 'first_content' in state.progress['timings']):
            state.progress['phase'] = phase
        self._broadcast(state, sse_event('progress', {
            'run_id': state.run_id, 'message_id': state.response_message_id,
            'progress': state.progress,
        }))

    def _publish_generation(self, state, trace):
        if state.finished or (state.cancel_requested and trace['status'] == 'running'):
            raise asyncio.CancelledError()
        save = getattr(self.conversations, 'save_generation_trace', None)
        last = trace['parts'][-1] if trace['parts'] else {}
        previous = state.generation_trace or {}
        earlier = previous.get('parts') or []
        # Only the text of the same active part may wait for the next checkpoint.
        # A new/closed part, a tool result (even on an earlier row), usage, or
        # the final snapshot must reach the database immediately.
        same_part = (trace['status'] == 'running' and last.get('status') == 'running' and earlier
                     and earlier[-1]['id'] == last['id'] and earlier[-1]['status'] == 'running'
                     and earlier[:-1] == trace['parts'][:-1] and previous.get('usage') == trace.get('usage'))
        recent = trace['elapsed_ms'] - state.generation_checkpoint_ms < GENERATION_CHECKPOINT_MS
        defer = same_part and (last['type'] == 'code' or (last['type'] in {'reasoning', 'text'} and recent))
        if save and not defer:
            if not save(state.run_id, trace):
                raise asyncio.CancelledError()
            state.generation_checkpoint_ms = trace['elapsed_ms']
        state.generation_trace = trace
        self._broadcast(state, sse_event('process', {'run_id': state.run_id, 'message_id': state.response_message_id,
            'trace': trace, 'reasoning_delta_follows': state.reasoning_delta_follows}))

    def _publish_search(self, state, trace):
        if state.cancel_requested or state.finished:
            raise asyncio.CancelledError()
        state.search_trace = trace
        if not self.conversations.save_search_trace(state.run_id, trace):
            raise asyncio.CancelledError()
        self._broadcast(state, sse_event("search", {"run_id": state.run_id, "message_id": state.response_message_id, "trace": trace}))

    def _track_title_task(self, task: asyncio.Task) -> None:
        self._title_tasks.add(task)
        task.add_done_callback(self._title_tasks.discard)

    def _schedule_automatic_title(self, state: RunState, config: ProviderConfig) -> None:
        try:
            prepared = self.conversations.prepare_automatic_title_run(
                state.identity_id,
                state.conversation_id,
                state.run_id,
            )
        except Exception:  # noqa: BLE001 - 标题失败不得影响主回复
            logger.exception("无法创建自动标题运行：%s", state.conversation_id)
            return
        if not prepared:
            return
        task = asyncio.create_task(
            self._execute_title_run(
                prepared["run"]["id"],
                prepared["inputs"],
                prepared["provider_config"],
            )
        )
        self._track_title_task(task)

    async def start_title_regeneration(
        self,
        identity_id: str,
        conversation_id: str,
    ) -> dict[str, Any]:
        prepared = self.conversations.prepare_manual_title_run(identity_id, conversation_id)
        task = asyncio.create_task(
            self._execute_title_run(
                prepared["run"]["id"],
                prepared["inputs"],
                prepared["provider_config"],
            )
        )
        self._track_title_task(task)
        return prepared["run"]

    async def _execute_title_run(
        self,
        title_run_id: str,
        inputs: list[dict[str, str]],
        config: ProviderConfig,
    ) -> None:
        diagnostic = None
        failure = None
        try:
            if not self.conversations.mark_title_run_running(title_run_id):
                return
            row = self.conversations.database.fetchone('SELECT identity_id FROM conversation_title_run WHERE id=?', (title_run_id,))
            diagnostic = ProviderDiagnostics(getattr(self.conversations, 'diagnostics', None),
                row['identity_id'], title_run_id, 'conversation', config.provider_kind, phase='title')
            def check_title():
                active = self.conversations.database.fetchone('''SELECT 1 FROM conversation_title_run r
                    JOIN conversation c ON c.id=r.conversation_id
                    WHERE r.id=? AND r.status='running' AND c.deleted_at IS NULL''', (title_run_id,))
                if not active:
                    raise asyncio.CancelledError()
            diagnostic.check = check_title
            title_config = replace(config, timeout_seconds=max(5, min(int(config.timeout_seconds), 30)), web_search=False)
            provider = build_provider(title_config, transport=self.transport)
            provider.diagnostics = diagnostic
            prompt = self.conversations.build_title_prompt(inputs, self.conversations.custom_prompt(row['identity_id'], 'title'))
            async with self._provider_slots:
                async with asyncio.timeout(float(title_config.timeout_seconds)):
                    title = await provider.generate_text(
                        prompt,
                        max_tokens=None,
                    )
            self.conversations.finalize_title_run(
                title_run_id,
                "succeeded",
                generated_title=title,
            )
        except asyncio.CancelledError as error:
            failure = error
            self.conversations.finalize_title_run(
                title_run_id,
                "failed",
                error_kind="interrupted",
                error_message="服务正在关闭，标题生成被中断",
            )
            raise
        except TimeoutError as error:
            failure = error
            self.conversations.finalize_title_run(
                title_run_id,
                "failed",
                error_kind="timeout",
                error_message="标题生成超时",
            )
        except ProviderError as error:
            failure = error
            self.conversations.finalize_title_run(
                title_run_id,
                "failed",
                error_kind=error.kind,
                error_message=str(error),
            )
        except ConversationError as error:
            failure = error
            self.conversations.finalize_title_run(
                title_run_id,
                "failed",
                error_kind="invalid_title",
                error_message=str(error),
            )
        except Exception as error:  # noqa: BLE001 - 独立后台任务不得影响正常对话
            failure = error
            logger.exception("标题运行失败：%s", title_run_id)
            self.conversations.finalize_title_run(
                title_run_id,
                "failed",
                error_kind="internal_error",
                error_message="标题生成内部错误",
            )
        finally:
            if diagnostic:
                row = self.conversations.database.fetchone('SELECT status,error_kind FROM conversation_title_run WHERE id=?', (title_run_id,))
                result = ('canceled' if isinstance(failure, asyncio.CancelledError) or not row or row['status'] == 'superseded' else row['status'])
                if result in {'succeeded', 'failed', 'canceled'}:
                    diagnostic.finish(result, failure, row['error_kind'] if row else None)

    def _finish(
        self,
        state: RunState,
        status: str,
        *,
        kind: str | None = None,
        message: str | None = None,
    ) -> None:
        if state.finished:
            return
        try:
            if state.recorder:
                state.recorder.finish(status, message if status == 'failed' else None)
            if state.search_trace.get("status") in {"queued", "running"} and status in {"failed", "canceled"}:
                state.search_trace.update(status="failed", message="搜索已取消" if status == "canceled" else (message or "本轮搜索未完成"))
                self.conversations.save_search_trace(state.run_id, state.search_trace)
            persisted_status = self.conversations.finalize_run(
                state.run_id,
                status,
                content=state.text,
                reasoning_content=state.reasoning_text,
                error_kind=kind,
                error_message=message,
                artifact_revision=state.artifact_publication if status == 'succeeded' and state.artifact_publication
                    and 'parent_answer_id' in state.artifact_publication else None,
                **({'artifact_creation':state.artifact_publication} if status == 'succeeded' and state.artifact_publication
                    and 'parent_answer_id' not in state.artifact_publication else {}),
                **({'coach_proposal':state.coach_stream.proposal()} if state.coach_stream and status=='succeeded' else {}),
                **(state.teaching_stream.outcome()
                   if state.teaching_stream and status == 'succeeded' else {}),
            )
        except Exception as error:  # noqa: BLE001 - 收敛失败不能再抛进后台 task
            status = "failed"
            if state.artifact_publication and isinstance(error, (ProviderError, HarnessJournalError)):
                kind = error.kind if isinstance(error, ProviderError) else 'artifact_source_unavailable'
                message = str(error) if isinstance(error, ProviderError) else '原作品已变化，本次修改未发布。'
            else:
                logger.exception("无法收敛 AI 运行记录：%s", state.run_id)
                kind = "persistence_error"
                message = "AI 回复保存失败，请重新加载后重试"
            try:
                persisted_status = self.conversations.finalize_run(
                    state.run_id,
                    status,
                    content=state.text,
                    reasoning_content=state.reasoning_text,
                    error_kind=kind,
                    error_message=message,
                )
            except Exception:  # noqa: BLE001 - 数据库持续失败时只能在内存中报错
                logger.exception("无法记录 AI 持久化失败：%s", state.run_id)
                persisted_status = None
        state.status = persisted_status or status
        if state.status == 'succeeded' and state.harness_journal is not None:
            try:
                state.harness_journal.retire_content()
            except Exception:
                logger.warning('Harness replay cleanup deferred for run %s', state.run_id)
        if (persisted_status == 'failed' and state.harness_journal is not None
                and rejected_output(kind, coach=state.coach_stream is not None)):
            try:
                state.harness_journal.reject_publication()
            except Exception:
                logger.warning('Publication rejection reconciliation deferred for run %s', state.run_id)
        state.release_harness()
        if state.status == "failed":
            state.error_kind = kind
            state.error_message = message
        else:
            state.error_kind = None
            state.error_message = None
        state.finished = True
        self._broadcast(state, None)

    @staticmethod
    def _broadcast(state: RunState, payload: str | None) -> None:
        for queue in list(state.subscribers):
            try:
                queue.put_nowait(payload)
            except asyncio.QueueFull:
                with suppress(asyncio.QueueEmpty):
                    while True:
                        queue.get_nowait()
                queue.put_nowait(_SUBSCRIBER_OVERFLOW)

    # ------------------------------------------------------------------
    async def cancel(self, identity_id: str, run_id: str) -> dict[str, Any]:
        run = self.conversations.owned_run(identity_id, run_id)
        state = self._runs.get(run_id)
        if state is not None and not state.finished:
            state.cancel_requested = True
            task = state.task
            if task is not None and not task.done():
                task.cancel()
                await asyncio.wait({task}, timeout=2.0)
            if not state.finished:
                self._finish(state, "canceled")
        elif run["status"] in {"queued", "running"}:
            # 进程重启后遗留的运行记录：直接收敛，不让它永远挂着。
            snapshot = json.loads(run.get("config_snapshot_json") or "{}")
            process = interrupt_trace(snapshot.get("generation_trace"), "canceled")
            content = reasoning = ""
            if process:
                self.conversations.save_generation_trace(run_id, process)
                content = "".join(part.get("text", "") for part in process["parts"] if part["type"] == "text")
                reasoning = "\n\n".join(part.get("text", "") for part in process["parts"] if part["type"] == "reasoning")
            search = snapshot.get("search_trace")
            if search and search.get("status") in {"queued", "running"}:
                search.update(status="failed", message="搜索已取消")
                self.conversations.save_search_trace(run_id, search)
            self.conversations.finalize_run(run_id, "canceled", content=content, reasoning_content=reasoning)
        return self.conversations.owned_run(identity_id, run_id)

    # ------------------------------------------------------------------
    def forget_material_runs(self, run_ids):
        for run_id in run_ids:
            state = self._runs.get(run_id)
            if state is None:
                continue
            state.cancel_requested = True
            state.finished = True
            state.status = 'canceled'
            state.chunks.clear()
            state.reasoning_chunks.clear()
            state.response_chars = 0
            state.search_trace = {'mode': 'off', 'status': 'off', 'items': []}
            state.generation_trace = None
            state.recorder = None
            state.teaching_stream = None
            state.coach_stream = None
            state.release_harness()
            state.error_kind = state.error_message = None
            if state.task and not state.task.done():
                state.task.cancel()
            for queue in state.subscribers:
                while not queue.empty():
                    queue.get_nowait()
                queue.put_nowait(sse_event('start', {
                    'run_id': run_id, 'conversation_id': state.conversation_id,
                    'message_id': state.response_message_id, 'status': 'canceled',
                    'content': '', 'reasoning_content': '', 'search_trace': state.search_trace,
                    'generation_trace': None,
                }))
            self._broadcast(state, None)

    async def stream(self, identity_id: str, run_id: str) -> AsyncIterator[str]:
        run = self.conversations.owned_run(identity_id, run_id)
        state = self._runs.get(run_id)
        if state is None or state.identity_id != identity_id:
            async for frame in self._replay_from_database(run):
                yield frame
            return

        queue: asyncio.Queue = asyncio.Queue(maxsize=SUBSCRIBER_QUEUE_SIZE)
        # add 与快照之间没有 await，因此不会漏掉正在广播的增量。
        state.subscribers.add(queue)
        finished = state.finished
        try:
            yield self._snapshot_frame(state)
            if not finished:
                while True:
                    try:
                        payload = await asyncio.wait_for(queue.get(), timeout=HEARTBEAT_SECONDS)
                    except asyncio.TimeoutError:
                        yield ": keep-alive\n\n"
                        continue
                    if payload is None:
                        break
                    if payload is _SUBSCRIBER_OVERFLOW:
                        # Replace pending deltas with one authoritative snapshot.
                        # No await between clearing and capture: no gap or duplicates.
                        while not queue.empty():
                            queue.get_nowait()
                        diagnostics = getattr(self.conversations, 'diagnostics', None)
                        if diagnostics:
                            diagnostics.record(state.identity_id, module='ai', event='stream.resynced',
                                run_id=state.run_id, code='subscriber_lag', result='resynced')
                        finished = state.finished
                        yield self._snapshot_frame(state)
                        if finished:
                            break
                        continue
                    yield payload
            yield self._final_frame(state)
        finally:
            # 浏览器断开只是退订，不影响后台生成继续跑完。
            state.subscribers.discard(queue)

    def _snapshot_frame(self, state):
        return sse_event('start', {
            'run_id': state.run_id, 'conversation_id': state.conversation_id,
            'message_id': state.response_message_id, 'status': state.status,
            'content': state.text, 'reasoning_content': state.reasoning_text,
            'search_trace': state.search_trace, 'generation_trace': state.generation_trace,
            'progress': state.progress,
            **self._coach_payload(state.run_id),
        })

    def _coach_payload(self, run_id):
        if not self.conversations.coach_conversations:
            return {}
        row=self.conversations.database.fetchone('SELECT identity_id,conversation_id,config_snapshot_json FROM ai_run WHERE id=?',(run_id,))
        if not row: return {}
        frozen=json.loads(row['config_snapshot_json'] or '{}').get('coach')
        if not frozen: return {}
        return {'coach':self.conversations.coach_conversations.public(row['identity_id'],row['conversation_id'],frozen)}

    def _final_frame(self, state: RunState) -> str:
        if state.status == "failed":
            return sse_event(
                "error",
                {
                    "run_id": state.run_id,
                    "message_id": state.response_message_id,
                    "status": "failed",
                    "kind": state.error_kind,
                    "message": state.error_message or "AI 运行失败",
                    "content": state.text,
                    "reasoning_content": state.reasoning_text,
                    "search_trace": state.search_trace,
                    "generation_trace": state.generation_trace,
                },
            )
        return sse_event(
            "done",
            {
                "run_id": state.run_id,
                "message_id": state.response_message_id,
                "status": state.status,
                "content": state.text,
                "reasoning_content": state.reasoning_text,
                "search_trace": state.search_trace,
                "generation_trace": state.generation_trace,
                **self._coach_payload(state.run_id),
            },
        )

    async def _replay_from_database(self, run: dict[str, Any]) -> AsyncIterator[str]:
        content = ""
        reasoning_content = ""
        if run["response_message_id"]:
            row = self.conversations.database.fetchone(
                "SELECT content, reasoning_content FROM message WHERE id = ?",
                (run["response_message_id"],),
            )
            if row:
                content = row["content"]
                reasoning_content = row["reasoning_content"]
        status = run["status"]
        snapshot = json.loads(run.get("config_snapshot_json") or "{}")
        search_trace = snapshot.get("search_trace")
        generation_trace = snapshot.get("generation_trace")
        if status in {"queued", "running"} and generation_trace:
            generation_trace = interrupt_trace(generation_trace)
            self.conversations.save_generation_trace(run["id"], generation_trace)
            content = "".join(part.get("text", "") for part in generation_trace["parts"] if part["type"] == "text")
            reasoning_content = "\n\n".join(part.get("text", "") for part in generation_trace["parts"] if part["type"] == "reasoning")
        if status in {"queued", "running"} and search_trace and search_trace.get("status") in {"queued", "running"}:
            search_trace.update(status="failed", message="服务已重启，本轮搜索被中断")
            self.conversations.save_search_trace(run["id"], search_trace)
        yield sse_event(
            "start",
            {
                "run_id": run["id"],
                "conversation_id": run["conversation_id"],
                "message_id": run["response_message_id"],
                "status": status,
                "content": content,
                "reasoning_content": reasoning_content,
                "search_trace": search_trace,
                "generation_trace": generation_trace,
                **self._coach_payload(run['id']),
            },
        )
        if status in {"queued", "running"}:
            # 内存里没有这次运行，说明服务重启过；收敛为失败而不是一直挂着。
            self.conversations.finalize_run(
                run["id"],
                "failed",
                content=content,
                reasoning_content=reasoning_content,
                error_kind="interrupted",
                error_message="服务已重启，本次生成被中断",
            )
            yield sse_event(
                "error",
                {
                    "run_id": run["id"],
                    "message_id": run["response_message_id"],
                    "status": "failed",
                    "kind": "interrupted",
                    "message": "服务已重启，本次生成被中断",
                    "content": content,
                    "reasoning_content": reasoning_content,
                    "search_trace": search_trace,
                    "generation_trace": generation_trace,
                },
            )
            return
        if status == "failed":
            yield sse_event(
                "error",
                {
                    "run_id": run["id"],
                    "message_id": run["response_message_id"],
                    "status": "failed",
                    "kind": run["error_kind"],
                    "message": run["error_message"] or "AI 运行失败",
                    "content": content,
                    "reasoning_content": reasoning_content,
                    "search_trace": search_trace,
                    "generation_trace": generation_trace,
                },
            )
            return
        yield sse_event(
            "done",
            {
                "run_id": run["id"],
                "message_id": run["response_message_id"],
                "status": status,
                "content": content,
                "reasoning_content": reasoning_content,
                "search_trace": search_trace,
                "generation_trace": generation_trace,
                **self._coach_payload(run['id']),
            },
        )

    # ------------------------------------------------------------------
    async def shutdown(self) -> None:
        tasks = [state.task for state in self._runs.values() if state.task and not state.task.done()]
        tasks.extend(task for task in self._title_tasks if not task.done())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.wait(set(tasks), timeout=2.0)
