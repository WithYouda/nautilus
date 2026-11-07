"""Measure creation from a blank learning-room conversation, including independent browser acceptance."""
import argparse
import base64
import asyncio
from dataclasses import replace
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import time

from fastapi.testclient import TestClient

from app.artifact_checker import DesktopArtifactChecker
from app.config import Settings
from app.credentials import CredentialStore
from app.db import Database
from app.learning_storage import open_learning_database
from app.main import create_app
from n06_app import HERE, ROOT, api, configure, send, sha
from trial_provider import default_provider

SUITE = json.loads((HERE / 'n05-suite.json').read_text())


def run(args):
    suite_path = HERE / getattr(args, 'suite', 'n05-suite.json')
    suite = json.loads(suite_path.read_text())
    if args.product not in suite['runs']:
        raise ValueError('Product is outside the frozen suite')
    config = default_provider(args.desktop_trial)
    checker = DesktopArtifactChecker.available(args.node, ROOT)
    if not checker:
        raise RuntimeError('missing_browser')
    result = {'product':args.product, 'case_id':suite['case_id'], 'track':'app_pair' if len(suite['runs'])>1 else 'app_single', 'suite_version':suite['suite_version'],
        'suite_sha256':sha(suite_path.read_bytes()), 'task_sha256':sha(suite['task'].encode()),
        'grader_contract':suite['grader'],'started_at':datetime.now(timezone.utc).isoformat(),
        'model':config.model,'protocol':config.provider_kind,'wall_limit_seconds':suite['main_wall_limit_seconds'],'billed_usd':None}

    class FixtureCredentials(CredentialStore):
        def get(self, name):
            saved = super().get(name)
            return config.api_key if name.startswith('provider:') and saved == 'fixture-reference' else saved

    with tempfile.TemporaryDirectory(prefix='nautilus-new-work-') as path:
        root = Path(path)
        settings = replace(Settings.from_env(), data_dir=root, database_path=root/'nautilus.sqlite3',
            runtime_token_path=root/'runtime/access-token',cookie_secure=False,learning_database_path=root/'learning.sqlite3',
            harness_node=args.node if args.product=='nautilus-core' else None)
        Database(settings.database_path, settings.migrations_dir).close()
        open_learning_database(settings.learning_database_path, migrate=True).close()
        app = create_app(settings, credential_store_factory=FixtureCredentials)
        with TestClient(app) as client:
            configure(client, config.base_url, config.model, config.provider_kind, suite['provider_timeout_seconds'])
            cid = api(client,'POST','/api/ai/conversations',{'title':suite['case_id'],'context_scope':'independent'})['conversation']['id']
            start = time.monotonic()
            row, answer, messages = send(client,cid,{'content':suite['task'],'client_message_id':suite['case_id'].lower()+'-blank'},
                                        suite['main_wall_limit_seconds'])
            wall = time.monotonic() - start
            saved = app.state.database.fetchone('SELECT status,error_kind,config_snapshot_json FROM ai_run WHERE id=?',(row['id'],))
            snapshot = json.loads(saved['config_snapshot_json'])
            executor = snapshot.get('executor',{}).get('kind','legacy')
            assert executor == ('deepseek_core' if args.product == 'nautilus-core' else 'legacy')
            trace = answer.get('generation_trace') or {}
            result.update(main_wall_seconds=round(wall,3),executor=executor,status=saved['status'],error_kind=saved['error_kind'],
                usage=trace.get('usage'),elapsed_ms=trace.get('elapsed_ms'),user_messages=sum(m['role']=='user' for m in messages),
                publication=snapshot.get('artifact_creation'), actions=[{k:p.get(k) for k in ('name','status','duration_ms')} for p in trace.get('parts',[]) if p['type']=='tool'])
            item = next((d for d in answer['interactive'] if (d.get('spec') or {}).get('version') == 2), None)
            if not item:
                return result | {'reward':0,'failure':saved['error_kind'] or 'no_published_work'}
            code = item['code']
            h = sha(code.encode())
            args.artifacts.mkdir(parents=True,exist_ok=True)
            (args.artifacts/(h+'.json')).write_text(code)
            start = time.monotonic()
            grade = asyncio.run(checker.check({'contract':suite['grader'],'parent_digest':None,'candidate':code},None,h))
            preview = grade.pop('preview_png',None)
            if preview:
                (args.artifacts/(h+'.png')).write_bytes(base64.b64decode(preview,validate=True))
            passed = saved['status']=='succeeded' and wall<=suite['main_wall_limit_seconds'] and grade['passed']
            return result | {'reward':int(passed),'candidate_sha256':h,'grader':grade,'grader_seconds':round(time.monotonic()-start,3),
                             'failure':None if passed else 'timeout' if wall>suite['main_wall_limit_seconds'] else 'verification'}

if __name__ == '__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--suite',choices=['n05-suite.json','n09-suite.json'],default='n05-suite.json')
    cli.add_argument('--product',choices=SUITE['runs'],required=True)
    cli.add_argument('--desktop-trial',type=Path,required=True)
    cli.add_argument('--node',type=Path,required=True)
    cli.add_argument('--artifacts',type=Path,required=True)
    print(json.dumps(run(cli.parse_args()),ensure_ascii=False,allow_nan=False))
