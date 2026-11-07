"""Run N06 through two actual App configurations and grade the committed answer."""
import argparse
import asyncio
from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import tempfile
from threading import Timer
import time

import httpx
from fastapi.testclient import TestClient

from app.artifact_checker import DesktopArtifactChecker
from app.config import Settings
from app.credentials import CredentialStore
from app.db import Database
from app.learning_storage import open_learning_database
from app.main import create_app
from trial_provider import default_provider

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SUITE = json.loads((HERE / 'n06-app-suite.json').read_text())


def sha(data):
    return hashlib.sha256(data).hexdigest()


def seed_provider(request):
    body = json.loads(request.content)
    if not body.get('stream'):
        return httpx.Response(200, json={'choices': [{'message': {'content': 'Board'}}]})
    code = (ROOT / SUITE['fixture']).read_text().strip()
    text = '初始棋盘。\n```open-generative-ui\n' + code + '\n```'
    event = {'choices': [{'delta': {'content': text}, 'finish_reason': 'stop'}]}
    return httpx.Response(200, text='data: ' + json.dumps(event) + '\n\ndata: [DONE]\n\n')


def api(client, method, path, data=None):
    response = client.request(method, path, json=data)
    response.raise_for_status()
    return response.json()


def configure(client, url, model, protocol):
    api(client, 'POST', '/api/auth/authorize', {'access_token': client.app.state.auth.runtime_access_token})
    # The measured task is a single learner request; auxiliary suggestions are outside the case.
    client.app.state.ai_runs.suggestions = None
    api(client, 'PUT', '/api/ai/provider', {'display_name': 'Benchmark', 'model': model, 'base_url': url,
        'api_protocol': protocol, 'api_key': 'fixture-reference', 'request_timeout_seconds': SUITE['provider_timeout_seconds'],
        'enabled': True})


def send(client, cid, payload, wall_limit=None):
    start = time.monotonic()
    run = api(client, 'POST', f'/api/ai/conversations/{cid}/messages', payload)['run']
    timer = None
    if wall_limit is not None:
        timer = Timer(max(0, start + wall_limit - time.monotonic()), client.post,
                      args=(f"/api/ai/runs/{run['id']}/cancel",))
        timer.start()
    try:
        response = client.get(f"/api/ai/runs/{run['id']}/stream")
        response.raise_for_status()
    finally:
        if timer is not None:
            timer.cancel()
            timer.join()
    messages = api(client, 'GET', f'/api/ai/conversations/{cid}')['messages']
    answer = next(m for m in messages if m['id'] == run['response_message_id'])
    return run, answer, messages


def run(args):
    config = default_provider(args.desktop_trial)
    parent = (ROOT / SUITE['fixture']).read_text().strip()
    result = {'case_id': 'N06', 'product': args.product, 'suite_version': SUITE['suite_version'],
        'started_at': datetime.now(timezone.utc).isoformat(), 'limits': {k: v for k, v in SUITE.items() if 'seconds' in k},
        'fixture_sha256': sha(parent.encode()), 'task_sha256': sha(SUITE['task'].encode()),
        'suite_sha256': sha((HERE / 'n06-app-suite.json').read_bytes()),
        'grader_contract': SUITE['grader'], 'model': config.model, 'protocol': config.provider_kind, 'cost': None}
    with tempfile.TemporaryDirectory(prefix='nautilus-n06-app-') as path:
        root = Path(path)
        settings = replace(Settings.from_env(), data_dir=root, database_path=root / 'nautilus.sqlite3',
                           runtime_token_path=root / 'runtime/access-token', cookie_secure=False,
                           learning_database_path=root / 'learning.sqlite3', harness_node=None)
        Database(settings.database_path, settings.migrations_dir).close()
        open_learning_database(settings.learning_database_path, migrate=True).close()
        with TestClient(create_app(settings, provider_transport=httpx.MockTransport(seed_provider))) as client:
            configure(client, 'https://fixture.invalid/v1', 'seed-board', 'openai_compatible')
            cid = api(client, 'POST', '/api/ai/conversations', {'title': 'N06', 'context_scope': 'independent'})['conversation']['id']
            _, source, _ = send(client, cid, {'content': '做一个可落子、撤销、重开、讨论且带备注输入的八乘八棋盘。',
                                              'client_message_id': 'n06-seed'})
        assert source['interactive'][0]['code'] == parent

        class FixtureCredentials(CredentialStore):
            def get(self, name):
                saved = super().get(name)
                return config.api_key if name.startswith('provider:') and saved == 'fixture-reference' else saved

        current = args.product == 'nautilus-core'
        app = create_app(replace(settings, harness_node=args.node if current else None),
                         credential_store_factory=FixtureCredentials)
        with TestClient(app) as client:
            configure(client, config.base_url, config.model, config.provider_kind)
            start = time.monotonic()
            run_row, answer, messages = send(client, cid, {'content': SUITE['task'], 'client_message_id': 'n06-revision',
                'parent_message_id': source['id'], 'interactive_attempt': {'id': 'n06-submitted', 'version': 2,
                'answer_id': source['id'], 'digest': source['interactive'][0]['digest'], 'text': SUITE['task'],
                'state': SUITE['submitted_state']}}, SUITE['main_wall_limit_seconds'])
            result['main_wall_seconds'] = round(time.monotonic() - start, 3)
            timed_out = result['main_wall_seconds'] > SUITE['main_wall_limit_seconds']
            db_row = app.state.database.fetchone('SELECT status,error_kind,config_snapshot_json FROM ai_run WHERE id=?', (run_row['id'],))
            snapshot = json.loads(db_row['config_snapshot_json'])
            trace = answer.get('generation_trace') or {}
            executor = snapshot.get('executor', {}).get('kind', 'legacy')
            assert executor == ('deepseek_core' if current else 'legacy')
            original = next(m for m in messages if m['id'] == source['id'])
            retained = original['content'] == source['content'] and original['interactive'][0]['digest'] == source['interactive'][0]['digest']
            result.update(status=db_row['status'], error_kind=db_row['error_kind'], executor=executor,
                original_retained=retained, usage=trace.get('usage'), elapsed_ms=trace.get('elapsed_ms'),
                actions=[{'name': p.get('name'), 'status': p['status'], 'duration_ms': p.get('duration_ms')}
                         for p in trace.get('parts', []) if p['type'] == 'tool'])
            item = next((d for d in answer['interactive'] if (d.get('spec') or {}).get('version') == 2), None)
            if not item:
                result.update(reward=0, failure='timeout' if timed_out else db_row['error_kind'] or 'no_published_work')
                return result
            code = item['code']
            result['candidate_sha256'] = sha(code.encode())
            args.artifacts.mkdir(parents=True, exist_ok=True)
            (args.artifacts / (result['candidate_sha256'] + '.json')).write_text(code)
            checker = DesktopArtifactChecker.available(args.node, ROOT)
            if not checker:
                raise RuntimeError('missing_browser')
            start = time.monotonic()
            checked = asyncio.run(checker.check({'contract': SUITE['grader'], 'parent': parent, 'candidate': code,
                'published_initial': item.get('initial_state')}, sha(parent.encode()), sha(code.encode())))
            passed = not timed_out and db_row['status'] == 'succeeded' and retained and checked['passed']
            result.update(grader_seconds=round(time.monotonic() - start, 3),
                grader={k: v for k, v in checked.items() if k != 'detail'},
                reward=int(passed), failure=None if passed else 'timeout' if timed_out else db_row['error_kind'] or 'verification')
            return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--desktop-trial', type=Path, required=True)
    parser.add_argument('--product', choices=SUITE['runs'], required=True)
    parser.add_argument('--node', type=Path, required=True)
    parser.add_argument('--artifacts', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run(args), ensure_ascii=False))
