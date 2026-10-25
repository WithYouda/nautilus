import json

import httpx
import pytest

from app.generation_trace import GenerationRecorder
from app.generation_usage import usage_fields
from test_ai_conversations import authorize, configure_provider, create_task, make_client, read_sse, start_conversation


@pytest.mark.parametrize('protocol,event,expected', [
    ('openai_compatible', {'usage': {'prompt_tokens': 120, 'completion_tokens': 30, 'prompt_tokens_details': {'cached_tokens': 80}}}, {'input_tokens': 120, 'output_tokens': 30, 'cached_tokens': 80}),
    ('openai_compatible', {'usage': {'prompt_tokens': 120, 'completion_tokens': 30, 'prompt_cache_hit_tokens': 64}}, {'input_tokens': 120, 'output_tokens': 30, 'cached_tokens': 64}),
    ('openai_responses', {'response': {'usage': {'input_tokens': 120, 'output_tokens': 30, 'input_tokens_details': {'cached_tokens': 50}}}}, {'input_tokens': 120, 'output_tokens': 30, 'cached_tokens': 50}),
    ('anthropic', {'message': {'usage': {'input_tokens': 10, 'cache_creation_input_tokens': 50, 'cache_read_input_tokens': 100, 'output_tokens': 0}}}, {'input_tokens': 160, 'cached_tokens': 100, 'output_tokens': 0}),
    ('anthropic', {'usage': {'output_tokens': 25}}, {'output_tokens': 25}),
    ('google', {'usageMetadata': {'promptTokenCount': 120, 'cachedContentTokenCount': 60, 'candidatesTokenCount': 20, 'thoughtsTokenCount': 10}}, {'input_tokens': 120, 'cached_tokens': 60, 'output_tokens': 30}),
    ('openai_compatible', {'usage': {'prompt_tokens': True, 'completion_tokens': -1, 'prompt_tokens_details': 'invalid'}}, {}),
    ('openai_compatible', {'usage': {'prompt_tokens': 0, 'completion_tokens': 0}}, {'input_tokens': 0, 'output_tokens': 0}),
])
def test_reported_usage_has_protocol_correct_cache_and_unknown_semantics(protocol, event, expected):
    assert usage_fields(event, protocol) == expected


def test_request_updates_replace_cumulative_counts_and_do_not_count_tools_or_unknown_steps_as_zero():
    recorder = GenerationRecorder(lambda _: None)
    recorder.record_usage(1, {'input_tokens': 100, 'output_tokens': 2, 'cached_tokens': 80}, 1000)
    recorder.record_usage(1, {'output_tokens': 20}, 2000)
    recorder.record_usage(1, {}, 2100)
    recorder.record_usage(2, {}, 0)
    assert recorder.trace['usage']['input_tokens'] is None
    recorder.record_usage(2, {'input_tokens': 150, 'output_tokens': 30, 'cached_tokens': 100}, 900)
    assert recorder.trace['usage'] == {'input_tokens': 250, 'output_tokens': 50, 'cached_tokens': 180, 'generation_ms': 3000, 'requests': 2}
    recorder.finish('succeeded')
    recorder.record_usage(2, {'output_tokens': 999}, 10000)
    assert recorder.trace['usage']['output_tokens'] == 50


def test_stream_usage_is_saved_with_the_answer_and_not_as_answer_text(tmp_path):
    def handler(request):
        payload = json.loads(request.content)
        if not payload.get('stream'):
            return httpx.Response(200, json={'choices': [{'message': {'content': 'Synthetic title'}}]})
        assert payload['stream_options'] == {'include_usage': True}
        events = [
            {'choices': [{'delta': {'content': 'Only this is answer text.'}}]},
            {'choices': [{'delta': {}, 'finish_reason': 'stop'}]},
            {'choices': [], 'usage': {'prompt_tokens': 128, 'completion_tokens': 24, 'prompt_tokens_details': {'cached_tokens': 64}}},
        ]
        return httpx.Response(200, text=''.join('data: '+json.dumps(event)+'\n\n' for event in events)+'data: [DONE]\n\n')
    with make_client(tmp_path, handler) as client:
        authorize(client); configure_provider(client)
        conversation = start_conversation(client, create_task(client))
        sent = client.post(f'/api/ai/conversations/{conversation}/messages', json={'content': 'Synthetic usage question', 'client_message_id': 'usage-one'})
        assert sent.status_code == 202, sent.text
        events = read_sse(client, sent.json()['run']['id'])
        assert events[-1][0] == 'done'
        answer = client.get(f'/api/ai/conversations/{conversation}').json()['messages'][-1]
        assert answer['content'] == 'Only this is answer text.'
        usage = answer['generation_trace']['usage']
        assert usage['input_tokens'] == 128 and usage['cached_tokens'] == 64 and usage['output_tokens'] == 24
        assert usage['requests'] == 1 and usage['generation_ms'] >= 0
