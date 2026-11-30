import asyncio
from contextlib import asynccontextmanager
import json
from types import SimpleNamespace

import pytest

from app import harness_device_tools as device
from app.harness_model import StructuredToolError
from test_harness_journal import journal_world


class Bridge:
    def __init__(self, result):
        self.result = result
        self.called = self.closed = None

    def begin(self, token, name, args):
        self.called = token, name, json.loads(args)

    def poll(self, token):
        assert token == self.called[0]
        return self.result

    def cancel(self, token):
        self.closed = token


def tools_for(journal):
    def authorize(identity, kind, scope):
        assert (identity, kind, scope) == ({'id': 'me'}, 'conversation', 'my-room')
    chats = SimpleNamespace(materials=SimpleNamespace(owned_scope=authorize))
    return {tool.schema['name']: tool for tool in device.device_tools(chats, 'me', 'conversation', 'my-room', journal)}


@pytest.mark.parametrize(('name', 'args'), [
    ('phone_use', {'action': 'tap', 'package': 'org.sample.app', 'target': '开', 'x': 50}),
    ('phone_use', {'action': 'input', 'package': 'org.sample.app', 'target': '名称'}),
    ('phone_use', {'action': 'tap', 'package': 'org.sample.app', 'target': '支付\u202e继续'}),
    ('calendar_create', {'title': '课', 'start': '2026-12-01T12:00', 'end': '2026-12-02T12:00'}),
    ('calendar_query', {'start': '2026-12-01T12:00Z', 'end': '2026-12-01T11:00Z'}),
    ('get_screen_time', {'date': '2026-02-31'}),
])
def test_bad_requests_stop_before_native_approval(name, args):
    with pytest.raises(StructuredToolError):
        tools_for(None)[name].validate(args)


def test_outside_android_reports_device_unavailable():
    journal = SimpleNamespace(assert_live=lambda: None)
    with pytest.raises(StructuredToolError) as failure:
        asyncio.run(tools_for(journal)['read_clipboard'].execute({}))
    assert json.loads(failure.value.content)['code'] == 'device_unavailable'


@pytest.mark.parametrize('decline', [False, True])
def test_wait_releases_model_then_uses_real_native_result(monkeypatch, decline):
    states = []
    @asynccontextmanager
    async def wait():
        states.append('waiting')
        try:
            yield
        finally:
            states.append('resumed')

    journal = SimpleNamespace(assert_live=lambda: None, wait_for_user=wait)
    receipt = {'ok': False, 'code': 'device_canceled', 'message': '本人取消了此次操作。'} if decline else {'ok': True, 'event_id': 39}
    bridge = Bridge(json.dumps(receipt))
    monkeypatch.setattr(device, 'native_bridge', lambda: bridge)
    create = tools_for(journal)['calendar_create']
    args = {'title': '复习', 'start': '2026-11-30T08:00:00+08:00', 'end': '2026-11-30T09:00:00+08:00'}
    if decline:
        with pytest.raises(StructuredToolError) as failure:
            asyncio.run(create.execute(args))
        assert json.loads(failure.value.content) == receipt
    else:
        assert json.loads(asyncio.run(create.execute(args))) == receipt
    assert bridge.called[2] == {'title': '复习', 'start': 1795996800000, 'end': 1796000400000}
    assert bridge.closed == bridge.called[0]
    assert states == ['waiting', 'resumed']
    assert create.effect == 'external' and create.operation_key(args) == create.operation_key(dict(reversed(args.items())))


def test_canceled_turn_revokes_pending_native_request(monkeypatch):
    bridge = Bridge(None)
    monkeypatch.setattr(device, 'native_bridge', lambda: bridge)

    async def cancel():
        tool = tools_for(SimpleNamespace(assert_live=lambda: None))['phone_use']
        task = asyncio.create_task(tool.execute({'action': 'swipe', 'package': 'org.sample.app',
                                                 'target': '练习', 'direction': 'down'}))
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(cancel())
    assert bridge.closed and bridge.closed == bridge.called[0]


@pytest.mark.asyncio
async def test_distinct_scrolls_require_new_approval_but_replay_uses_receipt(journal_world, monkeypatch):
    from app.function_tools import ToolCall, ToolTurn
    from test_harness_bridge import make_session
    from test_harness_journal import journal, start

    approvals = []
    class Confirmed(Bridge):
        def begin(self, token, name, args):
            super().begin(token, name, args)
            approvals.append(token)
            self.result = json.dumps({'ok': True, 'position': len(approvals)})

    monkeypatch.setattr(device, 'native_bridge', lambda: Confirmed(None))
    storage = journal(journal_world)
    start(storage)
    model = make_session('openai_compatible', None)
    model.journal = storage
    model.scoped_receipts = True
    tool = tools_for(storage)['phone_use']
    model.tools = {'phone_use': tool}
    args = {'action': 'swipe', 'target': '练习', 'package': 'org.study.app', 'direction': 'down'}
    model.pending = ToolTurn([ToolCall(identifier, 'phone_use', json.dumps(args))
                              for identifier in ('first', 'second')], {})
    async def dispatch(identifier):
        outcome = await model.execute_tool({'call_id': identifier, 'name': 'phone_use', 'arguments': args})
        return json.loads(outcome['content'])
    assert (await dispatch('first'))['position'] == 1
    assert (await dispatch('second'))['position'] == 2
    model.outcomes.clear()  # The domain receipt survived, but the caller lost the reply.
    assert (await dispatch('first'))['position'] == 1
    assert len(set(approvals)) == len(storage.effects()) == 2
