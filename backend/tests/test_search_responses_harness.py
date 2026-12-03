import json

import httpx
import pytest

from app.generation_trace import GenerationRecorder
from app.response_text_clean import ResponseTextCleaner
from app.sync_snapshot_ext import _generation_part
from app.function_tools import ToolSession, ToolTurn
from app.native_providers import OpenAIResponsesProvider
from test_function_tools import cfg, sse
from test_harness_bridge import require_core
from test_harness_discussion_search import app_client
from test_ai_conversations import read_sse, start_conversation
from test_search_runtime import send


def test_responses_search_trace_and_clean_text_through_harness(tmp_path):
    require_core()
    deltas = ['甲 ci', 'te turn0v', 'iew0；乙\ue200ci', 'te\ue202turn12345', 'view()\ue201；']
    tail = '丙【1:2†source】。'
    source = {'url': 'https://source.example/a', 'title': '原文'}
    started = {'type': 'web_search_call', 'id': 'web1', 'status': 'in_progress'}
    done = {**started, 'status': 'completed', 'action': {'queries':['山', '海'], 'sources':[source]}}
    def handle(req):
        payload = json.loads(req.content)
        if not payload.get('stream'):
            return httpx.Response(200, json={'status':'completed', 'output':[{'type':'message',
                'content':[{'type':'output_text', 'text':'标题'}]}]})
        assert {'type':'web_search'} in payload['tools']
        assert any(t.get('name') == 'generate_image' for t in payload['tools'])
        assert 'web_search_call.action.sources' in payload['include']
        events = [('response.output_item.added', {'output_index':0, 'item':started}),
                  ('response.output_item.done', {'output_index':0, 'item':done})]
        events.extend(('response.output_text.delta', {'delta':delta}) for delta in deltas)
        message = {'type':'message','role':'assistant','content':[{'type':'output_text','text':''.join(deltas)+tail}]}
        events.append(('response.completed', {'response':{'status':'completed','output':[done,message]}}))
        return sse(*events)

    with app_client(tmp_path, handle) as client:
        assert client.put('/api/ai/provider', json={'display_name':'Responses', 'model':'model-test',
            'api_protocol':'openai_responses', 'base_url':'https://api.example.com/v1','api_key':'fake-key'}).is_success
        scope = start_conversation(client, None)
        run = send(client, scope, 'native-harness', {'mode':'native'})
        assert run.status_code == 202, run.text
        result = read_sse(client, run.json()['run']['id'])[-1][1]
        assert result['status'] == 'succeeded', result
        assert result['content'] == '甲 ；乙；丙。'
        assert client.get('/api/ai/conversations/'+scope).json()['messages'][-1]['content'] == result['content']
        part, = [p for p in result['generation_trace']['parts'] if p.get('name') == 'native_search']
        assert part['query'] == part['result']['query'] == '山、海'
        assert part['result']['items'] == [{**source,'favicon_url':'https://source.example/favicon.ico'}]


async def test_hosted_image_and_search_share_the_function_session():
    def handle(req):
        payload = json.loads(req.content)
        assert {t['type'] for t in payload['tools']} == {'web_search','function','image_generation'}
        item = {'type':'image_generation_call','id':'ig'}
        done = {**item, 'result':'mock image bytes', 'size':'1024x1024'}
        final = {**done, 'quality':'high'}
        return sse(('response.output_item.added',{'item':item, 'output_index':0}),
                   ('response.image_generation_call.in_progress',{'item_id':'ig', 'prompt':'画树'}),
                   ('response.image_generation_call.generating',{'output_index':0, 'revised_prompt':'一棵树'}),
                   ('response.image_generation_call.partial_image',{'item_id':'ig', 'partial_image_b64':'unpublished',
                                                                    'revised_prompt':'一棵绿树'}),
                   ('response.output_item.done',{'item':done, 'output_index':0}),
                   ('response.completed',{'response':{'status':'completed','output':[final]}}))
    provider = OpenAIResponsesProvider(cfg('openai_responses'), httpx.MockTransport(handle))
    updates = []
    recorder = GenerationRecorder(updates.append)
    provider.hosted_image_event = recorder.observe
    provider.image_tool_model = 'illustrator'
    provider.save_hosted_image = lambda _: '![image](/local.png)'
    session = ToolSession(provider, [{'role':'user','content':'画树'}])
    chunks = [c async for c in session.stream_turn([{'name':'generate_image', 'parameters':{'type':'object'}}])]
    assert isinstance(chunks[-1], ToolTurn)
    part, = recorder.trace['parts']
    running = [t['parts'][0]['call_args'] for t in updates if t['parts'][0]['status'] == 'running']
    assert [(args.get('prompt'), args.get('revised_prompt')) for args in running] == [
        (None, None), ('画树', None), ('画树', '一棵树'), ('画树', '一棵绿树')]
    assert 'unpublished' not in str(updates)
    assert _generation_part(part)['call_args'] == {'model':'illustrator','tool':'image_generation',
        'output_format':'png','prompt':'画树','size':'1024x1024','quality':'high','revised_prompt':'一棵绿树'}


@pytest.mark.parametrize('value,expected', [
    ('a \ue200entity\ue202secret\ue201 b', 'a  b'),
    ('甲cite turn123view()() turn1search2乙', '甲乙'),
    ('【1†source】【2：3†ref】正文', '正文'),
    ('Markdown **city** $x^2$\n`excite turn9view`。引用【图1】', 'Markdown **city** $x^2$\n`excite turn9view`。引用【图1】'),
])
def test_clean_every_delta_boundary(value, expected):
    for split in range(len(value)+1):
        cleaner = ResponseTextCleaner()
        assert cleaner.feed(value[:split])+cleaner.feed(value[split:])+cleaner.feed('',final=True) == expected


@pytest.mark.parametrize('kind', ['google', 'anthropic', 'openai_compatible'])
async def test_server_search_keeps_function_declarations_and_emits_its_query(kind):
    from app.providers import build_provider
    config = cfg(kind)
    if kind == 'openai_compatible':
        config.base_url = 'https://api.deepseek.com'
        config.model = 'deepseek-flash'

    def handle(req):
        payload = json.loads(req.content)
        if kind == 'google':
            assert {'googleSearch': {}} in payload['tools']
            assert payload['tools'][0]['functionDeclarations'][0]['name'] == 'generate_image'
            assert payload['toolConfig']['includeServerSideToolInvocations']
            call = {'toolType': 'GOOGLE_SEARCH_WEB', 'id': 'g1'}
            parts = [{'toolCall': {**call, 'args': {'query': '海'}}}, {'toolResponse': call}, {'text': '答'}]
            return sse(('', {'candidates': [{'content': {'parts': parts}, 'finishReason':'STOP'}]}))
        if kind == 'anthropic':
            assert [t['name'] for t in payload['tools']] == ['generate_image', 'web_search']
            return sse(('content_block_start', {'index':0, 'content_block':{
                'id':'c1', 'type':'server_tool_use','name':'web_search','input':{}}}),
                ('content_block_delta', {'index':0,'delta':{'type':'input_json_delta','partial_json':'{"query":"海"}'}}),
                ('content_block_stop', {'index':0}),
                ('content_block_start', {'index':1,'content_block':{'type':'web_search_tool_result',
                    'tool_use_id':'c1','content':[]}}),
                ('message_delta', {'delta':{'stop_reason':'end_turn'}}), ('message_stop', {}))
        assert {'type':'deepseek_web_search'} in payload['tools']
        assert payload['tools'][0]['function']['name'] == 'generate_image'
        call = {'type':'deepseek_web_search', 'status':'completed', 'arguments':{'query':'海'}}
        return sse(('', {'choices':[{'delta':{'content':'答','server_tool_calls':[{'calls':[call]}]},
                                    'finish_reason':'stop'}]}))
    session = ToolSession(build_provider(config, transport=httpx.MockTransport(handle)), [{'role':'user','content':'查'}])
    chunks = [c async for c in session.stream_turn([{'name':'generate_image','description':'画','parameters':{'type':'object'}}])]
    recorder = GenerationRecorder(lambda _: None)
    for chunk in chunks:
        if not isinstance(chunk, ToolTurn):
            recorder.observe(chunk)
    part, = [p for p in recorder.trace['parts'] if p.get('name') == 'native_search']
    assert part['query'] == part['result']['query'] == '海'
    assert part['status'] == 'succeeded'
