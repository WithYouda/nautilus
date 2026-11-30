"""External search and outbound consent through the actual durable discussion entry."""
import asyncio
from contextlib import contextmanager
from dataclasses import replace
import gc
import json
import os
from pathlib import Path
import signal
import sys
import threading
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from app.dependencies import current_identity
from app.harness_journal import HarnessJournalError
from app.main import create_app
from conftest import build_settings
from test_ai_conversations import authorize, configure_provider
from test_harness_bridge import NODE, require_core
from test_learning_verifications import CHALLENGE, PASS, IDENTITY, create_context
from test_search_runtime import SEARCH_URL, answer_chunk, chat_stream, save_tavily, search_call


SEARCH_ENDPOINT = 'https://api.tavily.com/search'
PUBLIC_QUERY = 'Python regular expression matching'
PRIVATE_QUERY = 'synthetic private discussion 4821'
CONTINUED_QUERY = 'synthetic private discussion 9482'
SOURCE = 'Synthetic public source returned by the configured search adapter.'
REPLY = '讨论搜索已完成[来源1]。'
BASE = '/api/learning'


def post(client, path, payload):
    response = client.post(path, json=payload)
    assert response.is_success, response.text
    return response.json()


class SearchProvider:
    def __init__(self, query=PUBLIC_QUERY, *, cut=False, resumed=False):
        self.query, self.cut, self.resumed = query, cut, resumed
        self.fixture = [CHALLENGE, PASS] if not resumed else []
        self.steps, self.searches, self.reviews = [], [], []

    def __call__(self, request):
        body = json.loads(request.content)
        if str(request.url) == SEARCH_ENDPOINT:
            assert request.headers['Authorization'] == 'Bearer fake-search-key'
            self.searches.append(body)
            return httpx.Response(200, json={'results': [dict(title='Synthetic source', url=SEARCH_URL, content=SOURCE)]})
        assert request.url.host == 'api.example.com', 'No unmocked endpoint may be used'
        if not body.get('stream'):
            if self.fixture:
                content = self.fixture.pop(0)
            elif '独立的搜索外发内容核对器' in body['messages'][0]['content']:
                self.reviews.append(body)
                content = '{"decision":"confirm","reason":"private_material"}'
            else:
                assert body['messages'][0]['content'].startswith('为题目讨论决定是否查阅当前委托的历史。')
                content = '{"history_query":null}'
            return httpx.Response(200, json={'choices': [{'message': {'content': content}, 'finish_reason': 'stop'}]})
        self.steps.append(body)
        results = [message for message in body['messages'] if message.get('role') == 'tool']
        if self.resumed:
            assert results and SOURCE in results[0]['content'] and SEARCH_URL in results[0]['content']
            if len(self.steps) == 1:
                return httpx.Response(200, text=chat_stream(search_call(CONTINUED_QUERY, call_id='continued-search')))
            assert len(self.steps) == 2 and len(results) == 2
            return httpx.Response(200, text=chat_stream(answer_chunk(REPLY)))
        if not results:
            assert 'search_web' in {tool['function']['name'] for tool in body['tools']}
            return httpx.Response(200, text=chat_stream(search_call(self.query, call_id='discussion-search')))
        assert len(results) == 1 and results[0]['tool_call_id'] == 'discussion-search'
        assert SOURCE in results[0]['content'] and SEARCH_URL in results[0]['content']
        if self.cut:
            print('DISCUSSION_SEARCH_COMMITTED', flush=True)
            threading.Event().wait()
        return httpx.Response(200, text=chat_stream(answer_chunk(REPLY)))


@contextmanager
def app_client(root, provider, *, existing=False, search_budget=1, script=False):
    app = create_app(replace(build_settings(root), harness_node=NODE), provider_transport=httpx.MockTransport(provider))
    with TestClient(app) as client:
        if not existing:
            for database in (app.state.database, app.state.learning.database):
                with database.transaction() as c:
                    c.execute('''INSERT INTO local_identity
                        (id,device_id,display_name,timezone,created_at,updated_at) VALUES (?,?,?,?,?,?)''',
                        (IDENTITY['id'], IDENTITY['device_id'], IDENTITY['display_name'], IDENTITY['timezone'],
                         IDENTITY['created_at'], IDENTITY['created_at']))
        app.dependency_overrides[current_identity] = lambda: IDENTITY
        authorize(client)
        app.state.discussions.suggestions = None
        assert app.state.discussions.harness is app.state.ai_runs.harness
        if not existing:
            configure_provider(client)
            if not script:
                save_tavily(client)
            if search_budget != 1:
                search = app.state.search
                search.save(IDENTITY['id'], {**search.get(IDENTITY['id']), 'max_requests': search_budget})
        if script:
            from test_outbound_runtime import install_test_script, ScriptExecutor
            if existing:
                app.state.search.script_executor = ScriptExecutor(app.state.search.transport)
            else:
                install_test_script(app.state.search, IDENTITY['id'], 'tavily-test')
        yield client


def submitted_discussion(client):
    context = create_context(client.app.state.learning.database, key='h4-external-discussion')
    verification = post(client, BASE + '/verifications', dict(**context, mode='ai_challenge', request_key='verify'))
    path = BASE + '/verifications/' + verification['id']
    submitted = post(client, path + '/submit', dict(responses={'q1': '合成原始作答'}, request_key='submit', evidence_condition='independent'))
    sid = submitted['latest_submission_id']
    post(client, path + '/evaluate', dict(submission_id=sid, request_key='evaluate'))
    room = post(client, path + '/discussions', dict(submission_id=sid, question_id='q1', request_key='open'))
    return verification['id'], room['id']


def start(client, did, *, public=False):
    extra = {'public_search_query': PUBLIC_QUERY} if public else {}
    return post(client, BASE + f'/discussions/{did}/messages', dict(content='请联网解释合成作答', request_key='question',
        search={'mode': 'external', 'service_id': 'tavily-test'}, **extra))['turns'][-1]['id']


def saved(client, did, tid):
    turn = client.get(BASE + '/discussions/' + did).json()['turns'][-1]
    db = client.app.state.learning.database
    snapshot = json.loads(db.fetchone('SELECT provider_snapshot_json FROM learning_discussion_turn WHERE id=?', (tid,))[0])
    journal = db.fetchone('SELECT * FROM learning_harness_run WHERE id=?', (snapshot.get('attempt_id'),))
    return turn, snapshot, journal


def pending(client, did):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        items = client.get(f'/api/outbound/requests?kind=discussion&scope_id={did}').json()['items']
        if items:
            assert len(items) == 1
            return items[0]
        time.sleep(.01)
    pytest.fail('durable discussion did not reach the outbound consent boundary')


def decide(client, item, decision):
    return client.post(f"/api/outbound/requests/{item['id']}/decision", json={'digest': item['digest'], 'decision': decision})


def finish(client, did, tid):
    stream = client.get(BASE + f'/discussions/{did}/turns/{tid}/stream')
    assert stream.status_code == 200 and 'event: done' in stream.text


def test_discussion_external_search_reaches_second_model_step_and_retires_journal(tmp_path):
    require_core()
    provider = SearchProvider()
    with app_client(tmp_path, provider) as client:
        vid, did = submitted_discussion(client)
        before = client.get(BASE + '/verifications/' + vid).json()
        tid = start(client, did, public=True)
        finish(client, did, tid)
        turn, snapshot, journal = saved(client, did, tid)
        assert turn['status'] == 'succeeded' and turn['assistant_content'] == REPLY
        assert len(provider.steps) == 2 and len(provider.searches) == 1 and not provider.reviews
        assert provider.searches[0]['query'] == PUBLIC_QUERY
        assert turn['search_trace']['status'] == 'succeeded' and turn['search_trace']['items'][0]['url'] == SEARCH_URL
        events = [part for part in turn['generation_trace']['parts'] if part['type'] == 'tool']
        assert len(events) == 1 and events[0]['name'] == 'search_web' and events[0]['status'] == 'succeeded'
        assert events[0]['call_id'] == 'discussion-search'
        assert snapshot['executor']['kind'] == 'deepseek_core'
        assert journal and journal['id'] == snapshot['attempt_id']
        assert journal['scope_kind'] == 'discussion' and journal['scope_id'] == did and journal['state'] == 'succeeded'
        assert journal['header_json'] is None and json.loads(journal['host_state_json'])['retired'] is True
        assert client.app.state.learning.database.fetchone('SELECT count(*) FROM learning_harness_event WHERE run_id=?', (journal['id'],))[0] == 0
        refs = {(item['kind'], item['id']) for item in json.loads(journal['source_refs_json'])}
        assert {('discussion', did), ('verification', vid), ('submission', before['selected_submission_id'])} <= refs
        after = client.get(BASE + '/verifications/' + vid).json()
        assert before['content'] == after['content'] and before['result'] == after['result']
        assert client.get(f'/api/outbound/requests?kind=discussion&scope_id={did}').json()['items'] == []


@pytest.mark.parametrize('action', ['purge', 'cancel'])
def test_discussion_private_search_cannot_send_after_source_purge_or_cancellation(tmp_path, action):
    require_core()
    provider = SearchProvider(PRIVATE_QUERY)
    loop_errors = []
    with app_client(tmp_path, provider, script=True) as client:
        async def observe_unhandled_tasks():
            asyncio.get_running_loop().set_exception_handler(lambda _loop, context: loop_errors.append(context))
        client.portal.call(observe_unhandled_tasks)
        vid, did = submitted_discussion(client)
        tid = start(client, did)
        item = pending(client, did)
        turn, snapshot, journal = saved(client, did, tid)
        assert turn['status'] == 'running' and journal['state'] == 'running'
        assert item['run_id'] == snapshot['attempt_id'] == journal['id']
        assert item['call_id'] == 'discussion-search' and PRIVATE_QUERY in item['body']
        assert len(provider.steps) == 1 and not provider.reviews and not provider.searches
        if action == 'purge':
            post(client, BASE + '/verifications/' + vid + '/purge', {'confirmation': 'PURGE'})
        else:
            post(client, BASE + f'/discussions/{did}/turns/{tid}/cancel', {})
        assert decide(client, item, 'approve').status_code == 409
        assert client.get(f'/api/outbound/requests?kind=discussion&scope_id={did}').json()['items'] == []
        finish(client, did, tid)
        turn = client.get(BASE + '/discussions/' + did).json()['turns'][-1]
        journal = client.app.state.learning.database.fetchone('SELECT * FROM learning_harness_run WHERE id=?', (item['run_id'],))
        assert not provider.searches and len(provider.steps) == 1
        if action == 'purge':
            assert turn['status'] == 'purged' and turn['assistant_content'] is None
            assert journal['state'] == 'purged' and journal['header_json'] is None
        else:
            assert turn['status'] == 'failed' and turn['reason'] == 'cancelled'
            # Scope revocation can win the core's cancellation acknowledgment;
            # either terminal label must remain ineligible for continuation.
            assert journal['state'] == 'canceled'
            async def continue_canceled():
                return await client.app.state.discussions.checked_continuation(
                    IDENTITY, did, tid, continue_authorized=True)
            with pytest.raises(HarnessJournalError, match='not_resumable'):
                client.portal.call(continue_canceled)
        gc.collect()
    assert not loop_errors, [(item.get('message'), type(item.get('exception')).__name__) for item in loop_errors]


def recovery_worker(root):
    provider = SearchProvider(PRIVATE_QUERY, cut=True)
    with app_client(root, provider, search_budget=2, script=True) as client:
        _, did = submitted_discussion(client)
        start(client, did)
        item = pending(client, did)
        (root / 'first-outbound-consent.json').write_text(json.dumps({key: item[key] for key in ('id', 'digest')}))
        assert decide(client, item, 'approve').status_code == 200
        threading.Event().wait()


@pytest.mark.asyncio
async def test_discussion_search_continuation_reuses_receipt_and_requires_fresh_outbound_consent(tmp_path):
    require_core()
    process = await asyncio.create_subprocess_exec(sys.executable, str(Path(__file__).resolve()), str(tmp_path),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, start_new_session=True)
    try:
        marker = await asyncio.wait_for(process.stdout.readline(), 20)
        if marker != b'DISCUSSION_SEARCH_COMMITTED\n':
            pytest.fail(str((marker, (await process.stderr.read()).decode())))
    finally:
        if process.returncode is None:
            os.killpg(process.pid, signal.SIGKILL)
        await process.wait()
    assert process.returncode == -signal.SIGKILL
    provider = SearchProvider(resumed=True)
    with app_client(tmp_path, provider, existing=True, script=True) as client:
        db = client.app.state.learning.database
        turn = db.fetchone("SELECT * FROM learning_discussion_turn WHERE request_key='question'")
        did, tid = turn['discussion_id'], turn['id']
        assert turn['status'] == 'failed' and turn['reason'] == 'interrupted'
        assert not provider.steps and not provider.searches
        assert client.get(f'/api/outbound/requests?kind=discussion&scope_id={did}').json()['items'] == []
        old_consent = json.loads((tmp_path / 'first-outbound-consent.json').read_text())
        assert decide(client, old_consent, 'approve').status_code == 409
        original = tuple(turn)
        service = client.app.state.discussions
        with pytest.raises(HarnessJournalError, match='explicit_continue_required'):
            client.portal.call(lambda: service.checked_continuation(IDENTITY, did, tid))
        async def continue_authorized():
            return await service.checked_continuation(IDENTITY, did, tid, continue_authorized=True)
        continuation = client.portal.start_task_soon(continue_authorized)
        item = pending(client, did)
        assert client.get(f'{BASE}/discussions/{did}').json()['continuing'] is True
        with db.transaction() as c:
            c.execute('INSERT INTO local_identity VALUES (?,?,?,?,?,?)',
                      ('other', 'other-device', 'Other', 'UTC', IDENTITY['created_at'], IDENTITY['created_at']))
        client.app.dependency_overrides[current_identity] = lambda: {**IDENTITY, 'id': 'other', 'device_id': 'other-device'}
        assert client.get(f'{BASE}/discussions/{did}').status_code == 404
        client.app.dependency_overrides[current_identity] = lambda: IDENTITY
        assert item['id'] != old_consent['id'] and item['digest'] != old_consent['digest']
        assert item['run_id'] == json.loads(turn['provider_snapshot_json'])['attempt_id']
        assert item['call_id'] == 'continued-search' and CONTINUED_QUERY in item['body']
        assert len(provider.steps) == 1 and not provider.reviews and not provider.searches
        assert decide(client, old_consent, 'approve').status_code == 409
        assert decide(client, item, 'approve').status_code == 200
        result = continuation.result(timeout=10)
        assert client.get(f'{BASE}/discussions/{did}').json()['continuing'] is False
        new_turn = next(item for item in result['turns'] if item.get('retry_of') == tid)
        assert new_turn['assistant_content'] == REPLY and new_turn['status'] == 'succeeded'
        assert len(provider.steps) == 2 and len(provider.searches) == 1
        assert provider.searches[0]['query'] == CONTINUED_QUERY
        assert tuple(db.fetchone('SELECT * FROM learning_discussion_turn WHERE id=?', (tid,))) == original
        assert decide(client, item, 'approve').status_code == 409


if __name__ == '__main__':
    recovery_worker(Path(sys.argv[1]))
