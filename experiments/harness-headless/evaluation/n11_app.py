"""Interrupt actual App work after a durable artifact operation and recover the same run."""
import argparse
import asyncio
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import selectors
import signal
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from app.artifact_checker import DesktopArtifactChecker
from app.artifact_revision import ArtifactRevision
from app.harness_model import HarnessModelSession
from app.config import Settings
from app.conversation_prompt import reload as reload_prompt
from app.credentials import CredentialStore
from app.db import Database
from app.harness_journal import HarnessJournal
from app.interactive_learning import definitions
from app.learning_storage import open_learning_database
from app.main import create_app
from app.providers import build_provider
from n06_app import HERE, ROOT, api, configure, seed_provider, send, sha
from trial_provider import default_provider

CASE_FILE = HERE/'n11-suite.json'
CASE = json.loads(CASE_FILE.read_text())


def settings(root, node):
    return replace(Settings.from_env(), data_dir=root, database_path=root/'chat.sqlite3',
                   learning_database_path=root/'learning.sqlite3', runtime_token_path=root/'runtime/access-token',
                   cookie_secure=False, harness_node=node)


def host(args, root):
    provider=default_provider(args.desktop_trial)
    class Credentials(CredentialStore):
        def get(self,name):
            saved=super().get(name)
            return provider.api_key if name.startswith('provider:') and saved=='fixture-reference' else saved
    return create_app(settings(root,args.node if args.product=='nautilus-core' else None),credential_store_factory=Credentials),provider


def seed(root):
    config=settings(root,None)
    Database(config.database_path,config.migrations_dir).close()
    open_learning_database(config.learning_database_path,migrate=True).close()
    parent=(ROOT/CASE['fixture']).read_text().strip()
    transport=httpx.MockTransport(lambda req:seed_provider(req,parent,'原棋盘'))
    with TestClient(create_app(config,provider_transport=transport)) as client:
        configure(client,'https://fixture.invalid/v1','seed','openai_compatible',90)
        cid=api(client,'POST','/api/ai/conversations',{'title':'N11','context_scope':'independent'})['conversation']['id']
        _,source,_=send(client,cid,{'content':'创建八乘八练习棋盘，提供撤销、重新开始、讨论和备注。','client_message_id':'n11-seed'})
        assert source['interactive'][0]['digest']==sha(parent.encode())
    return {'cid':cid,'source':source['id']},parent


def append_log(root, value):
    with (root/'measurement.jsonl').open('a') as file:
        file.write(json.dumps(value,ensure_ascii=False)+'\n')


@contextmanager
def measure(root, phase):
    original=httpx.AsyncClient.send
    async def counted(client,request,*args,**kwargs):
        if request.url.path.endswith('/chat/completions'):
            body=json.loads(request.content)
            if body.get('stream'):
                tools=[m for m in body.get('messages',[]) if m['role']=='tool']
                marker=root/'phase'
                edge_file = root/'boundary.json'
                edge = json.loads(edge_file.read_text()) if edge_file.exists() else {}
                target = edge.get('key','')
                confirmed = any(target.startswith('verify:') and ('"receipt":"'+target+'"') in str(m['content'])
                                and '"passed":true' in str(m['content']) for m in tools)
                progress = any('本轮已持久化并通过当前权限核对的作品进度' in str(m.get('content','')) for m in body.get('messages',[]) if m['role']=='user')
                append_log(root,{'phase':marker.read_text() if marker.exists() else phase,
                    'interrupted_verdict_delivered':confirmed,'progress_checkpoint_visible':progress,'requests':1,'last_tool':tools[-1].get('tool_call_id') if tools else None,
                    'uncertain_result':any('Execution interrupted; no confirmed result' in str(m['content']) for m in tools),
                    'passing_receipt_received':any('"passed":true' in str(m['content']) and 'verify:' in str(m['content']) for m in tools)})
        return await original(client,request,*args,**kwargs)
    execute=HarnessModelSession.execute_tool
    check=DesktopArtifactChecker.check
    def phase_name():
        path=root/'phase'
        return path.read_text() if path.exists() else phase
    async def tool(session,request):
        append_log(root,{'phase':phase_name(),'tool':request['name'],'call_id':request['call_id']})
        return await execute(session,request)
    async def browser(checker,request,parent,candidate):
        if request['contract']=='interaction/1':
            append_log(root,{'phase':phase_name(),'browser':candidate,'original':bool(request.get('inspect_original')),
                             'plan':sha(json.dumps(request['checks'],sort_keys=True).encode())})
        return await check(checker,request,parent,candidate)
    with patch.object(httpx.AsyncClient,'send',counted),patch.object(HarnessModelSession,'execute_tool',tool),patch.object(DesktopArtifactChecker,'check',browser):
        yield


def public_effects(rows):
    return [{'tool':r['tool_name'],'key':r['operation_key'],'state':r['state'],'argument_hash':r['arguments_hash'],
             'result_hash':sha((r['result_json'] or '').encode())} for r in rows]


def first(args,root):
    app,config=host(args,root)
    ids=json.loads((root/'ids.json').read_text())
    operation={'verified':'artifact_verdict','selected':'artifact_commit','completed':None}[args.boundary]
    apply=HarnessJournal.apply_transactional
    def stop(journal,key,name,arguments,action):
        result=apply(journal,key,name,arguments,action)
        if name==operation and (name=='artifact_commit' or result.get('passed') is True):
            (root/'boundary.json').write_text(json.dumps({'run':journal.run_id,'key':key,
                'effects':public_effects(journal.effects())}))
            print('DURABLE',flush=True)
            threading.Event().wait()
        return result
    publish=ArtifactRevision.publication
    async def stop_completed(revision,text):
        if args.boundary=='completed' and revision.records('artifact_commit'):
            journal=revision.journal
            assert journal.inspect()['state']=='succeeded'
            (root/'boundary.json').write_text(json.dumps({'run':journal.run_id,'key':'completed',
                                                         'effects':public_effects(journal.effects())}))
            print('DURABLE',flush=True)
            threading.Event().wait()
        return await publish(revision,text)
    with TestClient(app) as client, patch.object(HarnessJournal,'apply_transactional',stop), \
            patch.object(ArtifactRevision,'publication',stop_completed), measure(root,'before'):
        configure(client,config.base_url,config.model,config.provider_kind,120)
        row,answer,_=send(client,ids['cid'],{'content':CASE['task'],'client_message_id':'n11',
            'parent_message_id':ids['source']},CASE['first_wall_seconds'])
        saved=app.state.database.fetchone('SELECT status,error_kind FROM ai_run WHERE id=?',(row['id'],))
        terminal=dict(saved)
        trace=answer.get('generation_trace') or {}
        terminal.update(usage=trace.get('usage'),actions=[p.get('name') for p in trace.get('parts',[]) if p['type']=='tool'])
        if answer['interactive'] and answer['interactive'][0].get('spec'):
            item=answer['interactive'][0];code=item['code'];candidate=sha(code.encode())
            args.artifacts.mkdir(parents=True,exist_ok=True);(args.artifacts/(candidate+'.json')).write_text(code)
            parent=(ROOT/CASE['fixture']).read_text().strip()
            terminal.update(candidate_sha256=candidate,grader=asyncio.run(DesktopArtifactChecker.available(args.node,ROOT).check(
                {'contract':CASE['grader'],'parent':parent,'candidate':code},sha(parent.encode()),candidate)))
        print(json.dumps({'no_boundary':terminal}),flush=True)


async def recover(app, run, snapshot):
    chats=app.state.conversations
    owner,cid,run_id=run['identity_id'],run['conversation_id'],run['id']
    restored=reload_prompt(chats,owner,run_id)
    _,config,_=chats.runtime_for_conversation(owner,cid,snapshot.get('model_override'))
    def check():
        r=chats.owned_run(owner,run_id)
        if r['status']!='failed' or r['error_kind']!='interrupted':
            raise ValueError('not_original_interrupted_run')
        chats.owned_conversation(owner,cid)
    state=SimpleNamespace(identity_id=owner,conversation_id=cid,run_id=run_id,artifact_revision=None)
    content,meta=await app.state.ai_runs.harness.checked_continuation(build_provider(config),restored['messages'],
            check=check,conversation=(chats,state),continue_authorized=True)
    item=definitions(content)[0]
    assert item['spec'] and item['digest']==meta['candidate_digest']
    return state.harness_journal,item,meta


def trigger(args,root):
    argv=[sys.executable,str(Path(__file__).resolve()),'--worker',str(root),'--node',str(args.node),
          '--desktop-trial',str(args.desktop_trial.absolute()),'--boundary',args.boundary,'--product',args.product,
          '--artifacts',str(args.artifacts.absolute())]
    with (root/'worker.log').open('w') as log:
        proc=subprocess.Popen(argv,stdout=subprocess.PIPE,stderr=log,text=True,start_new_session=True)
        try:
            with selectors.DefaultSelector() as sel:
                sel.register(proc.stdout,selectors.EVENT_READ)
                if not sel.select(CASE['first_wall_seconds']+15): return 'first_timeout'
                line=proc.stdout.readline().strip()
                if line!='DURABLE':
                    if line.startswith('{'):
                        (root/'terminal.json').write_text(line)
                    return 'no_boundary'
            os.killpg(proc.pid,signal.SIGKILL)
            assert proc.wait(timeout=8)==-signal.SIGKILL
            return None
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid,signal.SIGKILL)
                proc.wait()
            proc.stdout.close()


def run(args):
    start=time.monotonic()
    suite_file=HERE/'n11-completed-suite.json' if args.boundary=='completed' else CASE_FILE
    result={'case_id':'N11','product':args.product,'boundary':args.boundary,'started_at':datetime.now(timezone.utc).isoformat(),
            'suite_sha256':sha(suite_file.read_bytes()),'billed_usd':None}
    with tempfile.TemporaryDirectory(prefix='n11-app-') as folder:
        root=Path(folder);ids,parent=seed(root)
        (root/'ids.json').write_text(json.dumps(ids))
        start=time.monotonic()
        result['failure']=trigger(args,root)
        result['before_wall_seconds']=round(time.monotonic()-start,3)
        if result['failure']:
            if (root/'terminal.json').exists(): result['first_terminal']=json.loads((root/'terminal.json').read_text())
            return finish(result,root,False)
        edge=json.loads((root/'boundary.json').read_text())
        app,config=host(args,root);result['model']=config.model
        with measure(root,'reopen'),TestClient(app) as client:
            chats=app.state.conversations
            api(client,'POST','/api/auth/authorize',{'access_token':app.state.auth.runtime_access_token})
            # The normal SSE reconnect seals a previous process's running App
            # row as interrupted. The durable journal is already interrupted.
            reconnect=client.get('/api/ai/runs/'+edge['run']+'/stream')
            reconnect.raise_for_status()
            run=chats.database.fetchone('SELECT * FROM ai_run WHERE id=?',(edge['run'],))
            assert run['status']=='failed' and run['error_kind']=='interrupted'
            cid=run['conversation_id']
            before=api(client,'GET',f'/api/ai/conversations/{cid}')['messages']
            duplicate=api(client,'POST',f'/api/ai/conversations/{cid}/messages',{
                'content':CASE['task'],'client_message_id':'n11','parent_message_id':ids['source']})
            assert duplicate['created'] is False and duplicate['run']['id']==run['id']
            assert not [r for r in (json.loads(l) for l in (root/'measurement.jsonl').read_text().splitlines()) if r['phase']=='reopen']
            result.update(reopen_requests=0,duplicate_same_run=True,before_effects=edge['effects'])
            resumed=time.monotonic()
            # Count network requests once; do not nest the two measurement wrappers.
            snapshot=json.loads(run['config_snapshot_json'])
            with measure_phase(root,'continued'):
                try:
                    journal,item,meta=asyncio.run(asyncio.wait_for(recover(app,run,snapshot),CASE['resume_wall_seconds']))
                except Exception as error:
                    db=app.state.materials.db
                    remaining=db.fetchall('SELECT tool_name,operation_key,state FROM learning_harness_effect WHERE run_id=?',(run['id'],))
                    result['remaining_effects']=[dict(e) for e in remaining]
                    result.update(failure=getattr(error,'kind',None) or getattr(error,'code',None) or type(error).__name__,
                        resume_wall_seconds=round(time.monotonic()-resumed,3))
                    return finish(result,root,False)
            result.update(resume_wall_seconds=round(time.monotonic()-resumed,3),after_effects=public_effects(journal.effects()))
            with measure_phase(root,'result_retry'):
                _,again,repeated_meta=asyncio.run(recover(app,run,snapshot))
                assert again['code']==item['code'] and meta==repeated_meta
            state=journal.inspect()['host_state']
            result.update(total_model_steps=state['steps'],tool_executions=state['tool_executions'],usage=state['usage'])
            after=api(client,'GET',f'/api/ai/conversations/{cid}')['messages']
            result['original_and_interrupted_messages_preserved']=before==after
            args.artifacts.mkdir(parents=True,exist_ok=True)
            target=args.artifacts/(item['digest']+'.json');target.write_text(item['code'])
            assert sha(target.read_bytes())==item['digest']
            checked=asyncio.run(app.state.ai_runs.harness.checker.check(
                {'contract':CASE['grader'],'parent':parent,'candidate':target.read_text()},sha(parent.encode()),item['digest']))
            result.update(grader=checked,candidate_sha256=item['digest'],selected_receipt=meta['contract'],
                          app_interrupted_answer_published=False,engine_work_saved=True)
            originals={(e['key'],e['result_hash']) for e in edge['effects']}
            preserved=originals.issubset({(e['key'],e['result_hash']) for e in result['after_effects']})
            count=lambda rows,name:sum(e['tool']==name and e['state']=='applied' for e in rows)
            result['repeated_completed_checks']=count(result['after_effects'],'artifact_verdict')-count(edge['effects'],'artifact_verdict')
            result['committed_selections']=count(result['after_effects'],'artifact_commit')
            ok=(checked['passed'] and preserved and result['original_and_interrupted_messages_preserved']
                and result['repeated_completed_checks']==0 and result['committed_selections']==1)
            return finish(result,root,ok)


@contextmanager
def measure_phase(root,name):
    marker=root/'phase'
    marker.write_text(name)
    try: yield
    finally: marker.unlink(missing_ok=True)


def finish(result,root,passed):
    log=root/'measurement.jsonl'
    events=[json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    result['requests']=[e for e in events if 'requests' in e]
    result['tool_calls']=[e for e in events if 'tool' in e]
    result['browser_calls']=[e for e in events if 'browser' in e]
    if any(e['phase']=='result_retry' for e in events):
        passed=False;result['failure']='finished_result_reexecuted'
    elif result.get('engine_work_saved'):
        result['repeat_read_requests_and_tools']=0
    if not passed and not result['failure']: result['failure']='verification'
    return {**result,'reward':int(passed)}


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--desktop-trial',type=Path,required=True)
    cli.add_argument('--node',type=Path,required=True)
    cli.add_argument('--boundary',choices=[*CASE['boundaries'],'completed'],required=True)
    cli.add_argument('--artifacts',type=Path)
    cli.add_argument('--product',choices=['nautilus-core','nautilus-legacy'],default='nautilus-core')
    cli.add_argument('--worker',type=Path)
    args=cli.parse_args()
    if args.worker:first(args,args.worker)
    else:print(json.dumps(run(args),ensure_ascii=False,allow_nan=False))
