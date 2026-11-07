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
domain, phase = str(check_name).split('-')
starting = phase == 'start'
flag = workspace/'runtime'/(domain+'-check.json')
if starting:
    root = Path(tempfile.mkdtemp(dir=workspace.parent,prefix=domain+'-check-'))
else:
    root = Path(json.loads(flag.read_text())['root'])
    assert root.parent == workspace.parent and root.name.startswith(domain+'-check-')
settings = replace(live.state.settings,data_dir=root,database_path=root/'nautilus.sqlite3',
    learning_database_path=root/'learning.sqlite3',runtime_token_path=root/'runtime/access-token',cookie_secure=False)
calls = []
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
            await send_case(app,post,identity)
            await asyncio.sleep(95)
            raise RuntimeError('Coach run did not reach the interruption boundary')
        edge = json.loads(flag.read_text())
        return await recover_case(app,client,edge,identity,transport)

try:
    report = json.dumps(asyncio.run(check()))
except BaseException:
    if starting and not flag.exists():
        shutil.rmtree(root)
    raise
if not starting:
    flag.unlink()
    shutil.rmtree(root)
