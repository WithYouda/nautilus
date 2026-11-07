"""Harbor-only adapter. The production loop owns every model step and tool receipt."""
import asyncio
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
import time
from types import SimpleNamespace

from harbor.agents.base import BaseAgent
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext

from app.harness_journal import HarnessJournal
from app.harness_model import HarnessModelSession, HarnessTool, HarnessToolError
from app.harness_process import run_harness
from app.learning_storage import open_learning_database
from app.providers import build_provider
from app.sync_work_unit import WorkspaceGate
from trial_provider import default_provider


class SandboxTerminal:
    schema = {'name':'terminal','description':'Run a shell command inside the assigned disposable task environment. '
              'Use commands to inspect task inputs and produce the requested output there.',
              'parameters':{'type':'object','properties':{'command':{'type':'string'}},
                            'required':['command'],'additionalProperties':False}}

    def __init__(self, environment):
        self.environment = environment
        self.actions = []

    def validate(self, args):
        if not isinstance(args,dict) or set(args) != {'command'} or not isinstance(args['command'],str) or not args['command'].strip():
            raise HarnessToolError('Supply one shell command')
        if len(self.actions) >= 24:
            raise HarnessToolError('Terminal call budget exhausted')
        if self.actions and self.actions[-1]['exit_code'] is None:
            raise HarnessToolError('Prior terminal outcome is unconfirmed')

    async def execute(self, args):
        self.validate(args)
        action = {'command_sha256':sha256(args['command'].encode()).hexdigest(),'exit_code':None}
        self.actions.append(action)
        result = await self.environment.exec(command=args['command'],timeout_sec=60)
        out, err = result.stdout or '', result.stderr or ''
        action.update(exit_code=result.return_code,stdout_chars=len(out),stderr_chars=len(err))
        limit = 16000
        return json.dumps({'exit_code':result.return_code,'stdout':out[:limit],'stderr':err[:limit],
                           'truncated':len(out)>limit or len(err)>limit},ensure_ascii=False)


class NautilusTerminalAgent(BaseAgent):
    @staticmethod
    def name():
        return 'nautilus-core-terminal'

    def version(self):
        return 'p01/1'

    async def setup(self, environment: BaseEnvironment):
        # This is a host adapter. No model credentials or Nautilus files enter the task sandbox.
        pass

    async def run(self, instruction: str, environment: BaseEnvironment, context: AgentContext):
        config = default_provider(Path(os.environ['NAUTILUS_BENCH_TRIAL']))
        if self.model_name != config.model:
            raise ValueError('Requested model differs from the selected trial route')
        node = Path(os.environ['NAUTILUS_BENCH_NODE']).resolve(strict=True)
        script = Path(__file__).resolve().parents[1] / 'bridge.mjs'
        terminal = SandboxTerminal(environment)
        with TemporaryDirectory(prefix='nautilus-harbor-journal-') as directory:
            root = Path(directory)
            db = open_learning_database(root/'learning.sqlite3',migrate=True)
            gate = WorkspaceGate(root/'writer.lock')
            gate.ready = True
            db._lock = gate.lock
            try:
                with db.transaction() as conn:
                    conn.execute('INSERT INTO local_identity VALUES (?,?,?,?,?,?)',
                        ('benchmark','device','Public task','UTC','2026-11-08','2026-11-08'))
                journal = HarnessJournal(db,gate,owner='benchmark',run_id=str(uuid4()),check=lambda:None,bodies_authorized=True)
                # Identical external commands in one model step share a receipt; a later
                # step may inspect the same files again, after intervening writes.
                tool = HarnessTool(terminal.schema,terminal.validate,terminal.execute,effect='external',
                                   operation_key=lambda args:json.dumps([session.step_ref,args['command']]))
                session = HarnessModelSession(build_provider(config),[
                    {'role':'system','content':'Complete the user task using the terminal in the assigned environment.'},
                    {'role':'user','content':instruction}], [tool],check=lambda:None,max_model_steps=24,journal=journal)
                session.begin_journal(scope_kind='conversation',scope_id='public-terminal')
                result = await run_harness(session,executable=node,script=script,timeout=900)
                usage = result['usage']
                for attr,key in [('n_input_tokens','prompt_tokens'),('n_cache_tokens','cache_read_tokens'),
                                 ('n_output_tokens','output_tokens')]:
                    if usage and all(isinstance(v,dict) and key in v for v in usage):
                        setattr(context,attr,sum(v[key] for v in usage))
                context.metadata = {'executor':'nautilus-deepseek-core','model':config.model,'protocol':config.provider_kind,
                    'steps':result['model_steps'],'tool_executions':result['tool_executions'],'actions':terminal.actions,
                    'status':result['status'],'host_errors':result['host_errors']}
                if result['status'] != 'succeeded':
                    raise RuntimeError('Nautilus did not complete: ' + result['status'])
            finally:
                gate.close()
                db.close()


class NativeTerminalAgent(BaseAgent):
    """Native product process on the host, one Cordis/MCP tool bound to Harbor's task container."""
    @staticmethod
    def name():
        return os.environ['NAUTILUS_BENCH_CLIENT']

    def version(self):
        return 'controlled-terminal/1'

    async def setup(self, environment):
        pass

    async def run(self, instruction: str, environment: BaseEnvironment, context: AgentContext):
        from native_events import NativeEvents
        from pilot import PRODUCTS, command, execute, reason
        product = self.name()
        if product not in {'deepseek-harness','codex','opencode-deepseek','claude-code-deepseek'}:
            raise ValueError('Unknown evaluation client')
        config = PRODUCTS[product]
        if self.model_name != config['model']:
            raise ValueError('Requested model differs from the selected product route')
        terminal = SandboxTerminal(environment)
        lock, clients, rejected = asyncio.Lock(), set(), []

        async def handle(reader, writer):
            task = asyncio.current_task()
            clients.add(task)
            try:
                msg = json.loads(await asyncio.wait_for(reader.readline(),5))
                if msg.get('name') != 'terminal':
                    raise HarnessToolError('Unknown tool')
                async with lock:
                    data = {'result':await terminal.execute(msg.get('args'))}
                writer.write(json.dumps(data).encode()+b'\n')
                await writer.drain()
            except (ValueError,TimeoutError,HarnessToolError) as error:
                rejected.append(type(error).__name__)
                writer.write(json.dumps({'error':str(error) if isinstance(error,HarnessToolError) else 'Terminal request failed'}).encode()+b'\n')
                await writer.drain()
            except Exception as error:
                rejected.append(type(error).__name__)
                writer.write(b'{"error":"Sandbox command outcome unconfirmed"}\n')
                await writer.drain()
            finally:
                writer.close()
                clients.discard(task)

        env_args = SimpleNamespace(desktop_trial=Path(os.environ['NAUTILUS_BENCH_TRIAL']),
            node=Path(os.environ['NAUTILUS_BENCH_NODE']),mcp_python=Path(os.environ['NAUTILUS_BENCH_MCP_PYTHON']),
            opencode=os.environ['NAUTILUS_BENCH_OPENCODE'])
        with TemporaryDirectory(prefix='nautilus-public-client-') as temp:
            root = Path(temp)
            work = root/'work'
            work.mkdir()
            path = root/'terminal.sock'
            schemas = root/'tools.json'
            schemas.write_text(json.dumps([terminal.schema]))
            cli,env,prompt = command(product,config,env_args,root,instruction,path,'P01',schemas)
            if product == 'deepseek-harness':
                env['NAUTILUS_EVAL_SCHEMAS'] = schemas.read_text()
            stream = NativeEvents(product)
            start = time.monotonic()
            server = await asyncio.start_unix_server(handle,path=path,limit=2**20)
            code = None
            try:
                async with server:
                    code, diagnostics = await execute(cli,env,prompt,work,stream,start+900,start)
            finally:
                pending = list(clients)
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending,return_exceptions=True)
                context.metadata = {'product':product,'requested_model':config['model'],'reported_model':stream.model,
                    'exit_code':code,'completed':stream.completed,'tool_executions':len(terminal.actions),
                    'actions':terminal.actions,'native_tool_calls':len(stream.tool_ids),'bridge_rejections':rejected,
                    'usage_events':stream.usage,'reported_usd':stream.reported_usd}
            if code or not stream.completed:
                raise RuntimeError('Native client failed: '+reason(stream.error or diagnostics))
