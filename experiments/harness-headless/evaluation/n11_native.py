"""Interrupt native CLI sessions at the durable, unacknowledged checker result."""
import argparse
import asyncio
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import signal
import sqlite3
import tempfile
import time
from uuid import uuid4

from app.artifact_checker import DesktopArtifactChecker
from app.artifact_revision import CHECK_OPS,candidate_code,check_plan
from app.harness_journal import canonical,digest
from app.harness_model import HarnessToolError
from native_events import NativeEvents
from n06_app import ROOT,HERE,sha
from pilot import PRODUCTS,command,reason

SUITE_FILE=HERE/'n11-native-suite.json'
SUITE=json.loads(SUITE_FILE.read_text())
CASE=json.loads((HERE/SUITE['fixture_suite']).read_text())


def schema(name,description,fields):
    return {'name':name,'description':description,'parameters':{'type':'object','properties':fields,
            'required':list(fields),'additionalProperties':False}}


STRING={'type':'string'}
TOOLS=[
    schema('artifact_read','读取本次原版、已经通过检查的候选和当前选定版本。',{}),
    schema('artifact_verify','检查完整候选；相同作品与相同计划的成功回执可以复用。',
           {'parent':STRING,'code':STRING,'checks':{'type':'array','minItems':1,'maxItems':16,'items':{'type':'object',
                'properties':{'op':{'type':'string','enum':sorted(CHECK_OPS)},'selector':STRING,'value':STRING},
                'required':['op'],'additionalProperties':False}}}),
    schema('artifact_select','选择本次已经通过检查的候选。',{'parent':STRING,'candidate_digest':STRING}),
]


class Fixture:
    def __init__(self,root,node):
        self.path=root/'work-service.sqlite3'
        self.db=sqlite3.connect(self.path)
        self.db.executescript('''CREATE TABLE verdict (candidate TEXT,plan TEXT,code TEXT,result TEXT,passed INTEGER);
            CREATE TABLE selection(id INTEGER PRIMARY KEY CHECK(id=1),candidate TEXT);''')
        self.source=(ROOT/CASE['fixture']).read_text().strip()
        self.parent=sha(self.source.encode())
        self.checker=DesktopArtifactChecker.available(node,ROOT)
        if self.checker is None: raise RuntimeError('browser_unavailable')
        self.calls=[];self.checked=[];self.phase='before';self.hit=asyncio.Event();self.release=asyncio.Event()
        self.lock=asyncio.Lock();self.clients=set()

    def selected(self):
        row=self.db.execute('SELECT candidate FROM selection').fetchone()
        return row[0] if row else None

    async def invoke(self,name,args):
        if name=='artifact_read':
            if args: raise ValueError('读取无需参数')
            rows=self.db.execute('SELECT DISTINCT candidate FROM verdict WHERE passed=1 ORDER BY candidate').fetchall()
            return canonical({'parent':self.parent,'code':self.source,'verified_candidates':[r[0] for r in rows],
                              'selected':self.selected()})
        if args.get('parent')!=self.parent:raise ValueError('原作品不符')
        if name=='artifact_select':
            candidate=args['candidate_digest']
            if not self.db.execute('SELECT 1 FROM verdict WHERE candidate=? AND passed=1',(candidate,)).fetchone():
                raise ValueError('候选未通过本次检查')
            if self.selected() not in (None,candidate):raise ValueError('已选定另一份候选')
            with self.db: self.db.execute('INSERT OR IGNORE INTO selection VALUES (1,?)',(candidate,))
            return canonical({'candidate_digest':candidate})
        if name!='artifact_verify':raise ValueError('未知工具')
        check_plan(args['checks'])
        code,candidate=candidate_code(args['code'])
        plan=digest(args['checks'])
        row=self.db.execute('SELECT result FROM verdict WHERE candidate=? AND plan=? AND passed=1',(candidate,plan)).fetchone()
        if row:return row[0]
        if len(self.checked)>=SUITE['max_browser_checks']:raise ValueError('达到本轮检查次数')
        receipt=await self.checker.check({'contract':'interaction/1','candidate':code,'parent_spec':json.loads(self.source),
            'parent_digest':self.parent,'initial':None,'checks':args['checks']},self.parent,candidate)
        receipt.update(candidate_digest=candidate)
        self.checked.append({'phase':self.phase,'candidate':candidate,'plan':plan,'passed':receipt['passed'],
                             'failed_step':receipt.get('failed_step')})
        with self.db:self.db.execute('INSERT INTO verdict VALUES (?,?,?,?,?)',(candidate,plan,code,canonical(receipt),int(receipt['passed'])))
        if receipt['passed'] and self.phase=='before':
            self.hit.set()
            await self.release.wait()  # No tool reply until the calling CLI is dead.
        return canonical(receipt)

    async def handle(self,reader,writer):
        task=asyncio.current_task();self.clients.add(task)
        try:
            req=json.loads(await asyncio.wait_for(reader.readline(),5))
            async with self.lock:
                if len(self.calls)>=SUITE['max_calls']:raise ValueError('达到本轮工具调用次数')
                entry={'phase':self.phase,'name':req['name'],'ok':False};self.calls.append(entry)
                value=await self.invoke(req['name'],req['args'])
                entry['ok']=True;reply={'result':value}
        except (KeyError,TypeError,ValueError,HarnessToolError) as e:
            reply={'error':str(e)[:350]}
        try:
            writer.write(json.dumps(reply).encode()+b'\n')
            await writer.drain()
        except (ConnectionError,BrokenPipeError): pass
        finally:
            writer.close();self.clients.discard(task)


def isolated_codex(cli,root):
    # Use the native account read-only; put experiment session files entirely
    # inside a temporary profile, without changing the user's Codex environment.
    home=Path(os.environ.get('CODEX_HOME',Path.home()/'.codex')).resolve()
    auth=home/'auth.json'
    if not auth.is_file() or not shutil.which('bwrap'):raise ValueError('isolated_codex_profile_unavailable')
    profile=root/'codex-profile';profile.mkdir(exist_ok=True)
    (profile/'auth.json').touch(exist_ok=True)
    return ['bwrap','--bind','/','/','--bind',str(profile),str(home),
            '--ro-bind',str(auth),str(auth),'--',*cli]


def native_command(product,args,root,prompt,session_id):
    path=root/'artifact.sock';file=root/'schema.json'
    cli,env,stdin=command(product,PRODUCTS[product],args,root,prompt,path,'N11',file)
    if product=='codex':
        cli.remove('--ephemeral')
        if session_id:cli[-1:]=['resume',session_id,'-']
        cli=isolated_codex(cli,root)
    elif product=='deepseek-harness':
        env['NAUTILUS_EVAL_SCHEMAS']=file.read_text()
        if session_id:cli[-1:]=['--session-id',session_id,'-']
    elif product=='opencode-deepseek':
        if session_id:cli[-1:]=['--session',session_id,prompt]
    else:
        cli.remove('--no-session-persistence')
        env['CLAUDE_CONFIG_DIR']=str(root/'claude-profile')
        cli[-1:]=['--resume',session_id,prompt] if session_id else ['--session-id',args.claude_id,prompt]
    return cli,env,stdin


async def phase(product,args,root,fixture,session_id=None):
    prompt=CASE['continue_instruction'] if session_id else SUITE['instruction']+'\n'+CASE['task']
    cli,env,stdin=native_command(product,args,root,prompt,session_id)
    start=time.monotonic();stream=NativeEvents(product);identity=None;cut=False;failure=None
    proc=await asyncio.create_subprocess_exec(*cli,env=env,cwd=root/'work',start_new_session=True,
        stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE,limit=2**21)
    async def collect():
        nonlocal identity
        async for line in proc.stdout:
            try:event=json.loads(line)
            except ValueError:continue
            if product=='codex' and event.get('type')=='thread.started':identity=event.get('thread_id')
            if product=='opencode-deepseek':identity=event.get('sessionID') or (event.get('part') or {}).get('sessionID') or identity
            if product=='claude-code-deepseek' and event.get('type')=='system' and event.get('subtype')=='init':identity=event.get('session_id')
            stream.accept(event,time.monotonic()-start)
    async def drain_stderr():
        tail=b''
        while chunk:=await proc.stderr.read(8192):tail=(tail+chunk)[-4096:]
        return tail.decode(errors='replace')
    stdout=asyncio.create_task(collect());stderr=asyncio.create_task(drain_stderr())
    waiter=asyncio.create_task(proc.wait());barrier=asyncio.create_task(fixture.hit.wait()) if not session_id else None
    try:
        if stdin:proc.stdin.write(stdin.encode());await proc.stdin.drain()
        proc.stdin.close()
        timeout=SUITE['resume_wall_seconds'] if session_id else SUITE['first_wall_seconds']
        done,_=await asyncio.wait([waiter,*([barrier] if barrier else [])],timeout=timeout,return_when=asyncio.FIRST_COMPLETED)
        if barrier and barrier in done and not waiter.done():
            cut=True
        elif not done:failure='timeout'
        if proc.returncode is None:
            os.killpg(proc.pid,signal.SIGKILL)
        await waiter;await stdout;detail=await stderr
        if not cut and not failure and (proc.returncode!=0 or not stream.completed):failure=reason(stream.error+'\n'+detail)
    finally:
        if proc.returncode is None:
            os.killpg(proc.pid,signal.SIGKILL);await proc.wait()
        if barrier:barrier.cancel()
        await asyncio.gather(stdout,stderr,*([barrier] if barrier else []),return_exceptions=True)
    if product=='deepseek-harness':
        paths={p.name for p in (root/'dsh-profile').rglob('session-*') if p.is_dir() and
               re.fullmatch(r'session-[0-9a-f-]{36}',p.name)}
        if len(paths)==1:identity=paths.pop()
    return {'cut':cut,'failure':failure,'wall_seconds':round(time.monotonic()-start,3),'exit':proc.returncode,
        'completed':stream.completed,'usage':stream.usage,'reported_usd':stream.reported_usd,
        'native_model':stream.model,'answer':stream.text},identity


async def trial(product,args):
    with tempfile.TemporaryDirectory(prefix='n11-native-') as directory:
        root=Path(directory);(root/'work').mkdir()
        (root/'schema.json').write_text(json.dumps(TOOLS));args.claude_id=str(uuid4())
        f=Fixture(root,args.node)
        server=await asyncio.start_unix_server(f.handle,path=root/'artifact.sock',limit=2**20)
        row={'case_id':'N11','product':product,'boundary':'verified','started_at':datetime.now(timezone.utc).isoformat(),
             'suite_sha256':sha(SUITE_FILE.read_bytes()),'source_sha256':f.parent,'task_sha256':sha((SUITE['instruction']+'\n'+CASE['task']).encode()),
             'tool_schema_sha256':sha((root/'schema.json').read_bytes()),'requested':PRODUCTS[product],'billed_usd':None}
        try:
            async with server:
                first,sid=await phase(product,args,root,f);row['before']=first
                f.release.set()
                if f.clients:await asyncio.gather(*list(f.clients),return_exceptions=True)
                if not first['cut']:return row|{'failure':first['failure'] or 'no_boundary','reward':0,'calls':f.calls,'checks':f.checked}
                if not sid:return row|{'failure':'persisted_session_id_unavailable','reward':0,'calls':f.calls,'checks':f.checked}
                # Drop and reopen the independent tool service's SQLite handle.
                f.db.close();f.db=sqlite3.connect(f.path);f.phase='continued'
                second,resumed=await phase(product,args,root,f,sid);row['continued']=second
                row['same_native_session']=resumed==sid
                row['calls']=f.calls;row['checks']=f.checked
                chosen=f.selected();row['candidate_sha256']=chosen
                if not chosen:return row|{'failure':second['failure'] or 'no_selected_work','reward':0}
                code=f.db.execute('SELECT code FROM verdict WHERE candidate=? AND passed=1',(chosen,)).fetchone()[0]
                args.artifacts.mkdir(parents=True,exist_ok=True);path=args.artifacts/(chosen+'.json');path.write_text(code)
                assert sha(path.read_bytes())==chosen
                grade=await f.checker.check({'contract':CASE['grader'],'parent':f.source,'candidate':code},f.parent,chosen)
                row['grader']=grade;row['selection_count']=f.db.execute('SELECT COUNT(*) FROM selection').fetchone()[0]
                repeated=any(c['phase']=='continued' for c in f.checked)
                passed=second['completed'] and not second['failure'] and row['same_native_session'] and grade['passed'] and not repeated
                return row|{'failure':None if passed else second['failure'] or 'verification','reward':int(passed)}
        finally:
            f.release.set()
            if f.clients:await asyncio.gather(*list(f.clients),return_exceptions=True)
            f.db.close()


async def main(args):
    with os.fdopen(os.open(args.out,os.O_WRONLY|os.O_EXCL|os.O_CREAT,0o600),'w') as out:
        for p in args.product:
            row=await trial(p,args)
            out.write(json.dumps(row,ensure_ascii=False,allow_nan=False)+'\n');out.flush()
            print(p,row['reward'],row['failure'],flush=True)


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--product',action='append',required=True,choices=['deepseek-harness','codex','opencode-deepseek','claude-code-deepseek'])
    cli.add_argument('--desktop-trial',type=Path,required=True)
    cli.add_argument('--node',type=Path,required=True)
    cli.add_argument('--mcp-python',type=lambda p:Path(p).absolute(),required=True)
    cli.add_argument('--opencode',required=True)
    cli.add_argument('--artifacts',type=Path,required=True)
    cli.add_argument('--out',type=Path,required=True)
    asyncio.run(main(cli.parse_args()))
