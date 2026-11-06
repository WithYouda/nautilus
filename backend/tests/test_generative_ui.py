import asyncio
import json
import threading
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from app.generative_ui import GenerativeUIError, validate_content
from app.interactive_learning import definitions, bind_attempt, InteractiveError
from app.providers import ProviderError
from app.sync_snapshot import export_run_snapshot, SyncSnapshotError
from app.initial_import_settings import export_initial_import_settings
from app.sync_registry import validate_settings_coverage
from test_ai_conversations import authorize, configure_provider, identity_id, make_client, streaming_handler
from test_teaching_output_runtime import StructuredTeachingProvider, new_chat, send, proposal


EXAMPLES = Path(__file__).resolve().parents[2] / 'examples' / 'interactive-learning'
FAKE_JEV_KEY = 'synthetic-jev-key-for-test'


def board():
    return json.loads((EXAMPLES / 'generated-board.json').read_text())


def answer_body():
    return '点击棋盘就可以开始。\n```open-generative-ui\n' + json.dumps(board(), ensure_ascii=False) + '\n```'


def jev_choice(choice='interactive_diagram'):
    return {'answers': {'visualization': {'type': 'choice', 'choice': choice, 'confidence': .95, 'probabilities': {choice: .95}}}}


def test_settings_are_owner_scoped_masked_and_never_import_execution_or_credentials(tmp_path):
    with make_client(tmp_path, streaming_handler) as client:
        authorize(client)
        owner = identity_id(client)
        service = client.app.state.conversations.generative_ui
        assert client.get('/api/generative-ui').json() == {'mode': 'model', 'revision': 0, 'key_configured': False}
        original = service.freeze(owner)
        assert client.put('/api/generative-ui', json={'mode': 'jev', 'revision': 0}).status_code == 422
        saved = client.put('/api/generative-ui', json={'mode': 'jev', 'revision': 0, 'api_key': FAKE_JEV_KEY})
        assert saved.json() == {'mode': 'jev', 'revision': 1, 'key_configured': True}
        assert FAKE_JEV_KEY not in saved.text + client.get('/api/generative-ui').text
        assert service.get(str(uuid4()))['key_configured'] is False
        assert original == {'mode': 'model', 'revision': 0}
        assert service.freeze(owner) == {'mode': 'jev', 'revision': 1}
        assert client.put('/api/generative-ui', json={'mode': 'model', 'revision': 0}).status_code == 422
        credentials = client.app.state.conversations.credentials
        imported = export_initial_import_settings(credentials, owner)
        assert 'generative-ui' not in json.dumps(imported) and FAKE_JEV_KEY not in json.dumps(imported)
        validate_settings_coverage('credential_store', {f'generative-ui:{owner}': ['mode', 'api_key', 'revision']})
        assert client.put('/api/generative-ui', json={'mode': 'model', 'revision': 1, 'clear_api_key': True}).json()['key_configured'] is False


@pytest.mark.parametrize('choice,renderer', [('text', 'text'), ('table', 'a2ui'), ('interactive_diagram', 'open_generative_ui')])
def test_upstream_jev_choice_is_used_and_model_mode_never_calls_jev(tmp_path, choice, renderer):
    calls = []
    def handler(request):
        calls.append(request)
        return httpx.Response(200, json=jev_choice(choice))
    with make_client(tmp_path, handler) as client:
        authorize(client); owner = identity_id(client); service = client.app.state.conversations.generative_ui
        assert asyncio.run(service.decide(owner, service.freeze(owner), [{'role': 'user', 'content': 'plain'}])) is None
        assert not calls
        service.configure(owner, {'mode': 'jev', 'revision': 0, 'api_key': FAKE_JEV_KEY})
        messages = [{'role': 'system', 'content': 'DO NOT SEND SYSTEM CONTEXT'}] + [
            {'role': 'user' if i % 2 else 'assistant', 'content': str(i) * 7000} for i in range(6)]
        result = asyncio.run(service.decide(owner, service.freeze(owner), messages))
        assert result == {'source': 'jev', 'renderer': renderer, 'visualization': choice, 'confidence': .95}
        assert len(calls) == 1 and str(calls[0].url) == 'https://api.typesafe.ai/v1/systemone'
        body = json.loads(calls[0].content)
        assert body['model'] == 'jev-latest'
        assert len(body['state']['conversation']) == 4
        assert all(len(row['content']) == 6000 for row in body['state']['conversation'])
        assert 'DO NOT SEND SYSTEM CONTEXT' not in calls[0].content.decode()
        assert calls[0].headers['Authorization'] == 'Bearer ' + FAKE_JEV_KEY
        assert FAKE_JEV_KEY not in json.dumps(result)


@pytest.mark.parametrize('status,payload,kind', [(401, {'echo': FAKE_JEV_KEY}, 'presentation_auth'), (200, jev_choice('unknown'), 'presentation_invalid')])
def test_jev_failure_is_explicit_without_fallback_or_echoed_secret(tmp_path, status, payload, kind):
    with make_client(tmp_path, lambda _: httpx.Response(status, json=payload)) as client:
        authorize(client); owner = identity_id(client); service = client.app.state.conversations.generative_ui
        service.configure(owner, {'mode': 'jev', 'revision': 0, 'api_key': FAKE_JEV_KEY})
        with pytest.raises(ProviderError) as caught:
            asyncio.run(service.decide(owner, service.freeze(owner), [{'role': 'user', 'content': '做一个棋盘'}]))
        assert caught.value.kind == kind and FAKE_JEV_KEY not in str(caught.value)
        frozen = service.freeze(owner)
        service.configure(owner, {'mode': 'model', 'revision': 1})
        with pytest.raises(ProviderError, match='本机关闭'):
            asyncio.run(service.decide(owner, frozen, []))


def test_dynamic_code_is_version_bound_and_invalid_content_stays_inert():
    body = answer_body()
    rendered = definitions(body)[0]
    assert rendered['spec'] == board()
    assert definitions(body, complete=False) == []
    assert 'error' in definitions(body + '\n' + body)[0]
    with pytest.raises(GenerativeUIError): validate_content({**board(), 'network_access': True})
    with pytest.raises(GenerativeUIError): validate_content({**board(), 'html': 'x' * 256_001})
    record = {'version': 2, 'id': str(uuid4()), 'answer_id': 'answer', 'digest': rendered['digest'], 'text': '讨论这次摆放', 'state': {'moves': [1, 2]}}
    path = [{'id': 'answer', 'role': 'assistant', 'status': 'complete', 'content': body}]
    assert bind_attempt(record, path) == record
    with pytest.raises(InteractiveError): bind_attempt({**record, 'digest': '0' * 64}, path)
    with pytest.raises(InteractiveError): bind_attempt(record, [{**path[0], 'source_scope': {'purged': True}}])
    snapshot = {'interactive_attempt': record, 'presentation': {'mode': 'jev', 'revision': 1, 'decision': {'source': 'jev', 'renderer': 'open_generative_ui', 'visualization': 'interactive_diagram', 'confidence': .95}}}
    assert export_run_snapshot(snapshot) == snapshot
    with pytest.raises(SyncSnapshotError): export_run_snapshot({'presentation': {'mode': 'jev', 'revision': 1, 'api_key': FAKE_JEV_KEY}})


@pytest.mark.parametrize('mode', ['model', 'jev'])
def test_real_message_pipeline_keeps_generated_board_and_followup_snapshot(tmp_path, mode):
    provider = StructuredTeachingProvider()
    def transport(request):
        return httpx.Response(200, json=jev_choice()) if request.url.host == 'api.typesafe.ai' else provider(request)
    with make_client(tmp_path, transport) as client:
        authorize(client); configure_provider(client); cid = new_chat(client)
        if mode == 'jev':
            assert client.put('/api/generative-ui', json={'mode': 'jev', 'revision': 0, 'api_key': FAKE_JEV_KEY}).status_code == 200
        provider.next = {'body': answer_body(), 'proposal': proposal()}
        answer, _, _ = send(client, cid, '做一个可以落子和撤销的棋盘')
        definition = answer['interactive'][0]
        assert definition['spec']['html'] == board()['html']
        record = {'version': 2, 'id': str(uuid4()), 'answer_id': answer['id'], 'digest': definition['digest'],
                  'text': '解释这次摆放', 'state': {'state': {'moves': [{'cell': 4, 'color': 'black'}]}, 'controls': []}}
        provider.next = {'body': '这次记录包含一枚棋子。', 'proposal': proposal()}
        feedback, _, request = send(client, cid, record['text'], interactive_attempt=record, parent_message_id=answer['id'])
        detail = client.get('/api/ai/conversations/' + cid).json()
        saved = next(row for row in detail['messages'] if row['id'] == feedback['parent_message_id'])
        assert saved['interactive_attempt'] == record
        assert client.post(f'/api/ai/conversations/{cid}/messages', json=request).json()['created'] is False
        wrong = {**record, 'id': str(uuid4()), 'answer_id': str(uuid4())}
        rejected = client.post(f'/api/ai/conversations/{cid}/messages', json={'content': 'forged', 'client_message_id': str(uuid4()), 'interactive_attempt': wrong})
        assert rejected.status_code in (400, 422)


def test_jev_text_choice_cannot_be_bypassed_by_model_emitting_widget_code(tmp_path):
    provider = StructuredTeachingProvider()
    def transport(request):
        return httpx.Response(200, json=jev_choice('text')) if request.url.host == 'api.typesafe.ai' else provider(request)
    with make_client(tmp_path, transport) as client:
        authorize(client); configure_provider(client); cid = new_chat(client)
        client.put('/api/generative-ui', json={'mode': 'jev', 'revision': 0, 'api_key': FAKE_JEV_KEY})
        provider.next = {'body': answer_body(), 'proposal': proposal()}
        answer, _, _ = send(client, cid, '做一个棋盘')
        item = answer['interactive'][0]
        assert 'error' in item and 'spec' not in item
        forged = {'version': 2, 'id': str(uuid4()), 'answer_id': answer['id'], 'digest': item['digest'], 'text': 'bypass', 'state': None}
        result = client.post(f'/api/ai/conversations/{cid}/messages', json={'content': 'bypass', 'client_message_id': str(uuid4()), 'interactive_attempt': forged})
        assert result.status_code in (400, 422)
        assert client.put('/api/generative-ui', json={'mode': 'model', 'revision': 1}).status_code == 200
        provider.next = {'body': answer_body(), 'proposal': proposal()}
        retried, _, _ = send(client, cid, '做一个棋盘', regenerate_message_id=answer['id'])
        assert retried['id'] != answer['id'] and retried['interactive'][0]['spec']['version'] == 2


def test_cancel_during_jev_decision_stops_before_calling_the_answer_model(tmp_path):
    started, canceled = threading.Event(), threading.Event()
    model_calls = []
    async def transport(request):
        if request.url.host == 'api.typesafe.ai':
            started.set()
            try:
                await asyncio.sleep(60)
            finally:
                canceled.set()
            return httpx.Response(200, json=jev_choice())
        model_calls.append(request)
        return streaming_handler(request)
    with make_client(tmp_path, transport) as client:
        authorize(client); configure_provider(client); cid = new_chat(client)
        client.put('/api/generative-ui', json={'mode': 'jev', 'revision': 0, 'api_key': FAKE_JEV_KEY})
        accepted = client.post(f'/api/ai/conversations/{cid}/messages', json={'content': '做一个棋盘', 'client_message_id': str(uuid4())})
        assert accepted.status_code == 202 and started.wait(3)
        run_id = accepted.json()['run']['id']
        stopped = client.post(f'/api/ai/runs/{run_id}/cancel')
        assert stopped.status_code == 200 and stopped.json()['run']['status'] == 'canceled'
        assert canceled.wait(3) and not model_calls
