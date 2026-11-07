"""Fresh-work publication must use the successful candidate, including after a real failed check."""
from dataclasses import replace
import json

from fastapi.testclient import TestClient
import httpx
import pytest

from app.main import create_app
from app.sync_snapshot import export_run_snapshot, SyncSnapshotError
from conftest import build_settings
from test_ai_conversations import authorize, configure_provider
from test_generative_ui import EXAMPLES
from test_harness_bridge import require_core, NODE
from test_search_runtime import answer_chunk, chat_stream
from test_teaching_output_runtime import new_chat, send


def test_new_work_repairs_a_failed_candidate_without_a_second_user_message(tmp_path):
    require_core()
    good = json.loads((EXAMPLES/'generated-board.json').read_text())
    before = "getElementById('reset').addEventListener('click',()=>{moves.pop();"
    after = before.replace('moves.pop()', 'moves=[]')
    bad = {**good, 'jsFunctions': good['jsFunctions'].replace(after,before)}
    assert bad != good
    checks = [{'op':'click','selector':'#board button:nth-child(11)'},
              {'op':'click','selector':'#board button:nth-child(30)'}, {'op':'reload'},
              {'op':'text','selector':'#board button:nth-child(11)','value':'●'},
              {'op':'click','selector':'#reset'}, {'op':'state','value':'{"moves":[]}'}]
    evidence = []
    def respond(request):
        body = json.loads(request.content)
        if not body.get('stream'):
            return httpx.Response(200,json={'choices':[{'message':{'content':'Board'}}]})
        tools = {t['function']['name'] for t in body.get('tools', [])}
        results = [json.loads(m['content'].removeprefix('Error: ')) for m in body['messages']
                   if m['role']=='tool' and m.get('tool_call_id') != 'discover']
        name = 'artifact_create'
        if not any(m['role']=='tool' for m in body['messages']):
            assert tools == {'artifact_create'}
            assert '## Sandbox execution' not in body['messages'][0]['content']
            args = {}
        elif not results:
            assert tools == {'artifact_create'}
            assert any('## Sandbox execution' in m['content'] for m in body['messages'] if m['role']=='tool')
            args = {'spec':bad, 'checks':checks*3}  # Too long. Keep the candidate, repair just the plan.
        elif len(results)==1:
            assert 'artifact_repair' in tools
            name = 'artifact_repair'
            assert 'candidate_digest' in results[0] and '16' in results[0]['detail']
            evidence.append('plan_retry')
            args = {'base_digest':results[0]['candidate_digest'],'checks':checks}
        elif len(results)==2:
            name = 'artifact_repair'
            assert results[1]['passed'] is False and results[1]['failed_step']=='6.state'
            evidence.append('observed_wrong_restart')
            args = {'base_digest':results[1]['candidate_digest'],'edits':[{'field':'jsFunctions','old_string':before,'new_string':after}],'checks':checks}
        else:
            assert results[-1]['verification']=='actions'
            evidence.append('verified_repair')
            args = None
        call_id = 'discover' if args == {} else 'op-'+str(len(results))
        event = answer_chunk('棋盘已做好。') if args is None else {'delta':{'tool_calls':[{'index':0,'id':call_id,
            'type':'function','function':{'name':name,'arguments':json.dumps(args,ensure_ascii=False)}}]},'finish_reason':'tool_calls'}
        return httpx.Response(200,text=chat_stream(event))
    app = create_app(replace(build_settings(tmp_path),harness_node=NODE),provider_transport=httpx.MockTransport(respond))
    with TestClient(app) as client:
        authorize(client); configure_provider(client)
        cid = new_chat(client)
        answer,events,_ = send(client,cid,'新建可落子、撤销、重开的棋盘。')
        assert events[-1][1]['status']=='succeeded' and evidence==['plan_retry','observed_wrong_restart','verified_repair']
        artifact, = answer['interactive']
        assert artifact['spec']==good
        snapshot = json.loads(app.state.database.fetchone('SELECT config_snapshot_json FROM ai_run WHERE response_message_id=?',(answer['id'],))[0])
        receipt={'candidate_digest':artifact['digest'],'verification':'actions','contract':'interaction/1'}
        assert snapshot['artifact_creation']==receipt==export_run_snapshot(snapshot)['artifact_creation']
        assert 'artifact_revision' not in snapshot and 'initial_state' not in artifact and 'local_state_parent' not in artifact


@pytest.mark.parametrize('mode',['direct','fault','wrong_final','late_policy'])
def test_direct_definitions_and_creation_commit_integrity(tmp_path, mode):
    require_core()
    code = (EXAMPLES/'generated-board.json').read_text().strip()
    altered = code.replace('棋盘探索','不同棋盘')
    if mode=='fault':
        invalid = json.loads(code)
        invalid['jsExpressions']=['throw new Error("fixture startup fault")']
        code=json.dumps(invalid,ensure_ascii=False)
    def respond(request):
        body=json.loads(request.content)
        if not body.get('stream'):
            return httpx.Response(200,json={'choices':[{'message':{'content':'Board'}}]})
        tool_requested=mode in ('wrong_final','late_policy')
        if tool_requested and not any(m['role']=='tool' and m.get('tool_call_id')=='new' for m in body['messages']):
            event={'delta':{'tool_calls':[{'index':0,'id':'new','type':'function','function':{
                'name':'artifact_create','arguments':json.dumps({'code':code})}}]},'finish_reason':'tool_calls'}
        else:
            event=answer_chunk('棋盘。' if mode=='late_policy' else '作品\n```open-generative-ui\n'+(altered if mode=='wrong_final' else code)+'\n```')
        return httpx.Response(200,text=chat_stream(event))
    app=create_app(replace(build_settings(tmp_path),harness_node=NODE),provider_transport=httpx.MockTransport(respond))
    with TestClient(app) as client:
        authorize(client);configure_provider(client)
        if mode=='late_policy':
            finalize=app.state.conversations.finalize_run
            def change_policy(run_id,*args,**kwargs):
                if kwargs.get('artifact_creation'):
                    with app.state.database.transaction() as conn:
                        conn.execute("UPDATE ai_run SET config_snapshot_json=json_set(config_snapshot_json,'$.source_scope',json(?)) WHERE id=?",
                                     (json.dumps({'purged':True}),run_id))
                return finalize(run_id,*args,**kwargs)
            app.state.conversations.finalize_run=change_policy
        answer, events, _=send(client,new_chat(client),'新建棋盘')
        if mode=='direct':
            assert answer['interactive'][0]['code']==code
            snapshot=json.loads(app.state.database.fetchone('SELECT config_snapshot_json FROM ai_run WHERE response_message_id=?',(answer['id'],))[0])
            assert snapshot['artifact_creation']['verification']=='render_reload'
        else:
            assert answer['status']=='failed' and not answer['interactive']
            assert events[-1][1]['kind']==('artifact_unverified' if mode=='fault' else 'artifact_version_mismatch')


def test_only_public_creation_evidence_can_be_synced():
    with pytest.raises(SyncSnapshotError):
        export_run_snapshot({'artifact_creation':{'contract':'interaction/1','candidate_digest':'not-a-digest','verification':'actions'}})
