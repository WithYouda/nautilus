import asyncio
import json
from dataclasses import replace

import httpx
import pytest
from fastapi.testclient import TestClient

from app.conversation_prompt import reload as reload_prompt
from app.main import create_app
from app.sync_conversation import _portable, export_snapshot
from conftest import build_settings
from test_ai_conversations import authorize, configure_provider, identity_id, read_sse
from test_conversation_branches import new_chat, send
from test_harness_bridge import NODE, require_core
from test_search_runtime import answer_chunk, chat_stream
from test_sync_conversation import anchor, apply, capture, mapped, receiver


@pytest.mark.parametrize('scenario,harness', [
    ('automatic', False), ('overflow', False), ('overflow', True),
    ('already_compacted', False), ('partial', True), ('second_rejection', False)
])
def test_compaction_at_main_dispatch_and_reload(tmp_path, scenario, harness):
    if harness:
        require_core()
    requests, summaries = [], []
    summary = '独立保留的压缩摘要'
    original = '最早一轮的问题原文'
    sending = False

    def upstream(request):
        body = json.loads(request.content)
        if not body.get('stream'):
            summarizing = '接续的摘要' in body['messages'][0]['content']
            if summarizing:
                summaries.append(body)
            return httpx.Response(200, json={'choices': [{'message': {'content': summary if summarizing else '标题'}}]})
        if sending:
            requests.append(body)
            if scenario == 'partial':
                return httpx.Response(200, text='data: {"choices":[{"delta":{"reasoning_content":"partial"}}]}\n\n'
                                      'data: {"error":{"message":"too many tokens"}}\n\n')
            if scenario in ('already_compacted', 'second_rejection') or scenario == 'overflow' and len(requests) == 1:
                return httpx.Response(400, json={'error': {'message': 'too many tokens'}})
        return httpx.Response(200, text=chat_stream(answer_chunk('回答正文')))

    settings = build_settings(tmp_path)
    if harness:
        settings = replace(settings, harness_node=NODE)
    with TestClient(create_app(settings, provider_transport=httpx.MockTransport(upstream))) as client:
        authorize(client)
        configure_provider(client)
        owner, cid = identity_id(client), new_chat(client)
        chats = client.app.state.conversations
        root = f'/api/ai/conversations/{cid}'
        auto = scenario in ('automatic', 'already_compacted')
        preferences = client.get('/api/preferences').json()
        preferences['context_compaction'].update(mode='fixed', fixed_tokens=10000 if auto else 1000000,
                                                 keep_recent_turns=0)
        assert client.put('/api/preferences', json=preferences).is_success
        first = send(client, cid, original)
        sending = True
        current = '接着讨论' + ('学' * 7400 if auto else '')
        result = client.post(root + '/messages', json={'content': current, 'client_message_id': 'current'})
        assert result.status_code == 202, result.text
        run = result.json()['run']
        read_sse(client, run['id'])
        saved = chats.owned_run(owner, run['id'])
        snapshot = json.loads(saved['config_snapshot_json'])
        trace = snapshot['generation_trace']
        parts = [p for p in trace['parts'] if p.get('name') == 'context_compaction']
        if scenario == 'partial':
            assert saved['status'] == 'failed' and saved['error_kind'] == 'context_limit', saved['error_message']
            assert len(requests) == 1 and not parts and not summaries
            return
        assert len(summaries) == len(parts) == 1
        assert first in snapshot['source_history_message_ids'] and not snapshot['prompt_history_message_ids']
        assert parts[0]['status'] == 'succeeded' and parts[0]['label'].startswith('已压缩上下文 · ')
        assert 'before_tokens' in parts[0] and 'after_tokens' in parts[0]
        assert len(requests) == (1 if auto else 2)
        if not auto:
            assert original in json.dumps(requests[0], ensure_ascii=False)
        assert summary in json.dumps(requests[-1], ensure_ascii=False)
        assert original not in json.dumps(requests[-1], ensure_ascii=False)
        assert requests[-1]['messages'][-1]['content'] == current
        if scenario in ('already_compacted', 'second_rejection'):
            assert saved['status'] == 'failed' and saved['error_kind'] == 'context_limit'
            return
        assert saved['status'] == 'succeeded', saved['error_message']
        portable = export_snapshot(snapshot)
        assert _portable(portable) == portable
        assert summary not in json.dumps(portable, ensure_ascii=False)
        assert 'context_pressure_policy' not in portable
        assert portable['source_history_message_ids'] == snapshot['source_history_message_ids']
        assert parts[0] in portable['generation_trace']['parts']
        checkpoint = snapshot['context_compaction']
        service = chats.context_compaction
        service.change_checkpoint(owner, cid, checkpoint['id'], first, '之后编辑的内容')
        service.change_checkpoint(owner, cid, checkpoint['id'], first, None)
        reconstructed = reload_prompt(chats, owner, run['id'])['messages']
        assert summary in json.dumps(reconstructed, ensure_ascii=False)
        assert original not in json.dumps(reconstructed, ensure_ascii=False)


def test_frozen_summary_sync_projection_and_transitive_material_purge(tmp_path, receiver):
    secret = '本机冻结的摘要正文'
    streamed = []
    def upstream(request):
        body = json.loads(request.content)
        if body.get('stream'):
            streamed.append(body['messages'])
            event = {'choices': [answer_chunk('公开回答')], 'usage': {'prompt_tokens': 120, 'completion_tokens': 8}}
            return httpx.Response(200, text='data: ' + json.dumps(event) + '\n\ndata: [DONE]\n\n')
        content = secret if '接续的摘要' in body['messages'][0]['content'] else '另一条辅助建议'
        return httpx.Response(200, json={'choices': [{'message': {'content': content}}]})
    with TestClient(create_app(build_settings(tmp_path / 'source'),
                               provider_transport=httpx.MockTransport(upstream))) as client:
        authorize(client)
        configure_provider(client)
        owner, cid = identity_id(client), new_chat(client)
        source = client.app.state.database
        mapped(source, owner)
        preferences = client.get('/api/preferences').json()
        preferences['context_compaction'].update(mode='off', keep_recent_turns=0)
        assert client.put('/api/preferences', json=preferences).is_success
        materials = f'/api/materials/conversation/{cid}'
        one = client.post(materials, json={'title':'A', 'content':'第一份资料'}).json()
        two = client.post(materials, json={'title':'B', 'content':'第二份资料'}).json()
        first = send(client, cid, '第一轮的原话', source_scope={'mode':'reference', 'version_ids':[one['id']]})
        context = f'/api/ai/conversations/{cid}/context'
        compacted = client.post(context + '/compact', json={'leaf_id': first})
        assert compacted.is_success, compacted.text
        checkpoint = compacted.json()['active_checkpoint']
        assert checkpoint['summary'] == secret
        storage = tmp_path / 'source' / 'runtime' / 'compactions' / owner / f'{cid}.json'
        assert storage.is_file()
        second = send(client, cid, '使用第二份资料继续', source_scope={'mode':'reference', 'version_ids':[two['id']]})
        prompt = json.dumps(streamed[-1], ensure_ascii=False)
        assert secret in prompt and '第一轮的原话' not in prompt
        assert prompt.index('第二份资料') < prompt.index(secret)
        anchor(source, receiver, cid)
        for item in source.fetchall('SELECT id FROM ai_run WHERE conversation_id=? ORDER BY created_at,id', (cid,)):
            apply(receiver, capture(source, 'ordinary_answer', item['id']))
        stored = source.fetchone('SELECT config_snapshot_json FROM ai_run WHERE response_message_id=?', (second,))[0]
        imported = receiver.fetchone('SELECT config_snapshot_json FROM ai_run WHERE response_message_id=?', (second,))[0]
        assert secret in stored and secret not in imported
        assert first in json.loads(imported)['source_history_message_ids']
        assert json.loads(imported)['generation_trace']['last_provider_usage'] == {'input_tokens': 120, 'output_tokens': 8}
        branch = client.post(f'/api/ai/conversations/{cid}/branches', json={'message_id': second, 'request_key': 'fork'})
        assert branch.is_success, branch.text
        copied = source.fetchall('SELECT config_snapshot_json FROM ai_run WHERE conversation_id=?',
                                 (branch.json()['conversation']['id'],))
        assert copied and all('context_compaction' not in json.loads(row[0]) for row in copied)
        purge = client.post(f"{materials}/{one['material_id']}/purge")
        assert purge.is_success, purge.text
        scrubbed = source.fetchone('SELECT error_kind,config_snapshot_json FROM ai_run WHERE response_message_id=?', (second,))
        assert scrubbed[0] == 'content_purged' and secret not in scrubbed[1]
        assert not client.get(context).json()['active_checkpoint']
        assert not storage.exists()


@pytest.mark.asyncio
async def test_queued_run_keeps_its_prompt_when_earlier_manual_compaction_finishes(tmp_path):
    summarizing, release = asyncio.Event(), asyncio.Event()
    async def upstream(request):
        body = json.loads(request.content)
        if body.get('stream'):
            return httpx.Response(200, text=chat_stream(answer_chunk('回答')))
        if '接续的摘要' in body['messages'][0]['content']:
            summarizing.set()
            await release.wait()
        return httpx.Response(200, json={'choices': [{'message': {'content': '摘要'}}]})
    with TestClient(create_app(build_settings(tmp_path), provider_transport=httpx.MockTransport(upstream))) as client:
        authorize(client)
        configure_provider(client)
        owner, cid = identity_id(client), new_chat(client)
        prefs = client.get('/api/preferences').json()
        prefs['context_compaction'].update(mode='off', keep_recent_turns=0)
        assert client.put('/api/preferences', json=prefs).is_success
        first = send(client, cid, '原问题')
        chats = client.app.state.conversations
        service = chats.context_compaction
        manual = asyncio.create_task(service.compact(owner, cid, first))
        await asyncio.wait_for(summarizing.wait(), timeout=5)
        try:
            prepared = chats.prepare_run(owner, cid, content='继续', client_message_id='queued')
        finally:
            release.set()
        checkpoint = await manual
        snapshot = json.loads(prepared['run']['config_snapshot_json'])
        assert snapshot['context_compaction'] is None
        assert service.status(owner, cid, first)['active_checkpoint']['id'] == checkpoint['id']
        assert service.status(owner, cid, path=prepared['source_path'], snapshot=snapshot)['active_checkpoint'] is None
        assert first in snapshot['prompt_history_message_ids']
