"""Original loop, real native wire encoders, and isolated window checkpoints."""
import asyncio
import json

import httpx
import pytest

from app.harness_journal import HarnessJournalError
from app.harness_model import HarnessModelSession, HarnessTool
from app.harness_process import run_harness
from app.harness_window import RECALL
from app.providers import ProviderConfig, build_provider
from test_harness_bridge import CONTEXT, NODE, SCHEMA, SCRIPT, require_core, response, validate, sse
from test_harness_journal import journal, journal_world

LARGE = '公开资料。' * 1200 + '独立末尾标记9247'


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['openai_compatible','openai_responses','google','anthropic'])
async def test_closed_group_projection_preserves_the_exact_native_history(kind):
    require_core()
    requests, calls = [], []
    def send(request):
        requests.append(json.loads(request.content))
        data = response(kind,call=len(requests)<3)
        return httpx.Response(200,headers={'content-type':'text/event-stream'},
                              content=data.content.replace(b'count-1',f'count-{len(requests)}'.encode()))

    async def read(args):
        calls.append(args)
        return LARGE if len(calls)==1 else 'small latest result'

    provider = build_provider(ProviderConfig('https://fixture.test/v1','fixture','fake',
        provider_kind=kind,max_output_tokens=64000 if kind=='anthropic' else None), transport=httpx.MockTransport(send))
    model = HarnessModelSession(provider,CONTEXT,[HarnessTool(SCHEMA,validate,read)],
        check=lambda:None,max_model_steps=4,window_bytes=2048)
    result = await run_harness(model,executable=NODE,script=SCRIPT)
    assert result['status']=='succeeded', result
    assert len(calls)==2 and len(requests)==3
    original = json.dumps(requests[1],ensure_ascii=False)
    projected = json.dumps(requests[2],ensure_ascii=False)
    assert LARGE in original and LARGE not in projected and 'small latest result' in projected
    assert RECALL not in original and 'read_full_result' in projected
    assert ('native thought' if kind=='openai_compatible' else 'opaque-signed-value') in projected
    assert LARGE in json.dumps(model.session.export_turn(),ensure_ascii=False)
    step,call_id = next(iter(model.window.released))
    assert model.window.recall(model.session,step,call_id)==LARGE
    assert model.window.projected_requests==1


def chat_call(call_id,name,args):
    delta={'tool_calls':[{'index':0,'id':call_id,'type':'function','function':{'name':name,'arguments':json.dumps(args)}}]}
    return sse([('',{'choices':[{'delta':delta,'finish_reason':'tool_calls'}]})],done=True)


@pytest.mark.asyncio
async def test_saved_window_recalls_without_reexecuting_and_checks_authority(journal_world):
    require_core()
    storage=journal(journal_world)
    requests=[]
    reads, writes = [], []
    def send(request):
        body=json.loads(request.content)
        requests.append(body)
        if len(requests)==1: return chat_call('read-A','read_piece_count',{'board':'fixture-board'})
        if len(requests)==2: return chat_call('write-A','record_receipt',{})
        if len(requests)==3:
            assert body['messages'][-1]['content']=='one write committed'
            ref=json.loads(next(m['content'] for m in body['messages'] if m.get('tool_call_id')=='read-A'))['read_full_result']
            return chat_call('recall-A',RECALL,{'step':ref['step'],'call_id':ref['call_id']})
        assert body['messages'][-1]['tool_call_id']=='recall-A' and body['messages'][-1]['content']==LARGE
        return response('openai_compatible',call=False)
    async def read(args):
        reads.append(True)
        return LARGE
    def write(conn,args,key):
        writes.append(key)
        return 'one write committed'
    commit=HarnessTool({'name':'record_receipt','description':'record','parameters':{'type':'object','properties':{}}},
        lambda args:None,read,effect='transactional',operation_key=lambda args:'write-A',execute_transactional=write)
    provider=build_provider(ProviderConfig('https://fixture.test/v1','fixture','secret'),transport=httpx.MockTransport(send))
    model=HarnessModelSession(provider,CONTEXT,[HarnessTool(SCHEMA,validate,read),commit],
        check=lambda:None,max_model_steps=5,journal=storage,window_bytes=2048)
    model.begin_journal(scope_kind='conversation',scope_id='fixture')
    result=await run_harness(model,executable=NODE,script=SCRIPT)
    assert result['status']=='succeeded',result
    assert len(requests)==4 and len(reads)==len(writes)==1
    state=storage.inspect(configuration=model.configuration())['host_state']
    assert len(state['result_window']['released'])==1
    assert LARGE not in json.dumps(state['result_window'],ensure_ascii=False)
    assert storage.effects()[0]['state']=='applied'
    step,call_id=next(iter(model.window.released))
    assert model.window.recall(model.session,'another-run',call_id) is None
    # The closed run can no longer honor a recall, even with a real index.
    with pytest.raises(asyncio.CancelledError):
        await model.recall_tool().execute({'step':step,'call_id':call_id})


def window_worker(path, *, interrupt=False, revoked=False, route='fixture'):
    from app.harness_journal import HarnessJournal
    from app.harness_references import HarnessReferences
    from test_harness_recovery import open_world
    database, gate = open_world(path)
    requests = []
    def resolve(reference):
        return 'changed version' if revoked else LARGE
    references=HarnessReferences({'public_read':resolve},check=lambda:None)
    storage=HarnessJournal(database,gate,owner='owner',run_id='window-kill',check=lambda:None,
                           bodies_authorized=True,references=references)
    if interrupt:
        with database.transaction() as conn:
            conn.execute('INSERT INTO local_identity VALUES (?,?,?,?,?,?)',('owner','device','Fixture','UTC','2026-11-07','2026-11-07'))
            conn.execute('CREATE TABLE recorded (receipt TEXT PRIMARY KEY)')
    def handler(req):
        body=json.loads(req.content)
        requests.append(body)
        if interrupt:
            if len(requests)==1:
                return chat_call('read-A','read_piece_count',{'board':'fixture-board'})
            if len(requests)==2:
                return chat_call('write-B','record_receipt',{})
            assert 'read_full_result' in str(body) and LARGE not in str(body)
            print('WINDOW_COMMITTED',flush=True)
            import time
            while True:
                time.sleep(1)
        if len(requests)==1:
            old=next(m for m in body['messages'] if m.get('tool_call_id')=='read-A')
            ref=json.loads(old['content'])['read_full_result']
            assert ref['call_id']=='read-A' and LARGE not in str(body)
            assert 'one write committed' in str(body) and 'preserve history' in str(body)
            return chat_call('recall-C',RECALL,{'step':ref['step'],'call_id':ref['call_id']})
        assert body['messages'][-1]['content']==LARGE
        return response('openai_compatible',call=False)
    async def read(args):
        if not interrupt: raise AssertionError('completed read re-executed')
        references.admit(LARGE,{'kind':'public_read','version':'1'},sources=[{'kind':'fixture','id':'public'}])
        return LARGE
    def apply(conn,args,key):
        conn.execute('INSERT INTO recorded VALUES (?)',(key,))
        return 'one write committed'
    commit=HarnessTool({'name':'record_receipt','description':'record','parameters':{'type':'object','properties':{}}},
        lambda args:None,read,effect='transactional',operation_key=lambda args:'write-B',execute_transactional=apply)
    provider=build_provider(ProviderConfig('https://fixture.test/v1',route,'fixture-secret'),transport=httpx.MockTransport(handler))
    model=HarnessModelSession(provider,CONTEXT,[HarnessTool(SCHEMA,validate,read),commit],check=lambda:None,
        max_model_steps=6,window_bytes=2048,journal=storage)
    return database,gate,storage,model,requests


@pytest.mark.asyncio
async def test_killed_window_keeps_one_write_and_pending_task_without_automatic_requests(tmp_path):
    import os
    import signal
    import sys
    from pathlib import Path
    require_core()
    path=tmp_path/'learning.sqlite3'
    process=await asyncio.create_subprocess_exec(sys.executable,str(Path(__file__).resolve()),str(path),
        stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE,start_new_session=True)
    try:
        marker=await asyncio.wait_for(process.stdout.readline(),15)
        if marker!=b'WINDOW_COMMITTED\n':
            raise AssertionError((marker,(await process.stderr.read()).decode()))
    finally:
        if process.returncode is None: os.killpg(process.pid,signal.SIGKILL)
        await process.wait()
    for revoked,route,error in [(True,'fixture','reference_changed'),(False,'different-model','configuration_changed'),
                                 (False,'fixture',None)]:
        database,gate,storage,model,requests=window_worker(path,revoked=revoked,route=route)
        try:
            assert database.fetchone('SELECT COUNT(*) FROM recorded')[0]==1
            assert requests==[]
            if error:
                with pytest.raises(HarnessJournalError,match=error):
                    model.resume_journal(continue_authorized=True)
                assert requests==[]
                continue
            with pytest.raises(HarnessJournalError,match='explicit_continue_required'):
                model.resume_journal()
            assert storage.inspect()['state']=='interrupted'
            model.resume_journal(continue_authorized=True)
            assert requests==[]
            result=await run_harness(model,executable=NODE,script=SCRIPT)
            assert result['status']=='succeeded',result
            assert len(requests)==2 and database.fetchone('SELECT COUNT(*) FROM recorded')[0]==1
            assert result['text']=='There are 7 pieces.'
        finally:
            model.close();database.close();gate.close()


@pytest.mark.asyncio
async def test_parallel_calls_cannot_close_with_another_calls_receipt():
    require_core()
    requests, finished = [], []
    def handler(req):
        body=json.loads(req.content);requests.append(body)
        if len(requests)==1:
            calls=[{'index':i,'id':id_,'type':'function','function':{
                'name':'parallel_read','arguments':json.dumps({'key':id_})}} for i,id_ in enumerate(['slow','fast'])]
            return sse([('',{'choices':[{'delta':{'tool_calls':calls},'finish_reason':'tool_calls'}]})],done=True)
        assert {m['tool_call_id']:m['content'] for m in body['messages'] if m.get('role')=='tool'}=={'slow':LARGE,'fast':'B'}
        return response('openai_compatible',call=False)
    async def read(args):
        if args['key']=='slow': await asyncio.sleep(.15)
        finished.append(args['key'])
        return LARGE if args['key']=='slow' else 'B'
    provider=build_provider(ProviderConfig('https://fixture.test/v1','fixture','fixture-secret'),transport=httpx.MockTransport(handler))
    from app.function_tools import ToolCall, ToolTurn
    tool=HarnessTool({'name':'parallel_read','description':'read','parameters':{'type':'object','properties':{
        'key':{'type':'string'}},'required':['key']}},lambda _:None,read,concurrent_safe=True)
    model=HarnessModelSession(provider,CONTEXT,[tool],check=lambda:None,max_model_steps=3,window_bytes=2048)
    result=await run_harness(model,executable=NODE,script=SCRIPT)
    assert result['status']=='succeeded' and finished==['fast','slow']
    group=model.window.groups[0]
    assert group['count']==2 and group['entries'][0]['id']=='slow'
    from app.harness_window import ResultWindow
    fresh=ResultWindow(2048)
    with pytest.raises(HarnessJournalError,match='compaction_group_mismatch'):
        fresh.admit('S',{'step':'S','calls':['slow','fast'],'results':['slow','slow']},
                    ToolTurn([ToolCall('slow','parallel_read','{}'),ToolCall('fast','parallel_read','{}')],{}),[],{},0)
    assert fresh.groups==[]


@pytest.mark.asyncio
@pytest.mark.parametrize(('capacity','policy','reject','expected_attempts','projected'),[
    (None,None,False,3,False),(100,None,False,3,True),(None,None,True,4,True),
    (100,{'version':2,'limit_tokens':None},False,3,False),
    (1000,{'version':2,'limit_tokens':96},False,3,True),
    (100,{'version':2,'limit_tokens':97},False,3,False)])
async def test_normal_window_only_activates_under_provider_pressure(capacity,policy,reject,expected_attempts,projected):
    requests = []
    receipts = []
    def handle(req):
        body=json.loads(req.content);requests.append(body)
        if len(requests)<=2:
            delta={'tool_calls':[{'index':0,'id':f'read-{len(requests)}','type':'function','function':{
                'name':'read_piece_count','arguments':json.dumps({'board':'fixture-board'})}}]}
            return sse([('',{'choices':[{'delta':delta,'finish_reason':'tool_calls'}],
                             'usage':{'prompt_tokens':91,'completion_tokens':5}})],done=True)
        if reject and len(requests)==3:
            assert LARGE in body['messages'][-3]['content']
            return httpx.Response(400,json={'error':{'code':'context_length_exceeded'}})
        return response('openai_compatible',call=False)
    async def read(args):
        receipts.append(True)
        return LARGE if len(receipts)==1 else 'small'
    provider=build_provider(ProviderConfig('https://fixture.test/v1','fixture','fixture-secret'),transport=httpx.MockTransport(handle))
    model=HarnessModelSession(provider,CONTEXT,[HarnessTool(SCHEMA,validate,read)],check=lambda:None,
        max_model_steps=5,window_bytes=2048,pressure_only=True,context_tokens=capacity,pressure_policy=policy)
    result=await run_harness(model,executable=NODE,script=SCRIPT)
    assert result['status']=='succeeded',result
    assert len(requests)==expected_attempts and result['model_steps']==expected_attempts and len(receipts)==2
    old=next(m for m in requests[-1]['messages'] if m.get('tool_call_id')=='read-1')
    assert ('read_full_result' in old['content'])==projected
    assert (RECALL in {t['function']['name'] for t in requests[-1]['tools']})==projected
    if reject: assert model.usage[-2] is None


@pytest.mark.asyncio
async def test_unsupported_capacity_or_budget_never_automatically_resends():
    requests=[]
    def reject(request):
        requests.append(request)
        return httpx.Response(400,json={'error':{'code':'context_length_exceeded'}})
    provider=build_provider(ProviderConfig('https://fixture.test/v1','fixture','fixture-secret'),transport=httpx.MockTransport(reject))
    model=HarnessModelSession(provider,CONTEXT,[],check=lambda:None,max_model_steps=2,window_bytes=2048,pressure_only=True)
    result=await run_harness(model,executable=NODE,script=SCRIPT)
    assert result['status']=='failed' and len(requests)==1
    assert any(e.get('code')=='context_limit' for e in result['host_errors'])



@pytest.mark.asyncio
async def test_whole_step_recalls_exact_argument_after_pressure_without_replaying_work(journal_world):
    from app.harness_references import HarnessReferences
    from app.harness_window import ResultWindow

    prior = '先前的公开说明。' * 500 + '中间约束942' + '后文。' * 800
    argument = 'a' * 3600 + 'source-point:7281' + 'z' * 3600
    context = [CONTEXT[0], {'role':'user','content':'保留两次撤销。'},
               {'role':'assistant','content':prior}, CONTEXT[1]]
    source = {'text':prior}
    refs = HarnessReferences({'answer':lambda _:source['text']},check=lambda:None)
    refs.admit(prior, {'kind':'answer'}, sources=[{'kind':'answer','id':'example'}])
    storage = journal(journal_world,references=refs)
    requests, sizes, executed = [], [], []
    pending = {'remaining':'候选仍需检查','candidates':['candidate-1']}
    hidden = 'native reasoning for this step'
    def send(request):
        body = json.loads(request.content)
        requests.append(body)
        sizes.append(len(request.content))
        messages = body['messages']
        if len(requests) == 1:
            call = {'id':'long','index':0,'type':'function',
                    'function':{'name':SCHEMA['name'],'arguments':json.dumps({'board':argument})}}
            return sse([('', {'choices':[{'delta':{'content':'准备资料','reasoning_content':hidden,
                               'tool_calls':[call]},'finish_reason':'tool_calls'}]})],done=True)
        if len(requests) == 2:
            return chat_call('recent',SCHEMA['name'],{'board':'small'})
        if len(requests) == 3:
            assert prior in str(messages) and argument in str(messages)
            return httpx.Response(400,json={'error':{'code':'context_length_exceeded'}})
        if len(requests) == 4:
            assert context[0] in messages and context[1] in messages and context[-1] in messages
            assert prior not in str(messages) and argument not in str(messages)
            assert messages[-2:] == requests[2]['messages'][-2:]
            assert sizes[3] < sizes[2]
            previous = next(m for m in messages if m.get('reasoning_content') == hidden)
            cp = json.loads(previous['content'])
            assert cp['completed_calls'][0]['result'] == 'done once' and cp['current_artifact_work'] == pending
            assert previous['role'] == 'assistant' and 'tool_calls' not in previous
            return chat_call('recover',RECALL,{'step':cp['step'],'part':'arguments',
                             'call_id':cp['completed_calls'][0]['call_id'],'match':'source-point'})
        assert messages[-1]['tool_call_id'] == 'recover' and 'source-point:7281' in messages[-1]['content']
        return response('openai_compatible',call=False)

    async def execute(args):
        executed.append(args['board'])
        return 'done once' if args['board'] == argument else 'latest kept'

    provider = build_provider(ProviderConfig('https://fixture.test/v1','fixture','fixture-secret'),
                              transport=httpx.MockTransport(send))
    model = HarnessModelSession(provider,context,[HarnessTool(SCHEMA,lambda _:None,execute)],check=lambda:None,
        max_model_steps=6,window_bytes=2048,pressure_only=True,whole_steps=True,resume_state=lambda:pending,journal=storage)
    model.begin_journal(scope_kind='conversation',scope_id='fixture')
    result = await run_harness(model,executable=NODE,script=SCRIPT)
    assert result['status'] == 'succeeded', result
    assert len(requests) == 5 and executed == [argument,'small']
    assert argument in str(model.session.export_turn()) and model.session.request_history[2] == context[2]
    saved = storage.inspect(configuration=model.configuration())['host_state']['result_window']
    restored = ResultWindow(2048,refs,whole_steps=True)
    restored.restore(saved)
    assert prior not in str(saved) and argument not in str(saved) and hidden not in str(saved)
    prior_step = next(step for step in restored.archive.released if step.startswith('history-'))
    tool_step = next(step for step in restored.archive.released if step != prior_step)
    assert restored.recall(model.session,tool_step,None,'assistant') == '准备资料'
    assert restored.recall(model.session,tool_step,'long','arguments') == json.dumps({'board':argument})
    assert restored.recall(model.session,tool_step,'recent','arguments') is None
    assert restored.recall(model.session,prior_step,None,'assistant') == prior
    source['text'] = 'updated'
    with pytest.raises(HarnessJournalError,match='reference_changed'):
        restored.recall(model.session,prior_step,None,'assistant')


def test_native_signed_blocks_are_ineligible_for_whole_step_replacement():
    from app.function_tools import ToolCall, ToolTurn
    from app.harness_steps import public_step

    call = ToolCall('one','example','{}')
    responses = {'type':'function_call','call_id':call.id,'name':call.name,'arguments':call.arguments}
    google = {'functionCall':{'id':call.id,'name':call.name,'args':{}}}
    anthropic = {'type':'tool_use','id':call.id,'name':call.name,'input':{}}
    for kind, plain, signed in (
        ('openai_responses', [responses], [{'type':'reasoning','encrypted_content':'signature'},responses]),
        ('google', {'role':'model','parts':[google]}, {'role':'model','parts':[{**google,'thoughtSignature':'signature'}]}),
        ('anthropic', [anthropic], [{'type':'thinking','thinking':'hidden','signature':'signature'},anthropic]),
    ):
        assert public_step(kind,ToolTurn([call],plain)) is not None
        assert public_step(kind,ToolTurn([call],signed)) is None


if __name__=='__main__':
    import sys
    from pathlib import Path
    database,gate,storage,model,_=window_worker(Path(sys.argv[1]),interrupt=True)
    model.begin_journal(scope_kind='conversation',scope_id='window')
    asyncio.run(run_harness(model,executable=NODE,script=SCRIPT))
