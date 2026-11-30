"""Model tools for the Android host. Native approval and results stay in-process."""
import asyncio
from contextlib import nullcontext
from datetime import date, datetime, timedelta
import json
import re
from uuid import uuid4

from .harness_journal import canonical, digest
from .harness_model import HarnessTool, StructuredToolError


def string(description, length):
    return {'type': 'string', 'description': description, 'minLength': 1, 'maxLength': length}


TEXT = string('完整纯文本', 4000)
START = string('带时区的 ISO 8601 起始时间', 45)
END = string('带时区的 ISO 8601 结束时间', 45)
TOOLS = {
    'read_clipboard': ('经本人确认，将设备剪贴板的纯文本提供给本次对话。', {}, (), False),
    'write_clipboard': ('经本人确认，将文字复制到设备剪贴板。', {'text': TEXT}, ('text',), True),
    'text_to_speech': ('在设备上朗读指定文字，等待系统朗读结果。', {'text': TEXT}, ('text',), True),
    'get_screen_time': ('读取指定本地日期的屏幕点亮时长及系统按应用汇总的前台时长。', {
        'date': string('设备本地日期 YYYY-MM-DD', 10)}, ('date',), False),
    'calendar_query': ('查询系统日历在指定时间段的日程，最多返回 50 条。', {
        'start': START, 'end': END}, ('start', 'end'), False),
    'calendar_create': ('本人在设备上选择可写日历并确认后，新建一个日程。', {
        'title': string('日程标题', 240), 'start': START, 'end': END}, ('title', 'start', 'end'), True),
    'phone_use': ('本人到目标应用确认后，对当前页面中唯一匹配、支持该操作的控件操作一次。'
                  '需要已知应用包名、准确的控件标签或完整资源 ID。swipe 为控件支持的定向滚动。', {
        'package': string('目标应用的 Android 包名', 180),
        'target': string('当前页面准确的控件文字、辅助标签、提示或完整资源 ID', 180),
        'action': {'type': 'string', 'enum': ['tap', 'swipe', 'input']},
        'direction': {'type': 'string', 'enum': ['up', 'down', 'left', 'right']},
        'text': string('input 时要写入的完整文字', 1000)}, ('package', 'target', 'action'), True),
}


def invalid(message):
    raise StructuredToolError('device_arguments_invalid', message)


def validate(name, args):
    _, properties, required, _ = TOOLS[name]
    if not isinstance(args, dict) or set(args) - properties.keys() or set(required) - args.keys():
        invalid('设备工具参数不完整或含有未知字段。')
    for key, value in args.items():
        shape = properties[key]
        if not isinstance(value, str) or not value.strip() or len(value) > shape.get('maxLength', 4000):
            invalid('请提供符合长度要求的文字。')
        if 'enum' in shape and value not in shape['enum']:
            invalid('设备不支持所选操作或方向。')
        if any(ord(c) < 32 and c not in '\t\n\r' for c in value) or re.search('[\u202a-\u202e\u2066-\u2069]', value):
            invalid('请去掉不能在确认窗口准确显示的控制字符。')
    if name == 'get_screen_time':
        try:
            if date.fromisoformat(args['date']).isoformat() != args['date']:
                raise ValueError
        except ValueError:
            invalid('请提供有效的日期 YYYY-MM-DD。')
    if name.startswith('calendar_'):
        try:
            start, end = (datetime.fromisoformat(args[k]) for k in ('start', 'end'))
            if start.utcoffset() is None or end.utcoffset() is None or not timedelta(0) < end-start <= timedelta(days=366):
                raise ValueError
        except (ValueError, OverflowError):
            invalid('请提供带时区的起止时间，跨度须在一年以内。')
    if name == 'phone_use':
        if not re.fullmatch(r'[A-Za-z][\w]*(?:\.[A-Za-z][\w]*)+', args['package'], re.ASCII):
            invalid('请输入目标应用的完整包名。')
        extras = {'input': {'text'}, 'swipe': {'direction'}, 'tap': set()}
        if set(args) - set(required) != extras[args['action']]:
            invalid('点击只需目标，滑动需要方向，输入需要写入的文字。')


def native_bridge():
    try:
        from java import jclass
        return jclass('com.nautilus.runtime.StudyDeviceBridge')
    except Exception:  # Chaquopy reports a missing host class as a Java exception.
        raise StructuredToolError('device_unavailable', '此工具需要在 Android 版学习室中使用。') from None


def device_tools(chats, owner, scope_kind, scope_id, journal) -> list[HarnessTool]:
    def make_tool(name, description, properties, required, external):
        async def execute(args):
            validate(name, args)
            journal.assert_live()
            chats.materials.owned_scope({'id': owner}, scope_kind, scope_id)
            bridge = native_bridge()
            token = str(uuid4())
            native_args = dict(args)
            if name.startswith('calendar_'):
                for key in ('start', 'end'):
                    native_args[key] = int(datetime.fromisoformat(args[key]).timestamp() * 1000)
            async with getattr(journal, 'wait_for_user', nullcontext)():
                first = bridge.begin(token, name, canonical(native_args))
                if first is None:
                    try:
                        while True:
                            journal.assert_live()
                            first = bridge.poll(token)
                            if first is not None:
                                break
                            await asyncio.sleep(.25)
                    finally:
                        bridge.cancel(token)
            reply = json.loads(str(first))
            if reply.get('ok') is not True:
                raise StructuredToolError(reply['code'], reply['message'], outcome_unknown=reply.get('unknown', False))
            return canonical(reply)

        params = {'type': 'object', 'properties': properties, 'required': list(required), 'additionalProperties': False}
        return HarnessTool({'name': name, 'description': description, 'parameters': params},
                           lambda args: validate(name, args), execute,
                           effect='external' if external else 'read', operation_key=digest if external else None,
                           step_receipt=external)

    return [make_tool(name, *spec) for name, spec in TOOLS.items()]
