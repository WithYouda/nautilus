"""Run native product CLIs with the same isolated artifact tools and terminal browser grader."""
import argparse
import asyncio
from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time

from pilot import HERE, PRODUCTS, command, execute, reason, sha
from native_events import NativeEvents

sys.path.insert(0, str(HERE.parent))
from n06 import BoardTrial, HarnessToolError, inspect_candidate, sha as digest

from repair_trial import RepairTrial
from creation_trial import CreationTrial
from app.providers import ProviderError

SUITES = {'N05':'n05-native-suite.json','N06':'n06-native-suite.json', 'N07':'n07-native-suite.json', 'N08':'n08-native-suite.json'}


async def trial(product, args):
    suite_name = SUITES[args.case]
    if args.case == 'N05' and args.structured:
        suite_name = 'n05-native-plan-retry-suite.json' if args.plan_retry else 'n05-native-structured-suite.json'
    if args.case == 'N07' and args.structured:
        suite_name = 'n07-native-structured-suite.json'
    suite = json.loads((HERE / suite_name).read_text())
    case = json.loads((HERE / (suite.get('fixture_suite') or suite['board_fixture'])).read_text())
    if args.case == 'N05':
        board = CreationTrial(args.node,case)
    elif args.case in ('N07','N08'):
        board = RepairTrial(args.node,case)
    else:
        board = BoardTrial(args.node)
    try:
        return await run_product(product, args, suite_name, suite, case, board)
    finally:
        if isinstance(board, CreationTrial):
            board.close()


async def run_product(product, args, suite_name, suite, case, board):
    tools = {tool.schema['name']: tool for tool in board.tools()}
    typed_plans = (suite.get('typed_plans') or args.case == 'N07') and args.structured
    lock, calls, clients = asyncio.Lock(), [], set()

    async def handle(reader, writer):
        clients.add(asyncio.current_task())
        entry = None
        try:
            incoming = json.loads(await asyncio.wait_for(reader.readline(), 5))
            name = incoming['name']
            async with lock:
                if len(calls) >= suite['max_tool_calls']:
                    raise HarnessToolError('本轮作品工具调用次数已用完')
                if name not in tools:
                    raise HarnessToolError('没有这个作品工具')
                entry = {'name': name, 'ok': False}
                calls.append(entry)
                args_in = incoming['args']
                if args.structured:
                    entry['input_fields'] = {k:type(v).__name__ for k,v in args_in.items()}
                if typed_plans and 'checks' in args_in:
                    if not isinstance(args_in['checks'], list):
                        raise HarnessToolError('checks 需要是操作数组')
                    args_in = {**args_in,'checks':json.dumps(args_in['checks'],ensure_ascii=False)}
                tools[name].validate(args_in)
                result = await tools[name].execute(args_in)
                entry['ok'] = True
        except (ValueError, KeyError, TypeError, TimeoutError, HarnessToolError) as exc:
            payload = {'error': str(exc) if isinstance(exc, HarnessToolError) else '作品请求无效'}
            if args.structured and entry is not None:
                entry['reason'] = payload['error'][:320]
        except asyncio.CancelledError:
            writer.close()
            raise
        else:
            payload = {'result': result}
        finally:
            clients.discard(asyncio.current_task())
        writer.write(json.dumps(payload).encode() + b'\n')
        writer.close()

    stream = NativeEvents(product)
    start = time.monotonic()
    prompt = suite['instruction'] + '\n' + case['task']
    row = {'product': product, 'track': suite.get('track') or {'N05':'native_creation','N06':'native_board','N07':'native_revision','N08':'native_repair'}[args.case], 'case_id': args.case, 'suite_version': suite['suite_version'],
           'suite_sha256': sha(HERE / suite_name), 'fixture_sha256': digest(board.parent),
           'task_sha256': digest(prompt), 'grader_contract': suite['grader'], 'requested': PRODUCTS[product],
           'started_at': datetime.now(timezone.utc).isoformat(), 'wall_limit_seconds': suite['main_wall_seconds']}
    failure = None
    with tempfile.TemporaryDirectory(prefix='n06-cli-') as directory:
        root = Path(directory)
        work = root / 'work'
        work.mkdir()
        path = root / 'board.sock'
        server = await asyncio.start_unix_server(handle, path=path, limit=2**20)
        try:
            async with server:
                schema_file = None
                if typed_plans or args.case == 'N05' and args.structured:
                    schema_file = root/'artifact-schema.json'
                    if typed_plans:
                        from app.artifact_revision import CHECK_OPS
                        schemas = [deepcopy(tool.schema) for tool in tools.values()]
                        for schema in schemas:
                            fields = schema['parameters']['properties']
                            if 'checks' in fields:
                                fields['checks'] = {'type':'array','minItems':1,'maxItems':16,'items':{
                                    'type':'object','required':['op'],'additionalProperties':False,'properties':{
                                        'op':{'type':'string','enum':sorted(CHECK_OPS)},
                                        'selector':{'type':'string'},'value':{'type':'string'}}}}
                        schema_file.write_text(json.dumps(schemas))
                    else:
                        schema_file.write_text(json.dumps(tools['artifact_create'].schema))
                    row['tool_schema_sha256'] = sha(schema_file)
                cli, env, stdin = command(product, PRODUCTS[product], args, root, prompt, path, args.case, schema_file)
                if args.case == 'N05' and product == 'deepseek-harness':
                    env['NAUTILUS_EVAL_CREATE_SCHEMA'] = json.dumps(tools['artifact_create'].schema)
                if typed_plans and product == 'deepseek-harness':
                    env['NAUTILUS_EVAL_SCHEMAS'] = schema_file.read_text()
                code, info = await execute(cli, env, stdin, work, stream, start + suite['main_wall_seconds'], start)
                if code or not stream.completed:
                    failure = reason(stream.error + '\n' + info)
        except TimeoutError:
            failure = 'timeout'
        except FileNotFoundError:
            failure = 'missing_executable'
        except ValueError as exc:
            if str(exc) not in ('missing_provider', 'missing_executable'):
                raise
            failure = str(exc)
        finally:
            for client in list(clients):
                client.cancel()
            if clients:
                await asyncio.gather(*list(clients), return_exceptions=True)
    if args.case == 'N05' and not failure:
        try:
            await board.finish(stream.text)
        except (HarnessToolError,ProviderError):
            failure = 'verification'
    row.update(main_wall_seconds=round(time.monotonic() - start, 3), first_reported_text_seconds=stream.first_text,
        resolved_model=stream.model, usage=stream.usage, reported_usd=stream.reported_usd, additional=stream.additional,
        tools=calls, checks=[{k: v for k, v in check.items() if k != 'detail' or args.case != 'N06'} for check in board.checks],
        selected_digest=digest(board.selected) if board.selected else None)
    if stream.text:
        row['answer'] = stream.text
    if stream.product == 'codex':
        row['native_tool_events'] = stream.additional.get('tools', [])
    passed = False
    if board.selected is not None:
        args.artifacts.mkdir(parents=True, exist_ok=True)
        (args.artifacts / (digest(board.selected) + '.json')).write_text(board.selected)
        verify_start = time.monotonic()
        try:
            receipt = (await board.final_grade() if args.case != 'N06' else
                       await inspect_candidate(args.node, board.parent, board.selected))
            row['grader'] = {k: v for k, v in receipt.items() if k != 'detail'}
            passed = receipt['passed']
        except HarnessToolError:
            failure = failure or 'grader_environment'
        row['grader_seconds'] = round(time.monotonic() - verify_start, 3)
    return row | {'failure': failure or (None if passed else 'verification'), 'reward': int(passed and not failure)}


async def main(args):
    with os.fdopen(os.open(args.out, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600), 'w') as output:
        for product in args.product:
            row = await trial(product, args)
            output.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + '\n')
            output.flush()
            print(product, row['reward'], row['failure'], row['main_wall_seconds'], flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case', choices=SUITES, default='N06')
    parser.add_argument('--plan-retry',action='store_true',help='N05 diagnostic with retained candidate and corrected plan')
    parser.add_argument('--structured',action='store_true',help='Use the frozen structured N05/N07 diagnostic tools')
    parser.add_argument('--product', action='append', choices=('deepseek-harness','codex','claude-code-deepseek','opencode-deepseek'), required=True)
    parser.add_argument('--desktop-trial', type=Path, required=True)
    parser.add_argument('--node', type=Path, required=True)
    parser.add_argument('--mcp-python', type=lambda p: Path(p).absolute(), required=True)
    parser.add_argument('--opencode', default=shutil.which('opencode') or 'opencode')
    parser.add_argument('--artifacts', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    asyncio.run(main(parser.parse_args()))
