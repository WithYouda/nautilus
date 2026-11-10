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
from app import harness_discussion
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
        msg = next(m['content'] for m in body['messages'] if isinstance(m.get('content'), str)
                   and m['content'].startswith('Nautilus 本轮执行上下文'))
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
    call_file = root/'preparation-calls.json'
    def record_call(name):
        current = json.loads(call_file.read_text()) if call_file.exists() else {}
        current[name] = current.get(name, 0) + 1
        call_file.write_text(json.dumps(current))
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
            if any('为题目讨论决定是否查阅当前委托的历史。' in m.get('content','') for m in body['messages']):
                record_call('history_selection')
                if window.startswith('prepared_history'):
                    raw = '{"history_query":"registered phrase"}'
                    return httpx.Response(200,json={'choices':[{'message':{'content':raw},'finish_reason':'stop'}]})
            raw = fixture.pop(0) if fixture else '{"history_query":null}'
            return httpx.Response(200,json={'choices':[{'message':{'content':raw},'finish_reason':'stop'}]})
        if window in {'pending', 'image'}:
            if window == 'image':
                (root/'image-input.json').write_text(json.dumps(body['messages']))
            stop()
        if window == 'knowledge':
            if any(m.get('role')=='tool' for m in body['messages']): stop()
            return httpx.Response(200,text=chat_stream(local_call()))
        return answer(body)
    app = create_app(replace(build_settings(root),harness_node=NODE),provider_transport=httpx.MockTransport(model))
    if window.startswith('prepared_'):
        original_init = harness_discussion.DiscussionExecution.__init__
        def stop_before_execution(self,*args,**kwargs):
            print('DISCUSSION_PREPARED',flush=True)
            threading.Event().wait()
            return original_init(self,*args,**kwargs)
        harness_discussion.DiscussionExecution.__init__ = stop_before_execution
    with TestClient(app) as client:
        from app.dependencies import current_identity
        for database in (app.state.database, app.state.learning.database):
            with database.transaction() as c:
                c.execute('''INSERT INTO local_identity
                    (id,device_id,display_name,timezone,created_at,updated_at) VALUES (?,?,?,?,?,?)''',
                    (IDENTITY['id'], IDENTITY['device_id'], IDENTITY['display_name'],
                     IDENTITY['timezone'], IDENTITY['created_at'], IDENTITY['created_at']))
        app.dependency_overrides[current_identity] = lambda: IDENTITY
        authorize(client)
        provider = configure_provider(client)
        app.state.discussions.suggestions = None
        if window.startswith('prepared_'):
            ui = app.state.conversations.generative_ui
            ui.freeze = lambda _owner: {'mode':'jev','revision':7}
            async def decide(_owner,_frozen,_messages):
                record_call('presentation_decision')
                return {'renderer':'text','visualization':'text','confidence':0.9,'source':'jev'}
            ui.decide = decide
        context = create_context(app.state.learning.database,key='discussion-recovery')
        verified = post(client,BASE+'/verifications',dict(**context,mode='ai_challenge',request_key='start'))
        base = BASE+'/verifications/'+verified['id']
        sub = post(client,base+'/submit',{'responses':{'q1':SUBMITTED},'request_key':'submit','evidence_condition':'independent'})
        sid = sub['latest_submission_id']
        post(client,base+'/evaluate',{'submission_id':sid,'request_key':'evaluate'})
        room = post(client,base+'/discussions',{'submission_id':sid,'question_id':'q1','request_key':'open'})
        extra = {}
        if window.startswith('prepared_history'):
            prior = post(client,base+'/discussions',{'submission_id':sid,'question_id':'q1','request_key':'open-prior'})
            from uuid import uuid4
            with app.state.learning.database.transaction() as c:
                c.execute('''INSERT INTO learning_discussion_turn
                    (id,discussion_id,request_key,user_content,assistant_content,status,provider_snapshot_json,created_at)
                    VALUES (?,?,?,'旧问题','这是 registered phrase 的历史记录。','succeeded',?,?)''',
                    (str(uuid4()),prior['id'],'prior-turn',json.dumps({'source_scope':{'mode':'unspecified','version_ids':[]}}),
                     '2026-01-01T00:00:00Z'))
            state = choose_scope(client,room['id'],{'mode':'unspecified','version_ids':[]})
            extra.update(source_scope={'mode':'unspecified','version_ids':[]},current_state_revision=state['revision'])
        if window in {'knowledge','prepared_knowledge'}:
            vault = root/'vault';vault.mkdir();(vault/'note.md').write_text('matrix\n'+NOTE)
            (vault/'new.md').write_text('comet\nCONTINUED-NOTE-CONTENT')
            connection = client.put('/api/obsidian/connection',json={'root_path':str(vault),'expected_revision':None}).json()['connection']
            extra['source_scope'] = knowledge_selection(connection)
            state = choose_scope(client,room['id'],extra['source_scope'])
            extra['current_state_revision'] = state['revision']
        if window=='completed':
            app.state.conversations.teaching_output = lambda *a,**k:{'format':'json','version':1}
        if window == 'image':
            from test_material_image_runtime import capability, upload
            capability(client, provider)
            material = upload(client, '/api/materials/discussion/' + room['id'])
            extra['source_scope'] = {'mode':'reference','version_ids':[material['id']]}
            state = choose_scope(client, room['id'], extra['source_scope'])
            extra['current_state_revision'] = state['revision']
        post(client,BASE+'/discussions/'+room['id']+'/messages',
             {'content':'解释第一步','request_key':'discuss','search':{'mode':'off'},**extra})
        threading.Event().wait()


@pytest.mark.asyncio
@pytest.mark.parametrize(('window','change'),[
    ('pending',None),('completed',None),('knowledge',None),('pending','question'),('knowledge','scope'),('image',None)])
async def test_process_cut_recovers_owned_turn_without_new_version(tmp_path,window,change):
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
    if window=='knowledge' and change != 'scope':
        (tmp_path/'vault/note.md').write_text('matrix\nDIFFERENT-VAULT-CONTENT')
    sent=[]
    def model(request):
        body=json.loads(request.content);sent.append(body)
        if body.get('stream'):
            assert not any('history_query' in m.get('content','') for m in body['messages'] if isinstance(m.get('content'),str))
        wire=json.dumps(body,ensure_ascii=False)
        if window == 'image' and body.get('stream'):
            original = json.loads((tmp_path/'image-input.json').read_text())
            assert body['messages'][:len(original)] == original
            assert sum(isinstance(m.get('content'), list) for m in body['messages']) == 1
        if window=='knowledge':
            assert NOTE in wire and 'DIFFERENT-VAULT-CONTENT' not in wire and SUBMITTED not in wire
            if sum(item.get('stream',False) for item in sent)==1:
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
        service = app.state.discussions
        if change == 'question':
            verification_id=service._owned(IDENTITY['id'],did)['verification_id']
            question_set=json.loads(db.fetchone('SELECT challenge_json FROM learning_verification WHERE id=?',(verification_id,))[0])
            question_set['questions'][0]['prompt'] += '（题目已更新）'
            with db.transaction(immediate=True) as c:
                c.execute('UPDATE learning_verification SET challenge_json=? WHERE id=?',
                    (json.dumps(question_set,ensure_ascii=False),verification_id))
        elif change == 'scope':
            choose_scope(client,did,{'mode':'unspecified','version_ids':[]})
            choose_scope(client,did,snapshot['source_request'])
        if change:
            response=client.post(f'{BASE}/discussions/{did}/turns/{tid}/continue')
            assert response.status_code == 409
            assert not sent and before()==old
            return
        fragments = [SUBMITTED, NOTE]
        if window == 'image':
            original_messages = json.loads((tmp_path/'image-input.json').read_text())
            fragments += [part['image_url']['url'].split(',')[1] for message in original_messages
                          if isinstance(message['content'], list) for part in message['content'] if part['type']=='image_url']
        for fragment in fragments:
            assert all(fragment not in r[0] for r in db.fetchall('SELECT payload_json FROM learning_harness_event WHERE run_id=?',(rid,)))
            assert fragment not in db.fetchone('SELECT host_state_json FROM learning_harness_run WHERE id=?',(rid,))[0]
        with pytest.raises(HarnessJournalError,match='explicit_continue_required'):
            client.portal.call(lambda: service.checked_continuation(IDENTITY,did,tid,continue_authorized=False))
        expected = {'completed':0,'pending':1,'knowledge':2,'image':1}[window]
        if window == 'pending':
            async def continue_once():
                return await service.checked_continuation(IDENTITY,did,tid,continue_authorized=True)
            first = client.portal.start_task_soon(continue_once)
            second = client.portal.start_task_soon(continue_once)
            result = first.result(timeout=20)
            repeated = second.result(timeout=20)
            assert len(repeated['turns']) == len(result['turns'])
        else:
            response = client.post(f'{BASE}/discussions/{did}/turns/{tid}/continue')
            assert response.status_code == 200, response.text
            result = response.json()
        assert sum(item.get('stream',False) for item in sent)==expected
        new_turn = next(item for item in result['turns'] if item.get('retry_of') == tid)
        assert new_turn['id'] != tid and new_turn['status'] == 'succeeded' and new_turn['assistant_content'] == REPLY
        assert new_turn['question_id'] == next(item for item in result['turns'] if item['id'] == tid)['question_id']
        if window=='completed':
            assert new_turn['teaching']['status']=='applied' and new_turn['teaching']['after']['step']['source_answer_id']==new_turn['id']
        assert before()==old
        repeat = client.post(f'{BASE}/discussions/{did}/turns/{tid}/continue')
        assert repeat.status_code == 200 and sum(item.get('stream',False) for item in sent)==expected
        assert len(repeat.json()['turns']) == len(result['turns'])
        assert before()==old
        if window=='completed':
            vid=service._owned(IDENTITY['id'],did)['verification_id']
            service.verification.purge(IDENTITY,vid)
            assert db.fetchone('SELECT state FROM learning_harness_run WHERE id=?',(rid,))[0]=='purged'
        if window=='knowledge':
            evidence = db.fetchall("SELECT result_json FROM learning_harness_effect WHERE run_id=? AND tool_name='discussion_knowledge'",(rid,))
            assert evidence and all(not row[0] or 'CONTINUED-NOTE-CONTENT' not in row[0] for row in evidence)
            saved_backup=backup(db,tmp_path/'discussion-backup.sqlite3')
            register_backup(db.database_path,saved_backup)
            choose_scope(client,did,{'mode':'unspecified','version_ids':[]})
            choose_scope(client,did,snapshot['source_request'])
            repeat = client.post(f'{BASE}/discussions/{did}/turns/{tid}/continue')
            assert repeat.status_code == 200 and len(repeat.json()['turns']) == len(result['turns'])
            assert sum(item.get('stream',False) for item in sent)==expected
            vid=service._owned(IDENTITY['id'],did)['verification_id']
            result=post(client,BASE+'/verifications/'+vid+'/purge',{'confirmation':'PURGE'})
            assert result['purge']['status']=='complete'
            assert db.fetchone('SELECT state FROM learning_harness_run WHERE id=?',(rid,))[0]=='purged'
            with closing(sqlite3.connect(saved_backup)) as c:
                assert c.execute('SELECT state FROM learning_harness_run WHERE id=?',(rid,)).fetchone()[0]=='purged'
                assert c.execute('SELECT count(*) FROM learning_harness_event WHERE run_id=?',(rid,)).fetchone()[0]==0
            purged_repeat = client.post(f'{BASE}/discussions/{did}/turns/{tid}/continue')
            assert purged_repeat.status_code == 200 and purged_repeat.json()['purged']
            assert all(item['assistant_content'] is None for item in purged_repeat.json()['turns'])
            assert sum(item.get('stream',False) for item in sent)==expected


@pytest.mark.asyncio
@pytest.mark.parametrize('window',['prepared_history','prepared_history_purged','prepared_knowledge','prepared_config'])
async def test_process_cut_before_first_answer_reuses_preparation_and_rechecks_scope(tmp_path,window):
    require_core()
    proc = await asyncio.create_subprocess_exec(sys.executable,str(Path(__file__).resolve()),str(tmp_path),window,
        stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE,start_new_session=True)
    try:
        marker = await asyncio.wait_for(proc.stdout.readline(),20)
        if marker != b'DISCUSSION_PREPARED\n':
            raise AssertionError((marker,(await proc.stderr.read()).decode()))
    finally:
        if proc.returncode is None: os.killpg(proc.pid,signal.SIGKILL)
        await proc.wait()
    assert proc.returncode == -signal.SIGKILL
    calls = json.loads((tmp_path/'preparation-calls.json').read_text())
    assert calls['presentation_decision'] == 1
    assert calls.get('history_selection',0) == (0 if window == 'prepared_knowledge' else 1)

    sent=[]
    def model(request):
        body=json.loads(request.content);sent.append(body)
        assert body.get('stream'), 'Recovery must not repeat a completed helper request'
        if window == 'prepared_history':
            wire=json.dumps(body,ensure_ascii=False)
            assert 'registered phrase' in wire and '这是 registered phrase 的历史记录。' in wire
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
        assert turn['status']=='failed' and turn['reason']=='interrupted'
        assert snapshot['preparation'] == {'version':1,'history_selection_completed':True,
            'sources_registered':True,'presentation_decision_completed':True,'response_ready':True}
        assert snapshot['presentation']['decision']['visualization']=='text'
        assert db.fetchone('SELECT 1 FROM learning_harness_run WHERE id=?',(snapshot['attempt_id'],)) is None
        if window == 'prepared_history':
            refs=json.loads(turn['sources_json'])
            assert len(refs)==1 and refs[0]['kind']=='discussion'
            ui=app.state.conversations.generative_ui
            decision_calls=[]
            async def should_not_decide(*_args):
                decision_calls.append(True)
                return {'renderer':'text','visualization':'text','confidence':0.9,'source':'jev'}
            ui.decide=should_not_decide
            before=tuple(turn)
            response=client.post(f'{BASE}/discussions/{did}/turns/{tid}/continue')
            assert response.status_code == 200 and sum(item.get('stream',False) for item in sent)==1 and not decision_calls
            result=response.json()
            new_turn=next(item for item in result['turns'] if item.get('retry_of')==tid)
            assert new_turn['assistant_content']==REPLY and new_turn['status']=='succeeded'
            assert tuple(db.fetchone('SELECT * FROM learning_discussion_turn WHERE id=?',(tid,)))==before
            assert db.fetchone('SELECT state FROM learning_harness_run WHERE id=?',(snapshot['attempt_id'],))[0]=='succeeded'
        elif window == 'prepared_history_purged':
            ref=json.loads(turn['sources_json'])[0]
            with db.transaction(immediate=True) as c:
                c.execute("UPDATE learning_discussion_turn SET status='purged',assistant_content=NULL WHERE id=?",(ref['turn_id'],))
            assert client.post(f'{BASE}/discussions/{did}/turns/{tid}/continue').status_code == 409
            assert not sent
        elif window == 'prepared_config':
            with app.state.database.transaction(immediate=True) as c:
                c.execute('UPDATE provider_profile SET config_version=config_version+1 WHERE identity_id=? AND is_default=1 AND deleted_at IS NULL',(IDENTITY['id'],))
            assert client.post(f'{BASE}/discussions/{did}/turns/{tid}/continue').status_code == 409
            assert not sent
        else:
            choose_scope(client,did,{'mode':'unspecified','version_ids':[]})
            assert client.post(f'{BASE}/discussions/{did}/turns/{tid}/continue').status_code == 409
            assert not sent


if __name__=='__main__':
    worker(Path(sys.argv[1]),sys.argv[2])
