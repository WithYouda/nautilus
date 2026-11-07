"""Exercise the real discussion route, host death, source readback and domain-owned outcomes."""
import asyncio
from contextlib import closing
from dataclasses import replace
import json
import os
from pathlib import Path
import signal
import sqlite3
import sys
import threading

import httpx
import pytest
from fastapi.testclient import TestClient

from app.harness_journal import HarnessJournal, HarnessJournalError
from app.main import create_app
from app.purge_storage import register_backup
from conftest import build_settings
from test_ai_conversations import authorize, configure_provider
from test_harness_bridge import NODE, require_core
from test_knowledge_runtime import knowledge_selection, local_call
from test_learning_verifications import CHALLENGE, PASS, IDENTITY, create_context
from test_managed_purge import snapshot as backup
from test_search_runtime import answer_chunk, chat_stream

REPLY = '请先说明第一步的依据。'
SUBMITTED = '原始作答-仅从提交重建'
NOTE = 'PRIVATE-NOTE-LINE-REGISTERED-ON-DISCUSSION'
BASE = '/api/learning'


def post(client,url,payload):
    r = client.post(url,json=payload)
    r.raise_for_status()
    return r.json()


def answer(body):
    text = REPLY
    if body.get('response_format') == {'type':'json_object'}:
        msg = next(m['content'] for m in body['messages'] if m['content'].startswith('Nautilus 本轮执行上下文'))
        token = json.loads(msg.split('\n',1)[1])['token']
        result = dict(step=REPLY,attempt=None,mode=None,help=None,practice=None,project=None,adaptation=None,learning=None)
        text = json.dumps({'reply':REPLY,'teaching':result,'token':token},ensure_ascii=False)
    return httpx.Response(200,text=chat_stream(answer_chunk(text)))


def choose_scope(client, did, scope):
    route = '/api/conversation-state/discussion/'+did
    current = client.get(route).json()
    response = client.put(route,json={'expected_revision':current['revision'],'leaf_id':current['leaf_id'],
        'paths':current['paths'],'search_override':current['search_override'],'source_scope':scope})
    response.raise_for_status()
    return response.json()


def worker(root,window):
    fixture = [CHALLENGE,PASS]
    def stop():
        print('DISCUSSION_BOUNDARY',flush=True)
        threading.Event().wait()
    mark = HarnessJournal.mark_result
    def marked(store,state):
        mark(store,state)
        if window == 'completed' and state=='succeeded': stop()
    HarnessJournal.mark_result = marked
    def model(request):
        body = json.loads(request.content)
        if not body.get('stream'):
            raw = fixture.pop(0) if fixture else '{"history_query":null}'
            return httpx.Response(200,json={'choices':[{'message':{'content':raw},'finish_reason':'stop'}]})
        if window == 'pending': stop()
        if window == 'knowledge':
            if any(m.get('role')=='tool' for m in body['messages']): stop()
            return httpx.Response(200,text=chat_stream(local_call()))
        return answer(body)
    app = create_app(replace(build_settings(root),harness_node=NODE),provider_transport=httpx.MockTransport(model))
    with TestClient(app) as client:
        from app.dependencies import current_identity
        for database in (app.state.database, app.state.learning.database):
            with database.transaction() as c:
                c.execute('''INSERT INTO local_identity
                    (id,device_id,display_name,timezone,created_at,updated_at) VALUES (?,?,?,?,?,?)''',
                    (IDENTITY['id'], IDENTITY['device_id'], IDENTITY['display_name'],
                     IDENTITY['timezone'], IDENTITY['created_at'], IDENTITY['created_at']))
        app.dependency_overrides[current_identity] = lambda: IDENTITY
        authorize(client);configure_provider(client)
        app.state.discussions.suggestions = None
        context = create_context(app.state.learning.database,key='discussion-recovery')
        verified = post(client,BASE+'/verifications',dict(**context,mode='ai_challenge',request_key='start'))
        base = BASE+'/verifications/'+verified['id']
        sub = post(client,base+'/submit',{'responses':{'q1':SUBMITTED},'request_key':'submit','evidence_condition':'independent'})
        sid = sub['latest_submission_id']
        post(client,base+'/evaluate',{'submission_id':sid,'request_key':'evaluate'})
        room = post(client,base+'/discussions',{'submission_id':sid,'question_id':'q1','request_key':'open'})
        extra = {}
        if window=='knowledge':
            vault = root/'vault';vault.mkdir();(vault/'note.md').write_text('matrix\n'+NOTE)
            (vault/'new.md').write_text('comet\nCONTINUED-NOTE-CONTENT')
            connection = client.put('/api/obsidian/connection',json={'root_path':str(vault),'expected_revision':None}).json()['connection']
            extra['source_scope'] = knowledge_selection(connection)
            state = choose_scope(client,room['id'],extra['source_scope'])
            extra['current_state_revision'] = state['revision']
        if window=='completed':
            app.state.conversations.teaching_output = lambda *a,**k:{'format':'json','version':1}
        post(client,BASE+'/discussions/'+room['id']+'/messages',
             {'content':'解释第一步','request_key':'discuss','search':{'mode':'off'},**extra})
        threading.Event().wait()


@pytest.mark.asyncio
@pytest.mark.parametrize('window',['pending','completed','knowledge'])
async def test_process_cut_recovers_owned_turn_without_new_version(tmp_path,window):
    require_core()
    proc = await asyncio.create_subprocess_exec(sys.executable,str(Path(__file__).resolve()),str(tmp_path),window,
        stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE,start_new_session=True)
    try:
        line = await asyncio.wait_for(proc.stdout.readline(),20)
        if line!=b'DISCUSSION_BOUNDARY\n':
            raise AssertionError((line,(await proc.stderr.read()).decode()))
    finally:
        if proc.returncode is None: os.killpg(proc.pid,signal.SIGKILL)
        await proc.wait()
    assert proc.returncode == -signal.SIGKILL
    if window=='knowledge':
        (tmp_path/'vault/note.md').write_text('matrix\nDIFFERENT-VAULT-CONTENT')
    sent=[]
    def model(request):
        body=json.loads(request.content);sent.append(body)
        assert body['stream'] and not any('history_query' in m.get('content','') for m in body['messages'] if isinstance(m.get('content'),str))
        wire=json.dumps(body,ensure_ascii=False)
        if window=='knowledge':
            assert NOTE in wire and 'DIFFERENT-VAULT-CONTENT' not in wire and SUBMITTED not in wire
            if len(sent)==1:
                return httpx.Response(200,text=chat_stream(local_call(params={'query':'comet'},call_id='continued-kb')))
            assert 'CONTINUED-NOTE-CONTENT' in wire
        else:assert SUBMITTED in wire
        return answer(body)
    app = create_app(replace(build_settings(tmp_path),harness_node=NODE),provider_transport=httpx.MockTransport(model))
    with TestClient(app) as client:
        from app.dependencies import current_identity
        app.dependency_overrides[current_identity] = lambda: IDENTITY
        authorize(client)
        db=app.state.learning.database
        turn=db.fetchone("SELECT * FROM learning_discussion_turn WHERE request_key='discuss'")
        did,tid=turn['discussion_id'],turn['id']
        snapshot=json.loads(turn['provider_snapshot_json'])
        rid=snapshot['attempt_id']
        assert turn['status']=='failed' and turn['reason']=='interrupted' and not sent
        def before():
            return tuple(db.fetchone('SELECT * FROM learning_discussion_turn WHERE id=?',(tid,)))
        old=before()
        for fragment in [SUBMITTED,NOTE]:
            assert all(fragment not in r[0] for r in db.fetchall('SELECT payload_json FROM learning_harness_event WHERE run_id=?',(rid,)))
            assert fragment not in db.fetchone('SELECT host_state_json FROM learning_harness_run WHERE id=?',(rid,))[0]
        service = app.state.discussions
        async def recover(ok=True):
            return await service.checked_continuation(IDENTITY,did,tid,continue_authorized=ok)
        with pytest.raises(HarnessJournalError,match='explicit_continue_required'):
            await recover(False)
        text, teaching = await recover()
        expected = {'completed':0,'pending':1,'knowledge':2}[window]
        assert text==REPLY and len(sent)==expected
        if window=='completed':
            assert teaching['status']=='applied' and teaching['after']['step']['source_answer_id']==tid
        assert before()==old
        assert await recover() == (text,teaching) and len(sent)==expected
        assert before()==old
        if window=='completed':
            vid=service._owned(IDENTITY['id'],did)['verification_id']
            service.verification.purge(IDENTITY,vid)
            assert db.fetchone('SELECT state FROM learning_harness_run WHERE id=?',(rid,))[0]=='purged'
        if window=='knowledge':
            evidence = db.fetchall("SELECT result_json FROM learning_harness_effect WHERE run_id=? AND tool_name='discussion_knowledge'",(rid,))
            assert evidence and all('CONTINUED-NOTE-CONTENT' not in row[0] for row in evidence)
            saved_backup=backup(db,tmp_path/'discussion-backup.sqlite3')
            register_backup(db.database_path,saved_backup)
            choose_scope(client,did,{'mode':'unspecified','version_ids':[]})
            choose_scope(client,did,snapshot['source_request'])
            with pytest.raises(HarnessJournalError,match='content_purged'):
                await recover()
            assert len(sent)==expected
            vid=service._owned(IDENTITY['id'],did)['verification_id']
            result=post(client,BASE+'/verifications/'+vid+'/purge',{'confirmation':'PURGE'})
            assert result['purge']['status']=='complete'
            assert db.fetchone('SELECT state FROM learning_harness_run WHERE id=?',(rid,))[0]=='purged'
            with closing(sqlite3.connect(saved_backup)) as c:
                assert c.execute('SELECT state FROM learning_harness_run WHERE id=?',(rid,)).fetchone()[0]=='purged'
                assert c.execute('SELECT count(*) FROM learning_harness_event WHERE run_id=?',(rid,)).fetchone()[0]==0
            with pytest.raises(HarnessJournalError,match='not_resumable'):
                await recover()
            assert len(sent)==expected


if __name__=='__main__':
    worker(Path(sys.argv[1]),sys.argv[2])
