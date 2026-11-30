"""Local study tools and the questions currently waiting for the learner."""
from __future__ import annotations

import asyncio
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sys
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt, ValidationError, model_validator
from typing import Annotated, Literal

from .study_tool_client import CLIENT_TOOLS, accepted_client_tools
from .harness_journal import HarnessJournalError, canonical
from .harness_model import HarnessTool, StructuredToolError, active_tool_call
from .conversations import ConversationError
from .learning_domain import DomainError


LABELS = {
    'get_time_info': '获取本地时间', 'eval_javascript': '运行 JavaScript',
    'chart_display': '绘制图表', 'ask_user': '向你提问',
    'search_memory': '搜索记忆', 'save_memory': '保存记忆', 'search_conversations': '检索对话',
    'search_materials': '检索所选资料', 'list_workspace': '浏览工作区',
    'read_workspace_file': '读取工作区文件', 'propose_workspace_file': '拟写工作区文件',
    'list_skills': '查看已启用技能', 'read_skill': '阅读技能',
    'read_clipboard': '读取剪贴板', 'write_clipboard': '写入剪贴板', 'text_to_speech': '朗读',
    'get_screen_time': '查看屏幕使用时间', 'calendar_query': '查看系统日历',
    'calendar_create': '新建系统日程', 'phone_use': '操作手机',
}
_MCP_LABELS = {
    'search_notes': '检索外部笔记', 'read_note': '读取外部笔记', 'create_note': '创建外部笔记',
    'dictionary': '查询词典或翻译', 'unit_conversion': '换算单位', 'study_calculation': '学习计算',
    'literature_search': '检索文献', 'reference_search': '检索参考资料',
}


def study_tool_label(name):
    if not isinstance(name, str):
        return None
    if name.startswith('mcp_'):
        match = re.fullmatch(r'mcp_[0-9a-f]{12}_([a-z_]+?)(?:_[0-9a-f]{8})?', name)
        return _MCP_LABELS.get(match[1]) if match else None
    return LABELS.get(name)


def used_in_native_turn(messages):
    """A continued run may have invoked its private tool before this process started."""
    for message in messages:
        if message.get('type') == 'function_call' and study_tool_label(message.get('name')):
            return True
        if any(study_tool_label(call['function']['name']) for call in message.get('tool_calls', [])):
            return True
        if any(study_tool_label(part.get('functionCall', {}).get('name')) for part in message.get('parts', [])):
            return True
        blocks = message.get('content')
        if isinstance(blocks, list) and any(block.get('type') == 'tool_use' and study_tool_label(block.get('name'))
                                            for block in blocks):
            return True
    return False


class ToolInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True, allow_inf_nan=False)


ShortText = Annotated[str, Field(min_length=1, max_length=120)]
Number = StrictInt | StrictFloat
Values = Annotated[list[Number], Field(min_length=1, max_length=256)]


class Series(ToolInput):
    name: ShortText
    values: Values
    x_values: Values | None = None


class Chart(ToolInput):
    type: Literal['line', 'bar', 'scatter']
    title: ShortText
    x_axis: ShortText
    y_axis: ShortText
    x_unit: ShortText | None = None
    y_unit: ShortText | None = None
    labels: Annotated[list[ShortText], Field(min_length=1, max_length=256)] | None = None
    series: Annotated[list[Series], Field(min_length=1, max_length=8)]

    @model_validator(mode='after')
    def check_coordinates(self):
        categorical = self.labels is not None
        if self.type == 'bar' and not categorical or self.type == 'scatter' and categorical:
            raise ValueError('axes')
        for series in self.series:
            coordinates = self.labels if categorical else series.x_values
            if (coordinates is None or len(coordinates) != len(series.values)
                    or categorical and series.x_values is not None):
                raise ValueError('coordinates')
            for number in [*series.values, *(series.x_values or [])]:
                if abs(number) > sys.float_info.max:
                    raise ValueError('range')
        return self


class Question(ToolInput):
    question: Annotated[str, Field(min_length=1, max_length=1000)]
    mode: Literal['text', 'single', 'multiple']
    options: Annotated[list[ShortText], Field(max_length=8)] = Field(default_factory=list)

    @model_validator(mode='after')
    def check_options(self):
        if (self.mode == 'text' and self.options or self.mode != 'text' and len(self.options) < 2
                or len(set(self.options)) != len(self.options)):
            raise ValueError('options')
        return self


class Answer(ToolInput):
    selections: Annotated[list[ShortText], Field(max_length=8)] = Field(default_factory=list)
    text: Annotated[str, Field(max_length=4000)] = ''


@dataclass
class PendingQuestion:
    owner: str
    kind: str
    scope_id: str
    journal: object
    call_id: str
    question: Question
    answer: asyncio.Future

    def live(self):
        if self.answer.done():
            return False
        try:
            self.journal.assert_live()
        except (asyncio.CancelledError, HarnessJournalError, ConversationError, DomainError):
            self.answer.cancel()
            return False
        return True


def pending_questions(chats):
    # A conversation service belongs to one opened profile and one ASGI loop.
    if not hasattr(chats, 'study_questions'):
        chats.study_questions = {}
    return chats.study_questions


def local_time():
    instant = datetime.now(timezone.utc)
    if hasattr(sys, 'getandroidapilevel') or sys.platform == 'android':
        from java import jclass
        zone = jclass('java.util.TimeZone').getDefault()
        zone_name = str(zone.getID())
        here = instant.astimezone(timezone(timedelta(milliseconds=zone.getOffset(int(instant.timestamp() * 1000)))))
    else:
        here = instant.astimezone()
        zone_name = os.environ.get('TZ', '').lstrip(':')
        if not zone_name:
            path = str(Path('/etc/localtime').resolve())
            zone_name = path.split('/zoneinfo/', 1)[1] if '/zoneinfo/' in path else here.tzname()
    return {'date': here.date().isoformat(), 'time': here.strftime('%H:%M:%S'), 'timezone': zone_name,
            'weekday': '星期' + '一二三四五六日'[here.weekday()], 'iso': here.isoformat(timespec='seconds')}


def evaluate_javascript(code):
    # Bare QuickJS exposes no host callbacks, modules, timers, HTTP, filesystem or process API.
    import quickjs
    context = quickjs.Context()
    context.set_memory_limit(8 * 1024 * 1024)
    context.set_max_stack_size(256 * 1024)
    context.set_time_limit(0.35)
    try:
        evaluate = context.eval("""(() => {
            const evaluate = eval, stringify = JSON.stringify, finite = Number.isFinite;
            return source => {
                const result = evaluate(source);
                if (result && typeof result.then === 'function') throw Error('asynchronous result');
                const output = stringify(result, (_, value) => {
                    if (typeof value === 'number' && !finite(value)) throw Error('non-finite result');
                    return value;
                });
                if (typeof output !== 'string' || output.length > 16000) throw Error('invalid output');
                return output;
            };
        })()""")
        result = json.loads(evaluate(code))
        # QuickJS accepts isolated UTF-16 surrogates; host receipts require valid UTF-8.
        encoded = canonical({'ok': True, 'value': result})
        return encoded
    except (quickjs.JSException, UnicodeError, ValueError, RecursionError, HarnessJournalError):
        raise StructuredToolError('javascript_failed', '计算未完成。请检查代码、计算量，并使最后一个表达式返回有限的 JSON 数据。') from None


def _object(properties, required=()):
    return {'type': 'object', 'properties': properties, 'required': list(required), 'additionalProperties': False}


def study_tools(chats, owner, scope_kind, scope_id, journal):
    def check_none(args):
        if args != {}:
            raise StructuredToolError('time_arguments_invalid', '读取时间无需参数。')

    async def time_info(args):
        journal.assert_live()
        return canonical(local_time())

    def check_code(args):
        code = args.get('code')
        if set(args) != {'code'} or type(code) is not str or not code.strip() or len(code) > 16000:
            raise StructuredToolError('javascript_input_invalid', '请输入不超过 16000 字的 JavaScript。')

    async def calculate(args):
        journal.assert_live()
        return await asyncio.to_thread(evaluate_javascript, args['code'])

    def check_chart(args):
        if 'chart_display' not in accepted_client_tools.get():
            raise StructuredToolError('chart_display_unavailable', '当前界面无法绘图，请用文字或表格展示数据。')
        try:
            return Chart.model_validate(args)
        except ValidationError:
            raise StructuredToolError('chart_invalid', '请核对图型、坐标轴，以及每组横纵坐标的数量与数值。') from None

    async def chart(args):
        journal.assert_live()
        return canonical({'ok': True, 'chart': check_chart(args).model_dump(exclude_none=True)})

    def check_question(args):
        if 'ask_user' not in accepted_client_tools.get():
            raise StructuredToolError('question_input_unavailable', '当前界面无法接收提问，请在回答中直接向用户询问。')
        try:
            return Question.model_validate(args)
        except ValidationError:
            raise StructuredToolError('question_invalid', '请输入问题。选择题需要 2 到 8 个不同选项。') from None

    async def ask(args):
        journal.assert_live()
        question = check_question(args)
        pending = pending_questions(chats)
        request_id = str(uuid4())
        item = PendingQuestion(owner, scope_kind, scope_id, journal, active_tool_call.get(),
                               question, asyncio.get_running_loop().create_future())
        async with journal.wait_for_user():
            pending[request_id] = item
            try:
                answer = await item.answer
            finally:
                pending.pop(request_id, None)
        journal.assert_live()
        return canonical({'ok': True, **answer})

    string = {'type': 'string'}
    labels = {'type': 'array', 'items': string}
    numbers = {'type': 'array', 'items': {'type': 'number'}}
    series = _object({'name': string, 'values': numbers, 'x_values': numbers}, ['name', 'values'])
    chart_schema = _object({'type': {'type': 'string', 'enum': ['line', 'bar', 'scatter']}, 'title': string,
                            'x_axis': string, 'y_axis': string, 'x_unit': string, 'y_unit': string,
                            'labels': labels, 'series': {'type': 'array', 'items': series}},
                           ['type', 'title', 'x_axis', 'y_axis', 'series'])
    def tool(name, description, parameters, validate, execute):
        return HarnessTool(dict(name=name, description=description, parameters=parameters), validate, execute)
    return [
        tool('get_time_info', '需要当前日期、星期、当地时间或时区时读取设备时钟。', _object({}), check_none, time_info),
        tool('eval_javascript', '在无网络的 JavaScript 环境中计算，最后一个表达式给出可序列化的结果。',
             _object({'code': string}, ['code']), check_code, calculate),
        tool('chart_display', '展示折线、柱状或散点图。分类折线与柱状用 labels；数值折线与散点用每组 x_values。'
             '每组 values 与横坐标一一对应。', chart_schema, check_chart, chart),
        tool('ask_user', '仅在需要用户补充或决定时提问并等待。第一行写清问题，后续行简要交代相关背景、条件和答案将如何使用。text 可自由填写，single 或 multiple 给出简短选项，客户端另提供自由回答。',
             _object({'question': string, 'mode': {'type': 'string', 'enum': ['text', 'single', 'multiple']},
                      'options': labels}, ['question', 'mode']), check_question, ask),
    ]


def room_tools(chats, owner, kind, scope_id, journal, *, source_only, client_tools, waiting=nullcontext):
    from .harness_local_library import library_tools
    journal.wait_for_user = waiting
    library = library_tools(chats, owner, kind, scope_id, journal)
    if source_only:
        return [tool for tool in library if tool.schema['name'] == 'search_materials']
    study = study_tools(chats, owner, kind, scope_id, journal)
    study = [tool for tool in study if tool.schema['name'] not in CLIENT_TOOLS or tool.schema['name'] in client_tools]
    tools = [*study, *library]
    if hasattr(sys, 'getandroidapilevel') or sys.platform == 'android':
        from .harness_device_tools import device_tools, native_bridge
        try:
            native_bridge()
        except Exception:
            # The embedded Python runtime may be present without this app's Java bridge.
            return tools
        tools.extend(device_tools(chats, owner, kind, scope_id, journal))
    return tools
