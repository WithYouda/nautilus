"""Project the original loop into the application's existing ProviderChunk stream.

The application continues to own run state, SSE subscribers, outbound approvals,
and durable answer versions. This adapter supplies execution events, not a second
conversation manager.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from html.parser import HTMLParser
import json
from pathlib import Path
import re

from typing import Protocol
from .function_tools import ToolCall
from .harness_model import HarnessModelSession, HarnessTool, HarnessToolError, active_tool_call
from .harness_search import WEB_TOOLS, SearchLookup, public_parameters, search_schema
from .harness_process import run_harness
from .harness_journal import HarnessJournalError
from .providers import ProviderChunk, ProviderError
from .search_adapters import SearchError
from .search_service import SearchService
from .run_failures import failure_reason


_ARTIFACT_TOOLS = frozenset({"artifact_create", "artifact_repair", "artifact_verify", "artifact_inspect"})
_CHECK_LABELS = {
    "visible": "可见性", "text": "文字", "click": "点击", "fill": "输入",
    "absent": "元素不存在", "value": "输入值", "state": "界面状态", "reload": "刷新",
    "horizontal_span": "横向布局",
}
_ARTIFACT_CHECK_TOOLS = frozenset({"artifact_create", "artifact_repair", "artifact_inspect", "artifact_verify"})


class _ArtifactHeading(HTMLParser):
    """Read a display heading only; source code never becomes a process label."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.heading = None
        self.skipped = []
        self.text = []

    def handle_starttag(self, tag, attrs):
        if tag in {'script', 'style', 'template'}:
            self.skipped.append(tag)
        elif not self.skipped and self.heading is None and not self.text and tag in {'h1', 'h2', 'title'}:
            self.heading = tag

    def handle_endtag(self, tag):
        if self.skipped and self.skipped[-1] == tag:
            self.skipped.pop()
        elif not self.skipped and tag == self.heading:
            self.heading = None

    def handle_data(self, data):
        if self.heading and not self.skipped:
            self.text.append(data)


def _artifact_call_label(name, args):
    if name not in {'artifact_create', 'artifact_repair'}:
        return None
    if args == {}:
        return '读取交互内容运行说明'
    if name != 'artifact_create':
        return None
    spec = args.get('spec') if isinstance(args, dict) else None
    if spec is None and isinstance(args, dict) and isinstance(args.get('code'), str):
        try:
            spec = json.loads(args['code'])
        except ValueError:
            pass
    title = ''
    if isinstance(spec, dict):
        if isinstance(spec.get('title'), str):
            title = spec['title']
        elif isinstance(spec.get('html'), str):
            parser = _ArtifactHeading()
            parser.feed(spec['html'])
            title = ''.join(parser.text)
    title = ' '.join(title.split())
    return f'制作{title}' if title and len(title) <= 40 else '制作交互内容'


def _artifact_call_summary(name, args):
    """Describe the requested operation without copying generated source/code."""
    actions = {
        "artifact_create": "创作新作品",
        "artifact_repair": "修正作品候选",
        "artifact_verify": "检查作品候选",
        "artifact_inspect": "复现原作品问题",
        "artifact_propose": "提交修改候选",
        "artifact_edit": "局部修改作品",
        "artifact_commit": "选定作品版本",
        "artifact_read": "读取原作品",
    }
    if name not in actions:
        return None
    if name == "artifact_commit":
        return "提交已通过检查的作品版本。"
    if name == "artifact_read":
        return "读取当前作品与版本。"
    if not args and name in {"artifact_create", "artifact_repair"}:
        return "读取作品操作说明；没有提交候选。"
    if not isinstance(args, dict):
        return actions[name]
    if name == "artifact_create":
        subject = "提交完整作品定义" if "spec" in args else "提交作品代码"
    elif name == "artifact_repair":
        edits = args.get("edits")
        subject = "修正本轮候选" + (f"；局部替换 {len(edits)} 处" if isinstance(edits, list) else "")
    elif name == "artifact_edit":
        edits = args.get("edits")
        return f"局部替换 {len(edits)} 处" if isinstance(edits, list) else actions[name]
    else:
        subject = actions[name]
    checks = args.get("checks")
    if not isinstance(checks, list):
        suffix = "；执行页面打开和刷新检查。" if name in {"artifact_create", "artifact_repair"} else "；未提交检查动作。"
        return subject + suffix
    return subject + "；开始执行作品检查。"


def _artifact_result_summary(name, args, outcome):
    """Keep real artifact-check outcomes while excluding candidate source bodies."""
    if name == "artifact_commit" and isinstance(outcome, dict) and outcome.get("is_error"):
        detail = str(outcome.get("content", "")).removeprefix("Error: ").strip()
        if detail.startswith(("请选择本轮已通过的检查编号", "请用检查通过时返回", "这个候选或检查回执", "此版本没有通过", "本轮已选择另一个")):
            return "提交回执未匹配：" + _trim_activity_text(detail, 220)
        return "提交作品失败，请核对本轮已通过的检查编号。"
    if not isinstance(outcome, dict) or (name not in _ARTIFACT_TOOLS and not (
            name in {"artifact_edit", "artifact_propose"} and isinstance(args, dict) and "checks" in args)):
        return None
    if name == "artifact_create" and args == {} and not outcome.get("is_error"):
        return "已返回操作说明；本次没有创建作品候选。"
    content = outcome.get("content")
    if not isinstance(content, str):
        return None
    if outcome.get("is_error"):
        detail = content.removeprefix("Error: ").strip()
        try:
            report = json.loads(detail)
        except (ValueError, TypeError):
            return _trim_activity_text(detail)
        if not isinstance(report, dict):
            return _trim_activity_text(detail)
        failed_step = report.get("failed_step")
        passed = report.get("steps")
        reason = report.get("detail")
        completed = passed if isinstance(passed, list) else []
        passed_count = sum(1 for step in completed if isinstance(step, str) and re.fullmatch(r"\d+\.[a-z_]+", step))
        if isinstance(failed_step, str):
            match = re.fullmatch(r"(\d+)\.([a-z_]+)", failed_step)
            if match:
                position, operation = int(match.group(1)), match.group(2)
                label = _CHECK_LABELS.get(operation, "操作")
                summary = f"浏览器检查未通过：前 {passed_count} 项通过；第 {position} 项{label}检查未通过。"
            else:
                label = {"render": "页面渲染", "browser": "浏览器运行"}.get(failed_step, "作品检查")
                summary = f"作品检查在{label}阶段失败。"
        elif isinstance(reason, str) and reason.startswith("检查参数被拒"):
            return _trim_activity_text(reason)
        elif isinstance(reason, str) and "检查次数已用完" in reason:
            summary = "本轮检查次数已用完；这次修正没有运行检查。"
        elif isinstance(reason, str):
            summary = "检查计划未能执行。"
        else:
            summary = "作品检查未通过。"
        if isinstance(reason, str) and reason:
            summary += "原因：" + _trim_activity_text(reason, 220)
        return _trim_activity_text(summary)
    if name == "artifact_inspect":
        return "原作品诊断已完成；结果用于定位问题，不代表候选作品通过检查。"
    try:
        receipt = json.loads(content)
    except (ValueError, TypeError):
        receipt = None
    if name in {"artifact_create", "artifact_repair"}:
        if isinstance(receipt, dict) and receipt.get("contract") == "interaction/1":
            return "新作品通过检查并已登记；回答完成后随本轮发布。"
        return "本轮新作品已登记；本次未执行交互检查。"
    if isinstance(receipt, dict) and receipt.get("passed") is True:
        return "修改候选通过检查；仍需提交后才会发布。"
    return "作品检查已返回结果。"


def _artifact_check_steps(name, args, outcome=None, *, requested=False):
    """Project the submitted plan and host receipt without retaining candidate source."""
    if name not in _ARTIFACT_CHECK_TOOLS | {"artifact_edit", "artifact_propose"} or not isinstance(args, dict) or not isinstance(args.get("checks"), list):
        return None
    report = None
    if isinstance(outcome, dict) and isinstance(outcome.get("content"), str):
        content = outcome["content"].removeprefix("Error: ").strip()
        try:
            candidate = json.loads(content)
        except (ValueError, TypeError):
            candidate = None
        if isinstance(candidate, dict):
            report = candidate
    completed = report.get("steps", []) if report else []
    completed = set(completed) if isinstance(completed, list) and all(isinstance(item, str) for item in completed) else set()
    failed = report.get("failed_step") if report else None
    passed = bool(report and report.get("passed") is True)
    if (not passed and name in {"artifact_create", "artifact_repair"} and isinstance(report, dict)
            and report.get("contract") == "interaction/1" and not outcome.get("is_error")):
        passed = True
    result = []
    for index, check in enumerate(args["checks"], 1):
        if not isinstance(check, dict) or not isinstance(check.get("op"), str):
            continue
        step_id = f"{index}.{check['op']}"
        if requested:
            status = "pending"
        elif step_id in completed or passed:
            status = "succeeded"
        elif step_id == failed:
            status = "failed"
        else:
            status = "not_run"
        item = {"index": index, "op": check["op"], "status": status}
        for key in ("selector", "relative_to"):
            value = check.get(key)
            if isinstance(value, str) and value:
                item[key] = _trim_activity_text(value, 160)
        value = check.get("value")
        if isinstance(value, str):
            item["value"] = _trim_activity_text(value, 180)
        for key in ("start", "end"):
            value = check.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                item[key] = value
        if status == "failed" and report and isinstance(report.get("detail"), str):
            item["feedback"] = _trim_activity_text(report["detail"], 600)
        result.append(item)
    return result


def _trim_activity_text(value, limit=360):
    value = " ".join(value.split())
    return value if len(value) <= limit else value[:limit - 1] + "…"


class ArtifactChecker(Protocol):
    async def check(self, request, parent_digest, candidate_digest, *, progress=None): ...


@dataclass(frozen=True)
class HarnessRuntime:
    """Host bindings for the original core and the device-local artifact checker."""
    executable: Path
    script: Path
    checker: ArtifactChecker | None = None
    adapter_version: int = 26

    def stream(self, provider, messages, *, check, toolset=None, conversation=None, continue_authorized=False, read_completed=False):
        durable = {}
        event_queue = asyncio.Queue()
        def artifact_progress(call_id, step):
            event_queue.put_nowait(('chunk', ProviderChunk('tool_progress', json.dumps(
                {'call_id': active_tool_call.get() or call_id, 'check_step': step}, ensure_ascii=False))))
        def edit_result(call_id, rows):
            event_queue.put_nowait(('chunk', ProviderChunk('tool_progress', json.dumps(
                {'call_id': active_tool_call.get() or call_id, 'edit_rows': rows}, ensure_ascii=False))))
        if conversation is not None:
            from .harness_conversation import prepare
            chats, state = conversation
            durable = prepare(chats, state, provider, messages, toolset, check, self.checker, progress=artifact_progress, edit_result=edit_result)
        if continue_authorized and not durable.get('journal'):
            raise HarnessJournalError('not_resumable')
        messages = durable.pop('messages', messages)
        steps = self.step_budget(durable.get('tools', []), toolset)
        image_step = int(any(tool.schema['name'] == 'generate_image' for tool in durable.get('tools', [])))
        if steps - image_step == 1 and durable.get('whole_steps') and any(m.get('role') == 'assistant' for m in messages):
            # Plain chat can recover from a capacity rejection and read archived text once.
            steps += 2
        if durable.pop('hosted_image_fallback', False):
            # The last step disables tools. Allow hosted generation after a failed local image call.
            steps += 1
        return harness_stream(provider, messages, executable=self.executable, script=self.script,
                              check=check, max_model_steps=steps,
                              toolset=toolset, continue_authorized=continue_authorized, read_completed=read_completed,
                              event_queue=event_queue, **durable)

    @staticmethod
    def _continuation_guard(provider, conversation, check, contracts):
        chats,state = conversation
        def active():
            check()
            run = chats.owned_run(state.identity_id,state.run_id)
            snapshot = json.loads(run['config_snapshot_json'])
            executor = snapshot.get('executor') or {}
            if (run['conversation_id'] != state.conversation_id or run['status'] != 'failed'
                    or run['error_kind'] != 'interrupted' or (snapshot.get('search_trace') or {}).get('mode') == 'native'
                    or executor.get('persistence') != 'references'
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
            work_steps = len(names - {'generate_image'})
        return 1 + work_steps + int('generate_image' in names) + (toolset.budget if toolset else 0)


async def harness_stream(provider, messages, *, executable, script, check, max_model_steps,
                         tools=(), available_work_tools=None, result_window=False, pressure_only=False, context_tokens=None, toolset=None, journal=None, scope_kind=None, scope_id=None,
                         sources=(), binding=None, continue_authorized=False,
                         prompt_reference=None, restore_trace=None, resume_state=None, read_completed=False, scoped_receipts=False,
                         whole_steps=False, search_tool_version='2', event_queue=None, edit_file_name=None, pending_delivery=None,
                         pressure_policy=None, recover_prompt=None):
    if journal and toolset and (journal.references is None or prompt_reference is None or not callable(restore_trace)):
        raise ValueError('Durable source-backed tools require prompt references and an owned trace resolver')
    queue = event_queue if event_queue is not None else asyncio.Queue()
    cancel = asyncio.Event()
    published_starts, published_ends = set(), set()
    pending_starts = {}
    host_activity_names = {tool['name'] for tool in toolset.tools} if toolset else set()
    search_sources = bool(search_tool_version in {'3', '4'} and journal and result_window and
                          'search_web' in host_activity_names)
    readable_at_dispatch = set()
    any_content = False
    content_before_model = False
    step_content = False
    study_called = False
    provider_activity = False

    def publish(chunk):
        nonlocal provider_activity
        if chunk.kind != 'model_start':
            provider_activity = True
        if chunk.kind in {'tool_start', 'tool_end'}:
            info = json.loads(chunk.text)
            (published_starts if chunk.kind == 'tool_start' else published_ends).add(info['call_id'])
        queue.put_nowait(('chunk', chunk))

    def activity(value):
        nonlocal content_before_model, study_called
        if session.closed:
            return
        kind = value['kind']
        if kind == 'model_start':
            content_before_model = any_content
            publish(ProviderChunk(kind, ''))
            return
        call_id = value['call_id']
        data = {key: item for key, item in value.items() if key != 'kind'}
        call = next((item for item in session.pending.calls if item.id == call_id), None) if session.pending else None
        name = data.get('name') or pending_starts.get(call_id, {}).get('name')
        try:
            args = json.loads(call.arguments) if call is not None else None
        except (TypeError, ValueError):
            args = None
        if kind == 'tool_start':
            from .harness_study_tools import study_tool_label
            study_label = study_tool_label(name)
            if (study_label or name == 'generate_image') and isinstance(args, dict) and name in session.tools:
                from .tool_trace_args import safe_call_args
                fields = session.tools[name].schema['parameters'].get('properties', {})
                data['call_args'] = safe_call_args(args, allowed=fields, secrets=(provider.config.api_key,))
            if study_label:
                study_called = True
                data['label'] = study_label
            preview = getattr(session.session, 'preview', None)
            if name == 'artifact_create' and preview and call_id in preview.call_keys:
                data['code_ref'] = f'{session.step_ref}/{preview.call_keys[call_id]}'
            if name == 'artifact_read' and args == {}:
                data['call_args'] = args
            elif name in {'artifact_verify', 'artifact_propose'} and isinstance(args, dict) and 'checks' in args:
                from .artifact_revision import check_plan
                try:
                    check_plan(args['checks'], allow_span=True)
                except HarnessToolError:
                    pass
                else:
                    if (name == 'artifact_verify' and set(args) == {'candidate_digest', 'checks'} and isinstance(args['candidate_digest'], str)
                        or name == 'artifact_propose' and set(args) == {'parent_digest', 'code', 'checks'}
                        and all(isinstance(args[k], str) for k in ('parent_digest', 'code'))):
                        data['call_args'] = args
            elif name == 'artifact_commit' and isinstance(args, dict):
                if set(args) == {'choice'} and type(args['choice']) is int:
                    data['call_args'] = args
                elif set(args) == {'candidate_digest', 'receipt'} and all(isinstance(v, str) for v in args.values()):
                    data['call_args'] = args
            if name == 'artifact_edit' and edit_file_name and isinstance(args, dict):
                from .artifact_revision import check_plan, validate_edit
                try:
                    validate_edit({key: val for key, val in args.items() if key != 'checks'})
                    if 'checks' in args:
                        check_plan(args['checks'], allow_span=True)
                except HarnessToolError:
                    pass
                else:
                    data.update(edit_args=args, edit_file=edit_file_name)
            if name in {'artifact_create', 'artifact_repair'} and isinstance(args, dict) and args.get('checks'):
                from .artifact_revision import check_plan
                try:
                    check_plan(args['checks'], allow_span=True)
                except HarnessToolError:
                    pass
                else:
                    data['check_plan'] = args['checks']
            if ('check_plan' in data or (name in {'artifact_edit', 'artifact_propose', 'artifact_verify'}
                    and ('edit_args' in data or 'call_args' in data) and 'checks' in args)):
                data['check_steps'] = _artifact_check_steps(name, args, requested=True)
            pending_starts[call_id] = data
            label = _artifact_call_label(name, args)
            if name == 'generate_image':
                label = '生成图片'
            if label:
                data['label'] = label
            summary = _artifact_call_summary(name, args)
            if summary:
                data['summary'] = summary
                pending_starts[call_id] = data
            if toolset:
                tool = session.tools.get(data['name'])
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
            outcome = session.outcomes.get(call_id)
            label = pending_starts.get(call_id, {}).get('label')
            if label:
                data['label'] = label
            summary = _artifact_result_summary(name, args, outcome)
            if name in {'get_time_info', 'eval_javascript', 'chart_display', 'ask_user'} and outcome:
                if outcome['is_error']:
                    summary = outcome['content'].removeprefix('Error: ')
                else:
                    receipt = json.loads(outcome['content'])
                    if name == 'chart_display':
                        data['chart'] = receipt['chart']
                        summary = receipt['chart']['title']
                    elif name == 'get_time_info':
                        summary = f"{receipt['date']} {receipt['time']} · {receipt['timezone']}"
                    elif name == 'eval_javascript':
                        summary = _trim_activity_text(json.dumps(receipt['value'], ensure_ascii=False))
                    else:
                        data['question'] = args['question']
                        data['answer'] = {'selections': receipt['selections'], 'text': receipt['text']}
                        summary = '已收到回答'
            if name == 'generate_image' and outcome:
                if outcome['is_error']:
                    summary = outcome['content'].removeprefix('Error: ')
                else:
                    image = json.loads(outcome['content'])
                    from .tool_trace_args import safe_call_args
                    data['call_args'] = safe_call_args({**(args or {}), 'model': image['model'],
                        **({'revised_prompt': image['revised_prompt']} if image.get('revised_prompt') else {})},
                        image=True, secrets=(provider.config.api_key,))
                    summary = f"{image['provider']} · {image['model']}"
            if not summary and data.get('status') == 'failed' and outcome is None:
                if name == 'artifact_commit':
                    summary = '提交请求被拒，请核对本轮可用的提交参数。'
                elif name in _ARTIFACT_CHECK_TOOLS:
                    summary = '检查请求被拒，未取得浏览器检查回执。'
                    if isinstance(args, dict) and 'checks' in args:
                        from .artifact_revision import check_plan
                        try:
                            check_plan(args['checks'], allow_span=True)
                        except HarnessToolError as error:
                            summary = _trim_activity_text(str(error))
            if summary:
                data['message'] = summary
            check_steps = _artifact_check_steps(name, args, outcome)
            if check_steps is not None:
                data['check_steps'] = check_steps
            publish(ProviderChunk(kind, json.dumps(data, ensure_ascii=False)))

    def model_chunk(value):
        nonlocal any_content, step_content
        kind = value.get('type')
        if kind == 'model-reset':
            any_content = content_before_model
            step_content = False
            publish(ProviderChunk('model_reset', value.get('reason', '')))
        elif kind == 'correction-start':
            publish(ProviderChunk('model_start', ''))
        elif kind == 'text-delta':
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
    from .study_tool_client import CLIENT_TOOLS, accepted_client_tools
    # Recovery verifies the saved catalog. Recheck the rendering client before dispatch.
    unavailable = {tool.schema['name'] for tool in tools} & (CLIENT_TOOLS.keys() - accepted_client_tools.get())
    def available():
        nonlocal readable_at_dispatch
        work = available_work_tools() if available_work_tools else [tool.schema for tool in tools]
        if unavailable:
            work = [schema for schema in work if schema['name'] not in unavailable]
        if not toolset or toolset.attempts >= toolset.budget:
            return work
        if search_sources:
            readable_at_dispatch = toolset.readable_urls()
        names = toolset.available_tools(require_readable_url=search_tool_version != '1')
        return [*work, *(session.tools[item['name']].schema for item in names)]

    def retry_read(name, params):
        toolset.allow_interrupted_read_retry(name, public_parameters(params) if search_sources and name in WEB_TOOLS else params)

    frozen_binding = {**(binding or {}), **({'tool_policy_time': toolset.policy_time} if durable_tools else {})}
    async def first_overflow():
        if provider_activity or any_content or pending_starts or published_starts:
            return None
        return await recover_prompt()
    from .harness_window import WINDOW_BYTES
    session = HarnessModelSession(provider, toolset.messages if toolset else messages,
        [*tools, *(adapt(schema) for schema in toolset.tools)] if toolset else list(tools),
        check=scoped_check, max_model_steps=max_model_steps, journal=journal, binding=frozen_binding,
        window_bytes=WINDOW_BYTES if result_window and journal else None,
        pressure_only=pressure_only, context_tokens=context_tokens, resume_state=resume_state, scoped_receipts=scoped_receipts,
        pressure_policy=pressure_policy, recover_prompt=first_overflow if recover_prompt else None,
        whole_steps=whole_steps, pending_delivery=pending_delivery,
        search_sources=search_sources,
        available_tools=available if toolset or available_work_tools or unavailable else None,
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

    if any(tool.schema['name'] == 'artifact_create' for tool in tools):
        def show_code(key, text, offset, name, spec):
            info = {'key': f'{session.step_ref}/{key}', 'text': text, 'offset': offset, 'name': name}
            if name == 'artifact_create':
                try:
                    info['label'] = _artifact_call_label(name, {'spec': spec})
                except (ValueError, AssertionError):
                    info['label'] = '制作交互内容'
            publish(ProviderChunk('artifact_code', json.dumps(info, ensure_ascii=True)))
        session.session.on_code_preview = show_code

    if toolset and toolset.strict_only:
        session.session.web = False
    session.on_provider_event = publish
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
        image_event = getattr(provider, 'hosted_image_event', None)
        if image_event:
            provider.hosted_image_event = publish
        try:
            result = await run_harness(session, executable=executable, script=script, cancel=cancel,
                                       on_chunk=model_chunk, on_activity=activity)
            queue.put_nowait(('done', result))
        except BaseException as error:
            queue.put_nowait(('error', error))
        finally:
            if image_event:
                provider.hosted_image_event = image_event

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
                    if getattr(journal, 'study_question_canceled', False):
                        from .outbound import OutboundCanceled
                        raise OutboundCanceled()
                    raise asyncio.CancelledError()
                if value['status'] != 'succeeded':
                    host_errors = value.get('host_errors')
                    failure = (host_errors or value.get('errors') or [{}])[-1]
                    code = failure.get('code') or 'harness_failed'
                    # Only the local adapter supplies displayable detail. Raw child
                    # errors can contain provider data or generated tool arguments.
                    detail = failure.get('message') if host_errors else None
                    if code in {'artifact_check_missing', 'artifact_commit_missing'}:
                        detail = None
                    reason = failure_reason(code, detail)
                    stage = {'model': '模型请求', 'tool': '执行工具', 'storage': '保存运行记录'}.get(failure.get('operation'))
                    step = failure.get('step')
                    message = (f'第 {step} 次模型请求：{reason}' if stage == '模型请求' and step else
                               f'{stage}：{reason}' if stage else reason)
                    raise ProviderError(message, kind=code)
                if session.resuming and not any_content:
                    yield ProviderChunk('content', value.get('text', ''))
                if toolset:
                    toolset.finish()
                artifact_called = (any(item.get('name', '').startswith('artifact_') for item in pending_starts.values())
                                   or session.resuming and 'artifact_read' in session.tools)
                # Image prompts and local receipts remain in this execution; the next turn uses the public reply.
                image_called = (any(item.get('name') == 'generate_image' for item in pending_starts.values())
                                or session.resuming and 'generate_image' in session.tools and
                                any(row['tool_name'] == 'generate_image' for row in journal.effects(results_for='')))
                if not artifact_called and not image_called and (not toolset or not toolset.knowledge or not toolset.knowledge.used):
                    # Native searches keep provider evidence within this run; subsequent turns use the public reply.
                    if not study_called and not getattr(provider.config, "web_search", False):
                        turn = session.session.export_turn()
                        from .harness_study_tools import used_in_native_turn
                        if not session.resuming or not used_in_native_turn(turn['messages']):
                            yield ProviderChunk('model_turn', json.dumps(turn, ensure_ascii=False))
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
