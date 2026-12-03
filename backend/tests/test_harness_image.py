"""Real harness calls, selected Images endpoint and durable local originals, all offline."""
import asyncio
import base64
import json
import threading
from dataclasses import replace

import httpx
import pytest

from app.sync_snapshot_ext import _generation_part
from app.dependencies import current_identity
from app.harness_model import StructuredToolError
from app.harness_process import run_harness
from app.sync_registry import SyncRegistryError, prepare_setting_export, validate_settings_coverage
from test_ai_conversations import create_task, read_sse, start_conversation
from test_function_tools import sse
from test_harness_bridge import NODE, SCRIPT, make_session, require_core, response as model_response
from test_harness_discussion_search import BASE, SearchProvider, app_client, finish, post, saved, submitted_discussion
from test_learning_verifications import IDENTITY
from test_material_file_inputs import image_bytes
from test_search_runtime import answer_chunk, chat_stream, send


SETTINGS = '/api/ai/image-generation-model'
PROMPT = '画一条数轴'
MODEL = 'custom-illustrator'


def select_model(client):
    options = {'name': 'Illustrator', 'type': 'image', 'inputs': ['text'], 'outputs': ['image'], 'abilities': [],
               'route': {'url': 'https://images.example/v1', 'key': 'image-test-key', 'protocol': 'openai_compatible'}}
    provider = post(client, '/api/ai/providers', {
        'display_name': '图像工作室', 'base_url': 'https://other.example/v1', 'model': MODEL,
        'api_key': 'unused-provider-key', 'connection_settings': {'model_options': {MODEL: options}},
    })['provider']
    selection = {'provider_profile_id': provider['id'], 'provider_model_id': provider['models'][0]['id']}
    assert client.put(SETTINGS, json={**selection, 'provider_model_id': 'not-an-owned-row'}).is_client_error
    result = client.put(SETTINGS, json=selection)
    assert result.is_success and result.json() == client.get(SETTINGS).json() == selection
    return selection


@pytest.mark.parametrize('scenario', ['local_success', 'local_failure', 'no_local_model', 'no_harness', 'hosted_off'])
def test_responses_image_route_in_the_same_run(tmp_path, scenario):
    require_core()
    encoded = base64.b64encode(image_bytes()).decode()
    model_steps, image_calls = [], []
    immediate_hosted = scenario in {'no_local_model', 'no_harness'}

    def handle(request):
        body = json.loads(request.content)
        if request.url.host == 'images.example':
            image_calls.append(body['prompt'])
            if scenario == 'local_success':
                return httpx.Response(200, json={'data': [{'b64_json': encoded}]})
            return httpx.Response(503)
        if not body.get('stream'):
            return httpx.Response(200, json={'output_text': '图片'})
        hosted = any(tool['type'] == 'image_generation' for tool in body['tools'])
        model_steps.append(hosted)
        if len(model_steps) == 1 and not immediate_hosted:
            assert any(tool.get('name') == 'generate_image' for tool in body['tools'])
            item = {'type':'function_call', 'id':'fc', 'call_id':'img', 'name':'generate_image',
                    'arguments':json.dumps({'prompt':PROMPT})}
        elif hosted:
            assert body.get('tool_choice') != 'none'
            if scenario == 'local_failure':
                receipt = json.loads(next(i['output'] for i in body['input'] if i.get('type') == 'function_call_output'))
                assert receipt['code'] == 'image_provider_error' and 'image_generation' in receipt['message']
            item = {'type':'image_generation_call', 'id':'ig', 'status':'completed', 'result':encoded}
        else:
            receipt = json.loads(next(i['output'] for i in body['input'] if i.get('type') == 'function_call_output'))
            reply = receipt['markdown'] if receipt['ok'] else '图片生成失败。'
            item = {'type':'message', 'role':'assistant', 'content':[{'type':'output_text', 'text':reply}]}
        return sse(('response.completed', {'response':{'status':'completed', 'output':[item]}}))

    with app_client(tmp_path, handle) as client:
        if scenario != 'no_local_model':
            select_model(client)
        assert client.put('/api/ai/provider', json={'display_name':'Responses', 'model':'astra',
            'api_protocol':'openai_responses', 'base_url':'https://chat.example/v1','api_key':'test-chat'}).is_success
        assert client.put('/api/ai/hosted-tools', json={'image_generation': scenario != 'hosted_off',
                          'image_model':'hosted-illustrator'}).is_success
        # Image-only harness configuration exercises the smallest supported step budget.
        manager = client.app.state.ai_runs
        manager.harness = None if scenario == 'no_harness' else replace(manager.harness, adapter_version=25, checker=None)
        scope = start_conversation(client, None)
        run = send(client, scope, 'draw', {'mode':'off'})
        result = read_sse(client, run.json()['run']['id'])[-1][1]
        assert result['status'] == 'succeeded', result
        assert model_steps == ([True] if immediate_hosted else [False, scenario == 'local_failure'])
        assert image_calls == ([] if immediate_hosted else [PROMPT])
        parts = [p for p in result['generation_trace']['parts'] if p.get('name') == 'generate_image']
        expected = {'no_local_model':['succeeded'], 'no_harness':['succeeded'], 'local_success':['succeeded'],
                    'local_failure':['failed','succeeded'], 'hosted_off':['failed']}[scenario]
        assert [p['status'] for p in parts] == expected
        assert result['content'].count('![生成图片]') == int(scenario != 'hosted_off')


@pytest.mark.parametrize(('scope', 'scenario', 'search_mode'), [
    ('conversation', 'unconfigured', 'off'), ('conversation', 'success', 'off'), ('discussion', 'success', 'off'),
    ('conversation', 'success', 'native'), ('discussion', 'success', 'native'),
    ('discussion', 'provider_error', 'off'), ('conversation', 'invalid_image', 'off'),
])
def test_image_function_continues_into_an_answer(tmp_path, scope, scenario, search_mode):
    require_core()
    raw = image_bytes()
    outbound, receipts = [], []
    cleared = []
    prepare_discussion = SearchProvider()

    def provider(request):
        body = json.loads(request.content)
        if request.url.host == 'images.example':
            assert request.url.path == '/v1/images/generations'
            assert request.headers['authorization'] == 'Bearer image-test-key'
            assert body == {'model': MODEL, 'prompt': PROMPT, 'n': 1}
            outbound.append(body)
            if scenario == 'provider_error':
                return httpx.Response(503, json={'error': 'sensitive upstream detail'})
            output = base64.b64encode(raw if scenario == 'success' else b'invalid').decode()
            return httpx.Response(200, json={'data': [{'b64_json': output, 'revised_prompt': '修订数轴'}]})
        assert request.url.host == 'api.example.com'
        if not body.get('stream'):
            if scope == 'discussion':
                return prepare_discussion(request)
            return httpx.Response(200, json={'choices': [{'message': {'content': 'Title'}}]})
        if cleared:
            history = json.dumps(body['messages'], ensure_ascii=False)
            assert PROMPT not in history and cleared[0] not in history and base64.b64encode(raw).decode() not in history
            assert not any(message['role'] == 'tool' for message in body['messages'])
            return httpx.Response(200, text=chat_stream(answer_chunk('新对话')))
        results = [message for message in body['messages'] if message['role'] == 'tool']
        if not results:
            assert any(tool['function']['name'] == 'generate_image' for tool in body['tools'])
            assert not any(tool['type'] == 'deepseek_web_search' for tool in body['tools'])
            # Repeated model calls may use different wire IDs for the same paid request.
            count = 2 if scenario in {'success', 'provider_error'} else 1
            calls = [{'index': i, 'id': f'img-{i}', 'type': 'function',
                      'function': {'name': 'generate_image', 'arguments': json.dumps({'prompt': PROMPT})}}
                     for i in range(count)]
            return httpx.Response(200, text=chat_stream({'delta': {'tool_calls': calls}, 'finish_reason': 'tool_calls'}))
        receipts.extend(json.loads(message['content']) for message in results)
        first = receipts[0]
        reply = first['markdown'] if first['ok'] else '我可以用文字说明数轴。'
        return httpx.Response(200, text=chat_stream(answer_chunk(reply)))

    with app_client(tmp_path, provider) as client:
        empty = {'provider_profile_id': None, 'provider_model_id': None}
        assert client.get(SETTINGS).json() == empty
        if scenario != 'unconfigured':
            select_model(client)
        if scenario == 'success':
            updated = client.put('/api/ai/provider', json={'display_name':'DeepSeek',
                'base_url':'https://api.example.com/v1', 'model':'deepseek-chat', 'api_key':'synthetic-key'})
            assert updated.is_success, updated.text
        if scope == 'conversation':
            scope_id = start_conversation(client, create_task(client))
            run = send(client, scope_id, 'image', {'mode': search_mode})
            done = read_sse(client, run.json()['run']['id'])[-1][1]
            answer = client.get(f'/api/ai/conversations/{scope_id}').json()['messages'][-1]['content']
        else:
            _, scope_id = submitted_discussion(client)
            turn_id = post(client, BASE + f'/discussions/{scope_id}/messages',
                           {'content': '请画一条数轴', 'request_key': 'image', 'search': {'mode': search_mode}})['turns'][-1]['id']
            finish(client, scope_id, turn_id)
            done, _, _ = saved(client, scope_id, turn_id)
            answer = done['assistant_content']
        assert done['status'] == 'succeeded', done
        parts = [part for part in done['generation_trace']['parts'] if part.get('name') == 'generate_image']
        assert len(parts) == len(receipts) > 0
        assert all(_generation_part(part)['label'] == '生成图片' for part in parts)
        assert len(outbound) == int(scenario != 'unconfigured')
        material_path = f'/api/materials/{scope}/{scope_id}'
        versions = client.get(material_path).json()['versions']
        if scenario == 'success':
            assert all(part['call_args'] == {'prompt': PROMPT, 'model': MODEL, 'revised_prompt': '修订数轴'} for part in parts)
            if search_mode == 'native':
                assert done['search_trace']['status'] == 'not_used'
            assert len(versions) == 1 and len(receipts) == 2 and receipts[0] == receipts[1]
            image = receipts[0]
            assert image['provider'] == '图像工作室' and image['model'] == MODEL
            assert image['version_id'] == versions[0]['id']
            assert image['markdown'] == answer and all(part['status'] == 'succeeded' for part in parts)
            assert client.get(material_path + '/versions/' + image['version_id'] + '/original').content == raw
            if scope == 'conversation':
                assert client.delete('/api/ai/conversations/' + scope_id).is_success
                assert client.get(material_path + '/versions/' + image['version_id'] + '/original').status_code == 404
                cleared.append(image['version_id'])
                next_scope = start_conversation(client, create_task(client))
                next_run = send(client, next_scope, 'after-clear')
                assert read_sse(client, next_run.json()['run']['id'])[-1][1]['status'] == 'succeeded'
                assert client.get('/api/ai/conversations/' + next_scope).json()['messages'][-1]['content'] == '新对话'
        else:
            assert versions == [] and all(part['status'] == 'failed' for part in parts)
            assert answer == '我可以用文字说明数轴。' and all(result['ok'] is False for result in receipts)
            assert receipts[0]['code'] == {'unconfigured': 'image_model_not_configured',
                'provider_error': 'image_provider_error', 'invalid_image': 'image_result_invalid'}[scenario]
            if scenario == 'provider_error':
                assert receipts[1]['code'] == 'external_outcome_unconfirmed'
                assert 'sensitive upstream detail' not in str(receipts)
        assert client.put(SETTINGS, json=empty).json() == empty


def test_image_selection_is_owner_scoped_and_cancel_cannot_publish_a_late_image(tmp_path):
    require_core()
    started = threading.Event()

    async def provider(request):
        if request.url.host == 'images.example':
            started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                # A late transport response must still pass the run's live guard before storage.
                return httpx.Response(200, json={'data': [{'b64_json': base64.b64encode(image_bytes()).decode()}]})
        body = json.loads(request.content)
        if body.get('stream'):
            call = {'index': 0, 'id': 'image-cancel', 'type': 'function',
                    'function': {'name': 'generate_image', 'arguments': json.dumps({'prompt': PROMPT})}}
            return httpx.Response(200, text=chat_stream({'delta': {'tool_calls': [call]}, 'finish_reason': 'tool_calls'}))
        return httpx.Response(200, json={'choices': [{'message': {'content': 'Title'}}]})

    with app_client(tmp_path, provider) as client:
        selection = select_model(client)
        client.app.dependency_overrides[current_identity] = lambda: {**IDENTITY, 'id': 'other-owner'}
        assert client.get(SETTINGS).json()['provider_profile_id'] is None
        assert client.put(SETTINGS, json=selection).is_client_error
        client.app.dependency_overrides[current_identity] = lambda: IDENTITY
        scope_id = start_conversation(client, create_task(client))
        run_id = send(client, scope_id, 'cancel-image').json()['run']['id']
        assert started.wait(6)
        assert client.delete('/api/ai/conversations/' + scope_id).status_code == 409
        assert client.post(f'/api/ai/runs/{run_id}/cancel').is_success
        assert read_sse(client, run_id)[-1][1]['status'] == 'canceled'
        assert client.get(f'/api/materials/conversation/{scope_id}').json()['versions'] == []


@pytest.mark.parametrize('kind', ['google', 'anthropic'])
async def test_structured_tool_error_sets_native_error_and_continues(kind):
    require_core()
    requests = []
    def model(request):
        requests.append(json.loads(request.content))
        return model_response(kind, call=len(requests) == 1)
    async def unavailable(_):
        raise StructuredToolError('image_model_not_configured', '尚未配置生图模型。')
    session = make_session(kind, model, execute=unavailable)
    result = await run_harness(session, executable=NODE, script=SCRIPT, timeout=10)
    assert result['status'] == 'succeeded' and len(requests) == 2
    if kind == 'google':
        content = requests[1]['contents'][-1]['parts'][0]['functionResponse']['response']['error']
    else:
        native = requests[1]['messages'][-1]['content'][0]
        assert native['is_error'] is True
        content = native['content']
    assert json.loads(content)['code'] == 'image_model_not_configured'


def test_image_model_selection_is_device_local():
    key = 'image-generation-model:test-owner'
    selection = {'provider_profile_id': 'local-provider', 'provider_model_id': 'local-model'}
    assert validate_settings_coverage('credential_store', {key: selection.keys()}).setting_fields == 2
    with pytest.raises(SyncRegistryError, match='excluded_export_setting'):
        prepare_setting_export('credential_store', key, selection)
