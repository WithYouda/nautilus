"""N10 public-fixture tools for the actual product clients; no workspace files are granted."""
import argparse
import asyncio
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
import time

from fastapi.testclient import TestClient

from app.config import Settings
from app.db import Database
from app.knowledge import KnowledgeRun
from app.learning_domain import DomainError
from app.learning_storage import open_learning_database
from app.main import create_app
from app.search_runtime import merge_knowledge_reference
from n06_app import HERE,api,sha
from n10_app import fixture,grade
from native_events import NativeEvents
from pilot import PRODUCTS,command,execute,reason

SUITE = HERE/'n10-dependent-suite.json'
CASE = json.loads(SUITE.read_text())


@contextmanager
def knowledge_host(root):
    notes,readings=fixture(CASE)
    vault=root/'vault';vault.mkdir()
    for name,content in notes.items(): (vault/name).write_text(content)
    settings=replace(Settings.from_env(),data_dir=root,database_path=root/'chat.sqlite3',
        learning_database_path=root/'learning.sqlite3',runtime_token_path=root/'runtime/access-token',cookie_secure=False)
    Database(settings.database_path,settings.migrations_dir).close()
    open_learning_database(settings.learning_database_path,migrate=True).close()
    app=create_app(settings)
    with TestClient(app) as client:
        api(client,'POST','/api/auth/authorize',{'access_token':app.state.auth.runtime_access_token})
        cid=api(client,'POST','/api/ai/conversations',{'title':'N10','context_scope':'independent'})['conversation']['id']
        conn=api(client,'PUT','/api/obsidian/connection',{'root_path':str(vault),'expected_revision':None})['connection']
        selection={'mode':'only','version_ids':[],'knowledge_base':{'kind':'obsidian_local',
                   'connection_id':conn['connection_id'],'connection_revision':conn['revision']}}
        identity=dict(app.state.database.fetchone('SELECT * FROM local_identity LIMIT 1'))
        service=app.state.materials
        frozen=service.freeze(identity,'conversation',cid,selection)
        def register(version,reference):
            nonlocal frozen
            frozen=merge_knowledge_reference(frozen,version,reference)
            return frozen
        run=KnowledgeRun(service,identity,'conversation',cid,frozen,active=lambda:True,register=register)
        yield run,readings,notes,lambda:sorted({r['marker'] for r in frozen.get('knowledge_references',[])})


async def trial(product,args):
    with tempfile.TemporaryDirectory(prefix='n10-native-') as temp, knowledge_host(Path(temp)) as (knowledge,readings,notes,registered):
        root=Path(temp);work=root/'work';work.mkdir()
        schemas=knowledge.tools
        schema_file=root/'schema.json';schema_file.write_text(json.dumps(schemas))
        calls=[]; clients=set(); lock=asyncio.Lock()
        prompt=knowledge.policy+'\n'+CASE['task']
        async def handle(reader,writer):
            clients.add(asyncio.current_task())
            try:
                incoming=json.loads(await asyncio.wait_for(reader.readline(),5))
                name=incoming['name']
                async with lock:
                    if len(calls)>=knowledge.budget: raise ValueError('工具调用额度已用完')
                    call={'name':name,'ok':False};calls.append(call)
                    if name not in {schema['name'] for schema in schemas}: raise ValueError('没有此工具')
                    value=await knowledge.invoke(name,incoming['args'])
                    content=value['content'];call.update(ok=True,result_bytes=len(content.encode()),result_sha256=sha(content.encode()))
                payload={'result':content}
            except DomainError as error:
                payload={'error':error.code}
            except (KeyError,TypeError,ValueError,TimeoutError) as error:
                payload={'error':str(error)}
            finally:
                clients.discard(asyncio.current_task())
            writer.write(json.dumps(payload).encode()+b'\n')
            writer.close()
        path=root/'tools.sock'
        server=await asyncio.start_unix_server(handle,path=path)
        stream=NativeEvents(product); started=datetime.now(timezone.utc).isoformat(); start=time.monotonic();failure=None
        try:
            async with server:
                cli,env,stdin=command(product,PRODUCTS[product],args,root,prompt,path,'N10',schema_file)
                if product=='deepseek-harness': env['NAUTILUS_EVAL_SCHEMAS']=schema_file.read_text()
                code,info=await execute(cli,env,stdin,work,stream,start+CASE['main_wall_limit_seconds'],start)
                if code or not stream.completed: failure=reason(stream.error+'\n'+info)
        except TimeoutError:
            failure='timeout'
        except FileNotFoundError:
            failure='missing_executable'
        finally:
            for client in list(clients): client.cancel()
            if clients: await asyncio.gather(*list(clients),return_exceptions=True)
        elapsed=round(time.monotonic()-start,3)
        refs=registered()
        checks=grade(stream.text,readings,refs)
        if not all(checks.values()) and not failure: failure='verification'
        return {'product':product,'case_id':'N10','suite_version':CASE['suite_version'],'requested':PRODUCTS[product],
                'suite_sha256':sha(SUITE.read_bytes()),'task_sha256':sha(prompt.encode()),'tool_schema_sha256':sha(schema_file.read_bytes()),
                'fixture_sha256':{k:sha(v.encode()) for k,v in notes.items()},'started_at':started,
                'main_wall_seconds':elapsed,'requested_limit_seconds':CASE['main_wall_limit_seconds'],'resolved_model':stream.model,
                'tools':calls,'usage':stream.usage,'reported_usd':stream.reported_usd,'billed_usd':None,
                'references':refs,'answer':stream.text,'checks':checks,'failure':failure,'reward':int(not failure)}

async def main(args):
    with os.fdopen(os.open(args.out,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600),'w') as out:
        for product in args.product:
            row=await trial(product,args)
            out.write(json.dumps(row,ensure_ascii=False)+'\n');out.flush()
            print(product,row['reward'],row['failure'],row['main_wall_seconds'],flush=True)

if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--product',choices=['deepseek-harness','codex','opencode-deepseek','claude-code-deepseek'],action='append',required=True)
    cli.add_argument('--desktop-trial',required=True,type=Path)
    cli.add_argument('--mcp-python',required=True,type=lambda value:Path(value).absolute())
    cli.add_argument('--opencode',required=True)
    cli.add_argument('--out',required=True,type=Path)
    asyncio.run(main(cli.parse_args()))
