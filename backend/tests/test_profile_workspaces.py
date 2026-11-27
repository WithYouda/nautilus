"""Exercise the production host against isolated, on-disk dual stores."""
from contextlib import closing
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.auth import AuthService
from app.db import Database
from app.default_asgi import WorkspaceHost
from app.profile_workspaces import BUSY, ProfileWorkspaces, resolve_active_data_dir
from app.sync_host import HostBinding
from conftest import build_settings


def login(client, settings):
    return client.post('/api/auth/authorize', json={'access_token': settings.runtime_token_path.read_text()}).json()


def test_existing_workspace_is_registered_in_place_without_database_writes(tmp_path):
    settings = build_settings(tmp_path)
    with closing(Database(settings.database_path, settings.migrations_dir, migrate=False)) as db:
        identity = AuthService(db, 300).ensure_local_identity()
        with db.transaction() as conn:
            conn.execute("UPDATE local_identity SET display_name='原用户'")
    before = {p: p.read_bytes() for p in tmp_path.glob('*.sqlite3')}
    registry = ProfileWorkspaces(settings)
    assert resolve_active_data_dir(tmp_path) == tmp_path
    assert not registry.path.exists()
    first = registry.listing()['profiles'][0]
    assert first['name'] == '原用户' and first['created_at'] == identity['created_at']
    data = json.loads(registry.path.read_text())
    assert data['active_profile_id'] == 'default' and data['profiles'][0]['relative_dir'] == '.'
    assert {p: p.read_bytes() for p in before} == before
    assert not list(tmp_path.glob('*-wal'))


def test_round_trip_restores_bound_workspace_and_rejects_other_session(tmp_path):
    settings = build_settings(tmp_path)
    host = WorkspaceHost(settings)
    with TestClient(host) as client:
        assert client.get('/api/profiles').status_code == 401
        owner = login(client, settings)['identity']['id']
        old_cookie = client.cookies.get(settings.cookie_name)
        first = host.application.state
        binding = HostBinding(first.credentials)
        review = binding.review(first.materials, workspace_id='workspace-A', owner_mapping={owner: 'owner-A'})
        first.sync_capture = binding.confirm(first.materials, review, confirmed_digest=review.digest)
        actor = first.sync_capture.actor

        def save(label):
            state = host.application.state
            state.credentials.set('test-secret', label)
            prefs = client.get('/api/preferences').json()
            prefs['teacher_display_name'] = label
            assert client.put('/api/preferences', json=prefs).status_code == 200
            assert client.post('/api/ai/conversations', json={'title': label}).status_code == 201

        def verify(label):
            assert [c['title'] for c in client.get('/api/ai/conversations').json()] == [label]
            assert client.get('/api/preferences').json()['teacher_display_name'] == label
            assert host.application.state.credentials.get('test-secret') == label

        save('First')
        response = client.post('/api/profiles', json={'name': ' Second ', 'switch': True})
        assert response.status_code == 201 and 'httponly' in response.headers['set-cookie'].lower()
        other = response.json()['active_profile_id']
        root = tmp_path / 'profiles' / other
        assert resolve_active_data_dir(tmp_path) == root
        assert all((root / name).is_file() for name in ('nautilus.sqlite3', 'learning.sqlite3'))
        assert (root / 'runtime/credentials').is_dir() and (root / 'materials').is_dir()
        second = client.get('/api/me').json()
        assert second['display_name'] == 'Second' and second['id'] != owner
        assert client.get('/api/me', headers={'Cookie': f'{settings.cookie_name}={old_cookie}'}).status_code == 401
        assert first.materials.workspace_gate.closed
        assert host.application.state.sync_capture is None
        assert host.application.state.credentials.get('test-secret') is None
        assert client.get('/api/ai/conversations').json() == []
        save('Second')
        state = host.application.state
        binding_b = HostBinding(state.credentials)
        review_b = binding_b.review(state.materials, workspace_id='workspace-B', owner_mapping={second['id']: 'owner-B'})
        state.sync_capture = binding_b.confirm(state.materials, review_b, confirmed_digest=review_b.digest)
        actor_b = state.sync_capture.actor
        assert actor_b != actor and state.sync_capture.workspace != 'workspace-A'
        assert client.post('/api/profiles/default/switch').json()['switched']
        assert host.application.state.sync_capture.actor == actor
        assert client.get('/api/me').json()['id'] == owner
        verify('First')
        assert client.post('/api/profiles/default/switch').json() == dict(
            active_profile_id='default', switched=False, requires_native_restart=False)
        assert client.post(f'/api/profiles/{other}/switch').status_code == 200
        assert host.application.state.sync_capture.actor == actor_b
        verify('Second')
    with TestClient(WorkspaceHost(settings)) as restarted:
        assert restarted.get('/api/me', headers={'Cookie': f'{settings.cookie_name}={client.cookies.get(settings.cookie_name)}'}).json() == second


def test_busy_switch_and_busy_creation_preserve_selection(tmp_path):
    settings = build_settings(tmp_path)
    host = WorkspaceHost(settings)
    with TestClient(host) as client:
        login(client, settings)
        other = client.post('/api/profiles', json={'name': 'Second'}).json()['profile']['id']
        runs = host.application.state.ai_runs._runs
        runs['test'] = SimpleNamespace(run_id='test', finished=False, task=SimpleNamespace(done=lambda: False))
        try:
            for response in (client.post(f'/api/profiles/{other}/switch'),
                             client.post('/api/profiles', json={'name': 'Third', 'switch': True})):
                assert response.status_code == 409 and response.json()['detail'] == BUSY
            profiles = client.get('/api/profiles').json()
            assert profiles['active_profile_id'] == 'default' and len(profiles['profiles']) == 2
        finally:
            del runs['test']


def test_dossier_uses_closed_intervals_and_local_dates(tmp_path):
    settings = build_settings(tmp_path)
    host = WorkspaceHost(settings)
    with TestClient(host) as client:
        owner = login(client, settings)['identity']['id']
        state = host.application.state
        with state.database.transaction() as db:
            db.execute("""INSERT INTO learning_goal(id,identity_id,title,start_date,end_date,created_at,updated_at)
                          VALUES ('goal',?,'微积分','2026-07-01','2026-12-01','2026-07-01','2026-07-01')""", (owner,))
        times = ['2026-07-23T15:50:00Z', '2026-07-23T16:20:00Z', '2026-07-23T16:30:00Z']
        state.learning.principal(state.auth.ensure_local_identity())
        with state.study_clock.db.transaction() as db:
            for pid, status, start, end in [('p1', 'finished', times[0], times[1]),
                                            ('p2', 'finished', times[1], times[2]),
                                            ('p3', 'running', times[2], None)]:
                db.execute('INSERT INTO study_clock_period(id,owner_id,status,started_at,finished_at) VALUES (?,?,?,?,?)',
                           (pid, owner, status, start, end))
                db.execute('INSERT INTO study_clock_interval VALUES (?,?,?,?)', (pid, pid, start, end))
        other = client.post('/api/profiles', json={'name': '新用户'}).json()['profile']
        assert other['dossier']['top_topic'] == '尚未记录' and other['dossier']['total_minutes'] == 0
        dossier = client.get('/api/profiles').json()['profiles'][0]['dossier']
        assert (dossier['total_minutes'], dossier['active_days'], dossier['session_count'],
                dossier['daily_avg_minutes'], dossier['top_topic']) == (40, 2, 2, 20, '微积分')
        for name in ('  ', 'x' * 25, ' 新用户 '):
            assert client.post('/api/profiles', json={'name': name}).status_code in (409, 422)


def test_inactive_rename_is_deferred_and_sync_name_survives_restart(tmp_path):
    settings = build_settings(tmp_path)
    host = WorkspaceHost(settings)
    with TestClient(host) as client:
        login(client, settings)
        other = client.post('/api/profiles', json={'name': 'Before'}).json()['profile']['id']
        root = host.registry.settings(other).data_dir
        files = {p: (p.stat().st_mtime_ns, p.stat().st_size) for p in root.rglob('*') if p.is_file()}
        assert client.patch(f'/api/profiles/{other}', json={'name': 'After'}).json()['name'] == 'After'
        assert client.get('/api/profiles').json()['profiles'][1]['name'] == 'After'
        assert files == {p: (p.stat().st_mtime_ns, p.stat().st_size) for p in root.rglob('*') if p.is_file()}
        assert client.post(f'/api/profiles/{other}/switch').status_code == 200
        assert client.get('/api/me').json()['display_name'] == 'After'
        assert client.patch(f'/api/profiles/{other}', json={'name': 'Active'}).status_code == 200
        assert client.get('/api/me').json()['display_name'] == 'Active'
        with host.application.state.database.transaction() as db:
            db.execute("UPDATE local_identity SET display_name='同步后的名字'")
    with TestClient(WorkspaceHost(settings)) as reopened:
        reopened.cookies.update(client.cookies)
        assert reopened.get('/api/me').json()['display_name'] == '同步后的名字'
        assert reopened.get('/api/profiles').json()['profiles'][1]['name'] == '同步后的名字'


def test_target_start_failure_reopens_original_without_migrating(tmp_path):
    settings = build_settings(tmp_path)
    host = WorkspaceHost(settings)
    with TestClient(host) as client:
        identity = login(client, settings)['identity']
        other = client.post('/api/profiles', json={'name': 'Second'}).json()['profile']['id']
        db = host.registry.settings(other).learning_database_path
        db.rename(db.with_suffix('.held'))
        response = client.post(f'/api/profiles/{other}/switch')
        assert response.status_code == 503
        assert resolve_active_data_dir(tmp_path) == tmp_path and not db.exists()
        assert client.get('/api/me').json() == identity


@pytest.mark.parametrize('boot_fails', [False, True])
def test_android_bridge_consumes_only_approved_switch_and_resolves_imported_default(tmp_path, monkeypatch, boot_fails):
    from test_android_session import host as android
    from app.main import create_app

    directory = tmp_path / 'phone'
    original = directory / 'imported-workspaces' / ('a' * 32)
    root = directory / 'business-workspace'
    settings = build_settings(original)
    registry = ProfileWorkspaces(settings, root)
    app = create_app(settings, profile_registry=registry, profile_id='default', profile_host='android')
    with TestClient(app) as client:
        login(client, settings)
        other = client.post('/api/profiles', json={'name': '第二位'}).json()['profile']['id']
        state = dict(application=app)
        monkeypatch.setattr(android, '_state', state)
        with pytest.raises(RuntimeError, match='失效'):
            android.switch_profile(directory, 'web', other)
        result = client.post(f'/api/profiles/{other}/switch')
        assert result.json() == dict(active_profile_id=other, switched=True, requires_native_restart=True)
        assert not result.headers.get('set-cookie')
        assert client.get('/api/me').status_code == 409
        assert resolve_active_data_dir(root, default_dir=original) == original
        boots = []
        monkeypatch.setattr(android, 'stop', lambda: boots.append('stop'))

        def start(directory_arg, web_root, gateway_origin=None):
            selected = resolve_active_data_dir(root, default_dir=original)
            boots.append(selected)
            if boot_fails and selected != original:
                raise RuntimeError('startup failed')
            return json.dumps({'backend_port': 5050, 'cookie': 'fresh native authorization'})

        monkeypatch.setattr(android, 'start', start)
        with pytest.raises(RuntimeError, match='失效'):
            android.switch_profile(directory, 'web', 'default')
        launch = json.loads(android.switch_profile(directory, 'web', other))
        assert launch['cookie'] == 'fresh native authorization' and launch['backend_port'] == 5050
        assert boots[:2] == ['stop', root / 'profiles' / other]
        if boot_fails:
            assert boots[2:] == ['stop', original] and launch['notice'] == '切换失败，已返回原用户。'
        else:
            assert len(boots) == 2
