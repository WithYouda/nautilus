"""Kill the App after independent selection but before the model receives its receipt."""
import argparse
import asyncio
from dataclasses import replace
import json
import os
from pathlib import Path
import signal
import sys
import tempfile
import threading
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from app.harness_journal import HarnessJournal
from app.main import create_app
from app.providers import build_provider
from n06_app import ROOT, api, configure, send
import n11_app


def response(delta, reason):
    choice = {'choices': [{'delta': delta, 'finish_reason': reason}]}
    return httpx.Response(200, text='data: ' + json.dumps(choice) + '\n\ndata: [DONE]\n\n')


def worker(root, node, start_version=15):
    ids, _ = n11_app.seed(root)
    code = (ROOT / 'examples/interactive-learning/generated-plot.json').read_text().strip()

    def model(request):
        body = json.loads(request.content)
        if not body.get('stream'):
            return httpx.Response(200, json={'choices':[{'message':{'content':'Study'}}]})
        names = [tool['function']['name'] for tool in body['tools']]
        assert 'artifact_create' in names and 'artifact_verify' not in names
        args = json.dumps({'code':code})
        return response({'tool_calls':[{'index':0, 'id':'independent', 'type':'function',
                                        'function':{'name':'artifact_create','arguments':args}}]}, 'tool_calls')

    commit = HarnessJournal.apply_transactional
    def stop(store, key, name, args, apply):
        outcome = commit(store, key, name, args, apply)
        if name == 'artifact_standalone':
            print(json.dumps({'run':store.run_id, 'digest':outcome['digest']}), flush=True)
            threading.Event().wait()
        return outcome

    transport = httpx.MockTransport(model)
    with TestClient(create_app(n11_app.settings(root, node), provider_transport=transport)) as client:
        runtime = client.app.state.ai_runs.harness
        client.app.state.ai_runs.harness = replace(runtime, adapter_version=start_version)
        configure(client, 'https://fixture.invalid/v1', 'scripted', 'openai_compatible', 60)
        with patch.object(HarnessJournal, 'apply_transactional', stop):
            send(client, ids['cid'], {'content':'保留棋盘，另建一份曲线。', 'client_message_id':'new-curve',
                                      'parent_message_id':ids['source']}, 45)


async def control(root, node, start_version=15, resume_version=12):
    process = await asyncio.create_subprocess_exec(sys.executable, str(Path(__file__).resolve()),
        '--node', str(node), '--worker', str(root), '--start-version', str(start_version), stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE, start_new_session=True)
    try:
        line = await asyncio.wait_for(process.stdout.readline(), 45)
        if not line:
            raise RuntimeError((await process.stderr.read()).decode()[-1200:])
        boundary = json.loads(line)
    finally:
        if process.returncode is None:
            os.killpg(process.pid, signal.SIGKILL)
        await process.wait()
    assert process.returncode == -signal.SIGKILL
    offered = []
    def finish(request):
        body = json.loads(request.content)
        assert body.get('stream')
        offered.append([s['function']['name'] for s in body.get('tools', [])])
        assert set(offered[-1]) == {'artifact_read', 'artifact_inspect'}
        results = [json.loads(msg['content']) for msg in body['messages'] if msg['role'] == 'tool']
        assert any(r.get('digest') == boundary['digest'] for r in results)
        return response({'content':'曲线已完成。'}, 'stop')

    transport = httpx.MockTransport(finish)
    with TestClient(create_app(n11_app.settings(root, node), provider_transport=transport)) as client:
        app = client.app
        api(client, 'POST','/api/auth/authorize', {'access_token':app.state.auth.runtime_access_token})
        client.get('/api/ai/runs/' + boundary['run'] + '/stream').raise_for_status()
        run = app.state.database.fetchone('SELECT * FROM ai_run WHERE id=?', (boundary['run'],))
        snapshot = json.loads(run['config_snapshot_json'])
        assert snapshot['executor']['adapter_version'] == start_version and run['error_kind'] == 'interrupted' and not offered
        # Recovery follows the frozen run contract, even when the host default changes.
        app.state.ai_runs.harness = replace(app.state.ai_runs.harness, adapter_version=resume_version)
        with patch.object(n11_app, 'build_provider', lambda config: build_provider(config, transport=transport)):
            journal, item, _ = await n11_app.recover(app, run, snapshot)
            assert len(offered) == 1 and item['digest'] == boundary['digest']
            _, repeated, _ = await n11_app.recover(app, run, snapshot)
            assert len(offered) == 1 and repeated['digest'] == item['digest']
        counts = {name:sum(r['tool_name'] == name for r in journal.effects())
                  for name in ('artifact_new_candidate','artifact_new_verdict','artifact_standalone')}
        assert all(n == 1 for n in counts.values())
    return {'contract':start_version, 'resume_host_contract':resume_version,
            'kill_signal':'SIGKILL', 'boundary':'independent_selection_before_tool_return',
            'reopen_model_requests':0, 'continuation_model_requests':1, 'reread_model_requests':0,
            'offered_on_continuation':offered[0], 'durable_effect_counts':counts,
            'selected_digest':boundary['digest'], 'paid_model_requests':0}


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--node', type=Path, required=True)
    cli.add_argument('--worker', type=Path)
    cli.add_argument('--start-version', type=int, default=15)
    cli.add_argument('--resume-version', type=int, default=12)
    args = cli.parse_args()
    if args.worker:
        worker(args.worker, args.node, args.start_version)
    else:
        with tempfile.TemporaryDirectory(prefix='artifact-offer-recovery-') as directory:
            print(json.dumps(asyncio.run(control(Path(directory), args.node, args.start_version, args.resume_version)), indent=2))
