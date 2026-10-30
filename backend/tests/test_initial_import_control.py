from contextlib import closing
from pathlib import Path
import json
import sqlite3
import zipfile

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.initial_import_control import InitialImportControl, apply_pending_import, PENDING
from app.initial_import_snapshot import create_initial_import_snapshot
from app.initial_import_workspace import active_workspace, finish_initial_import_startup, selection
from conftest import build_settings
from test_ai_conversations import authorize
from test_initial_import_settings import settings as source_settings
from test_initial_import_snapshot import source_pair


def bundle(tmp_path):
    with source_pair(tmp_path) as (main, learning):
        root = tmp_path / 'snapshot'
        create_initial_import_snapshot(main.database_path, learning.database_path, root,
            credentials=source_settings(tmp_path / 'source-credentials'))
    archive = tmp_path / 'synthetic.nautilus'
    with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_DEFLATED) as output:
        for path in root.rglob('*'):
            if path.is_file(): output.write(path, path.relative_to(root).as_posix())
    return archive


def test_authorized_file_review_confirmation_and_offline_whole_workspace_startup(tmp_path):
    archive = bundle(tmp_path / 'source')
    base = tmp_path / 'phone'; root = base / 'business-workspace'
    original = build_settings(root)
    with TestClient(create_app(original)) as client:
        host = InitialImportControl(client.app, base)
        client.app.state.initial_import = host
        assert client.get('/api/initial-import').status_code == 401
        authorize(client)
        assert client.get('/api/initial-import').json() == {'available': True, 'can_import': True}
        with archive.open('rb') as file:
            response = client.post('/api/initial-import/preview', content=file.read(), headers={'Content-Type': 'application/octet-stream'})
        assert response.status_code == 200, response.text
        review = response.json()
        assert review['conversations'] == 1 and review['messages'] == 1 and review['originals'] == 1 and review['settings'] == 4
        assert client.app.state.database.fetchone('SELECT count(*) FROM conversation')[0] == 0
        assert client.post('/api/initial-import/confirm', json={'digest': 'stale'}).status_code == 409
        confirmed = client.post('/api/initial-import/confirm', json={'digest': review['digest']})
        assert confirmed.status_code == 200, confirmed.text
        token = confirmed.json()['restart_token']
        assert (base / PENDING).exists() and active_workspace(base) == root
    assert apply_pending_import(base) == token
    stage = active_workspace(base)
    assert selection(base)['phase'] == 'pending'
    assert not (base / 'incoming-imports' / token).exists()
    assert (root / 'nautilus.sqlite3').exists()
    imported = Settings(data_dir=stage, database_path=stage / 'nautilus.sqlite3',
        learning_database_path=stage / 'learning.sqlite3', migrations_dir=original.migrations_dir,
        runtime_token_path=stage / 'runtime' / 'access-token', host='127.0.0.1', port=0,
        session_ttl_seconds=300, session_cookie_max_age_seconds=300, cookie_secure=False)
    with TestClient(create_app(imported)) as client:
        authorize(client)
        assert client.app.state.auth.ensure_local_identity()['id'] == 'owner'
        assert client.app.state.database.fetchone('SELECT content FROM message')[0] == 'Synthetic WAL text'
        assert client.app.state.credentials.get('provider:synthetic') is None
        search = json.loads(client.app.state.credentials.get('search-settings:owner'))
        assert search['services'][0]['options']['search_script']
        assert all(service['secrets'] == {} for service in search['services'])
        finish_initial_import_startup(base)
    assert selection(base)['phase'] == 'active'


def test_changed_draft_refuses_confirmation_and_cancel_discards_only_staging(tmp_path):
    archive = bundle(tmp_path / 'source')
    base = tmp_path / 'phone'; root = base / 'business-workspace'
    draft = {'present': False}
    with TestClient(create_app(build_settings(root))) as client:
        client.app.state.initial_import = InitialImportControl(client.app, base, has_drafts=lambda owner: draft['present'])
        authorize(client)
        with archive.open('rb') as file:
            response = client.post('/api/initial-import/preview', content=file.read(), headers={'Content-Type': 'application/octet-stream'})
        assert response.status_code == 200, response.text
        draft['present'] = True
        assert client.post('/api/initial-import/confirm', json={'digest': response.json()['digest']}).status_code == 409
        assert not (base / PENDING).exists()
        assert client.delete('/api/initial-import').status_code == 204
        assert not list((base / 'imported-workspaces').iterdir())
        assert client.app.state.database.fetchone('SELECT count(*) FROM conversation')[0] == 0
        assert archive.exists()


def test_archive_paths_cannot_escape_the_private_import_directory(tmp_path):
    archive = tmp_path / 'bad.nautilus'
    with zipfile.ZipFile(archive, 'w') as output: output.writestr('../outside', 'must not write')
    base = tmp_path / 'phone'; root = base / 'business-workspace'
    with TestClient(create_app(build_settings(root))) as client:
        client.app.state.initial_import = InitialImportControl(client.app, base)
        authorize(client)
        with archive.open('rb') as file:
            assert client.post('/api/initial-import/preview', content=file.read(), headers={'Content-Type': 'application/octet-stream'}).status_code == 409
        assert not list((base / 'incoming-imports').iterdir())
        assert not (base / 'outside').exists()
        assert client.app.state.database.fetchone('SELECT count(*) FROM conversation')[0] == 0


async def test_cancel_waits_for_the_filesystem_worker_before_removing_its_stage(tmp_path, monkeypatch):
    import asyncio
    import threading
    import app.initial_import_control as module
    archive = bundle(tmp_path / 'source')
    base = tmp_path / 'phone'; root = base / 'business-workspace'
    entered, release = threading.Event(), threading.Event()
    errors = []
    original = module.prepare_initial_import
    def preparing(*args, **kwargs):
        try:
            entered.set(); release.wait(5)
            return original(*args, **kwargs)
        except Exception as error:
            errors.append(type(error).__name__); raise
    monkeypatch.setattr(module, 'prepare_initial_import', preparing)
    class Upload:
        async def stream(self): yield archive.read_bytes()
    with TestClient(create_app(build_settings(root))) as client:
        host = InitialImportControl(client.app, base)
        task = asyncio.create_task(host.preview(client.app.state.auth.ensure_local_identity(), Upload()))
        assert await asyncio.to_thread(entered.wait, 5)
        task.cancel(); release.set()
        import pytest
        with pytest.raises(asyncio.CancelledError): await task
        assert errors == []
        assert not list((base / 'incoming-imports').iterdir())
        assert not list((base / 'imported-workspaces').iterdir())
        assert client.app.state.database.fetchone('SELECT count(*) FROM conversation')[0] == 0
