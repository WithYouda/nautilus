"""Original Node loop through the actual four Python wire adapters, without paid APIs."""
import asyncio
import copy
import json
import os
from pathlib import Path

import httpx
import pytest

from app.harness_model import HarnessModelSession, HarnessTool, HarnessToolError
from app.harness_process import run_harness
from app.providers import ProviderConfig, ProviderError, build_provider

ROOT = Path(__file__).resolve().parents[2]
NODE = Path(os.environ.get('NAUTILUS_HARNESS_NODE', '/home/kingdom/.nvm/versions/node/v24.21.0/bin/node'))
SCRIPT = ROOT / 'experiments/harness-headless/bridge.mjs'
SCHEMA = {'name': 'read_piece_count', 'description': 'Read a synthetic board.',
          'parameters': {'type': 'object', 'properties': {'board': {'type': 'string'}},
                         'required': ['board'], 'additionalProperties': False}}
CONTEXT = [{'role': 'system', 'content': 'Frozen Nautilus context: preserve history.'},
           {'role': 'user', 'content': 'Read the board.'}]


def sse(events, *, done=False):
    wire = ''.join(f'event: {name}\ndata: {json.dumps(body)}\n\n' for name, body in events)
    if done:
        wire += 'data: [DONE]\n\n'
    return httpx.Response(200, text=wire)


def response(kind, *, call=True, bad_schema=False, unknown=False):
    args = {'board': 42 if bad_schema else 'fixture-board'}
    usage = {'prompt_tokens': 100, 'prompt_tokens_details': {'cached_tokens': 60}, 'completion_tokens': 20}
    if kind == 'openai_compatible':
        delta = {'reasoning_content': 'native thought', 'tool_calls': [
            {'index': 0, 'id': 'count-1', 'function': {'name': 'read_piece_count', 'arguments': json.dumps(args)}}
        ]} if call else {'content': 'There are 7 pieces.'}
        return sse([('', {'choices': [{'delta': delta, 'finish_reason': 'tool_calls' if call else None if unknown else 'stop'}],
                           'usage': usage})], done=True)
    if kind == 'openai_responses':
        items = [{'type': 'reasoning', 'id': 'rs-1', 'encrypted_content': 'opaque-signed-value'},
                 {'type': 'function_call', 'id': 'fc-1', 'call_id': 'count-1',
                  'name': 'read_piece_count', 'arguments': json.dumps(args)}] if call else [
                     {'type': 'message', 'content': [{'type': 'output_text', 'text': 'There are 7 pieces.'}]}]
        events = [('response.output_item.done', {'type': 'response.output_item.done', 'output_index': i, 'item': item})
                  for i, item in enumerate(items)]
        if not call:
            events.insert(0, ('response.output_text.delta', {'type': 'response.output_text.delta', 'delta': 'There are 7 pieces.'}))
        terminal = {'output': items, 'usage': {'input_tokens': 100, 'input_tokens_details': {'cached_tokens': 60}, 'output_tokens': 20}}
        if not unknown:
            terminal['status'] = 'completed'
        events.append(('response.completed', {'type': 'response.completed', 'response': terminal}))
        return sse(events)
    if kind == 'google':
        parts = [{'functionCall': {'id': 'count-1', 'name': 'read_piece_count', 'args': args},
                  'thoughtSignature': 'opaque-signed-value'}] if call else [{'text': 'There are 7 pieces.'}]
        return sse([('', {'candidates': [{'content': {'parts': parts}, 'finishReason': 'STOP'}],
                          'usageMetadata': {'promptTokenCount': 100, 'cachedContentTokenCount': 60,
                                            'candidatesTokenCount': 20, 'thoughtsTokenCount': 0, 'totalTokenCount': 120}})])
    events = [('message_start', {'type': 'message_start', 'message': {'usage': {
        'input_tokens': 40, 'cache_read_input_tokens': 60, 'cache_creation_input_tokens': 0, 'output_tokens': 0}}})]
    if call:
        events.extend([
            ('content_block_start', {'type': 'content_block_start', 'index': 0, 'content_block': {'type': 'thinking', 'thinking': ''}}),
            ('content_block_delta', {'type': 'content_block_delta', 'index': 0, 'delta': {'type': 'thinking_delta', 'thinking': 'native thought'}}),
            ('content_block_delta', {'type': 'content_block_delta', 'index': 0, 'delta': {'type': 'signature_delta', 'signature': 'opaque-signed-value'}}),
            ('content_block_stop', {'type': 'content_block_stop', 'index': 0}),
            ('content_block_start', {'type': 'content_block_start', 'index': 1, 'content_block': {
                'type': 'tool_use', 'id': 'count-1', 'name': 'read_piece_count', 'input': {}}}),
            ('content_block_delta', {'type': 'content_block_delta', 'index': 1, 'delta': {'type': 'input_json_delta', 'partial_json': json.dumps(args)}}),
            ('content_block_stop', {'type': 'content_block_stop', 'index': 1}),
        ])
    else:
        events.extend([
            ('content_block_start', {'type': 'content_block_start', 'index': 0, 'content_block': {'type': 'text', 'text': ''}}),
            ('content_block_delta', {'type': 'content_block_delta', 'index': 0, 'delta': {'type': 'text_delta', 'text': 'There are 7 pieces.'}}),
            ('content_block_stop', {'type': 'content_block_stop', 'index': 0}),
        ])
    events.extend([('message_delta', {'type': 'message_delta', 'delta': {'stop_reason': 'tool_use' if call else 'end_turn'},
                                     'usage': {'output_tokens': 20}}),
                   ('message_stop', {'type': 'message_stop'})])
    return sse(events)


def validate(args):
    if set(args) != {'board'} or not isinstance(args['board'], str):
        raise HarnessToolError('board must be a string')
    if args['board'] != 'fixture-board':
        raise HarnessToolError('Unknown board')


def make_session(kind, handler, *, execute=None, check=lambda: None, steps=5):
    config = ProviderConfig('https://provider.example.test/v1', 'fixture-model', 'never-forward-this-secret',
                            provider_kind=kind, timeout_seconds=10,
                            max_output_tokens=64000 if kind == 'anthropic' else None)
    provider = build_provider(config, transport=httpx.MockTransport(handler))
    async def read(args):
        return '7'
    return HarnessModelSession(provider, CONTEXT, [HarnessTool(SCHEMA, validate, execute or read)],
                               check=check, max_model_steps=steps)


def require_core():
    if not NODE.is_file() or not (SCRIPT.parent / 'node_modules/@deepseek-ai/dsh-agent-loop').is_dir():
        pytest.skip('Original-core integration needs the pinned npm dependencies and a tested Node runtime')


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['openai_compatible', 'openai_responses', 'google', 'anthropic'])
async def test_original_loop_preserves_native_tool_continuation(kind):
    require_core()
    requests = []
    def handler(request):
        requests.append(json.loads(request.content))
        assert request.headers.get('authorization') == 'Bearer never-forward-this-secret' if kind.startswith('openai') else True
        return response(kind, call=len(requests) == 1)
    session = make_session(kind, handler)
    chunks = []
    assert 'never-forward-this-secret' not in json.dumps(session.seed())
    result = await run_harness(session, executable=NODE, script=SCRIPT, on_chunk=chunks.append, timeout=10)
    assert result['status'] == 'succeeded', result
    assert result['text'] == 'There are 7 pieces.'
    assert result['model_steps'] == 2 and result['tool_executions'] == 1
    assert len(requests) == 2
    assert 'never-forward-this-secret' not in json.dumps(result) + json.dumps(chunks)
    assert 'opaque-signed-value' not in json.dumps(chunks), 'Native replay blocks stay in Python'
    second = requests[1]
    if kind == 'openai_compatible':
        assert second['messages'][0] == CONTEXT[0]
        assert second['messages'][-2]['reasoning_content'] == 'native thought'
        assert second['messages'][-1] == {'role': 'tool', 'tool_call_id': 'count-1', 'content': '7'}
    elif kind == 'openai_responses':
        assert second['input'][-3]['encrypted_content'] == 'opaque-signed-value'
        assert second['input'][-2]['id'] == 'fc-1' and second['input'][-2]['call_id'] == 'count-1'
        assert second['input'][-1] == {'type': 'function_call_output', 'call_id': 'count-1', 'output': '7'}
    elif kind == 'google':
        assert second['contents'][-2]['parts'][0]['thoughtSignature'] == 'opaque-signed-value'
        assert second['contents'][-1]['parts'][0]['functionResponse']['id'] == 'count-1'
    else:
        assert second['messages'][-2]['content'][0]['signature'] == 'opaque-signed-value'
        assert second['messages'][-1]['content'][0]['tool_use_id'] == 'count-1'
    assert len(result['usage']) == 2
    assert all(step['prompt_tokens'] == 100 and step['output_tokens'] == 20 for step in result['usage'])
    usage = [chunk['usage'] for chunk in chunks if chunk['type'] == 'usage']
    assert len(usage) == 2 and all(row['inputTokens'] == 40 and row['cacheReadTokens'] == 60 for row in usage)


@pytest.mark.asyncio
async def test_schema_error_reaches_model_without_invalid_tool_execution():
    require_core()
    requests = []
    def handler(request):
        requests.append(json.loads(request.content))
        return response('openai_compatible', call=len(requests) < 3, bad_schema=len(requests) == 1)
    session = make_session('openai_compatible', handler)
    result = await run_harness(session, executable=NODE, script=SCRIPT, timeout=10)
    assert result['status'] == 'succeeded', result
    assert result['model_steps'] == 3 and result['tool_executions'] == 1
    assert requests[1]['messages'][-1]['content'].startswith('Error:')


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['openai_compatible', 'openai_responses'])
async def test_unknown_completion_cannot_be_reported_as_success(kind):
    require_core()
    session = make_session(kind, lambda request: response(kind, call=False, unknown=True))
    result = await run_harness(session, executable=NODE, script=SCRIPT, timeout=10)
    assert result['status'] == 'failed'
    assert result['tool_executions'] == 0
    assert result['host_errors'] == [{'operation': 'model', 'code': 'invalid_response',
                                       'message': '提供方没有明确确认本轮响应结束', 'step': 1}]


@pytest.mark.asyncio
async def test_cancel_drains_active_host_tool_and_stops_next_request():
    require_core()
    cancel = asyncio.Event()
    stopped = False
    async def tool(args):
        nonlocal stopped
        cancel.set()
        try:
            await asyncio.Future()
        finally:
            stopped = True
    session = make_session('openai_compatible', lambda request: response('openai_compatible'), execute=tool)
    result = await run_harness(session, executable=NODE, script=SCRIPT, cancel=cancel, timeout=10)
    assert result['status'] == 'canceled', result
    assert stopped and result['model_steps'] == 1 and result['tool_executions'] == 1


@pytest.mark.asyncio
async def test_cancel_closes_live_provider_stream_and_retains_partial_text():
    require_core()
    cancel = asyncio.Event()
    closed = False
    class SlowStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'data: {"choices":[{"delta":{"content":"partial"},"finish_reason":null}]}\n\n'
            await asyncio.Future()
        async def aclose(self):
            nonlocal closed
            closed = True
    session = make_session('openai_compatible', lambda request: httpx.Response(200, stream=SlowStream()))
    visible = []
    def observe(chunk):
        if chunk['type'] == 'text-delta':
            visible.append(chunk['text'])
            cancel.set()
    result = await run_harness(session, executable=NODE, script=SCRIPT, cancel=cancel,
                               on_chunk=observe, timeout=10)
    assert result['status'] == 'canceled', result
    assert closed and visible == ['partial'] and result['model_steps'] == 1


@pytest.mark.asyncio
async def test_canceled_before_start_makes_no_provider_request():
    require_core()
    cancel = asyncio.Event()
    cancel.set()
    requests = []
    def handler(request):
        requests.append(request)
        return response('openai_compatible', call=False)
    session = make_session('openai_compatible', handler)
    result = await run_harness(session, executable=NODE, script=SCRIPT, cancel=cancel, timeout=10)
    assert result['status'] == 'canceled', result
    assert requests == [] and result['model_steps'] == 0


@pytest.mark.asyncio
async def test_truncated_provider_output_is_not_a_successful_answer():
    require_core()
    session = make_session('openai_compatible', lambda request: sse([('', {
        'choices': [{'delta': {'content': 'partial'}, 'finish_reason': 'length'}]})], done=True))
    visible = []
    result = await run_harness(session, executable=NODE, script=SCRIPT, on_chunk=visible.append, timeout=10)
    assert result['status'] == 'failed'
    assert result['host_errors'] == [{'operation': 'model', 'code': 'output_truncated',
                                       'message': '提供方输出达到长度上限，结果不完整', 'step': 1}]
    assert any(chunk.get('text') == 'partial' for chunk in visible)


@pytest.mark.asyncio
async def test_revoke_scope_prevents_tool_result_and_next_provider_request():
    require_core()
    revoked = False
    requests = []
    def check():
        if revoked:
            raise ProviderError('Scope revoked', kind='permission')
    async def tool(args):
        nonlocal revoked
        revoked = True
        return 'PRIVATE_TOOL_DATA'
    def handler(request):
        requests.append(request)
        return response('openai_compatible')
    session = make_session('openai_compatible', handler, execute=tool, check=check)
    result = await run_harness(session, executable=NODE, script=SCRIPT, timeout=10)
    assert result['status'] == 'failed'
    assert len(requests) == 1
    assert 'PRIVATE_TOOL_DATA' not in json.dumps(result)


def canonical_input():
    return {'provider': 'nautilus', 'model': 'fixture-model', 'tools': [copy.deepcopy(SCHEMA)],
            'messages': [{'id': 'input-1', 'role': 'user', 'content': [{'type': 'text', 'text': 'Read the board.'}],
                          'source': {'kind': 'user'}}]}


@pytest.mark.asyncio
@pytest.mark.parametrize('mutation', ['edit_prefix', 'new_system', 'forged_result', 'old_step'])
async def test_context_or_outcome_mutations_are_rejected_before_next_request(mutation):
    requests = []
    def handler(request):
        requests.append(request)
        return response('openai_compatible')
    session = make_session('openai_compatible', handler)
    initial = canonical_input()
    try:
        events = [event async for event in session.model_events(initial)]
        outcome = await session.execute_tool({'call_id': 'count-1', 'name': 'read_piece_count',
                                               'arguments': {'board': 'fixture-board'}})
        request = copy.deepcopy(initial)
        request['messages'].extend([
            {'id': 'answer-1', 'role': 'assistant', 'content': [e['block'] for e in events if e['type'] == 'block-end'],
             'source': {'kind': 'model', 'provider': 'nautilus', 'model': 'fixture-model', 'replayState': events[-1]['replayState']}},
            {'id': 'result-1', 'role': 'tool', 'toolCallId': 'count-1',
             'content': [{'type': 'text', 'text': outcome['content']}], 'source': {'kind': 'tool', 'callId': 'count-1'}},
        ])
        if mutation == 'edit_prefix':
            request['messages'][0]['content'][0]['text'] = 'Changed input'
        elif mutation == 'new_system':
            request['messages'].insert(1, {'role': 'system', 'content': [{'type': 'text', 'text': 'New rules'}]})
        elif mutation == 'forged_result':
            request['messages'][-1]['content'][0]['text'] = '999'
        else:
            request['messages'][-2]['source']['replayState']['response']['step_ref'] = 'old-step'
        with pytest.raises(ProviderError) as error:
            _ = [event async for event in session.model_events(request)]
        assert error.value.kind == 'harness_protocol'
        assert len(requests) == 1
    finally:
        session.close()


@pytest.mark.asyncio
async def test_original_core_process_does_not_inherit_provider_environment(tmp_path, monkeypatch):
    require_core()
    monkeypatch.setenv('N06_API_KEY', 'synthetic-environment-check')
    entry = tmp_path / 'check-environment.mjs'
    entry.write_text("if (process.env.N06_API_KEY) process.exit(12);\n" + f"await import({json.dumps(SCRIPT.as_uri())});")
    session = make_session('openai_compatible', lambda request: response('openai_compatible', call=False))
    result = await run_harness(session, executable=NODE, script=entry, timeout=10)
    assert result['status'] == 'succeeded', result


@pytest.mark.asyncio
@pytest.mark.parametrize('failure,kind,reason', [
    ('length', 'output_truncated', '输出长度上限'),
    ('eof', 'protocol_error', '流式响应未正常结束'),
    ('args', 'protocol_error', '工具参数不是完整有效的 JSON'),
    ('disconnect', 'network_error', 'ReadError'),
])
async def test_second_responses_request_explains_failure_after_tools(failure, kind, reason):
    from app.harness_stream import harness_stream
    require_core()
    requests = []
    def handler(request):
        requests.append(1)
        if len(requests) == 1:
            return response('openai_responses', call=True)
        if failure == 'disconnect':
            raise httpx.ReadError('private fixture detail')
        events = [('response.reasoning_text.delta', {'type': 'response.reasoning_text.delta', 'delta': '思考'})]
        if failure == 'length':
            events.append(('response.incomplete', {'response': {'status': 'incomplete',
                'incomplete_details': {'reason': 'max_output_tokens'}}}))
        if failure == 'args':
            events.append(('response.completed', {'response': {'status': 'completed', 'output': [
                {'type': 'function_call', 'call_id': 'bad', 'name': 'read_piece_count', 'arguments': '{"secret-fixture":'}]}}))
        return sse(events)
    session = make_session('openai_responses', handler)
    session.close()
    with pytest.raises(ProviderError) as caught:
        async for _ in harness_stream(session.provider, CONTEXT, executable=NODE, script=SCRIPT, check=lambda: None,
                                      max_model_steps=5, tools=list(session.tools.values())):
            pass
    assert caught.value.kind == kind and reason in str(caught.value)
    assert str(caught.value).startswith(f'第 {len(requests)} 次模型请求')
    assert 'private fixture' not in str(caught.value) and 'secret-fixture' not in str(caught.value)
