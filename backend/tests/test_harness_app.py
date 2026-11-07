"""Opt-in application route keeps existing answer/SSE/source/idempotency contracts."""
from contextlib import contextmanager
from dataclasses import replace
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from conftest import build_settings
from test_ai_conversations import authorize, configure_provider, create_task, read_sse, start_conversation
from test_harness_bridge import NODE, require_core
from test_search_runtime import SEARCH_URL, answer_chunk, chat_stream, save_tavily, search_call, send
import test_outbound_runtime as outbound_cases
import test_knowledge_runtime as knowledge_cases
from app.harness_journal import HarnessJournal


def test_app_route_uses_original_loop_and_existing_search_trace_and_duplicate_submission(tmp_path):
    require_core()
    calls = []
    def handler(request):
        body = json.loads(request.content) if request.content else {}
        calls.append((str(request.url), body))
        if str(request.url) == 'https://api.tavily.com/search':
            return httpx.Response(200, json={'results': [
                {'title': 'Source', 'url': SEARCH_URL, 'content': 'Verified source'}]})
        if body.get('stream'):
            has_result = any(message.get('role') == 'tool' for message in body['messages'])
            return httpx.Response(200, text=chat_stream(
                search_call('focused') if any(t['function']['name'] == 'search_web' for t in body.get('tools',[])) and not has_result else answer_chunk()))
        return httpx.Response(200, json={'choices': [{'message': {'content': 'Title'}}]})
    app = create_app(replace(build_settings(tmp_path), harness_node=NODE),
                     provider_transport=httpx.MockTransport(handler))
    with TestClient(app) as client:
        authorize(client)
        configure_provider(client)
        save_tavily(client)
        conversation = start_conversation(client, create_task(client))
        off = send(client, conversation, 'plain')
        off_events = read_sse(client, off.json()['run']['id'])
        assert off_events[-1][1]['status'] == 'succeeded', off_events[-1]
        assert not any(url == 'https://api.tavily.com/search' for url, _ in calls)
        first = send(client, conversation, 'search', {'mode': 'external', 'service_id': 'tavily-test'},
                     public_search_query='focused')
        assert first.status_code == 202, first.text
        run_id = first.json()['run']['id']
        events = read_sse(client, run_id)
        assert events[-1][1]['status'] == 'succeeded', events[-1]
        assert events[-1][1]['search_trace']['items'][0]['url'] == SEARCH_URL
        saved = client.get(f'/api/ai/conversations/{conversation}').json()['messages'][-1]
        assert saved['content'] == 'Answer'
        parts = saved['generation_trace']['parts']
        assert sum(part['type'] == 'tool' for part in parts) == 1
        assert next(part for part in parts if part['type'] == 'tool')['result']['items'][0]['url'] == SEARCH_URL
        before = len([body for _, body in calls if body.get('stream')])
        repeated = send(client, conversation, 'search', {'mode': 'external', 'service_id': 'tavily-test'})
        assert repeated.status_code == 202 and repeated.json()['created'] is False
        assert len([body for _, body in calls if body.get('stream')]) == before
        assert len([url for url, _ in calls if url == 'https://api.tavily.com/search']) == 1
        run = client.app.state.conversations.owned_run(saved['identity_id'] if 'identity_id' in saved else
            client.app.state.auth.ensure_local_identity()['id'], run_id)
        assert json.loads(run['config_snapshot_json'])['executor']['kind'] == 'deepseek_core'


@pytest.mark.parametrize('scenario', ['approve', 'deny', 'cancel', 'purge'])
def test_existing_outbound_contract_through_new_loop(tmp_path, monkeypatch, scenario):
    require_core()
    applications = []
    def harness_client(path, handler):
        app = create_app(replace(build_settings(path), harness_node=NODE),
                         provider_transport=httpx.MockTransport(handler))
        applications.append(app)
        return TestClient(app)
    monkeypatch.setattr(outbound_cases, 'make_client', harness_client)
    if scenario == 'approve':
        outbound_cases.test_pending_survives_refresh_then_exact_approval_is_single_use(tmp_path)
    elif scenario in {'deny', 'cancel'}:
        outbound_cases.test_denial_or_cancellation_never_sends_private_search(tmp_path, scenario)
    else:
        outbound_cases.test_purged_material_invalidates_pending_request(tmp_path)
    if scenario == 'cancel':
        assert all(state.status == 'canceled' for state in applications[0].state.ai_runs._runs.values())


@pytest.mark.parametrize('version', [12, 15])
def test_existing_knowledge_evidence_and_purge_contract_through_new_loop(tmp_path, monkeypatch, version):
    require_core()
    @contextmanager
    def harness_client(path, handler):
        def transport(request):
            # The reused evidence assertions index answer requests. Background
            # title/suggestion calls are unrelated and finish nondeterministically.
            if not json.loads(request.content).get('stream'):
                return httpx.Response(200, json={'choices': [{'message': {'content': 'Synthetic title'}}]})
            return handler(request)
        app = create_app(replace(build_settings(path), harness_node=NODE),
                         provider_transport=httpx.MockTransport(transport))
        with TestClient(app) as client:
            app.state.ai_runs.harness = replace(app.state.ai_runs.harness, adapter_version=version)
            yield client
    monkeypatch.setattr(knowledge_cases, 'make_client', harness_client)
    knowledge_cases.test_conversation_registers_immutable_evidence_before_provider_and_purge_scrubs_history(tmp_path)


def test_saved_answer_survives_cleanup_failure_and_restart_only_retires_temporary_replay(tmp_path, monkeypatch):
    require_core()
    requests = []
    def handler(request):
        body = json.loads(request.content)
        requests.append(body)
        if body.get('stream'):
            return httpx.Response(200, text=chat_stream(answer_chunk('Preserved answer')))
        return httpx.Response(200, json={'choices': [{'message': {'content': 'Title'}}]})
    settings = replace(build_settings(tmp_path), harness_node=NODE)
    app = create_app(settings, provider_transport=httpx.MockTransport(handler))
    with TestClient(app) as client:
        authorize(client)
        configure_provider(client)
        conversation = start_conversation(client, create_task(client))
        with monkeypatch.context() as fail:
            def unavailable(self):
                raise OSError('Injected cleanup failure')
            fail.setattr(HarnessJournal, 'retire_content', unavailable)
            response = send(client, conversation, 'cleanup-window')
            run_id = response.json()['run']['id']
            assert read_sse(client, run_id)[-1][1]['status'] == 'succeeded'
        row = app.state.learning.database.fetchone('SELECT state,header_json,host_state_json FROM learning_harness_run WHERE id=?', (run_id,))
        assert row['state'] == 'succeeded' and row['header_json'] is not None
        assert 'nautilus-harness-references/1' in row['host_state_json']
        assert 'Question' not in row['host_state_json']
        assert client.get(f'/api/ai/conversations/{conversation}').json()['messages'][-1]['content'] == 'Preserved answer'
    before = len(requests)
    reopened = create_app(settings, provider_transport=httpx.MockTransport(handler))
    with TestClient(reopened):
        row = reopened.state.learning.database.fetchone('SELECT state,header_json,host_state_json FROM learning_harness_run WHERE id=?', (run_id,))
        assert row['state'] == 'succeeded' and row['header_json'] is None
        assert json.loads(row['host_state_json'])['retired'] is True
        assert json.loads(row['host_state_json'])['summary']['steps'] == 1
        assert reopened.state.learning.database.fetchone('SELECT count(*) FROM learning_harness_event WHERE run_id=?', (run_id,))[0] == 0
        assert reopened.state.database.fetchone('SELECT content FROM message WHERE id=(SELECT response_message_id FROM ai_run WHERE id=?)',
                                               (run_id,))[0] == 'Preserved answer'
        assert len(requests) == before, 'Cleanup recovery must not launch a model or tool'
