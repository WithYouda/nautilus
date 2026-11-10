"""Coach recovery must use the frozen caller, decoder and source erasure contract."""
import asyncio
from contextlib import closing
from dataclasses import replace
import json
import os
from pathlib import Path
import re
import signal
import sqlite3
import sys
import threading
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from app.conversation_prompt import reload as reload_prompt
from app.conversations import ConversationConflict
from app.harness_journal import HarnessJournal, HarnessJournalError
from app.main import create_app
from app.providers import build_provider
from app.purge_storage import register_backup
from conftest import build_settings
from test_coach_conversation import BASE, coach_chat, open_chat, send
from test_harness_bridge import NODE, require_core
from test_evidence_claims import authorize
from test_managed_purge import snapshot
from test_search_runtime import answer_chunk, chat_stream

REPLY = '可以先核对当前计划。'


def coach_response(request):
    body = json.loads(request.content)
    if not body.get('stream'):
        return httpx.Response(200, json={'choices':[{'message':{'content':'合成标题'}}]})
    assert not body.get('tools')
    text = REPLY
    if body.get('response_format') == {'type':'json_object'}:
        system = body['messages'][0]['content']
        token = re.search(r'token必须为([^。]+)', system)[1]
        inputs = json.JSONDecoder().raw_decode(system.split('当前最小摘要：',1)[1])[0]
        text = json.dumps({'reply':REPLY, 'coach':{'actions':[inputs['actions'][0]['id']]},'token':token},ensure_ascii=False)
    return httpx.Response(200, text=chat_stream(answer_chunk(text)))


def worker(root, window):
    def stop():
        print('COACH_BOUNDARY',flush=True)
        threading.Event().wait()
    original = HarnessJournal.mark_result
    def mark(store, status):
        original(store,status)
        if status == 'succeeded' and window == 'completed': stop()
    HarnessJournal.mark_result = mark
    def model(request):
        if window == 'pending' and json.loads(request.content).get('stream'): stop()
        return coach_response(request)
    app = create_app(replace(build_settings(root),harness_node=NODE))
    with TestClient(app) as client:
        ctx = coach_chat.__wrapped__(client)
        if window == 'completed':
            ctx['chats'].teaching_output = lambda *a,**k: {'format':'json'}
        app.state.ai_runs.transport = httpx.MockTransport(model)
        send(ctx,open_chat(ctx)['conversation']['id'])


@pytest.mark.asyncio
@pytest.mark.parametrize('window', ['pending','completed'])
async def test_coach_host_death_replay_and_purge(tmp_path,window):
    require_core()
    process = await asyncio.create_subprocess_exec(sys.executable,str(Path(__file__).resolve()),str(tmp_path),window,
        stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE,start_new_session=True)
    try:
        marker = await asyncio.wait_for(process.stdout.readline(),20)
        if marker != b'COACH_BOUNDARY\n':
            raise AssertionError((marker,(await process.stderr.read()).decode()))
    finally:
        if process.returncode is None:
            os.killpg(process.pid,signal.SIGKILL)
        await process.wait()
    assert process.returncode == -signal.SIGKILL
    calls = []
    def model(request):
        calls.append(request.url.path)
        return coach_response(request)
    transport = httpx.MockTransport(model)
    app = create_app(replace(build_settings(tmp_path),harness_node=NODE),provider_transport=transport)
    with TestClient(app) as client:
        chats, db = app.state.conversations, app.state.learning.database
        owner = authorize(client)['id']
        stale = chats.database.fetchone("SELECT id FROM ai_run WHERE identity_id=? AND status='running'",(owner,))
        assert client.get('/api/ai/runs/'+stale['id']+'/stream').status_code == 200
        run = chats.database.fetchone("SELECT * FROM ai_run WHERE id=?",(stale['id'],))
        assert run and run['status']=='failed' and not calls
        owner, conversation, run_id = run['identity_id'],run['conversation_id'],run['id']
        frozen = json.loads(run['config_snapshot_json'])
        assert frozen['executor']['persistence']=='references' and frozen['executor']['coach_contract']==1
        plan = frozen['coach']['inputs']['plans'][0]['id']
        journal = db.fetchone('SELECT source_refs_json,host_state_json FROM learning_harness_run WHERE id=?',(run_id,))
        refs = {(r['kind'],r['id']) for r in json.loads(journal[0])}
        assert {('plan_content',plan),('coach_conversation',conversation)} <= refs
        assert 'COACH_PLAN_PRIVATE_TITLE' not in journal[1]
        for event in db.fetchall('SELECT payload_json FROM learning_harness_event WHERE run_id=?',(run_id,)):
            assert 'COACH_PLAN_PRIVATE_TITLE' not in event[0]
        state = SimpleNamespace(identity_id=owner,conversation_id=conversation,run_id=run_id,artifact_revision=None)
        msgs = reload_prompt(chats,owner,run_id)['messages']
        _,config,_ = chats.runtime_for_conversation(owner,conversation,None)
        provider = build_provider(config,transport=transport)
        async def recover(authorized):
            return await app.state.ai_runs.harness.checked_coach_continuation(provider,msgs,conversation=(chats,state),
                check=lambda:None,continue_authorized=authorized)
        with pytest.raises(HarnessJournalError,match='explicit_continue_required'):
            await recover(False)
        wrong_provider = build_provider(replace(config,model='other-model'),transport=transport)
        with pytest.raises(HarnessJournalError,match='configuration_changed'):
            await app.state.ai_runs.harness.checked_coach_continuation(wrong_provider,msgs,conversation=(chats,state),
                check=lambda:None,continue_authorized=True)
        old_messages = chats.list_messages(owner,conversation)
        text, meta = await recover(True)
        assert text==REPLY and meta['role']=='coach' and meta['actions'] and all(a['available'] for a in meta['actions'])
        assert len(calls)==(1 if window=='pending' else 0)
        assert (await recover(True)) == (text,meta) and len(calls)==(1 if window=='pending' else 0)
        assert chats.list_messages(owner,conversation)==old_messages
        guard = chats.coach_conversations.send_guard(owner,conversation,frozen['coach']['source_revision'])
        guard()
        if window == 'completed':
            with closing(sqlite3.connect(db.database_path)) as c, c:
                c.execute("UPDATE learning_plan SET title='Changed source revision' WHERE owner_id=? AND id=?",(owner,plan))
        else:
            with db.transaction(immediate=True) as c:
                c.execute("UPDATE learning_plan SET title='Changed source revision' WHERE owner_id=? AND id=?",(owner,plan))
        with pytest.raises(ConversationConflict,match='依据已变化'):
            guard()
        with pytest.raises(ConversationConflict,match='依据已变化'):
            await recover(True)
        assert len(calls)==(1 if window=='pending' else 0)
        backup = snapshot(db,tmp_path/'coach-journal-backup.sqlite3')
        register_backup(db.database_path,backup)
        if window == 'pending':
            response = client.post(BASE+'/'+conversation+'/purge',json={'confirm':True,'request_key':'erase-coach-harness'})
        else:
            base = '/api/learning/plans/'+plan
            revision = client.get(base+'/organization').json()['revision']
            response = client.post(base+'/organization-content/purge',json={'expected_revision':revision,
                'request_key':'erase-coach-harness','confirmation':'PURGE'})
        assert response.status_code==200,response.text
        assert response.json()['purge_report']['status']=='complete'
        with closing(sqlite3.connect(backup)) as copied:
            for c in (db.connection,copied):
                assert c.execute('SELECT state FROM learning_harness_run WHERE id=?',(run_id,)).fetchone()[0]=='purged'
                assert c.execute('SELECT count(*) FROM learning_harness_event WHERE run_id=?',(run_id,)).fetchone()[0]==0
                assert c.execute('SELECT count(*) FROM learning_harness_effect WHERE run_id=?',(run_id,)).fetchone()[0]==0
        with pytest.raises(HarnessJournalError,match='not_resumable'):
            await recover(True)


def test_plan_erasure_source_follows_only_contributing_owned_coach_answers():
    from app.coach_conversation_purge import execution_sources
    with closing(sqlite3.connect(':memory:')) as c:
        c.execute('CREATE TABLE ai_run (id TEXT,identity_id TEXT,conversation_id TEXT,response_message_id TEXT,config_snapshot_json TEXT)')
        for run, owner, plan, history in [
            ('first','a','original-plan',[]), ('second','a','later-plan',['first']),
            ('other','b','foreign-plan',[]), ('sibling','a','unrelated-plan',[]),
            ('current','a','current-plan',['second','other']),
        ]:
            config = {'coach':{'role':'coach','inputs':{'plans':[{'id':plan}]}},'source_history_message_ids':history}
            c.execute('INSERT INTO ai_run VALUES (?,?,?,?,?)',(run,owner,'conversation-'+run,run,json.dumps(config)))
        chats = SimpleNamespace(database=SimpleNamespace(fetchall=lambda sql,params:c.execute(sql,params).fetchall()))
        sources = execution_sources(chats,'a','current')
        assert {i for kind,i in sources if kind=='plan_content'}=={'original-plan','later-plan','current-plan'}
        assert {i for kind,i in sources if kind=='coach_conversation'}=={'conversation-first','conversation-second','conversation-current'}


@pytest.mark.asyncio
async def test_public_coach_continue_keeps_old_version_and_decodes_navigation(tmp_path):
    require_core()
    proc = await asyncio.create_subprocess_exec(sys.executable,str(Path(__file__).resolve()),str(tmp_path),'completed',
        stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE,start_new_session=True)
    try:
        marker = await asyncio.wait_for(proc.stdout.readline(),20)
        if marker != b'COACH_BOUNDARY\n':
            raise AssertionError((marker,(await proc.stderr.read()).decode()))
    finally:
        if proc.returncode is None: os.killpg(proc.pid,signal.SIGKILL)
        await proc.wait()
    calls = []
    def model(request):
        if json.loads(request.content).get('stream'): calls.append(request.url.path)
        return coach_response(request)
    app = create_app(replace(build_settings(tmp_path),harness_node=NODE),provider_transport=httpx.MockTransport(model))
    with TestClient(app) as client:
        from test_ai_conversations import read_sse
        authorize(client)
        db = app.state.database
        run = dict(db.fetchone("SELECT * FROM ai_run WHERE workflow='tutor_chat'"))
        cid, old_id = run['conversation_id'], run['response_message_id']
        read_sse(client,run['id'])
        old = tuple(db.fetchone('SELECT * FROM message WHERE id=?',(old_id,)))
        detail = client.get('/api/ai/conversations/'+cid).json()
        assert next(m for m in detail['messages'] if m['id']==old_id)['can_continue']
        response = client.post(f'/api/ai/conversations/{cid}/messages/{old_id}/continue')
        assert response.status_code == 202, response.text
        new = response.json()['run']
        events = read_sse(client,new['id'])
        assert events[-1][0]=='done', events[-1]
        detail = client.get('/api/ai/conversations/'+cid).json()
        answer = next(m for m in detail['messages'] if m['id']==new['response_message_id'])
        assert answer['content']==REPLY
        assert answer['coach']['actions'] and all(a['available'] for a in answer['coach']['actions'])
        assert tuple(db.fetchone('SELECT * FROM message WHERE id=?',(old_id,))) == old
        assert calls == []


def test_unusable_coach_envelope_keeps_failure_and_releases_live_prompt(tmp_path):
    from app.harness_conversation import recover_device_runs
    require_core()
    app = create_app(replace(build_settings(tmp_path),harness_node=NODE))
    with TestClient(app) as client:
        ctx = coach_chat.__wrapped__(client)
        ctx['chats'].teaching_output = lambda *a,**k: {'format':'json'}
        app.state.ai_runs.transport = httpx.MockTransport(lambda _:
            httpx.Response(200,text=chat_stream(answer_chunk('{"unexpected":"synthetic"}'))))
        accepted,_ = send(ctx,open_chat(ctx)['conversation']['id'])
        run_id = accepted['run']['id']
        saved = ctx['chats'].database.fetchone('SELECT status,error_kind FROM ai_run WHERE id=?',(run_id,))
        assert tuple(saved)==('failed','empty_response')
        db = ctx['db']
        def journal_state():
            return db.fetchone('SELECT state FROM learning_harness_run WHERE id=?',(run_id,))[0]
        assert journal_state()=='failed' and app.state.ai_runs._runs[run_id].harness_journal is None
        with db.transaction(immediate=True) as connection:
            connection.execute("UPDATE learning_harness_run SET state='succeeded' WHERE id=?",(run_id,))
        recover_device_runs(ctx['chats'])
        assert journal_state()=='failed'


if __name__ == '__main__':
    worker(Path(sys.argv[1]),sys.argv[2])
