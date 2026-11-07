"""Run a frozen artifact task through two App configurations and grade the saved answer."""
import argparse
import base64
import asyncio
from contextlib import nullcontext
from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import tempfile
from threading import Timer
import time
from unittest.mock import patch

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
SUITES = {'N06': 'n06-app-suite.json', 'N07': 'n07-suite.json', 'N08': 'n08-suite.json', 'N09-repair':'n09-repair-suite.json'}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def seed_provider(request, code, introduction):
    body = json.loads(request.content)
    if not body.get('stream'):
        return httpx.Response(200, json={'choices': [{'message': {'content': 'Board'}}]})
    text = introduction + '\n```open-generative-ui\n' + code + '\n```'
    event = {'choices': [{'delta': {'content': text}, 'finish_reason': 'stop'}]}
    return httpx.Response(200, text='data: ' + json.dumps(event) + '\n\ndata: [DONE]\n\n')


def api(client, method, path, data=None):
    response = client.request(method, path, json=data)
    response.raise_for_status()
    return response.json()


def configure(client, url, model, protocol, timeout):
    api(client, 'POST', '/api/auth/authorize', {'access_token': client.app.state.auth.runtime_access_token})
    # The measured task is a single learner request; auxiliary suggestions are outside the case.
    client.app.state.ai_runs.suggestions = None
    api(client, 'PUT', '/api/ai/provider', {'display_name': 'Benchmark', 'model': model, 'base_url': url,
        'api_protocol': protocol, 'api_key': 'fixture-reference', 'request_timeout_seconds': timeout,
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



class RepairEvidence:
    """Record only synthetic browser verdicts and whether a real model request received them."""
    def __init__(self, checker):
        self.checker = checker
        self.verdicts = []
        self.deliveries = []

    async def check(self, request, parent_digest, candidate_digest):
        result = await self.checker.check(request, parent_digest, candidate_digest)
        self.verdicts.append({'target': 'original' if request.get('inspect_original') else 'candidate',
            'digest': candidate_digest, 'operations': [item['op'] for item in request['checks']],
            **{k: result[k] for k in ('passed','steps','failed_step','detail','source_location') if k in result}})
        return result

    def observe_requests(self):
        send = httpx.AsyncClient.send
        async def measured(client, request, *args, **kwargs):
            if request.url.path.endswith('/chat/completions'):
                body = json.loads(request.content)
                receipts = []
                for message in body.get('messages', []):
                    if message.get('role') != 'tool':
                        continue
                    try:
                        value = json.loads(message['content'].removeprefix('Error: '))
                    except (ValueError, AttributeError):
                        continue
                    if isinstance(value, dict) and str(value.get('receipt','')).startswith('inspect:'):
                        detail = value.get('detail','')
                        receipts.append({'passed': value['passed'], 'failed_step': value.get('failed_step'),
                            'observed_push_type_error': 'TypeError' in detail and 'push' in detail,
                            'observed_span_mismatch':'横向起止比例' in detail,
                            **({'source_location':value['source_location']} if 'source_location' in value else {})})
                self.deliveries.append(receipts)
            return await send(client, request, *args, **kwargs)
        return patch.object(httpx.AsyncClient, 'send', measured)


def run(args):
    suite_path = HERE / (getattr(args,'suite_file',None) or SUITES[args.case])
    suite = json.loads(suite_path.read_text())
    grader_contract = getattr(args, 'grader_contract', None) or suite['grader']
    config = default_provider(args.desktop_trial)
    parent = (ROOT / suite['fixture']).read_text().strip()
    result = {'case_id': args.case, 'product': args.product, 'suite_version': suite['suite_version'],
        'started_at': datetime.now(timezone.utc).isoformat(), 'limits': {k: v for k, v in suite.items() if 'seconds' in k},
        'fixture_sha256': sha(parent.encode()), 'task_sha256': sha(suite['task'].encode()),
        'suite_sha256': sha(suite_path.read_bytes()),
        'grader_contract': grader_contract, 'model': config.model, 'protocol': config.provider_kind, 'cost': None}
    with tempfile.TemporaryDirectory(prefix='nautilus-artifact-app-') as path:
        root = Path(path)
        settings = replace(Settings.from_env(), data_dir=root, database_path=root / 'nautilus.sqlite3',
                           runtime_token_path=root / 'runtime/access-token', cookie_secure=False,
                           learning_database_path=root / 'learning.sqlite3', harness_node=None)
        Database(settings.database_path, settings.migrations_dir).close()
        open_learning_database(settings.learning_database_path, migrate=True).close()
        intro = '初始棋盘。' if args.case == 'N06' else '初始作品。'
        with TestClient(create_app(settings, provider_transport=httpx.MockTransport(lambda req: seed_provider(req, parent, intro)))) as client:
            configure(client, 'https://fixture.invalid/v1', 'seed-board' if args.case == 'N06' else 'seed-work', 'openai_compatible', suite['provider_timeout_seconds'])
            cid = api(client, 'POST', '/api/ai/conversations', {'title': args.case, 'context_scope': 'independent'})['conversation']['id']
            _, source, _ = send(client, cid, {'content': suite.get('seed_task', '做一个可落子、撤销、重开、讨论且带备注输入的八乘八棋盘。'),
                                              'client_message_id': 'artifact-seed'})
        assert source['interactive'][0]['code'] == parent

        class FixtureCredentials(CredentialStore):
            def get(self, name):
                saved = super().get(name)
                return config.api_key if name.startswith('provider:') and saved == 'fixture-reference' else saved

        current = args.product == 'nautilus-core'
        app = create_app(replace(settings, harness_node=args.node if current else None),
                         credential_store_factory=FixtureCredentials)
        with TestClient(app) as client:
            configure(client, config.base_url, config.model, config.provider_kind, suite['provider_timeout_seconds'])
            if current and getattr(args, 'adapter_version', None) is not None:
                app.state.ai_runs.harness = replace(app.state.ai_runs.harness, adapter_version=args.adapter_version)
            evidence = None
            if current and args.case in ('N08','N09-repair'):
                runtime = app.state.ai_runs.harness
                evidence = RepairEvidence(runtime.checker)
                app.state.ai_runs.harness = replace(runtime, checker=evidence)
            start = time.monotonic()
            payload = {'content': suite['task'], 'client_message_id': 'artifact-revision', 'parent_message_id': source['id']}
            if suite['submitted_state'] is not None:
                payload['interactive_attempt'] = {'id': 'artifact-submitted', 'version': 2, 'answer_id': source['id'],
                    'digest': source['interactive'][0]['digest'], 'text': suite['task'], 'state': suite['submitted_state']}
            with evidence.observe_requests() if evidence else nullcontext():
                run_row, answer, messages = send(client, cid, payload, suite['main_wall_limit_seconds'])
            if evidence:
                result.update(browser_verdicts=evidence.verdicts, model_requests_with_diagnosis=evidence.deliveries)
            result['main_wall_seconds'] = round(time.monotonic() - start, 3)
            timed_out = result['main_wall_seconds'] > suite['main_wall_limit_seconds']
            db_row = app.state.database.fetchone('SELECT status,error_kind,config_snapshot_json FROM ai_run WHERE id=?', (run_row['id'],))
            snapshot = json.loads(db_row['config_snapshot_json'])
            trace = answer.get('generation_trace') or {}
            executor = snapshot.get('executor', {}).get('kind', 'legacy')
            assert executor == ('deepseek_core' if current else 'legacy')
            original = next(m for m in messages if m['id'] == source['id'])
            retained = original['content'] == source['content'] and original['interactive'][0]['digest'] == source['interactive'][0]['digest']
            result.update(status=db_row['status'], error_kind=db_row['error_kind'], executor=executor,
                adapter_version=snapshot.get('executor', {}).get('adapter_version'),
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
            checker = getattr(args,'terminal_checker',None) or DesktopArtifactChecker.available(args.node, ROOT)
            if not checker:
                raise RuntimeError('missing_browser')
            start = time.monotonic()
            request = {'contract': grader_contract, 'parent': parent, 'candidate': code, 'published_initial': item.get('initial_state')}
            if getattr(args, 'expected_publication', None):
                kind = args.expected_publication
                meta = snapshot.get('artifact_' + kind) or {}
                parent_digest = sha(parent.encode())
                root_matches = (meta.get('parent_digest') == parent_digest if kind == 'revision' else
                                'local_state_parent' not in item and item.get('initial_state') is None and
                                not snapshot.get('artifact_revision'))
                result['publication_matches'] = meta.get('candidate_digest') == item['digest'] and root_matches
                result['publication_kind'] = ('revision' if snapshot.get('artifact_revision') else
                                              'creation' if snapshot.get('artifact_creation') else None)
                request['parent_digest'] = parent_digest
            if args.case == 'N07':
                request.update(parent_answer_id=source['id'], local_parent=item.get('local_state_parent'))
            if args.case == 'N08':
                request.update(reference=suite['reference_positions'], tolerance=suite['reference_tolerance'])
            checked = asyncio.run(checker.check(request, sha(parent.encode()), sha(code.encode())))
            preview = checked.pop('preview_png',None)
            if preview:
                (args.artifacts / (result['candidate_sha256']+'.png')).write_bytes(base64.b64decode(preview,validate=True))
            passed = not timed_out and db_row['status'] == 'succeeded' and retained and checked['passed'] and result.get('publication_matches', True)
            result.update(grader_seconds=round(time.monotonic() - start, 3),
                grader={k: v for k, v in checked.items() if k != 'detail' or args.case == 'N09-repair'},
                reward=int(passed), failure=None if passed else 'timeout' if timed_out else db_row['error_kind'] or 'verification')
            return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--desktop-trial', type=Path, required=True)
    parser.add_argument('--product', choices=('nautilus-legacy','nautilus-core'), required=True)
    parser.add_argument('--case', choices=SUITES, default='N06')
    parser.add_argument('--node', type=Path, required=True)
    parser.add_argument('--artifacts', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run(args), ensure_ascii=False))
