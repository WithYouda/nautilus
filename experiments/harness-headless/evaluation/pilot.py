"""Run one frozen N01 trial per selected product, sequentially, outside the workspace."""
import argparse
import asyncio
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlparse

from grade_n01 import grade
from native_events import NativeEvents

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SUITE = json.loads((HERE / 'n01-suite.json').read_text())
PROMPT = (HERE / SUITE['task']).read_text().strip()
PRODUCTS = SUITE['products'] | json.loads((HERE / 'n01-extra-routes.json').read_text())


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def reason(message):
    text = message.lower()
    if any(x in text for x in ('quota', 'rate limit', 'rate_limit', '429', 'usage limit', 'out of credits', 'credit balance')):
        return 'provider_quota'
    if any(x in text for x in ('not logged in', 'authentication', 'unauthorized', 'api key', 'api_key', '401', 'oauth token', 'missing_provider')):
        return 'provider_auth'
    if any(x in text for x in ('network_error', 'connection', 'fetch failed', 'tls', 'certificate', 'network', 'stream disconnected', 'dns', 'unable to reach')):
        return 'provider_network'
    if any(x in text for x in ('time limit', 'timeout', 'timed out')):
        return 'timeout'
    if any(x in text for x in ('model not found', 'unknown model', 'unsupported model')):
        return 'model_unavailable'
    return 'runtime_error'


def official_deepseek_key(directory):
    from trial_provider import default_provider
    if not directory:
        raise ValueError('missing_provider')
    provider = default_provider(directory)
    url = urlparse(provider.base_url)
    if url.scheme != 'https' or url.netloc != 'api.deepseek.com' or url.path.rstrip('/') not in ('', '/v1'):
        raise ValueError('missing_provider')
    return provider.api_key


def command(product, config, args, root, prompt=PROMPT, board_socket=None, case='N06', schema_file=None):
    env = os.environ.copy()
    mcp = [str(args.mcp_python), str(HERE / 'task_tools.py')]
    names = ['read_motion_fixture']
    if board_socket:
        mcp.extend(['--board', str(board_socket), '--case', case])
        if schema_file is not None:
            mcp.extend(['--schema', str(schema_file)])
        names = ['artifact_read', 'artifact_verify', 'artifact_select']
        if case in ('N07','N08'):
            names.append('artifact_inspect')
        elif case == 'N05':
            names = ['artifact_create']
        elif case == 'P01':
            names = ['terminal']
        elif case == 'N10':
            names = ['search_knowledge_base','read_knowledge_note']
        if schema_file is not None:
            declarations = json.loads(schema_file.read_text())
            names = [tool['name'] for tool in (declarations if isinstance(declarations,list) else [declarations])]
    if product.startswith('nautilus-'):
        if not args.desktop_trial:
            raise ValueError('missing_provider')
        node = args.node or shutil.which('node')
        if not node:
            raise ValueError('missing_executable')
        env['PYTHONPATH'] = str(ROOT / 'backend')
        return [sys.executable, str(HERE / 'app_trial.py'), product, str(args.desktop_trial), str(node)], env, prompt
    if product == 'codex':
        cli = ['codex', 'exec', '--json', '--ephemeral', '--skip-git-repo-check', '--ignore-user-config',
               '--ignore-rules', '--sandbox', 'read-only', '-m', config['model'],
               '-c', f'model_reasoning_effort="{config["effort"]}"', '-c', 'web_search="disabled"',
               '-c', 'approval_policy="never"', '-c', 'project_doc_max_bytes=0',
               '-c', 'mcp_servers.nautilus_eval.command=' + json.dumps(mcp[0]),
               '-c', 'mcp_servers.nautilus_eval.args=' + json.dumps(mcp[1:])]
        if board_socket:
            cli.extend(['-c', 'mcp_servers.nautilus_eval.required=true',
                        '-c', 'mcp_servers.nautilus_eval.enabled_tools=' + json.dumps(names),
                        '-c', 'mcp_servers.nautilus_eval.default_tools_approval_mode="approve"'])
        for feature in ('shell_tool', 'unified_exec', 'multi_agent', 'apps', 'plugins', 'browser_use', 'computer_use', 'image_generation'):
            cli.extend(['--disable', feature])
        return [*cli, '-'], env, prompt
    if product in ('claude-code', 'claude-code-deepseek'):
        servers = {'mcpServers': {'nautilus_eval': {'command': mcp[0], 'args': mcp[1:]}}}
        # Preserve the user's native Claude authentication route without importing
        # unrelated hooks/plugins. Never put credentials in argv or the report.
        native_settings = Path.home() / '.claude/settings.json'
        source = json.loads(native_settings.read_text()) if native_settings.is_file() else {}
        if product == 'claude-code-deepseek':
            env = {key: value for key, value in env.items() if not key.startswith(('ANTHROPIC_', 'CLAUDE_'))}
            env.update(ANTHROPIC_BASE_URL='https://api.deepseek.com/anthropic',
                       ANTHROPIC_AUTH_TOKEN=official_deepseek_key(args.desktop_trial),
                       ANTHROPIC_MODEL='deepseek-flash', ANTHROPIC_DEFAULT_HAIKU_MODEL='deepseek-flash',
                       ANTHROPIC_DEFAULT_SONNET_MODEL='deepseek-flash', ANTHROPIC_DEFAULT_OPUS_MODEL='deepseek-flash',
                       CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC='1', DISABLE_TELEMETRY='1')
            source = {}
        for key, value in source.get('env', {}).items():
            if (key.startswith('ANTHROPIC_') or key == 'CLAUDE_CODE_OAUTH_TOKEN') and isinstance(value, str):
                env[key] = value
        return ['claude', '-p', '--output-format', 'stream-json', '--verbose', '--setting-sources', '',
                '--tools', '', '--allowedTools', ','.join('mcp__nautilus_eval__' + name for name in names),
                '--disable-slash-commands', '--no-session-persistence', '--strict-mcp-config',
                '--mcp-config', json.dumps(servers), '--permission-mode', 'dontAsk',
                '--model', config['model'], '--effort', config['effort'], prompt], env, ''
    if product in ('opencode', 'opencode-deepseek'):
        for key in ('XDG_DATA_HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_STATE_HOME'):
            env[key] = str(root / key)
        provider = 'deepseek' if product == 'opencode-deepseek' else 'opencode'
        settings = {}
        if provider == 'deepseek':
            env['DEEPSEEK_API_KEY'] = official_deepseek_key(args.desktop_trial)
            settings = {'deepseek': {'options': {'baseURL': 'https://api.deepseek.com/v1'},
                         'models': {'deepseek-flash': {'name': 'DeepSeek Flash'}}}}
        env['OPENCODE_CONFIG_CONTENT'] = json.dumps({'enabled_providers': [provider], 'provider': settings, 'share': 'disabled',
            'autoupdate': False, 'permission': {'*': 'deny', 'nautilus_eval_*': 'allow'},
            'mcp': {'nautilus_eval': {'type': 'local', 'command': mcp, 'enabled': True}}})
        env['OPENCODE_DISABLE_CLAUDE_CODE'] = '1'
        return [str(args.opencode), 'run', '--pure', '--format', 'json', '-m', config['model'], prompt], env, ''
    if product == 'deepseek-harness':
        cli = shutil.which('dsh')
        if not cli:
            raise ValueError('missing_executable')
        env = {k: v for k, v in os.environ.items() if k in (
            'PATH', 'HOME', 'TMPDIR', 'LANG', 'LC_ALL', 'HTTP_PROXY', 'HTTPS_PROXY', 'NO_PROXY', 'ALL_PROXY',
            'http_proxy', 'https_proxy', 'no_proxy', 'all_proxy', 'DEEPSEEK_API_KEY')}
        env.update(DSH_HOME=str(root / 'dsh-profile'), DSH_PERMISSION_MODE='read-only')
        # dsh is distributed with Node 24. Keep that installation's runtime first.
        env['PATH'] = str(Path(cli).parent) + os.pathsep + env['PATH']
        if not env.get('DEEPSEEK_API_KEY') and args.desktop_trial:
            env['DEEPSEEK_API_KEY'] = official_deepseek_key(args.desktop_trial)
        if board_socket:
            env['NAUTILUS_EVAL_BOARD_SOCKET'] = str(board_socket)
            env['NAUTILUS_EVAL_CASE'] = case
        shipped = subprocess.check_output([cli, 'headless', '--dump-default-config'], cwd=root, env=env, text=True, timeout=15)
        ids = re.findall(r'^- id: (tool-[\w-]+|skill-filesystem|session-title-llm)$', shipped, re.M)
        patch = [{'id': name, 'disabled': True} for name in ids]
        patch.append({'insert': [{'id': 'pilot-fixture', 'name': (HERE / 'dsh_fixture.mjs').as_uri()}]})
        overlay = root / 'tools.json'
        overlay.write_text(json.dumps(patch))
        return [cli, 'headless', '--patch', str(overlay), '--json', '-'], env, prompt
    raise ValueError('unknown_product')


async def execute(cli, env, prompt, cwd, stream, deadline, start):
    process = await asyncio.create_subprocess_exec(*cli, env=env, cwd=cwd, start_new_session=True,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, limit=2**20)
    diagnostics = []
    async def drain(reader, events):
        async for raw in reader:
            line = raw.decode(errors='replace')
            if events:
                try:
                    parsed = json.loads(line)
                except ValueError:
                    parsed = None
                if isinstance(parsed, dict):
                    stream.accept(parsed, round(time.monotonic() - start, 3))
                    continue
            diagnostics.append(line[:1500])
            if len(diagnostics) > 20:
                diagnostics.pop(0)
    async def collect():
        process.stdin.write(prompt.encode())
        process.stdin.close()
        await asyncio.gather(drain(process.stdout, True), drain(process.stderr, False), process.wait())
    try:
        await asyncio.wait_for(collect(), max(0, deadline - time.monotonic()))
        return process.returncode, ''.join(diagnostics)
    finally:
        if process.returncode is None:
            try:
                os.killpg(process.pid, signal.SIGTERM)
                await asyncio.wait_for(process.wait(), 3)
            except TimeoutError:
                os.killpg(process.pid, signal.SIGKILL)
                await process.wait()
            except ProcessLookupError:
                await process.wait()


async def trial(product, args):
    config = PRODUCTS[product]
    stream = NativeEvents(product)
    result = {'product': product, 'case_id': 'N01', 'suite_version': SUITE['suite_version'],
              'task_sha256': sha(HERE / SUITE['task']), 'grader_sha256': sha(HERE / SUITE['grader']),
              'fixture_sha256': sha(HERE / 'n01-data.json'), 'requested': config, 'wall_limit_seconds': SUITE['wall_seconds'],
              'started_at': datetime.now(timezone.utc).isoformat(), 'track': 'app_pair' if product.startswith('nautilus-') else 'product'}
    failure, exit_code = None, None
    start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix='nautilus-n01-') as directory:
        root = Path(directory)
        workspace = root / 'work'
        workspace.mkdir()
        try:
            cli, env, prompt = command(product, config, args, root)
            exit_code, diagnostic = await execute(cli, env, prompt, workspace, stream, start + SUITE['wall_seconds'], start)
            if exit_code or not stream.completed:
                failure = reason(stream.error + '\n' + diagnostic)
        except TimeoutError:
            failure = 'timeout'
        except FileNotFoundError:
            failure = 'missing_executable'
        except ValueError as error:
            if str(error) not in ('missing_executable', 'missing_provider'):
                raise
            failure = str(error)
    tool_count = stream.additional.get('tools') if product.startswith('nautilus-') else len(stream.tool_ids) if stream.completed else None
    score = grade(stream.text, tool_count)
    result.update(wall_seconds=round(time.monotonic() - start, 3), first_reported_text_seconds=stream.first_text,
        resolved_model=stream.model, exit_code=exit_code, tools=tool_count, usage=stream.usage,
        reported_usd=stream.reported_usd, additional=stream.additional, checks=score['checks'],
        reward=0 if failure else score['reward'], failure=failure or ('model_output' if not score['reward'] else None))
    # Keep the final candidate for regrading, including format/semantic misses.
    # Output is local and private until reviewed for publication.
    if stream.completed and stream.text:
        result['answer'] = stream.text
        result['answer_sha256'] = hashlib.sha256(stream.text.encode()).hexdigest()
    return result


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--product', choices=PRODUCTS, action='append', required=True)
    parser.add_argument('--out', type=Path, required=True, help='New JSONL path (never overwrite a prior trial)')
    parser.add_argument('--desktop-trial', type=lambda s: Path(s).resolve())
    parser.add_argument('--opencode', default=shutil.which('opencode') or 'opencode')
    parser.add_argument('--mcp-python', type=lambda s: Path(s).absolute(), required=True)
    parser.add_argument('--node', type=lambda s: Path(s).resolve())
    return parser.parse_args()


async def main(args):
    with os.fdopen(os.open(args.out, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600), 'w', encoding='utf8') as output:
        for product in args.product:
            row = await trial(product, args)
            output.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + '\n')
            output.flush()
            print(product, row['reward'], row['failure'], row['wall_seconds'], flush=True)


if __name__ == '__main__':
    asyncio.run(main(arguments()))
