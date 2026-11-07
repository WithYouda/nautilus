"""Exercise the upstream rolling pool and exclusive barriers through the host."""
import asyncio
import json

import httpx
import pytest

from app.harness_model import HarnessModelSession, HarnessTool, HarnessToolError
from app.harness_process import run_harness
from app.providers import ProviderConfig, build_provider
from test_harness_bridge import CONTEXT, NODE, SCRIPT, require_core, response, sse
from test_harness_journal import journal, journal_world  # noqa: F401


def schema(name):
    return {'name': name, 'description': name,
            'parameters': {'type': 'object', 'properties': {'slot': {'type': 'string'}},
                           'required': ['slot'], 'additionalProperties': False}}


def validate(args):
    if set(args) != {'slot'} or not isinstance(args['slot'], str):
        raise HarnessToolError('slot must be a string')


def calls_response(calls):
    return sse([('', {'choices': [{'delta': {'tool_calls': [
        {'index': i, 'id': slot, 'function': {'name': name, 'arguments': json.dumps({'slot': slot})}}
        for i, (name, slot) in enumerate(calls)]}, 'finish_reason': 'tool_calls'}]})], done=True)


def provider(handler):
    return build_provider(ProviderConfig('https://fixture.example/v1', 'fixture-model', 'fixture-key'),
                          transport=httpx.MockTransport(handler))


@pytest.mark.asyncio
async def test_original_pool_overlaps_safe_reads_and_orders_writes_and_results(journal_world):
    require_core()
    database, _ = journal_world
    with database.transaction() as connection:
        connection.execute('CREATE TABLE fixture_counter (value INTEGER)')
        connection.execute('INSERT INTO fixture_counter VALUES (0)')
    storage = journal(journal_world)
    calls = [('read', 'r1'), ('read', 'r2'), ('write', 'w1'), ('read', 'r3'), ('write', 'w2'), ('write', 'w3')]
    requests, order = [], []
    second_started = asyncio.Event()
    running = set()
    peak = 0

    async def read(args):
        nonlocal peak
        slot = args['slot']
        running.add(slot)
        peak = max(peak, len(running))
        order.append('start:' + slot)
        try:
            if slot == 'r1':
                await asyncio.wait_for(second_started.wait(), 2)
            if slot == 'r2':
                second_started.set()
            value = database.fetchone('SELECT value FROM fixture_counter')[0]
            order.append('end:' + slot)
            return str(value)
        finally:
            running.discard(slot)

    def write(connection, args, key):
        assert not running, 'A write must be an exclusive upstream barrier'
        order.append('write:' + args['slot'])
        connection.execute('UPDATE fixture_counter SET value=value+1')
        return str(connection.execute('SELECT value FROM fixture_counter').fetchone()[0])

    def handler(request):
        requests.append(json.loads(request.content))
        return calls_response(calls) if len(requests) == 1 else response('openai_compatible', call=False)

    model = HarnessModelSession(provider(handler), CONTEXT, [
        HarnessTool(schema('read'), validate, read, concurrent_safe=True),
        HarnessTool(schema('write'), validate, read, effect='transactional',
                    operation_key=lambda args: args['slot'], execute_transactional=write),
    ], check=lambda: None, max_model_steps=3, max_parallel_tools=2, journal=storage)
    model.begin_journal(scope_kind='conversation', scope_id='scope-1')
    result = await run_harness(model, executable=NODE, script=SCRIPT, timeout=10)
    assert result['status'] == 'succeeded', result
    assert peak == 2 and order.index('end:r2') < order.index('end:r1')
    assert order.index('end:r1') < order.index('write:w1') < order.index('start:r3')
    assert order.index('end:r3') < order.index('write:w2') < order.index('write:w3')
    assert database.fetchone('SELECT value FROM fixture_counter')[0] == 3
    results = [item for item in requests[-1]['messages'] if item['role'] == 'tool']
    assert [item['tool_call_id'] for item in results] == [slot for _, slot in calls]
    assert [item['content'] for item in results] == ['0', '0', '1', '1', '2', '3']


@pytest.mark.asyncio
async def test_cancel_stops_replenishing_original_read_pool_and_drains_started_calls():
    require_core()
    started, drained = [], []
    both = asyncio.Event()
    cancel = asyncio.Event()
    async def read(args):
        started.append(args['slot'])
        if len(started) == 2:
            both.set()
        try:
            await asyncio.Event().wait()
        finally:
            drained.append(args['slot'])
    model = HarnessModelSession(provider(lambda request: calls_response([('read', str(i)) for i in range(5)])),
        CONTEXT, [HarnessTool(schema('read'), validate, read, concurrent_safe=True)],
        check=lambda: None, max_model_steps=3, max_parallel_tools=2)
    task = asyncio.create_task(run_harness(model, executable=NODE, script=SCRIPT, timeout=10, cancel=cancel))
    await asyncio.wait_for(both.wait(), 5)
    cancel.set()
    result = await task
    assert result['status'] == 'canceled', result
    assert started == ['0', '1'] and sorted(drained) == ['0', '1']
    assert result['model_steps'] == 1


@pytest.mark.asyncio
async def test_direct_answer_needs_only_one_model_step_and_no_tool():
    require_core()
    requests = []
    def handler(request):
        requests.append(json.loads(request.content))
        return response('openai_compatible', call=False)
    model = HarnessModelSession(provider(handler), CONTEXT, [], check=lambda: None, max_model_steps=1)
    result = await run_harness(model, executable=NODE, script=SCRIPT, timeout=10)
    assert result['status'] == 'succeeded' and result['text'] == 'There are 7 pieces.'
    assert len(requests) == 1 and result['tool_executions'] == 0


@pytest.mark.asyncio
async def test_repeated_unauthorized_calls_leave_one_tool_disabled_explanation_step():
    require_core()
    requests = []
    def handler(request):
        body = json.loads(request.content)
        requests.append(body)
        if len(requests) <= 2:
            return calls_response([('not_authorized', 'same-invalid-operation')])
        assert body['tool_choice'] == 'none'
        return response('openai_compatible', call=False)
    async def never(args):
        pytest.fail('An unauthorized tool must not invoke the registered tool')
    model = HarnessModelSession(provider(handler), CONTEXT, [HarnessTool(schema('read'), validate, never)],
                                check=lambda: None, max_model_steps=8)
    result = await run_harness(model, executable=NODE, script=SCRIPT, timeout=10)
    assert result['status'] == 'succeeded', result
    assert len(requests) == 3 and result['tool_executions'] == 0


@pytest.mark.asyncio
async def test_ignoring_final_step_budget_fails_without_executing_the_extra_call():
    require_core()
    requests, executed = [], []
    def handler(request):
        requests.append(json.loads(request.content))
        return calls_response([('read', str(len(requests)))])
    async def read(args):
        executed.append(args)
        return '7'
    model = HarnessModelSession(provider(handler), CONTEXT, [HarnessTool(schema('read'), validate, read)],
                                check=lambda: None, max_model_steps=2)
    result = await run_harness(model, executable=NODE, script=SCRIPT, timeout=10)
    assert result['status'] == 'failed'
    assert len(requests) == 2 and len(executed) == 1
    assert requests[-1]['tool_choice'] == 'none'
    assert any(item['code'] == 'tool_limit' for item in result['host_errors'])
