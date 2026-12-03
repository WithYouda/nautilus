import json
from types import SimpleNamespace

import httpx
import pytest

from app.function_tools import ToolSession, ToolTurn
from app.native_providers import AnthropicProvider, GoogleProvider, OpenAIResponsesProvider
from app.providers import OpenAICompatibleProvider, ProviderConfig, ProviderError


def cfg(kind):
    return SimpleNamespace(base_url="https://api.example.test/v1beta" if kind == "google" else "https://api.example.test/v1",
                           model="test", api_key="sk-private-test-secret", timeout_seconds=5, idle_timeout_seconds=5,
                           provider_kind=kind, web_search=True, max_output_tokens=64000)


def sse(*events):
    wire = "".join(f"event: {name}\ndata: {json.dumps(body)}\n\n" for name, body in events)
    # Complete Chat fixtures need both the model reason and transport terminal.
    # Incomplete/truncated fixtures deliberately retain their missing terminal.
    if any(any(choice.get("finish_reason") in {"stop", "tool_calls"} for choice in body.get("choices", []))
           for _, body in events):
        wire += "data: [DONE]\n\n"
    return httpx.Response(200, text=wire)


TOOL = {"name": "search", "description": "Search", "parameters": {"type": "object", "properties": {"q": {"type": "string"}}}}


async def collect(session, *, allow=True):
    return [item async for item in session.stream_turn([TOOL], allow_tools=allow)]


@pytest.mark.asyncio
@pytest.mark.parametrize('finish', ['stop', 'length'])
async def test_long_chat_stream_preserves_reasoning_and_provider_finish_reason(finish):
    # Reproduce the former event-count cutoff without calling a real model.
    count = 20_005
    delta = 'data: ' + json.dumps({'choices': [{'delta': {'reasoning_content': 'x'}}]}) + '\n\n'
    terminal = 'data: ' + json.dumps({'choices': [{'delta': {'content': 'answer'}, 'finish_reason': finish}]}) + '\n\n'
    requests = []
    def handler(request):
        requests.append(request)
        return httpx.Response(200, text=delta * count + terminal + 'data: [DONE]\n\n')
    provider = OpenAICompatibleProvider(ProviderConfig('https://provider.example.test/v1', 'test', 'test-key'),
                                        httpx.MockTransport(handler))
    session = ToolSession(provider, [{'role': 'user', 'content': 'test'}])
    emitted = []
    async def consume():
        async for item in session.stream_turn([TOOL]):
            emitted.append(item)
    if finish == 'length':
        with pytest.raises(ProviderError) as error:
            await consume()
        assert error.value.kind == 'output_truncated'
        assert not any(isinstance(item, ToolTurn) for item in emitted)
    else:
        await consume()
        assert isinstance(emitted[-1], ToolTurn)
        assert emitted[-1].completion == 'complete'
    assert ''.join(item.text for item in emitted if getattr(item, 'kind', None) == 'reasoning') == 'x' * count
    assert ''.join(item.text for item in emitted if getattr(item, 'kind', None) == 'content') == 'answer'
    assert len(requests) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("reasoning_delta", [
    {"reasoning_content": "think"}, {"reasoning": "think"},
    {"reasoning_content": None, "reasoning": "think"}, {"reasoning_content": "", "reasoning": "think"},
    {"reasoning_content": "think", "reasoning": "duplicate"},
])
async def test_chat_split_calls_and_deepseek_reasoning_roundtrip(reasoning_delta):
    requests = []
    def handler(request):
        body = json.loads(request.content)
        requests.append(body)
        if len(requests) == 1:
            return sse(("", {"choices": [{"delta": {**reasoning_delta, "tool_calls": [{"index": 0, "id": "call_", "function": {"name": "sea", "arguments": '{"q":'}}]}, "finish_reason": None}]}),
                       ("", {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "1", "function": {"name": "rch", "arguments": '"x"}'}}]}, "finish_reason": "tool_calls"}]}))
        return sse(("", {"choices": [{"delta": {"content": "answer"}, "finish_reason": "stop"}]}))
    session = ToolSession(OpenAICompatibleProvider(cfg("openai_compatible"), httpx.MockTransport(handler)), [{"role": "user", "content": "q"}])
    first = await collect(session)
    assert [item.text for item in first[:-1] if item.kind == "reasoning"] == ["think"]
    turn = first[-1]
    assert turn.calls[0].id == "call_1"
    assert turn.calls[0].arguments == '{"q":"x"}'
    session.append_results(turn, [{"call_id": "call_1", "content": "found"}])
    second = await collect(session)
    assert second[-1].calls == []
    assert requests[0]["tools"][0]["function"]["name"] == "search"
    assert requests[1]["messages"][-2]["reasoning_content"] == "think"
    assert requests[1]["messages"][-1] == {"role": "tool", "tool_call_id": "call_1", "content": "found"}


@pytest.mark.asyncio
async def test_responses_call_id_and_reasoning_item_roundtrip():
    requests = []
    reasoning = {"type": "reasoning", "id": "rs_1", "encrypted_content": "opaque"}
    function = {"type": "function_call", "id": "fc_1", "call_id": "call_1", "name": "search", "arguments": '{"q":"x"}'}
    def handler(request):
        requests.append(json.loads(request.content))
        if len(requests) == 1:
            return sse(responses_event("response.output_item.added", output_index=0, item={**reasoning, "encrypted_content": "initial"}),
                       ("response.reasoning_summary_text.delta", {"type": "response.reasoning_summary_text.delta", "delta": "summary"}),
                       ("response.output_item.done", {"type": "response.output_item.done", "output_index": 0, "item": reasoning}),
                       ("response.output_item.done", {"type": "response.output_item.done", "output_index": 1, "item": function}),
                       ("response.completed", {"type": "response.completed", "response": {"output": [reasoning, function]}}))
        return sse(("response.output_text.delta", {"type": "response.output_text.delta", "delta": "answer"}),
                   ("response.completed", {"type": "response.completed", "response": {"output": [{"type": "message", "content": [{"type": "output_text", "text": "answer"}]}]}}))
    session = ToolSession(OpenAIResponsesProvider(cfg("openai_responses"), httpx.MockTransport(handler)), [{"role": "user", "content": "q"}])
    first = await collect(session)
    assert first[0].kind == "reasoning"
    turn = first[-1]
    assert turn.calls[0].id == "call_1"
    session.append_results(turn, [{"call_id": "call_1", "content": "found"}])
    await collect(session)
    assert requests[0]["tools"][0]["strict"] is False
    assert requests[0]["store"] is False
    assert requests[1]["input"][-3] == reasoning
    assert requests[1]["input"][-1] == {"type": "function_call_output", "call_id": "call_1", "output": "found"}


def responses_event(kind, **body):
    return kind, {'type': kind, **body}


@pytest.mark.asyncio
@pytest.mark.parametrize('argument_stage', ['delta', 'arguments.done', 'item.done', 'added'])
@pytest.mark.parametrize('terminal_output', [None, 'sparse'])
async def test_responses_sparse_snapshots_reconcile_execution_and_native_history(argument_stage, terminal_output):
    native = {'type': 'function_call', 'id': 'fc_1', 'call_id': 'call_1',
              'name': 'search', 'arguments': '{"q":"x"}'}
    added = {**native, 'arguments': native['arguments'] if argument_stage == 'added' else ''}
    events = [responses_event('response.output_item.added', output_index=0, item=added)]
    if argument_stage == 'delta':
        # ID-only argument events must join the already indexed item.
        events.extend(responses_event('response.function_call_arguments.delta', item_id='fc_1', delta=part)
                      for part in ('{"q":', '"x"}'))
    elif argument_stage == 'arguments.done':
        events.append(responses_event('response.function_call_arguments.done', item_id='fc_1',
                                      arguments=native['arguments']))
    events.append(responses_event('response.output_item.done', output_index=0,
                                  item={'type': 'function_call', 'id': 'fc_1',
                                        'arguments': native['arguments'] if argument_stage == 'item.done' else ''}))
    events.append(responses_event('response.completed', response={
        'status': 'completed', **({'output': [{'type': 'function_call', 'id': 'fc_1', 'arguments': ''}]}
                                if terminal_output else {})}))
    requests = []
    def handler(request):
        requests.append(json.loads(request.content))
        return sse(*events) if len(requests) == 1 else sse(responses_event(
            'response.completed', response={'status': 'completed', 'output': []}))
    provider = OpenAIResponsesProvider(cfg('openai_responses'), httpx.MockTransport(handler))
    session = ToolSession(provider, [{'role': 'user', 'content': 'q'}])
    turn = (await collect(session))[-1]
    assert len(turn.calls) == 1
    assert (turn.calls[0].id, turn.calls[0].name, turn.calls[0].arguments) == ('call_1', 'search', native['arguments'])
    assert turn.continuation == [native]
    session.append_results(turn, [{'call_id': 'call_1', 'content': 'found'}])
    await collect(session)
    assert requests[1]['input'][-2:] == [native, {'type': 'function_call_output', 'call_id': 'call_1', 'output': 'found'}]
    saved = session.export_turn()
    restored = ToolSession(provider, [{'role': 'user', 'content': 'q'},
                                      {'role': 'assistant', 'content': 'answer', '_model_turn': saved},
                                      {'role': 'user', 'content': 'again'}])
    await collect(restored)
    assert requests[2]['input'][1:3] == requests[1]['input'][-2:]


@pytest.mark.asyncio
async def test_responses_interleaved_calls_bind_index_and_id_without_duplicate_execution():
    reasoning = {'type': 'reasoning', 'id': 'rs_1', 'encrypted_content': 'opaque'}
    first = {'type': 'function_call', 'id': 'fc_1', 'call_id': 'call_1', 'name': 'search', 'arguments': '{"q":"one"}'}
    second = {**first, 'id': 'fc_2', 'call_id': 'call_2', 'arguments': '{"q":"two"}'}
    events = [
        responses_event('response.output_item.done', output_index=0, item=reasoning),
        responses_event('response.function_call_arguments.delta', item_id='fc_2', delta='{"q":'),
        responses_event('response.function_call_arguments.delta', output_index=2, delta='"two"}'),
        responses_event('response.output_item.added', output_index=1, item={**first, 'arguments': ''}),
        responses_event('response.output_item.added', output_index=2, item={**second, 'arguments': ''}),
        responses_event('response.function_call_arguments.delta', output_index=1, item_id='fc_1', delta=first['arguments']),
        responses_event('response.function_call_arguments.done', output_index=2, item_id='fc_2', arguments=second['arguments']),
        responses_event('response.output_item.done', output_index=2, item=second),
        responses_event('response.completed', response={'status': 'completed', 'output': [
            {'type': 'reasoning', 'id': 'rs_1'}, {'id': 'fc_1'}, second]}),
    ]
    provider = OpenAIResponsesProvider(cfg('openai_responses'), httpx.MockTransport(lambda request: sse(*events)))
    session = ToolSession(provider, [{'role': 'user', 'content': 'q'}])
    turn = (await collect(session))[-1]
    assert [call.id for call in turn.calls] == ['call_1', 'call_2']
    assert [call.arguments for call in turn.calls] == [first['arguments'], second['arguments']]
    assert turn.continuation == [reasoning, first, second]
    session.append_results(turn, [{'call_id': 'call_2', 'content': 'two'}, {'call_id': 'call_1', 'content': 'one'}])
    assert session.request_history[-5:] == [reasoning, first, second,
        {'type': 'function_call_output', 'call_id': 'call_1', 'output': 'one'},
        {'type': 'function_call_output', 'call_id': 'call_2', 'output': 'two'}]


@pytest.mark.asyncio
async def test_responses_arguments_done_explicit_metadata_completes_sparse_item():
    events = [responses_event('response.function_call_arguments.done', item_id='fc_1', output_index=0,
                              name='search', call_id='call_1', arguments='{"q":"x"}'),
              responses_event('response.completed', response={'status': 'completed', 'output': [{'id': 'fc_1'}]})]
    provider = OpenAIResponsesProvider(cfg('openai_responses'), httpx.MockTransport(lambda request: sse(*events)))
    session = ToolSession(provider, [{'role': 'user', 'content': 'q'}])
    turn = (await collect(session))[-1]
    assert [(call.id, call.name, call.arguments) for call in turn.calls] == [('call_1', 'search', '{"q":"x"}')]
    assert turn.continuation == [{'type': 'function_call', 'id': 'fc_1', 'call_id': 'call_1', 'name': 'search', 'arguments': '{"q":"x"}'}]


@pytest.mark.asyncio
@pytest.mark.parametrize('snapshot_stage', ['arguments.done', 'item.done', 'completed'])
async def test_responses_complete_argument_snapshot_supplies_missing_suffix_deltas(snapshot_stage):
    native = {'type': 'function_call', 'id': 'fc_1', 'call_id': 'call_1', 'name': 'search', 'arguments': '{"q":"full"}'}
    events = [responses_event('response.output_item.added', output_index=0, item={**native, 'arguments': ''}),
              responses_event('response.function_call_arguments.delta', item_id='fc_1', delta='{"q":"fu')]
    if snapshot_stage == 'arguments.done':
        events.append(responses_event('response.function_call_arguments.done', item_id='fc_1', arguments=native['arguments']))
    elif snapshot_stage == 'item.done':
        events.append(responses_event('response.output_item.done', output_index=0, item=native))
    events.append(responses_event('response.completed', response={'status': 'completed', 'output': [
        native if snapshot_stage == 'completed' else {'id': 'fc_1'}]}))
    provider = OpenAIResponsesProvider(cfg('openai_responses'), httpx.MockTransport(lambda request: sse(*events)))
    session = ToolSession(provider, [{'role': 'user', 'content': 'q'}])
    turn = (await collect(session))[-1]
    assert len(turn.calls) == 1 and turn.calls[0].arguments == native['arguments']
    session.append_results(turn, [{'call_id': 'call_1', 'content': 'found'}])
    assert session.request_history[-2] == native


@pytest.mark.asyncio
@pytest.mark.parametrize('missing', ['call_id', 'name', 'arguments'])
async def test_responses_missing_required_field_reports_terminal_merge_and_never_admits_call(missing):
    native = {'type': 'function_call', 'id': 'fc_1', 'call_id': 'call_1',
              'name': 'search', 'arguments': '{"q":"private-argument"}'}
    del native[missing]
    response = sse(responses_event('response.output_item.added', output_index=0, item=native),
                   responses_event('response.completed', response={'status': 'completed', 'output': [{'id': 'fc_1'}]}))
    provider = OpenAIResponsesProvider(cfg('openai_responses'), httpx.MockTransport(lambda request: response))
    session = ToolSession(provider, [{'role': 'user', 'content': 'q'}])
    emitted = []
    with pytest.raises(ProviderError) as error:
        async for item in session.stream_turn([TOOL]):
            emitted.append(item)
    assert error.value.kind == 'protocol_error'
    assert missing in str(error.value) and 'response.completed 合并后' in str(error.value)
    assert 'private-argument' not in str(error.value) and 'sk-private-test-secret' not in str(error.value)
    assert session.pending_turn is None and not any(isinstance(item, ToolTurn) for item in emitted)
    assert session.request_history == [{'role': 'user', 'content': 'q'}]


@pytest.mark.asyncio
@pytest.mark.parametrize('conflict', ['call_id', 'name', 'arguments', 'item.id', 'output_index', 'duplicate_call_id',
                                    'arguments.done.name', 'arguments.done.call_id'])
async def test_responses_conflicting_fields_report_location_without_disclosing_values(conflict):
    private = 'private-conflicting-value'
    native = {'type': 'function_call', 'id': 'fc_1', 'call_id': 'call_1', 'name': 'search', 'arguments': '{"q":"x"}'}
    events = [responses_event('response.output_item.added', output_index=0, item=native)]
    if conflict.startswith('arguments.done.'):
        events.append(responses_event('response.function_call_arguments.done', item_id='fc_1',
                                      arguments=native['arguments'], **{conflict.rsplit('.', 1)[-1]: private}))
    elif conflict in {'call_id', 'name', 'arguments'}:
        value = json.dumps({'q': private}) if conflict == 'arguments' else private
        events.append(responses_event('response.output_item.done', output_index=0, item={**native, conflict: value}))
    elif conflict == 'item.id':
        events.append(responses_event('response.function_call_arguments.delta', output_index=0, item_id=private, delta='{}'))
    elif conflict == 'output_index':
        events.append(responses_event('response.function_call_arguments.done', output_index=1, item_id='fc_1', arguments=native['arguments']))
    else:
        events.append(responses_event('response.output_item.done', output_index=1, item={**native, 'id': private}))
    events.append(responses_event('response.completed', response={'status': 'completed'}))
    requests = []
    def handler(request):
        requests.append(request)
        return sse(*events)
    provider = OpenAIResponsesProvider(cfg('openai_responses'), httpx.MockTransport(handler))
    session = ToolSession(provider, [{'role': 'user', 'content': 'q'}])
    with pytest.raises(ProviderError) as error:
        await collect(session)
    assert error.value.kind == 'protocol_error'
    assert ('call_id' if conflict == 'duplicate_call_id' else conflict.rsplit('.', 1)[-1]) in str(error.value)
    assert 'response.' in str(error.value)
    assert private not in str(error.value) and 'sk-private-test-secret' not in str(error.value)
    assert len(requests) == 1 and session.pending_turn is None


@pytest.mark.asyncio
@pytest.mark.parametrize('failure', ['missing_identity', 'missing_terminal', 'invalid_json', 'delta_conflict'])
async def test_responses_unusable_argument_stream_reports_field_and_stage(failure):
    native = {'type': 'function_call', 'id': 'fc_1', 'call_id': 'call_1', 'name': 'search', 'arguments': ''}
    events = [responses_event('response.output_item.added', output_index=0, item=native)]
    arguments = '{"q":"private-argument"}'
    identity = {} if failure == 'missing_identity' else {'item_id': 'fc_1'}
    events.append(responses_event('response.function_call_arguments.delta', **identity,
                                  delta=arguments[:-1] if failure == 'invalid_json' else arguments))
    if failure == 'delta_conflict':
        events.append(responses_event('response.function_call_arguments.done', item_id='fc_1', arguments='{}'))
    if failure != 'missing_terminal':
        events.append(responses_event('response.completed', response={'status': 'completed'}))
    provider = OpenAIResponsesProvider(cfg('openai_responses'), httpx.MockTransport(lambda request: sse(*events)))
    session = ToolSession(provider, [{'role': 'user', 'content': 'q'}])
    with pytest.raises(ProviderError) as error:
        await collect(session)
    message = str(error.value)
    assert error.value.kind == 'protocol_error'
    assert ('response.completed' if failure == 'missing_terminal' else 'response.function_call_arguments.delta') in message
    assert ('output_index' if failure == 'missing_identity' else 'response.completed' if failure == 'missing_terminal' else 'arguments') in message
    assert 'private-argument' not in message and 'sk-private-test-secret' not in message
    assert session.pending_turn is None


@pytest.mark.asyncio
async def test_google_signature_and_function_response_id():
    requests = []
    def handler(request):
        requests.append(json.loads(request.content))
        if len(requests) == 1:
            return sse(("", {"candidates": [{"content": {"parts": [{"functionCall": {"id": "call_1", "name": "search", "args": {"q": "x"}}, "thoughtSignature": "opaque"}]}, "finishReason": "STOP"}]}))
        return sse(("", {"candidates": [{"content": {"parts": [{"text": "answer"}]}, "finishReason": "STOP"}]}))
    session = ToolSession(GoogleProvider(cfg("google"), httpx.MockTransport(handler)), [{"role": "user", "content": "q"}])
    turn = (await collect(session))[-1]
    session.append_results(turn, [{"call_id": "call_1", "content": "found"}])
    await collect(session)
    assert "functionDeclarations" in requests[0]["tools"][0]
    assert requests[1]["contents"][-2]["parts"][0]["thoughtSignature"] == "opaque"
    assert requests[1]["contents"][-1]["parts"][0]["functionResponse"]["id"] == "call_1"


@pytest.mark.asyncio
async def test_anthropic_thinking_signature_and_tool_result():
    requests = []
    def handler(request):
        requests.append(json.loads(request.content))
        if len(requests) == 1:
            return sse(("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": ""}}),
                       ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "think"}}),
                       ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "signature_delta", "signature": "opaque"}}),
                       ("content_block_start", {"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "id": "tool_1", "name": "search", "input": {}}}),
                       ("content_block_delta", {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": '{"q":"x"}'}}),
                       ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "tool_use"}}),
                       ("message_stop", {"type": "message_stop"}))
        return sse(("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
                   ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "answer"}}),
                   ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn"}}),
                   ("message_stop", {"type": "message_stop"}))
    session = ToolSession(AnthropicProvider(cfg("anthropic"), httpx.MockTransport(handler)), [{"role": "user", "content": "q"}])
    turn = (await collect(session))[-1]
    session.append_results(turn, [{"call_id": "tool_1", "content": "found"}])
    await collect(session)
    assert requests[0]["tools"][0]["input_schema"] == TOOL["parameters"]
    assert requests[1]["messages"][-2]["content"][0]["signature"] == "opaque"
    assert requests[1]["messages"][-1]["content"][0]["tool_use_id"] == "tool_1"


@pytest.mark.asyncio
@pytest.mark.parametrize("kind,cls", [("openai_compatible", OpenAICompatibleProvider), ("openai_responses", OpenAIResponsesProvider), ("google", GoogleProvider), ("anthropic", AnthropicProvider)])
async def test_disable_tools_wire(kind, cls):
    seen = []
    def handler(request):
        seen.append(json.loads(request.content))
        if kind == "openai_compatible":
            return sse(("", {"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]}))
        if kind == "openai_responses":
            return sse(("response.completed", {"type": "response.completed", "response": {"output": []}}))
        if kind == "google":
            return sse(("", {"candidates": [{"content": {"parts": [{"text": "ok"}]}, "finishReason": "STOP"}]}))
        return sse(("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": "ok"}}),
                   ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn"}}),
                   ("message_stop", {"type": "message_stop"}))
    session = ToolSession(cls(cfg(kind), httpx.MockTransport(handler)), [{"role": "user", "content": "q"}])
    output = await collect(session, allow=False)
    assert isinstance(output[-1], ToolTurn)
    if kind == "google":
        assert seen[0]["toolConfig"]["functionCallingConfig"]["mode"] == "NONE"
    elif kind == "anthropic":
        assert seen[0]["tool_choice"] == {"type": "none"}
    else:
        assert seen[0]["tool_choice"] == "none"


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["truncated", "oversize", "http_error"])
async def test_incomplete_or_bad_call_never_yields_turn(mode):
    def handler(request):
        if mode == "http_error":
            return httpx.Response(500, text="sk-private-test-secret")
        args = "x" * 20001 if mode == "oversize" else '{"q":"x"}'
        finish = "tool_calls" if mode == "oversize" else "length"
        return sse(("", {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_1", "function": {"name": "search", "arguments": args}}]}, "finish_reason": finish}]}))
    session = ToolSession(OpenAICompatibleProvider(cfg("openai_compatible"), httpx.MockTransport(handler)), [{"role": "user", "content": "q"}])
    emitted = []
    with pytest.raises(ProviderError) as error:
        async for item in session.stream_turn([TOOL]):
            emitted.append(item)
    assert not any(isinstance(item, ToolTurn) for item in emitted)
    assert "sk-private-test-secret" not in str(error.value)


@pytest.mark.asyncio
async def test_chat_export_restores_final_reasoning_and_empty_call_reasoning():
    seen = []
    def handler(request):
        body = json.loads(request.content)
        seen.append(body)
        if len(seen) == 1:
            return sse(("", {"choices": [{"delta": {"reasoning_content": "", "tool_calls": [{"index": 0, "id": "call_1", "function": {"name": "search", "arguments": '{"q":"x"}'}}]}, "finish_reason": "tool_calls"}]}))
        if len(seen) == 2:
            return sse(("", {"choices": [{"delta": {"reasoning_content": "final thought", "content": "final"}, "finish_reason": "stop"}]}))
        return sse(("", {"choices": [{"delta": {"content": "next"}, "finish_reason": "stop"}]}))
    provider = OpenAICompatibleProvider(cfg("openai_compatible"), httpx.MockTransport(handler))
    session = ToolSession(provider, [{"role": "user", "content": "q"}])
    turn = (await collect(session))[-1]
    session.append_results(turn, [{"call_id": "call_1", "content": "found"}])
    assert (await collect(session))[-1].calls == []
    assert seen[1]["messages"][-2]["reasoning_content"] == ""
    exported = session.export_turn()
    assert exported["messages"][-1]["reasoning_content"] == "final thought"
    restored = ToolSession(provider, [{"role": "user", "content": "q"},
                                      {"role": "assistant", "content": "final", "_model_turn": exported},
                                      {"role": "user", "content": "next?"}])
    await collect(restored)
    assert seen[2]["messages"][-2]["reasoning_content"] == "final thought"
    assert seen[2]["messages"][-4]["tool_calls"][0]["id"] == "call_1"
    assert restored.export_turn()["messages"][-1]["content"] == "next"


@pytest.mark.asyncio
async def test_responses_export_restores_final_encrypted_reasoning():
    seen = []
    reasoning = {"type": "reasoning", "id": "rs_final", "encrypted_content": "opaque-final"}
    final = {"type": "message", "id": "msg_final", "content": [{"type": "output_text", "text": "answer"}]}
    def handler(request):
        seen.append(json.loads(request.content))
        output = [reasoning, final] if len(seen) == 1 else []
        return sse(("response.completed", {"type": "response.completed", "response": {"output": output}}))
    provider = OpenAIResponsesProvider(cfg("openai_responses"), httpx.MockTransport(handler))
    session = ToolSession(provider, [{"role": "user", "content": "q"}])
    assert (await collect(session))[-1].calls == []
    saved = session.export_turn()
    assert saved["messages"][0] == reasoning
    restored = ToolSession(provider, [{"role": "user", "content": "q"},
                                      {"role": "assistant", "content": "answer", "_model_turn": saved},
                                      {"role": "user", "content": "again"}])
    await collect(restored)
    assert seen[1]["input"][1:3] == [reasoning, final]


@pytest.mark.asyncio
async def test_google_export_restores_signed_final_part():
    seen = []
    def handler(request):
        seen.append(json.loads(request.content))
        return sse(("", {"candidates": [{"content": {"parts": [{"text": "answer", "thoughtSignature": "signed"}]}, "finishReason": "STOP"}]}))
    provider = GoogleProvider(cfg("google"), httpx.MockTransport(handler))
    session = ToolSession(provider, [{"role": "user", "content": "q"}])
    await collect(session)
    saved = session.export_turn()
    restored = ToolSession(provider, [{"role": "user", "content": "q"},
                                      {"role": "assistant", "content": "answer", "_model_turn": saved},
                                      {"role": "user", "content": "again"}])
    await collect(restored)
    assert seen[1]["contents"][1]["parts"][0]["thoughtSignature"] == "signed"


@pytest.mark.asyncio
async def test_mismatched_marker_falls_back_to_clean_text():
    seen = []
    def handler(request):
        seen.append(json.loads(request.content))
        return sse(("", {"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]}))
    marker = {"provider_kind": "google", "model": "test", "base_url": "https://api.example.test/v1",
              "messages": [{"role": "model", "parts": [{"functionCall": {"name": "bad"}}]}]}
    session = ToolSession(OpenAICompatibleProvider(cfg("openai_compatible"), httpx.MockTransport(handler)),
                          [{"role": "assistant", "content": "plain", "_model_turn": marker, "reasoning_content": ""},
                           {"role": "user", "content": "q"}])
    await collect(session)
    assert seen[0]["messages"][0] == {"role": "assistant", "content": "plain", "reasoning_content": ""}


@pytest.mark.asyncio
async def test_anthropic_export_restores_final_thinking_signature():
    seen = []
    def handler(request):
        seen.append(json.loads(request.content))
        return sse(("content_block_start", {"type": "content_block_start", "index": 0,
                                            "content_block": {"type": "thinking", "thinking": "", "signature": ""}}),
                   ("content_block_delta", {"type": "content_block_delta", "index": 0,
                                            "delta": {"type": "thinking_delta", "thinking": "summary"}}),
                   ("content_block_delta", {"type": "content_block_delta", "index": 0,
                                            "delta": {"type": "signature_delta", "signature": "opaque"}}),
                   ("content_block_start", {"type": "content_block_start", "index": 1,
                                            "content_block": {"type": "text", "text": "answer"}}),
                   ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn"}}),
                   ("message_stop", {"type": "message_stop"}))
    provider = AnthropicProvider(cfg("anthropic"), httpx.MockTransport(handler))
    session = ToolSession(provider, [{"role": "user", "content": "q"}])
    await collect(session)
    saved = session.export_turn()
    restored = ToolSession(provider, [{"role": "user", "content": "q"},
                                      {"role": "assistant", "content": "answer", "_model_turn": saved},
                                      {"role": "user", "content": "again"}])
    await collect(restored)
    assert seen[1]["messages"][1]["content"][0] == {"type": "thinking", "thinking": "summary", "signature": "opaque"}


@pytest.mark.asyncio
async def test_replay_keeps_all_permitted_whole_turns_without_byte_truncation():
    import app.function_tools as function_tools

    older_native = [{"role": "assistant", "content": None,
                     "tool_calls": [{"id": "old_call", "type": "function",
                                     "function": {"name": "search", "arguments": '{"q":"old"}'}}]},
                    {"role": "tool", "tool_call_id": "old_call", "content": "old result"},
                    {"role": "assistant", "content": "old final", "reasoning_content": "old thought"}]
    recent_native = [{"role": "assistant", "content": None,
                      "tool_calls": [{"id": "new_call", "type": "function",
                                      "function": {"name": "search", "arguments": '{"q":"new"}'}}]},
                     {"role": "tool", "tool_call_id": "new_call", "content": "new result"},
                     {"role": "assistant", "content": "new final", "reasoning_content": "new thought"}]
    older_native[1]["content"] += "x" * (256 * 1024)
    base = {"provider_kind": "openai_compatible", "model": "test",
            "base_url": "https://api.example.test/v1"}
    messages = [{"role": "user", "content": "q1"},
                {"role": "assistant", "content": "old final", "reasoning_content": "old saved",
                 "_model_turn": {**base, "messages": older_native}},
                {"role": "user", "content": "q2"},
                {"role": "assistant", "content": "new final",
                 "_model_turn": {**base, "messages": recent_native}},
                {"role": "user", "content": "q3"}]
    seen = []
    def handler(request):
        seen.append(json.loads(request.content))
        return sse(("", {"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]}))
    provider = OpenAICompatibleProvider(cfg("openai_compatible"), httpx.MockTransport(handler))
    session = ToolSession(provider, messages)
    await collect(session)
    wire = seen[0]["messages"]
    assert [m["content"] for m in wire if m["role"] == "user"] == ["q1", "q2", "q3"]
    assert wire[1:4] == older_native
    assert wire[5:8] == recent_native
    assert not any("_model_turn" in m for m in wire)
    assert any(m.get("tool_call_id") == "old_call" for m in wire)


@pytest.mark.asyncio
async def test_responses_artifact_preview_is_readable_bounded_and_keeps_exact_tool_arguments():
    from app.generation_trace import GenerationRecorder
    from app.providers import ProviderChunk
    from app.sync_snapshot import export_run_snapshot

    html = '<button>试一试</button>\n' * 900
    args = json.dumps({'spec': {'html': html}, 'checks': [{'value': 'not in source'}]}, ensure_ascii=False)
    item = {'type':'function_call','id':'piece','call_id':'tool-1','name':'artifact_create','arguments':''}
    events = [responses_event('response.output_item.added', output_index=0, item=item),
              responses_event('response.function_call_arguments.delta', item_id='piece', delta=args[:120]),
              responses_event('response.function_call_arguments.done', item_id='piece', arguments=args),
              responses_event('response.completed', response={'status':'completed','output':[{**item,'arguments':args}]})]
    provider = OpenAIResponsesProvider(cfg('openai_responses'), transport=httpx.MockTransport(lambda _: sse(*events)))
    session = ToolSession(provider, [{'role':'user','content':'board'}])
    recorder = GenerationRecorder(lambda _: None)
    previews = []
    def preview(key, text, offset, name, spec):
        previews.append((offset, text))
        recorder.observe(ProviderChunk('artifact_code', json.dumps({'key':key,'text':text,'offset':offset})))
    session.on_code_preview = preview
    tools = [{**TOOL, 'name':'artifact_create'}]
    turns = [value async for value in session.stream_turn(tools, allow_tools=True)]
    assert session.preview.call_keys == {'tool-1': '0'}
    assert turns[-1].calls[0].arguments == args
    assert '<button>' in previews[0][1] and len(previews[0][1]) < 120
    offset, tail = previews[-1]
    assert offset > 0 and tail == html[offset:]
    recorder.finish('succeeded')
    assert export_run_snapshot({'generation_trace':recorder.trace})['generation_trace']['parts'] == recorder.trace['parts']
