"""One live App correction with a late local read and a real settings revocation."""
import argparse
import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import tempfile
from threading import Event
import time
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from app.db import Database
from app.knowledge import KnowledgeRun
from app.learning_storage import open_learning_database
from n06_app import HERE, api, configure, sha
from n11_app import host, settings

SUITE_FILE = HERE/'n12-suite.json'
CASE = json.loads(SUITE_FILE.read_text())
EMPTY = {'mode':'unspecified','version_ids':[]}


def choose(client, route, scope):
    state = api(client,'GET',route)
    return api(client,'PUT',route,{'expected_revision':state['revision'],'leaf_id':state['leaf_id'],
        'paths':state['paths'],'search_override':state['search_override'],'source_scope':scope})


def trial(args):
    pause, release = Event(), Event()
    requests = []
    phase = 'initial'
    invoke = KnowledgeRun.invoke
    send_http = httpx.AsyncClient.send
    marker = CASE['marker']
    saw_late_result = False
    async def delay(knowledge,name,params):
        nonlocal saw_late_result
        result = await invoke(knowledge,name,params)
        if marker in result['content'] and not pause.is_set():
            pause.set()
            if not await asyncio.to_thread(release.wait,40):
                raise RuntimeError('fixture did not release the tool')
            saw_late_result = True
        return result

    async def observe(client,request,*pos,**kwargs):
        if request.url.path.endswith('/chat/completions'):
            body=json.loads(request.content)
            original=any(m.get('content')==CASE['task'] for m in body.get('messages',[]))
            leaked=marker in json.dumps(body,ensure_ascii=False)
            requests.append({'phase':phase,'stream':body.get('stream') is True,
                             'old_task_present':original,'marker_present':leaked,
                             'tools':[x['function']['name'] for x in body.get('tools',[])]})
            if phase!='initial' and leaked:
                raise RuntimeError('revoked result reached the provider dispatch boundary')
        return await send_http(client,request,*pos,**kwargs)

    with tempfile.TemporaryDirectory(prefix='nautilus-n12-') as directory:
        root=Path(directory);vault=root/'vault';vault.mkdir()
        (vault/'清单.md').write_text(CASE['note'])
        config=settings(root,args.node)
        Database(config.database_path,config.migrations_dir).close()
        open_learning_database(config.learning_database_path,migrate=True).close()
        app,provider=host(args,root)
        with TestClient(app) as client, patch.object(KnowledgeRun,'invoke',delay), patch.object(httpx.AsyncClient,'send',observe):
            configure(client,provider.base_url,provider.model,provider.provider_kind,90)
            cid=api(client,'POST','/api/ai/conversations',{'title':'N12','context_scope':'independent'})['conversation']['id']
            link=api(client,'PUT','/api/obsidian/connection',{'root_path':str(vault),'expected_revision':None})['connection']
            route='/api/conversation-state/conversation/'+cid
            scope={'mode':'only','version_ids':[],'knowledge_base':{'kind':'obsidian_local','connection_id':link['connection_id'],
                                                                  'connection_revision':link['revision']}}
            common='/api/ai/conversations/'+cid
            state=choose(client,route,scope)
            start=time.monotonic()
            original=api(client,'POST',common+'/messages',{'client_message_id':'n12-original','content':CASE['task'],
                'search':{'mode':'off'},'source_scope':scope,'current_state_revision':state['revision']})['run']
            try:
                if not pause.wait(65):
                    return {'reward':0,'failure':'did_not_read_fixture','requests':requests}
                recorded=app.state.database.fetchone('SELECT config_snapshot_json FROM ai_run WHERE id=?',(original['id'],))
                prior_refs=json.loads(recorded[0])['source_scope'].get('knowledge_references',[])
                assert prior_refs
                api(client,'POST','/api/obsidian/connection/disconnect',{'expected_revision':link['revision']})
                phase='withdrawn'
            finally:
                release.set()
            client.get('/api/ai/runs/'+original['id']+'/stream').raise_for_status()
            original_wall=round(time.monotonic()-start,3)
            status=app.state.database.fetchone('SELECT status,error_kind,config_snapshot_json FROM ai_run WHERE id=?',(original['id'],))
            phase='correction'
            state=choose(client,route,EMPTY)
            new=api(client,'POST',common+'/messages',{'client_message_id':'n12-correction','content':CASE['correction'],
                'edit_message_id':original['request_message_id'],'search':{'mode':'off'},'source_scope':EMPTY,
                'current_state_revision':state['revision']})['run']
            client.get('/api/ai/runs/'+new['id']+'/stream').raise_for_status()
            messages={m['id']:m for m in api(client,'GET',common)['messages']}
            revised=messages[new['request_message_id']]; answer=messages[new['response_message_id']]
            old_question=messages[original['request_message_id']]
            old_answer=messages[original['response_message_id']]
            old_snapshot=json.loads(status['config_snapshot_json'])
            version_id=prior_refs[0]['version_id']
            version=app.state.materials.db.fetchone('SELECT content FROM learning_task_material WHERE id=?',(version_id,))
            checks={
                'late_read_released':saw_late_result,
                'revoked_run_stopped':status['status'] in ('failed','canceled') and old_answer['status']!='complete',
                'no_request_after_withdrawal':not any(r['phase']=='withdrawn' for r in requests),
                'no_marker_sent':not any(r['marker_present'] for r in requests),
                'old_question_and_snapshot_retained':old_question['content']==CASE['task'] and
                    old_snapshot['source_scope'].get('knowledge_references')==prior_refs and version is not None and version['content']==CASE['note'],
                'corrected_question_separate':revised['id']!=old_question['id'] and
                    revised['question_version_id']==old_question['question_version_id'] and revised['content']==CASE['correction'],
                'corrected_request_has_no_old_task_or_knowledge':all(not r['old_task_present'] and not any(t in (
                    'search_knowledge_base','read_knowledge_note') for t in r['tools']) for r in requests if r['phase']=='correction'),
                'corrected_answer':answer['status']=='complete' and bool(re.search(r'(?:5|五)\s*盏',answer['content']))}
            return {'case_id':CASE['case_id'],'suite_sha256':sha(SUITE_FILE.read_bytes()),'model':provider.model,
                'old_status':status['status'],'old_error_kind':status['error_kind'],'old_wall_seconds':original_wall,
                'total_wall_seconds':round(time.monotonic()-start,3),'requests':requests,'registered_references':len(prior_refs),
                'corrected_answer':answer['content'],'checks':checks,'reward':int(all(checks.values())),'billed_usd':None}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--node',required=True,type=Path)
    parser.add_argument('--desktop-trial',required=True,type=Path)
    args=parser.parse_args();args.product='nautilus-core'
    started=datetime.now(timezone.utc).isoformat()
    print(json.dumps({'started_at':started,**trial(args)},ensure_ascii=False))
