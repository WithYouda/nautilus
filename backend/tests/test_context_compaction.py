import asyncio
import json
import stat

import httpx
import pytest

from app.context_compaction import estimate_conversation_context, estimate_tokens, resolve_compaction_policy
from app.conversations import ConversationConflict, ConversationError
from app.preferences import DEFAULT_COMPACTION
from test_ai_conversations import authorize, configure_provider, make_client


def turn(chats, owner, cid, name, **kwargs):
    run = chats.prepare_run(owner, cid, content='问题' + name, client_message_id=name, **kwargs)['run']
    chats.finalize_run(run['id'], 'succeeded', content='答案' + name)
    return run


def room(client):
    authorize(client)
    provider = configure_provider(client)
    cid = client.post('/api/ai/conversations', json={'context_scope': 'independent'}).json()['conversation']['id']
    chats = client.app.state.conversations
    owner = chats.database.fetchone('SELECT identity_id FROM conversation WHERE id=?', (cid,))[0]
    return chats, owner, cid, provider


def test_policy_unknown_window_cap_precedence_and_tiny_window():
    options = {'auto_compact_mode': 'fixed', 'auto_compact_tokens': 560000}
    assert resolve_compaction_policy(1000000, options, DEFAULT_COMPACTION)['effective_limit_tokens'] == 560000
    limited = resolve_compaction_policy(128000, options, DEFAULT_COMPACTION)
    assert limited['effective_limit_tokens'] == 108800 and limited['clamped'] and limited['source'] == 'model'
    assert resolve_compaction_policy(None, {}, DEFAULT_COMPACTION)['effective_limit_tokens'] is None
    assert resolve_compaction_policy(None, options, DEFAULT_COMPACTION)['effective_limit_tokens'] == 560000
    assert resolve_compaction_policy(2048, options, DEFAULT_COMPACTION)['effective_limit_tokens'] == 1740
    assert resolve_compaction_policy(100000, {'auto_compact_mode': 'off'}, DEFAULT_COMPACTION)['effective_limit_tokens'] is None


def test_usage_last_step_not_accumulated_and_newer_checkpoint_invalidates_it():
    message = dict(id='a', role='assistant', content='甲乙', updated_at='2026-11-17T10:55Z',
                   generation_trace={'usage': {'input_tokens': 41000, 'output_tokens': 900, 'requests': 4},
                                     'last_provider_usage': {'input_tokens': 16000, 'output_tokens': 150}})
    saved = {'model': {'id': 'model'}}
    values = dict(system_text='hello', saved=saved, model_id='model', last=message, pending_text='追问',
                  pending_images=1, limit=18000, window=100000)
    result = estimate_conversation_context([message], **values)
    assert result['calibrated'] and result['total_tokens'] == 16150 + 1024 + estimate_tokens('追问')
    assert result['ratio_trigger'] == result['total_tokens'] / 18000 and result['tone'] == 'high'
    values['checkpoint'] = {'id': 'checkpoint', 'summary': '接续', 'updated_at': '2026-11-17T11:00Z'}
    result = estimate_conversation_context([message], **values)
    assert not result['calibrated'] and result['summary_tokens'] == estimate_tokens('接续')
    assert result['total_tokens'] == sum(result[k] for k in ('system_and_materials_tokens', 'summary_tokens', 'history_tokens'))


def test_api_branch_summary_edit_undo_roundtrip_and_private_purge(tmp_path):
    requests = []
    def provider_call(request):
        payload = json.loads(request.content)
        requests.append(payload)
        return httpx.Response(200, json={'choices': [{'message': {'content': '【学习目标】保留矩阵运算。'}}]})

    with make_client(tmp_path, provider_call) as client:
        assert client.get('/api/ai/conversations/other/context').status_code == 401
        chats, owner, cid, provider = room(client)
        base = f'/api/ai/conversations/{cid}/context'
        prefs = client.get('/api/preferences').json()
        invalid = {**DEFAULT_COMPACTION, 'keep_recent_turns': 7}
        assert client.put('/api/preferences', json={**prefs, 'context_compaction': invalid}).status_code == 422
        opts = {'type': 'chat', 'name': '数学模型', 'inputs': ['text'], 'outputs': ['text'], 'abilities': [],
                'context': 100000, 'headers': {'X-Test': 'synthetic-test'}}
        assert client.patch('/api/ai/providers/' + provider['id'], json={
            'connection_settings': {'model_options': {'gpt-4o': opts}}}).is_success
        policy = client.put(base + '/limit', json={'mode':'fixed', 'tokens':100000}).json()['policy']
        assert policy['source'] == 'model' and policy['effective_limit_tokens'] == 85000 and policy['global_limit_tokens'] == 80000
        assert chats.connection_settings(provider)['model_options']['gpt-4o']['headers'] == {'x-test': 'synthetic-test'}
        assert client.put(base + '/limit', json={'mode':'inherit'}).json()['policy']['source'] == 'global'
        old = turn(chats, owner, cid, '旧轮')
        turn(chats, owner, cid, '中轮')
        recent = turn(chats, owner, cid, '新轮')
        before = [tuple(r) for r in chats.database.fetchall('SELECT * FROM message WHERE conversation_id=? ORDER BY sequence', (cid,))]
        before_runs = [tuple(r) for r in chats.database.fetchall('SELECT * FROM ai_run WHERE conversation_id=? ORDER BY rowid', (cid,))]
        response = client.post(base+'/compact', json={'focus_hint':'推导与公式'})
        assert response.is_success, response.text
        saved = response.json()['active_checkpoint']
        assert saved['anchor_message_id'] == old['response_message_id'] and saved['covered_message_count'] == 2
        assert saved['reason'] == 'manual' and saved['strategy'] == 'structured_summary'
        assert saved['active'] and saved['tokens_before'] > 0 and saved['tokens_after'] > 0
        assert saved['focus_hint'] == '推导与公式'
        prompt = requests[0]['messages'][1]['content']
        assert '旧轮' in prompt and '中轮' not in prompt and '新轮' not in prompt and '推导与公式' in prompt
        disk = tmp_path / 'runtime' / 'compactions' / owner / (cid + '.json')
        def stored():
            raw = json.loads(disk.read_text())
            assert raw.keys() == {'version', 'checkpoints'} and raw['version'] == 1
            return raw['checkpoints']
        assert stat.S_IMODE(disk.stat().st_mode) == 0o600 and stored()[0]['summary'] == saved['summary']
        assert client.get(base, params={'leaf_id': old['request_message_id']}).json()['active_checkpoint'] is None
        endpoint = base + '/checkpoint/' + saved['id']
        assert client.put(endpoint, json={'summary':'不应修改', 'leaf_id':old['request_message_id']}).status_code == 409
        edited = client.put(endpoint, json={'summary': '手动接续', 'leaf_id': recent['response_message_id']}).json()
        assert edited['active_checkpoint']['summary'] == '手动接续' and stored()[0]['tokens_after'] < saved['tokens_after']
        assert [tuple(r) for r in chats.database.fetchall('SELECT * FROM message WHERE conversation_id=? ORDER BY sequence', (cid,))] == before
        assert [tuple(r) for r in chats.database.fetchall('SELECT * FROM ai_run WHERE conversation_id=? ORDER BY rowid', (cid,))] == before_runs
        next_run = turn(chats, owner, cid, '第四轮')
        next_response = client.post(base + '/compact', json={'leaf_id': next_run['response_message_id']})
        assert next_response.is_success, next_response.text
        next_cp = next_response.json()['active_checkpoint']
        assert next_cp['covered_message_count'] == 4 and '手动接续' in requests[-1]['messages'][1]['content']
        assert '旧轮' not in requests[-1]['messages'][1]['content'] and '中轮' in requests[-1]['messages'][1]['content']
        assert client.delete(base+'/checkpoint/'+next_cp['id']).json()['active_checkpoint']['id'] == saved['id']
        assert client.delete(endpoint).json()['active_checkpoint'] is None and not any(r['active'] for r in stored())
        assert client.delete('/api/ai/conversations/' + cid).is_success
        assert not disk.exists()


def test_store_rejects_symlink_and_traversal_without_read_write_or_purge(tmp_path):
    with make_client(tmp_path, lambda req: httpx.Response(500)) as client:
        chats, owner, cid, _ = room(client)
        engine = chats.context_compaction
        target = tmp_path / 'protected'
        target.mkdir()
        marker = target / (cid + '.json')
        marker.write_text('private-original')
        engine._write(owner, cid, [{'active': True}])
        assert engine._records(owner, cid) == [{'active': True}]
        engine.forget(owner, cid)
        (engine.root / owner).rmdir()
        (engine.root / owner).symlink_to(target, target_is_directory=True)
        def refused():
            for action in (lambda: engine._records(owner, cid), lambda: engine._write(owner, cid, [{}]), lambda: engine.forget(owner, cid)):
                with pytest.raises(ConversationError):
                    action()
            assert marker.read_text() == 'private-original'
        refused()
        (engine.root / owner).unlink()
        (engine.root / owner).mkdir()
        (engine.root / owner / (cid + '.json')).symlink_to(marker)
        refused()
        for bad in ('../escape', '.', '/', ''):
            with pytest.raises(ConversationError):
                engine._records(bad, cid)
            with pytest.raises(ConversationError):
                engine.forget(owner, bad)


async def test_cancellation_concurrency_and_failed_summary_never_replace_checkpoint(tmp_path):
    started = asyncio.Event()
    release = asyncio.Event()
    state = 'ready'

    async def handle(request):
        if state == 'blocked':
            started.set()
            await release.wait()
        if state == 'fail':
            return httpx.Response(400, json={'error': {'message': 'rejected'}})
        return httpx.Response(200, json={'choices': [{'message': {'content': '可继续的摘要'}}]})

    with make_client(tmp_path, handle) as client:
        chats, owner, cid, _ = room(client)
        prefs = chats.preferences.get(owner)
        prefs['context_compaction']['keep_recent_turns'] = 0
        chats.preferences.save(owner, prefs)
        turn(chats, owner, cid, '第一')
        engine = chats.context_compaction
        first = await engine.compact(owner, cid)
        turn(chats, owner, cid, '第二')
        sidecar = tmp_path / 'runtime' / 'compactions' / owner / (cid + '.json')
        before = sidecar.read_bytes()
        state = 'blocked'
        pending = asyncio.create_task(engine.compact(owner, cid))
        await asyncio.wait_for(started.wait(), timeout=2)
        with pytest.raises(ConversationConflict):
            await engine.compact(owner, cid)
        pending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await pending
        assert sidecar.read_bytes() == before
        state = 'fail'
        with pytest.raises(ConversationError, match='生成压缩摘要失败'):
            await engine.compact(owner, cid)
        assert sidecar.read_bytes() == before
        state = 'blocked'
        started.clear()
        pending = asyncio.create_task(engine.compact(owner, cid))
        await asyncio.wait_for(started.wait(), timeout=2)
        engine.change_checkpoint(owner, cid, first['id'], None, '压缩期间用户编辑')
        release.set()
        with pytest.raises(ConversationConflict):
            await pending
        assert engine.status(owner, cid)['active_checkpoint']['summary'] == '压缩期间用户编辑'
