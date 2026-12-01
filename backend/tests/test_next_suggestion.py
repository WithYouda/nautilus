import asyncio
import json
import threading
import time

import httpx
import pytest
from test_ai_conversations import make_client, authorize, configure_provider, create_task, start_conversation, read_sse, streaming_handler, identity_id


def handler(calls):
    def respond(request):
        payload = json.loads(request.content)
        calls.append(payload)
        if payload.get('stream'):
            return streaming_handler(request)
        suggestion = '后续消息建议' in str(payload['messages'])
        return httpx.Response(200, json={'choices': [{'message': {'content': '我想试着解释行列相乘。' if suggestion else '矩阵乘法练习'}}]})
    return respond


def send(client, cid, key, **extra):
    result = client.post(f'/api/ai/conversations/{cid}/messages', json={'content': '解释矩阵乘法', 'client_message_id': key, **extra})
    assert result.status_code == 202, result.text
    run = result.json()['run']
    read_sse(client, run['id'])
    return run


def endpoint(cid, run):
    return f"/api/next-suggestion/conversation/{cid}/{run['response_message_id']}"


def wait(client, url):
    for _ in range(100):
        result = client.get(url)
        assert result.status_code == 200, result.text
        value = result.json()
        if value['status'] != 'pending':
            return value
        time.sleep(.01)
    raise AssertionError('suggestion did not finish')


def test_independent_global_models_cache_versions_and_owner_boundary(tmp_path):
    calls = []
    with make_client(tmp_path, handler(calls)) as client:
        authorize(client)
        provider = configure_provider(client)
        refs = []
        for name in ('suggest-model', 'title-model'):
            model = client.post(f"/api/ai/providers/{provider['id']}/models/manual", json={'model_id': name, 'display_name': name}).json()['model']
            refs.append({'provider_profile_id': provider['id'], 'provider_model_id': model['id']})
        prefs = client.get('/api/preferences').json()
        prefs['prompts'].update(title='自定义生成简短标题', suggestion='自定义后续消息建议', chat='自定义聊天开头')
        prefs.update(suggestion_model=refs[0], title_model=refs[1])
        assert client.put('/api/preferences', json=prefs).status_code == 200
        assert client.put('/api/preferences', json={**prefs, 'suggestion_model': {**refs[0], 'provider_model_id': 'other-owner'}}).status_code == 422
        # Legacy clients cannot reset either independent choice.
        legacy = {k: v for k, v in prefs.items() if k not in ('suggestion_model', 'title_model')}
        assert client.put('/api/preferences', json=legacy).json() == prefs
        cid = start_conversation(client, create_task(client))
        first = send(client, cid, 'first')
        url = endpoint(cid, first)
        assert wait(client, url) == {'status': 'ready', 'content': '我想试着解释行列相乘。'}
        system = next(p['messages'][0]['content'] for p in calls if p.get('stream'))
        assert '自定义聊天开头' in system and '本次调用没有联网搜索工具' in system and '当前学习上下文' in system
        for model, key in [('suggest-model', 'suggestion'), ('title-model', 'title')]:
            assert next(p for p in calls if p['model'] == model)['messages'][0]['content'] == prefs['prompts'][key]
        assert {p['model'] for p in calls if p.get('stream')} == {'gpt-4o'}
        assert [p['model'] for p in calls if '后续消息建议' in str(p['messages'])] == ['suggest-model']
        assert [p['model'] for p in calls if '生成简短标题' in str(p['messages'])] == ['title-model']
        for _ in range(3):
            assert client.post(url).json()['status'] == 'ready'
        # New settings affect new work only, leaving old version caches stable.
        prefs['suggestion_model'] = None
        client.put('/api/preferences', json=prefs)
        second = send(client, cid, 'second', regenerate_message_id=first['response_message_id'])
        assert wait(client, endpoint(cid, second))['status'] == 'ready'
        assert client.post(url).json()['status'] == 'ready'
        suggestions = [p for p in calls if '后续消息建议' in str(p['messages'])]
        assert [p['model'] for p in suggestions] == ['suggest-model', 'gpt-4o']
        assert all(not p.get('tools') for p in suggestions)
        snapshot = json.loads(client.app.state.database.fetchone('SELECT config_snapshot_json FROM ai_run WHERE id=?', (first['id'],))[0])
        assert snapshot['model']['model_id'] == 'gpt-4o'
        assert snapshot['next_suggestion']['model_config']['model_id'] == 'suggest-model'
        assert 'api_key' not in json.dumps(snapshot['next_suggestion'])
        with pytest.raises(ValueError):
            client.app.state.next_suggestions.read('different-owner', 'conversation', cid, first['response_message_id'])


def test_pending_is_idempotent_and_purge_blocks_late_result(tmp_path):
    entered, release = threading.Event(), threading.Event()
    calls = []
    normal = handler(calls)
    async def delayed(request):
        if '后续消息建议' in request.content.decode():
            entered.set()
            while not release.is_set():
                await asyncio.sleep(.01)
        return normal(request)
    with make_client(tmp_path, delayed) as client:
        authorize(client); configure_provider(client)
        cid = start_conversation(client, create_task(client))
        base = f'/api/materials/conversation/{cid}'
        material = client.post(base, json={'title': '合成资料', 'content': 'PRIVATE-NEXT-SUGGESTION'}).json()
        run = send(client, cid, 'material', source_scope={'mode': 'only', 'version_ids': [material['id']]})
        assert entered.wait(1)
        url = endpoint(cid, run)
        for _ in range(4):
            assert client.post(url).json()['status'] == 'pending'
        purged = client.post(base + '/' + material['material_id'] + '/purge')
        assert purged.status_code == 200, purged.text
        release.set()
        for _ in range(100):
            if not client.app.state.next_suggestions.tasks:
                break
            time.sleep(.01)
        assert not client.app.state.next_suggestions.tasks
        assert client.get(url).json()['status'] == 'unavailable'
        saved = client.app.state.database.fetchone('SELECT config_snapshot_json FROM ai_run WHERE id=?', (run['id'],))[0]
        assert 'next_suggestion' not in saved and 'PRIVATE-NEXT-SUGGESTION' not in saved
        assert len([p for p in calls if '后续消息建议' in str(p['messages'])]) == 1


def test_strict_material_scope_does_not_send_unrelated_ancestor_to_suggestion(tmp_path):
    calls = []
    with make_client(tmp_path, handler(calls)) as client:
        authorize(client); configure_provider(client)
        cid = start_conversation(client, create_task(client))
        first = send(client, cid, 'old')
        wait(client, endpoint(cid, first))
        material = client.post(f'/api/materials/conversation/{cid}', json={'title': '资料', 'content': '合成内容'}).json()
        second = send(client, cid, 'new', parent_message_id=first['response_message_id'], source_scope={'mode': 'only', 'version_ids': [material['id']]})
        assert wait(client, endpoint(cid, second))['status'] == 'ready'
        prompt = [p for p in calls if '后续消息建议' in str(p['messages'])][-1]
        transcript = json.loads(prompt['messages'][1]['content'])
        assert len(transcript) == 2
        assert transcript[-1]['id'] == second['response_message_id']


def test_suggestion_failure_does_not_fail_reply_or_retry_on_reload(tmp_path):
    calls = []
    normal = handler(calls)
    def fail(request):
        if '后续消息建议' in request.content.decode():
            calls.append(json.loads(request.content))
            return httpx.Response(503)
        return normal(request)
    with make_client(tmp_path, fail) as client:
        authorize(client); configure_provider(client)
        cid = start_conversation(client, create_task(client))
        run = send(client, cid, 'failed-aux')
        assert wait(client, endpoint(cid, run))['status'] == 'failed'
        assert client.post(endpoint(cid, run)).json()['status'] == 'failed'
        assert client.get(f'/api/ai/conversations/{cid}').json()['messages'][-1]['status'] == 'complete'
        assert len([p for p in calls if '后续消息建议' in str(p['messages'])]) == 1


@pytest.mark.parametrize('transcribe', [False, True])
def test_discussion_suggestions_follow_shared_setting_and_respect_strict_sources(tmp_path, transcribe):
    from app.core.commands import CreateLearningAction, CreateOutcome, CreateDelegation
    from test_learning_verifications import CHALLENGE, PASS, response_transport
    calls = []
    with make_client(tmp_path, handler(calls)) as client:
        authorize(client)
        provider = configure_provider(client)
        app = client.app.state
        identity = dict(app.database.fetchone('SELECT * FROM local_identity LIMIT 1'))
        principal = app.learning.principal(identity)
        core = app.learning.core
        action = core.execute(principal, CreateLearningAction(title='合成任务', context_key='aux'), 'aux-action')
        outcome = core.execute(principal, CreateOutcome(object_description='合成对象', behavior='解释过程', context_key='aux'), 'aux-outcome')
        delegation = core.execute(principal, CreateDelegation(action_id=action['id'], outcome_id=outcome['id'], criterion_id=None,
            boundaries='合成范围', stop_conditions='解释一次', time_budget_minutes=30, expected_version=1), 'aux-delegation')
        app.verification.transport = response_transport([CHALLENGE, PASS])
        async def prepare():
            v = await app.verification.start(identity, dict(action_id=action['id'], delegation_id=delegation['id'], session_id=None, mode='ai_challenge'), 'aux-verification')
            v = await app.verification.submit(identity, v['id'], dict(responses={'q1': 'PRIVATE-ORIGINAL'}, request_key='aux-submission', evidence_condition='independent'))
            v = await app.verification.evaluate(identity, v['id'], v['latest_submission_id'], 'aux-evaluate')
            return app.discussions.create(identity, v['id'], v['latest_submission_id'], 'q1', 'aux-discussion')
        detail = client.portal.call(prepare)
        app.verification.transport = httpx.MockTransport(handler(calls))
        did = detail['id']
        base = f'/api/materials/discussion/{did}'
        if transcribe:
            from test_material_image_runtime import choose_ocr, upload
            choose_ocr(client, provider)
            prefs = client.get('/api/preferences').json()
            prefs['prompts'].update(chat='讨论开场规则', ocr='只做文字转写')
            assert client.put('/api/preferences', json=prefs).is_success
            material = upload(client, base)
        else:
            material = client.post(base, json={'title': '仅限资料', 'content': '合成材料'}).json()
        result = client.post(f'/api/learning/discussions/{did}/messages', json={'content': '解释资料', 'request_key': 'aux-discuss', 'source_scope': {'mode': 'only', 'version_ids': [material['id']]}})
        assert result.status_code == 200, result.text
        tid = result.json()['turns'][-1]['id']
        for _ in range(100):
            current = client.get(f'/api/learning/discussions/{did}').json()
            if current['turns'][-1]['status'] != 'running':
                break
            time.sleep(.01)
        assert current['turns'][-1]['status'] == 'succeeded'
        if transcribe:
            step = next(p for p in current['turns'][-1]['generation_trace']['parts'] if p.get('name') == 'auto_ocr')
            assert step['status'] == 'succeeded'
            ocr = next(p for p in calls if p.get('model') == 'synthetic-ocr')
            assert ocr['messages'][0]['content'] == '只做文字转写'
            chat = next(p for p in calls if p.get('stream'))
            assert '讨论开场规则' in chat['messages'][0]['content']
            assert '【资料1】第 1 页' in chat['messages'][-1]['content'] and 'base64' not in json.dumps(chat)
        url = f'/api/next-suggestion/discussion/{did}/{tid}'
        assert wait(client, url)['status'] == 'ready'
        assert client.post(url).json()['status'] == 'ready'
        prompts = [p for p in calls if '后续消息建议' in str(p['messages'])]
        assert len(prompts) == 1
        assert 'PRIVATE-ORIGINAL' not in str(prompts)
        assert client.post(base + '/' + material['material_id'] + '/purge').status_code == 200
        assert client.get(url).json()['status'] == 'unavailable'
        saved = app.discussions.db.fetchone('SELECT provider_snapshot_json FROM learning_discussion_turn WHERE id=?', (tid,))[0]
        assert 'next_suggestion' not in saved


@pytest.mark.parametrize('status', ['failed', 'canceled'])
def test_unsuccessful_main_answer_never_starts_suggestion(tmp_path, status):
    from test_ai_conversations import SlowHandler
    calls = []
    slow = SlowHandler(chunks=50, delay=.02)
    def unsuccessful(request):
        calls.append(json.loads(request.content))
        return httpx.Response(503) if status == 'failed' else slow(request)
    with make_client(tmp_path, unsuccessful) as client:
        authorize(client); configure_provider(client)
        cid = start_conversation(client, create_task(client))
        accepted = client.post(f'/api/ai/conversations/{cid}/messages', json={'content': '合成问题', 'client_message_id': status}).json()
        run = accepted['run']
        if status == 'canceled':
            assert client.post(f"/api/ai/runs/{run['id']}/cancel").status_code == 200
        read_sse(client, run['id'])
        assert client.post(endpoint(cid, run)).json()['status'] == 'unavailable'
        assert not any('后续消息建议' in str(p['messages']) for p in calls)
