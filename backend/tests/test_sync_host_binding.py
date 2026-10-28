"""User-confirmed enrollment and restart use the same durable host identity."""
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.sync_host import HostBinding,KEY
from app.sync_sidecar import KEY as IDENTITY_KEY
from app.sync_storage import SyncStorageError
from test_ai_conversations import make_client,streaming_handler,authorize,build_settings,configure_provider
from test_sync_capture import completed_source


def review(client):
    identity=client.app.state.auth.ensure_local_identity()
    host=HostBinding(client.app.state.credentials)
    return host,host.review(client.app.state.materials,workspace_id='explicit-workspace',owner_mapping={identity['id']:'explicit-owner'})


def bind_on_restart(materials,gate,identity):
    return HostBinding(materials.conversations.credentials).resume(materials)


def test_preview_and_confirmation_do_not_guess_authority_or_enroll_changed_history(tmp_path):
    with make_client(tmp_path,streaming_handler) as client:
        authorize(client);host,preview=review(client)
        assert host.load() is None
        with pytest.raises(SyncStorageError,match='confirmation_required'):
            host.confirm(client.app.state.materials,preview,confirmed_digest='0'*64)
        identity=client.app.state.auth.ensure_local_identity()
        configure_provider(client)
        completed_source(client,identity)
        with pytest.raises(SyncStorageError,match='preview_changed'):
            host.confirm(client.app.state.materials,preview,confirmed_digest=preview.digest)
        assert host.load() is None
        assert not client.app.state.database.fetchone("SELECT 1 FROM sqlite_master WHERE name='sync_identity'")


def test_approved_history_and_actor_owner_binding_survive_restart(tmp_path):
    with make_client(tmp_path,streaming_handler) as client:
        authorize(client);identity=client.app.state.auth.ensure_local_identity()
        configure_provider(client)
        _,_,run=completed_source(client,identity)
        preferences=client.get('/api/preferences').json();preferences['teacher_display_name']='Synthetic sync profile'
        assert client.put('/api/preferences',json=preferences).status_code==200
        host,preview=review(client)
        assert preview.settings['count']>0
        runtime=host.confirm(client.app.state.materials,preview,confirmed_digest=preview.digest)
        client.app.state.sync_capture=runtime
        saved=host.load();assert saved['phase']=='active'
        assert runtime.actor==saved['actor_id'] and runtime.owner_mapping=={identity['id']:'explicit-owner'}
        assert client.get('/api/sync/status').json()['enabled'] is False
    with TestClient(create_app(build_settings(tmp_path),sync_runtime_factory=bind_on_restart)) as reopened:
        runtime=reopened.app.state.sync_capture
        assert runtime.actor==saved['actor_id'] and runtime.workspace=='explicit-workspace'
        assert runtime.device==saved['device_id']
        assert runtime.databases['main'].fetchone('SELECT content FROM message WHERE id=?',(run['response_message_id'],))[0]=='ERASABLE ANSWER'
        authorize(reopened)
        assert reopened.get('/api/preferences').json()['teacher_display_name']=='Synthetic sync profile'


def test_interruption_after_approved_intent_resumes_without_a_new_actor(tmp_path,monkeypatch):
    from app import sync_host
    with make_client(tmp_path,streaming_handler) as client:
        authorize(client);host,preview=review(client)
        actual=sync_host.CaptureRuntime
        def interrupted(*args,**kwargs):raise RuntimeError('synthetic interruption')
        monkeypatch.setattr(sync_host,'CaptureRuntime',interrupted)
        with pytest.raises(RuntimeError,match='synthetic interruption'):
            host.confirm(client.app.state.materials,preview,confirmed_digest=preview.digest)
        saved=host.load();assert saved['phase']=='preparing'
        monkeypatch.setattr(sync_host,'CaptureRuntime',actual)
    with TestClient(create_app(build_settings(tmp_path),sync_runtime_factory=bind_on_restart)) as reopened:
        assert reopened.app.state.sync_capture.actor==saved['actor_id']
        assert HostBinding(reopened.app.state.credentials).load()['phase']=='active'


@pytest.mark.parametrize('key,reason',[(IDENTITY_KEY,'device_identity_missing'),(KEY,'binding_missing')])
def test_missing_device_key_cannot_silently_replace_bound_identity(tmp_path,key,reason):
    with make_client(tmp_path,streaming_handler) as client:
        authorize(client);host,preview=review(client)
        runtime=host.confirm(client.app.state.materials,preview,confirmed_digest=preview.digest)
        client.app.state.sync_capture=runtime
        client.app.state.credentials.delete(key)
    with pytest.raises(SyncStorageError,match=reason):
        with TestClient(create_app(build_settings(tmp_path),sync_runtime_factory=bind_on_restart)):pass
    from app.credentials import CredentialStore
    assert not CredentialStore(build_settings(tmp_path).credentials_dir).has(key)


def test_committed_enrollment_recovers_after_active_marker_write_failure(tmp_path,monkeypatch):
    client=make_client(tmp_path,streaming_handler);client.__enter__()
    try:
        authorize(client);host,preview=review(client)
        save=host._save
        def fail_active(value):
            if value['phase']=='active':raise OSError('synthetic marker write interruption')
            save(value)
        monkeypatch.setattr(host,'_save',fail_active)
        with pytest.raises(OSError,match='marker write'):
            host.confirm(client.app.state.materials,preview,confirmed_digest=preview.digest)
        # Read the protected file directly: ordinary business access is frozen.
        from app.credentials import CredentialStore
        saved=HostBinding(CredentialStore(build_settings(tmp_path).credentials_dir)).load()
        assert saved['phase']=='preparing'
        assert not client.app.state.materials.workspace_gate.ready
        with pytest.raises(SyncStorageError,match='recovery_required'):
            client.app.state.database.fetchone('SELECT COUNT(*) FROM local_identity')
    finally:
        try:client.__exit__(None,None,None)
        except SyncStorageError:pass  # Closed recovery guards also cover shutdown readers.
    with TestClient(create_app(build_settings(tmp_path),sync_runtime_factory=bind_on_restart)) as reopened:
        assert reopened.app.state.sync_capture.actor==saved['actor_id']
        assert HostBinding(reopened.app.state.credentials).load()['phase']=='active'
