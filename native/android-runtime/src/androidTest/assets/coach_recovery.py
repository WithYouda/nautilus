"""Two instrumentation launches, separated by a real force-stop. Synthetic work stays in a disposable App workspace."""
import asyncio
from dataclasses import replace
import json
from pathlib import Path
import shutil
import tempfile
import threading
import time
from types import SimpleNamespace

import httpx
import local_runtime
from app.conversation_prompt import reload
from app.db import Database
from app.harness_journal import HarnessJournal
from app.learning_storage import open_learning_database
from app.main import create_app
from app.providers import build_provider

for _ in range(300):
    host = local_runtime._state or {}
    if host.get('application') and host.get('origin'):
        break
    time.sleep(.1)
else:
    raise RuntimeError('Android App did not start')
live = host['application']
workspace = Path(live.state.settings.data_dir)
flag = workspace/'runtime/coach-check.json'
starting = str(check_name) == 'coach-start'
if starting:
    root = Path(tempfile.mkdtemp(dir=workspace.parent,prefix='coach-check-'))
else:
    root = Path(json.loads(flag.read_text())['root'])
    assert root.parent == workspace.parent and root.name.startswith('coach-check-')
settings = replace(live.state.settings,data_dir=root,database_path=root/'nautilus.sqlite3',
    learning_database_path=root/'learning.sqlite3',runtime_token_path=root/'runtime/access-token',cookie_secure=False)
calls = []
def model(request):
    data = json.loads(request.content)
    if not data.get('stream'):
        return httpx.Response(200,json={'choices':[{'message':{'content':'合成教练'}}]})
    calls.append(1)
    assert starting and not data.get('tools')
    body = json.dumps({'choices':[{'delta':{'content':'先核对加法练习计划。'},'finish_reason':'stop'}]},ensure_ascii=False)
    return httpx.Response(200,text='data: '+body+'\n\ndata: [DONE]\n\n')

async def check():
    if starting:
        Database(settings.database_path,settings.migrations_dir,migrate=True).close()
        open_learning_database(settings.learning_database_path,migrate=True).close()
        original = HarnessJournal.mark_result
        def stop(journal,status):
            original(journal,status)
            if status=='succeeded' and journal.db.database_path == settings.learning_database_path:
                flag.write_text(json.dumps({'root':str(root),'run':journal.run_id,'requests':len(calls)}))
                threading.Event().wait(90)
                raise RuntimeError('Controller missed the force-stop boundary')
        HarnessJournal.mark_result = stop
    transport = httpx.MockTransport(model)
    app = create_app(settings, provider_transport=transport, harness_runtime=live.state.ai_runs.harness)
    async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://testserver') as client:
        async def post(url,data):
            response = await client.post(url,json=data)
            response.raise_for_status()
            return response.json()
        identity = (await post('/api/auth/authorize',{'access_token':app.state.auth.runtime_access_token}))['identity']
        if starting:
            res = await client.put('/api/ai/provider',json={'display_name':'合成检查','base_url':'https://synthetic.invalid/v1',
                'api_key':'synthetic-only','model':'coach-fixture','enabled':True})
            res.raise_for_status()
            await post('/api/learning/plans',{'title':'合成加法计划','request_key':'mobile-plan'})
            cid = (await post('/api/learning/coach/conversations',{'request_key':'mobile-open'}))['conversation']['id']
            await post('/api/ai/conversations/'+cid+'/messages',{'content':'如何开始今天的加法练习？','client_message_id':'mobile-coach-cut'})
            await asyncio.sleep(95)
            raise RuntimeError('Coach run did not reach the interruption boundary')
        edge = json.loads(flag.read_text())
        rid = edge['run']
        res = await client.get('/api/ai/runs/'+rid+'/stream')
        res.raise_for_status()
        chats = app.state.conversations
        owner = identity['id']
        run = chats.owned_run(owner,rid)
        assert run['status']=='failed' and run['error_kind']=='interrupted' and not calls
        cid = run['conversation_id']
        restored = reload(chats,owner,rid)
        _,cfg,_ = chats.runtime_for_conversation(owner,cid,None)
        state = SimpleNamespace(identity_id=owner,conversation_id=cid,run_id=rid,artifact_revision=None)
        before = chats.list_messages(owner,cid)
        reply,meta = await app.state.ai_runs.harness.checked_coach_continuation(build_provider(cfg,transport=transport),
            restored['messages'],conversation=(chats,state),check=lambda:None,continue_authorized=True)
        assert reply=='先核对加法练习计划。' and meta['actions'] and all(a['available'] for a in meta['actions'])
        assert chats.list_messages(owner,cid)==before and not calls
        return {'passed':True,'requests_before_kill':edge['requests'],'requests_after_restart':len(calls),
                'actions':len(meta['actions']),'original_messages_preserved':True,
                'persistence':restored['snapshot']['executor']['persistence']}

report = json.dumps(asyncio.run(check()))
if not starting:
    flag.unlink()
    shutil.rmtree(root)
