"""Continuation preserves answer versions and resumes their accumulated evidence."""
import asyncio
from dataclasses import replace
import json
import os
from pathlib import Path
import signal
import sys
import threading

import httpx
import pytest
from fastapi.testclient import TestClient

from app.harness_conversation import recover_device_runs
from app.harness_journal import HarnessJournal
from app.main import create_app
from conftest import build_settings
from test_ai_conversations import authorize, configure_provider, read_sse
from test_conversation_branches import new_chat
from test_harness_bridge import NODE, require_core
from test_knowledge_runtime import knowledge_selection, local_call
from test_material_image_runtime import capability, upload
from test_search_runtime import answer_chunk, chat_stream


def pause():
    print('VERSION_BOUNDARY', flush=True)
    threading.Event().wait()


def app_at(root, handler):
    return create_app(replace(build_settings(root), harness_node=NODE), provider_transport=httpx.MockTransport(handler))


def worker(root, mode):
    def handler(request):
        body = json.loads(request.content)
        if not body.get('stream'):
            return httpx.Response(200, json={'choices':[{'message':{'content':'Title'}}]})
        if mode != 'knowledge_continue':
            (root/'original-input.json').write_text(json.dumps(body['messages']))
            pause()
        if any(message.get('role') == 'tool' for message in body['messages']):
            pause()
        return httpx.Response(200, text=chat_stream(
            {'delta':{'content':'已找到的部分说明。'}}, local_call()))

    app = app_at(root, handler)
    with TestClient(app) as client:
        authorize(client)
        if mode == 'knowledge_continue':
            run = dict(app.state.database.fetchone("SELECT * FROM ai_run WHERE workflow='tutor_chat'"))
            read_sse(client, run['id'])
            response = client.post(f"/api/ai/conversations/{run['conversation_id']}/messages/{run['response_message_id']}/continue")
        else:
            provider = configure_provider(client)
            cid = new_chat(client)
            extra = {}
            if mode == 'image':
                capability(client, provider)
                material = upload(client, '/api/materials/conversation/' + cid)
                extra['source_scope'] = {'mode':'reference','version_ids':[material['id']]}
                app.state.conversations.teaching_output = lambda *a, **k: {'format':'json','version':1}
            else:
                vault = root/'vault'
                vault.mkdir()
                (vault/'note.md').write_text('matrix\nIMMUTABLE-CONTINUATION-EVIDENCE')
                connection = client.put('/api/obsidian/connection', json={
                    'root_path':str(vault),'expected_revision':None}).json()['connection']
                extra['source_scope'] = knowledge_selection(connection)
            response = client.post(f'/api/ai/conversations/{cid}/messages', json={
                'content':'解释第一步', 'client_message_id':'versions', 'search':{'mode':'off'}, **extra})
        assert response.status_code == 202, response.text
        threading.Event().wait()


async def kill_at_boundary(root, mode):
    process = await asyncio.create_subprocess_exec(sys.executable, str(Path(__file__).resolve()), str(root), mode,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, start_new_session=True)
    try:
        marker = await asyncio.wait_for(process.stdout.readline(), 20)
        if marker != b'VERSION_BOUNDARY\n':
            raise AssertionError((marker, (await process.stderr.read()).decode()))
    finally:
        if process.returncode is None:
            os.killpg(process.pid, signal.SIGKILL)
        await process.wait()
    assert process.returncode == -signal.SIGKILL


@pytest.mark.asyncio
@pytest.mark.parametrize('purged', [False, True], ids=['resume', 'purge'])
async def test_image_teaching_continuation_reconstructs_input_and_adopts_new_answer(tmp_path, purged):
    require_core()
    await kill_at_boundary(tmp_path, 'image')
    calls = []
    def handler(request):
        body = json.loads(request.content)
        if body.get('stream'):
            calls.append(body)
            original = json.loads((tmp_path/'original-input.json').read_text())
            assert body['messages'][:len(original)] == original
            assert sum(isinstance(m.get('content'), list) for m in body['messages']) == 1
            context = next(json.loads(m['content'].split('\n',1)[1]) for m in body['messages']
                           if isinstance(m.get('content'),str) and m['content'].startswith('Nautilus 本轮执行上下文'))
            proposal = dict(step='图中的第一步。',attempt=None,mode=None,help=None,practice=None,
                            project=None,adaptation=None,learning=None)
            raw = json.dumps({'reply':'图中的第一步。','teaching':proposal,'token':context['token']})
            return httpx.Response(200, text=chat_stream(answer_chunk(raw)))
        return httpx.Response(200, json={'choices':[{'message':{'content':'Title'}}]})
    app = app_at(tmp_path, handler)
    with TestClient(app) as client:
        authorize(client)
        db = app.state.database
        run = dict(db.fetchone("SELECT * FROM ai_run WHERE workflow='tutor_chat'"))
        cid, old_id = run['conversation_id'], run['response_message_id']
        read_sse(client, run['id'])
        assert calls == []
        old = tuple(db.fetchone('SELECT * FROM message WHERE id=?',(old_id,)))
        frozen = json.loads(db.fetchone('SELECT config_snapshot_json FROM ai_run WHERE id=?',(run['id'],))[0])
        assert frozen['executor']['persistence'] == 'references'
        payload = (tmp_path/'original-input.json').read_text()
        image_url = next(p['image_url']['url'] for m in json.loads(payload) if isinstance(m['content'],list)
                         for p in m['content'] if p['type']=='image_url')
        journal = app.state.learning.database.fetchone('SELECT host_state_json FROM learning_harness_run WHERE id=?',(run['id'],))[0]
        assert image_url.split(',')[1] not in journal
        if purged:
            material_id = frozen['source_scope']['material_ids'][0]
            cleared = client.post(f'/api/materials/conversation/{cid}/{material_id}/purge')
            assert cleared.status_code == 200, cleared.text
            response = client.post(f'/api/ai/conversations/{cid}/messages/{old_id}/continue')
            assert response.status_code == 409 and calls == []
            assert db.fetchone('SELECT count(*) FROM ai_run')[0] == 1
            assert app.state.learning.database.fetchone(
                'SELECT state FROM learning_harness_run WHERE id=?',(run['id'],))[0] == 'purged'
            return
        response = client.post(f'/api/ai/conversations/{cid}/messages/{old_id}/continue')
        assert response.status_code == 202, response.text
        new = response.json()['run']
        events = read_sse(client, new['id'])
        assert events[-1][0] == 'done', events[-1]
        detail = client.get('/api/ai/conversations/'+cid).json()
        answer = next(m for m in detail['messages'] if m['id']==new['response_message_id'])
        assert answer['content'] == '图中的第一步。' and len(calls)==1
        saved = json.loads(db.fetchone('SELECT config_snapshot_json FROM ai_run WHERE id=?',(new['id'],))[0])
        assert saved['teaching']['answer_id'] == answer['id']
        result = saved['teaching']['result']
        assert not saved['teaching'].get('not_applied_reason')
        assert result['after']['step']['source_answer_id']==answer['id']
        assert tuple(db.fetchone('SELECT * FROM message WHERE id=?',(old_id,))) == old


@pytest.mark.asyncio
async def test_second_continuation_keeps_nonempty_version_and_new_evidence(tmp_path, monkeypatch):
    require_core()
    await kill_at_boundary(tmp_path, 'knowledge')
    await kill_at_boundary(tmp_path, 'knowledge_continue')
    (tmp_path/'vault/note.md').write_text('matrix\nCHANGED-LIVE-NOTE')
    calls = []
    def handler(request):
        body = json.loads(request.content)
        if body.get('stream'):
            calls.append(body)
            wire = json.dumps(body)
            assert 'IMMUTABLE-CONTINUATION-EVIDENCE' in wire and 'CHANGED-LIVE-NOTE' not in wire
            assert any(m.get('role')=='tool' for m in body['messages'])
            return httpx.Response(200, text=chat_stream(answer_chunk('完整说明【资料1】')))
        return httpx.Response(200, json={'choices':[{'message':{'content':'Title'}}]})
    app = app_at(tmp_path, handler)
    with TestClient(app) as client:
        authorize(client)
        db = app.state.database
        runs = [dict(r) for r in db.fetchall("SELECT * FROM ai_run WHERE workflow='tutor_chat' ORDER BY created_at")]
        assert len(runs)==2
        root, interrupted = runs
        read_sse(client, interrupted['id'])
        assert calls == []
        root_before = tuple(db.fetchone('SELECT * FROM ai_run WHERE id=?',(root['id'],)))
        partial_before = tuple(db.fetchone('SELECT * FROM message WHERE id=?',(interrupted['response_message_id'],)))
        message = db.fetchone('SELECT content FROM message WHERE id=?',(interrupted['response_message_id'],))
        assert message['content'] == '已找到的部分说明。'
        original = json.loads(root['config_snapshot_json'])
        partial = json.loads(db.fetchone('SELECT config_snapshot_json FROM ai_run WHERE id=?',(interrupted['id'],))[0])
        assert not original['source_scope'].get('knowledge_references')
        assert partial['source_scope']['knowledge_references']
        # Exercise the publication/cleanup crash window without another model request.
        retire = HarnessJournal.retire_content
        monkeypatch.setattr(HarnessJournal, 'retire_content', lambda self: None)
        cid = root['conversation_id']
        response = client.post(f"/api/ai/conversations/{cid}/messages/{interrupted['response_message_id']}/continue")
        assert response.status_code == 202, response.text
        new = response.json()['run']
        events = read_sse(client, new['id'])
        assert events[-1][0]=='done', events[-1]
        assert len(calls)==1
        saved = json.loads(db.fetchone('SELECT config_snapshot_json FROM ai_run WHERE id=?',(new['id'],))[0])
        assert saved['source_scope']['knowledge_references'] == partial['source_scope']['knowledge_references']
        assert saved['search_trace'] == {**partial['search_trace'], 'requests':partial['search_trace'].get('requests', [])}
        assert tuple(db.fetchone('SELECT * FROM ai_run WHERE id=?',(root['id'],))) == root_before
        assert tuple(db.fetchone('SELECT * FROM message WHERE id=?',(interrupted['response_message_id'],))) == partial_before
        ldb = app.state.learning.database
        assert ldb.fetchone('SELECT header_json FROM learning_harness_run WHERE id=?',(root['id'],))[0]
        monkeypatch.setattr(HarnessJournal, 'retire_content', retire)
        recover_device_runs(app.state.conversations)
        assert ldb.fetchone('SELECT header_json FROM learning_harness_run WHERE id=?',(root['id'],))[0] is None
        assert len(calls)==1


if __name__ == '__main__':
    worker(Path(sys.argv[1]), sys.argv[2])
