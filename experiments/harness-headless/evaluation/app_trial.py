"""One real, isolated N01 application run. Executed under the pilot's deadline."""
import json
import sys
import tempfile
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from app.config import Settings
from app.credentials import CredentialStore
from app.db import Database
from app.learning_storage import open_learning_database
from app.main import create_app
from trial_provider import default_provider


def run(product, directory, node, prompt):
    config = default_provider(directory)
    with tempfile.TemporaryDirectory(prefix='nautilus-pilot-app-') as path:
        root = Path(path)
        settings = replace(Settings.from_env(), data_dir=root, database_path=root / 'nautilus.sqlite3',
                           runtime_token_path=root / 'runtime/access-token', cookie_secure=False,
                           learning_database_path=root / 'learning.sqlite3',
                           harness_node=node if product == 'nautilus-core' else None)
        Database(settings.database_path, settings.migrations_dir).close()
        open_learning_database(settings.learning_database_path, migrate=True).close()

        class FixtureCredentials(CredentialStore):
            def get(self, name):
                saved = super().get(name)
                return config.api_key if name.startswith('provider:') and saved == 'fixture-reference' else saved

        app = create_app(settings, credential_store_factory=FixtureCredentials)
        with TestClient(app) as client:
            def req(method, route, **kw):
                response = client.request(method, route, **kw)
                response.raise_for_status()
                return response
            req('POST', '/api/auth/authorize', json={'access_token': app.state.auth.runtime_access_token})
            req('PUT', '/api/ai/provider', json={'display_name': 'Benchmark', 'model': config.model,
                'base_url': config.base_url, 'api_protocol': config.provider_kind,
                'api_key': 'fixture-reference', 'request_timeout_seconds': 60, 'enabled': True})
            cid = req('POST', '/api/ai/conversations', json={'title': 'N01', 'context_scope': 'independent'}).json()['conversation']['id']
            run = req('POST', f'/api/ai/conversations/{cid}/messages',
                json={'content': prompt, 'client_message_id': str(uuid4()), 'search': {'mode': 'off'}}).json()['run']
            with client.stream('GET', f"/api/ai/runs/{run['id']}/stream") as sse:
                for line in sse.iter_lines():
                    if line.startswith('event: '):
                        event = line[7:]
                    elif line.startswith('data: ') and event == 'delta':
                        part = json.loads(line[6:])
                        if part.get('kind') == 'content' and part.get('text'):
                            print(json.dumps({'type': 'text', 'text': part['text']}), flush=True)
            row = app.state.database.fetchone('SELECT status,error_kind,config_snapshot_json FROM ai_run WHERE id=?', (run['id'],))
            snapshot = json.loads(row['config_snapshot_json'])
            answer = next(m for m in req('GET', f'/api/ai/conversations/{cid}').json()['messages'] if m['id'] == run['response_message_id'])
            trace = answer.get('generation_trace') or {}
            executor = snapshot.get('executor', {}).get('kind', 'legacy')
            assert executor == ('deepseek_core' if product == 'nautilus-core' else 'legacy')
            print(json.dumps({'type': 'result', 'ok': row['status'] == 'succeeded', 'error': row['error_kind'],
                'text': answer['content'], 'model': config.model, 'protocol': config.provider_kind,
                'tools': sum(part['type'] == 'tool' for part in trace.get('parts', [])) if trace else None,
                'usage': trace.get('usage'), 'app_elapsed_ms': trace.get('elapsed_ms'), 'executor': executor}), flush=True)


if __name__ == '__main__':
    run(sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]), sys.stdin.read().strip())
