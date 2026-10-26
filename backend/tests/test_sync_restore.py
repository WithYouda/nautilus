"""Synthetic dual-store snapshots, offline roll-forward and fence-safe startup."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
import hashlib
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import threading

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.purge_storage import backups, directory
from app.sync_capture import CaptureRuntime
from app.sync_canonical import encode, parse
from app.sync_keys import load_payload_cipher
from app.sync_restore import (assert_restore_ready, binding, create_snapshot, finish_restore,
                              preview_restore, recover_restore, recovery_startup, restore,
                              refresh_managed_snapshot_manifests)
from app.sync_storage import SyncStorageError
from test_ai_conversations import build_settings, streaming_handler
from test_sync_capture import completed_source
from test_sync_receive import peer


def fingerprints(current):
    return {part: hashlib.sha256(Path(current[part + '_path']).read_bytes()).hexdigest() for part in ('main', 'learning')}


def identities(current):
    result = {}
    for part in ('main', 'learning'):
        with sqlite3.connect(current[part + '_path']) as c:
            result[part] = c.execute('SELECT actor_id,device_id,next_seq FROM sync_identity').fetchone()
    return result


@contextmanager
def restored_app(path, current, actor, *, before_finish=None):
    def factory(materials, gate, identity):
        runtime = CaptureRuntime(materials, gate=gate, workspace_id=current['workspace_id'], actor_id=actor,
            device_id=current['device_id'], owner_mapping=current['owner_mapping'],
            cipher=load_payload_cipher(materials.conversations.credentials),
            receive_authorizer=lambda *_: {'workspace-owner'})
        if before_finish is not None:
            before_finish(runtime)
        return runtime
    app = create_app(build_settings(path), provider_transport=httpx.MockTransport(streaming_handler),
        sync_runtime_factory=factory, sync_restore_binding=current)
    with TestClient(app) as client:
        yield client, client.app.state.sync_capture


def stopped_snapshot(tmp_path):
    root = tmp_path / 'workspace'
    with peer(root, 'A') as (client, runtime, identity, _):
        before = client.app.state.conversations.create_conversation(identity['id'], title='Before snapshot')['conversation']['id']
        current = binding(runtime)
        snapshot = create_snapshot(runtime, tmp_path / 'snapshot')
        after = client.app.state.conversations.create_conversation(identity['id'], title='After snapshot')['conversation']['id']
    return root, current, snapshot, before, after


def test_pair_snapshot_restore_changes_both_actors_and_keeps_public_identity_old_journal_and_credentials(tmp_path):
    root, current, snapshot, before, after = stopped_snapshot(tmp_path)
    ledger = directory(Path(current['main_path'])) / 'sync-v3-control' / 'ledger.json'
    control = ledger.read_bytes()
    with sqlite3.connect(current['main_path']) as c:
        original = c.execute("SELECT actor_id,seq,change_digest FROM sync_journal WHERE actor_id='A' ORDER BY seq").fetchall()
    preview = preview_restore(snapshot['manifest_path'], current)
    result = restore(snapshot['manifest_path'], current, expected_digest=preview['digest'])
    assert result['actor_id'] != 'A' and result['recovery_required']
    for row in identities(current).values():
        assert row == (result['actor_id'], current['device_id'], 1)
    for part in ('main', 'learning'):
        with pytest.raises(SyncStorageError, match='recovery_required'):
            assert_restore_ready(current[part + '_path'])
    with restored_app(root, current, result['actor_id']) as (client, runtime):
        assert runtime.gate.ready
        assert client.app.state.database.fetchone('SELECT 1 FROM conversation WHERE id=?', (before,))
        assert client.app.state.database.fetchone('SELECT 1 FROM conversation WHERE id=?', (after,)) is None
        kept = client.app.state.database.fetchall("SELECT actor_id,seq,change_digest FROM sync_journal WHERE actor_id='A' ORDER BY seq")
        assert [tuple(row) for row in kept] == original[:len(kept)]
        assert kept
        identity = client.app.state.auth.ensure_local_identity()
        client.app.state.conversations.create_conversation(identity['id'], title='New actor write')
        fresh = runtime.export_range('main', 1, 1, actor=result['actor_id'])
        assert len(fresh) == 1 and fresh[0]['actor_id'] == result['actor_id'] and fresh[0]['seq'] == 1
        assert runtime.purges.ledger.device_id == current['transport_device_id']
    assert ledger.read_bytes() == control
    for part in ('main', 'learning'):
        assert_restore_ready(current[part + '_path'])
        assert not list((directory(Path(current[part + '_path'])) / 'sync-v3-restore' / 'staging').glob('*/*.sqlite3'))
    assert set(Path(snapshot['manifest_path']).parent.iterdir()) == {
        Path(snapshot['manifest_path']), Path(snapshot['manifest_path']).parent / 'main.sqlite3',
        Path(snapshot['manifest_path']).parent / 'learning.sqlite3'}
    assert all(stat.S_IMODE(path.stat().st_mode) == 0o600 for path in Path(snapshot['manifest_path']).parent.iterdir())
    assert set(snapshot['manifest']) == {'format','snapshot_id','created_at','workspace_id','device_id','transport_device_id','owner_mapping','actor_id','databases'}


def test_online_restore_is_rejected_by_the_existing_lifetime_writer_lock(tmp_path):
    with peer(tmp_path / 'workspace', 'A') as (_, runtime, _, _):
        current = binding(runtime)
        snapshot = create_snapshot(runtime, tmp_path / 'snapshot')
        preview = preview_restore(snapshot['manifest_path'], current)
        before = fingerprints(current)
        with pytest.raises(SyncStorageError, match='already_open'):
            restore(snapshot['manifest_path'], current, expected_digest=preview['digest'])
        assert fingerprints(current) == before


def test_snapshot_holds_one_barrier_across_both_sqlite_backups(tmp_path, monkeypatch):
    import app.sync_restore as module
    with peer(tmp_path / 'workspace', 'A') as (client, runtime, identity, _), ThreadPoolExecutor(max_workers=1) as pool:
        attempted, completed = threading.Event(), threading.Event()
        actual = module._closed_backup
        tasks = []
        def concurrent_write():
            attempted.set()
            with runtime.source_units.operation():
                chat = client.app.state.conversations.create_conversation(identity['id'], title='Concurrent pair')['conversation']['id']
                material = client.app.state.materials.create(identity, 'conversation', chat, title='Concurrent material', content='Synthetic')
            completed.set()
            return chat, material['id']
        def copy(source, target):
            actual(source, target)
            if target.name == 'main.sqlite3':
                tasks.append(pool.submit(concurrent_write))
                assert attempted.wait(2)
                assert not completed.wait(0.05)
        monkeypatch.setattr(module, '_closed_backup', copy)
        snapshot = create_snapshot(runtime, tmp_path / 'snapshot')
        chat, material = tasks[0].result(timeout=5)
        with sqlite3.connect(Path(snapshot['manifest_path']).parent / 'main.sqlite3') as c:
            assert c.execute('SELECT 1 FROM conversation WHERE id=?', (chat,)).fetchone() is None
        with sqlite3.connect(Path(snapshot['manifest_path']).parent / 'learning.sqlite3') as c:
            assert c.execute('SELECT 1 FROM learning_task_material WHERE id=?', (material,)).fetchone() is None
        assert completed.is_set()


def test_preview_recheck_rejects_changed_manifest_current_data_and_backup_bytes(tmp_path):
    _, current, snapshot, _, _ = stopped_snapshot(tmp_path)
    path = Path(snapshot['manifest_path'])
    initial = path.read_bytes()
    preview = preview_restore(path, current)
    value = deepcopy(snapshot['manifest']); value['created_at'] = 'changed-after-preview'
    path.write_bytes(encode(value))
    before = fingerprints(current)
    with pytest.raises(SyncStorageError, match='preview_changed'):
        restore(path, current, expected_digest=preview['digest'])
    assert fingerprints(current) == before
    path.write_bytes(initial)
    with sqlite3.connect(current['main_path']) as c:
        c.execute("UPDATE conversation SET title='Changed current state'")
    before = fingerprints(current)
    with pytest.raises(SyncStorageError, match='preview_changed'):
        restore(path, current, expected_digest=preview['digest'])
    assert fingerprints(current) == before
    with sqlite3.connect(path.parent / 'main.sqlite3') as c:
        c.execute("UPDATE conversation SET title='Changed backup state'")
    with pytest.raises(SyncStorageError, match='backup_changed'):
        preview_restore(path, current)
    assert fingerprints(current) == before


def test_foreign_device_owner_mapping_and_single_learning_backup_never_replace_target(tmp_path):
    _, current, snapshot, _, _ = stopped_snapshot(tmp_path)
    path = Path(snapshot['manifest_path']); original = path.read_bytes()
    before = fingerprints(current)
    for field, value in (('workspace_id', 'foreign'), ('device_id', 'foreign'), ('transport_device_id', 'foreign'),
                         ('owner_mapping', {'foreign': 'workspace-owner'})):
        manifest = deepcopy(snapshot['manifest']); manifest[field] = value
        path.write_bytes(encode(manifest))
        with pytest.raises(SyncStorageError, match='foreign_backup'):
            preview_restore(path, current)
    path.write_bytes(original)
    with pytest.raises(SyncStorageError, match='pair_manifest_required'):
        preview_restore(path.parent / 'learning.sqlite3', current)
    assert fingerprints(current) == before


def test_unsafe_snapshot_permissions_symlink_and_manifest_paths_are_rejected(tmp_path):
    _, current, snapshot, _, _ = stopped_snapshot(tmp_path)
    path = Path(snapshot['manifest_path'])
    database = path.parent / 'main.sqlite3'
    before = fingerprints(current)
    database.chmod(0o644)
    with pytest.raises(SyncStorageError, match='unsafe_path'):
        preview_restore(path, current)
    database.chmod(0o600)
    saved = database.with_suffix('.private')
    database.rename(saved)
    database.symlink_to(saved.name)
    with pytest.raises(SyncStorageError, match='unsafe_path'):
        preview_restore(path, current)
    database.unlink(); saved.rename(database)
    value = deepcopy(snapshot['manifest'])
    value['databases']['main']['file'] = '../../outside.sqlite3'
    path.write_bytes(encode(value))
    with pytest.raises(SyncStorageError, match='pair_manifest_required'):
        preview_restore(path, current)
    assert fingerprints(current) == before


def test_stage_preparation_failure_preserves_pair_and_reclaims_registered_orphan(tmp_path, monkeypatch):
    import app.sync_restore as module
    root, current, snapshot, _, _ = stopped_snapshot(tmp_path)
    preview = preview_restore(snapshot['manifest_path'], current)
    before = fingerprints(current)
    actual = module._stage
    def fail_second(source, target, part, *args):
        if part == 'learning':
            raise OSError('synthetic disk failure')
        return actual(source, target, part, *args)
    with monkeypatch.context() as patch:
        patch.setattr(module, '_stage', fail_second)
        with pytest.raises(OSError, match='synthetic disk failure'):
            restore(snapshot['manifest_path'], current, expected_digest=preview['digest'])
    assert fingerprints(current) == before
    orphan = [path for path in backups(Path(current['main_path'])) if '/sync-v3-restore/staging/' in str(path)]
    assert len(orphan) == 1 and orphan[0].exists()
    for part in ('main', 'learning'):
        assert_restore_ready(current[part + '_path'])
    result = restore(snapshot['manifest_path'], current, expected_digest=preview['digest'])
    assert not orphan[0].exists()
    for part in ('main', 'learning'):
        assert not any('/sync-v3-restore/staging/' in str(path) for path in backups(Path(current[part + '_path'])))
    with restored_app(root, current, result['actor_id']) as (_, runtime):
        assert runtime.gate.ready


def test_finish_failure_keeps_intent_and_read_gate_closed_until_recovery_succeeds(tmp_path):
    root, current, snapshot, _, _ = stopped_snapshot(tmp_path)
    preview = preview_restore(snapshot['manifest_path'], current)
    result = restore(snapshot['manifest_path'], current, expected_digest=preview['digest'])
    attempted = []
    def before_finish(runtime):
        def fail_recovery():
            attempted.append(True)
            runtime.gate.ready = True
            raise OSError('synthetic recovery failure')
        runtime.purges.recover = fail_recovery
    with pytest.raises(OSError, match='synthetic recovery failure'):
        with restored_app(root, current, result['actor_id'], before_finish=before_finish):
            raise AssertionError('failed restore must not serve requests')
    assert attempted == [True]
    for part in ('main', 'learning'):
        with pytest.raises(SyncStorageError, match='recovery_required'):
            assert_restore_ready(current[part + '_path'])
    recovered = recover_restore(current)
    with restored_app(root, current, recovered['actor_id']) as (_, runtime):
        assert runtime.gate.ready


def test_durable_staging_is_managed_and_startup_exception_is_pair_and_thread_scoped(tmp_path):
    _, current, snapshot, _, _ = stopped_snapshot(tmp_path)
    preview = preview_restore(snapshot['manifest_path'], current)
    def stop(boundary):
        if boundary == 'intent_durable':
            raise RuntimeError('synthetic interruption')
    with pytest.raises(RuntimeError, match='synthetic interruption'):
        restore(snapshot['manifest_path'], current, expected_digest=preview['digest'], fault=stop)
    for part in ('main', 'learning'):
        path = Path(current[part + '_path'])
        pending = [copy for copy in backups(path) if '/sync-v3-restore/staging/' in str(copy)]
        assert len(pending) == 1 and pending[0].exists()
        with pytest.raises(SyncStorageError, match='recovery_required'):
            assert_restore_ready(path)
    result = recover_restore(current)
    with recovery_startup(current) as actor:
        assert actor == result['actor_id']
        assert_restore_ready(current['main_path'])
        assert_restore_ready(current['learning_path'])
        with ThreadPoolExecutor(max_workers=1) as pool:
            with pytest.raises(SyncStorageError, match='recovery_required'):
                pool.submit(assert_restore_ready, current['main_path']).result(timeout=3)
    with pytest.raises(SyncStorageError, match='recovery_required'):
        assert_restore_ready(current['main_path'])
    intent = parse((directory(Path(current['main_path'])) / 'sync-v3-restore' / 'intent.json').read_bytes())
    assert set(intent) == {'version','restore_id','binding','actor_id','snapshot_id','stages','phase'}
    assert intent['phase'] == 'installed'


def test_process_exit_after_first_replace_rolls_forward_second_database_before_factory_start(tmp_path):
    root, current, snapshot, _, _ = stopped_snapshot(tmp_path)
    preview = preview_restore(snapshot['manifest_path'], current)
    parameters = tmp_path / 'restore-input.json'
    parameters.write_bytes(encode(dict(binding=current, manifest=snapshot['manifest_path'], digest=preview['digest'])))
    script = '''
import os, sys
from pathlib import Path
from app.sync_canonical import parse
from app.sync_restore import restore
value=parse(Path(sys.argv[1]).read_bytes())
def crash(boundary):
    if boundary=='replaced_main':os._exit(73)
restore(value['manifest'],value['binding'],expected_digest=value['digest'],fault=crash)
raise AssertionError('expected actual process exit')
'''
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]))
    result = subprocess.run([sys.executable, '-c', script, str(parameters)], env=env, capture_output=True, text=True, timeout=25)
    assert result.returncode == 73, result.stderr
    mixed = identities(current)
    assert mixed['main'][0] != mixed['learning'][0]
    for part in ('main','learning'):
        with pytest.raises(SyncStorageError, match='recovery_required'):
            assert_restore_ready(current[part + '_path'])
    recovered = recover_restore(current)
    assert len({row[0] for row in identities(current).values()}) == 1
    with restored_app(root, current, recovered['actor_id']) as (_, runtime):
        assert runtime.gate.ready
    for part in ('main','learning'):
        assert_restore_ready(current[part + '_path'])


def test_normal_app_and_offline_access_are_blocked_before_opening_restored_files(tmp_path,monkeypatch):
    from app.sync_access import database_access
    root,current,snapshot,_,_=stopped_snapshot(tmp_path)
    preview=preview_restore(snapshot['manifest_path'],current)
    restore(snapshot['manifest_path'],current,expected_digest=preview['digest'])
    for part in ('main','learning'):
        with pytest.raises(SyncStorageError,match='sync_restore_recovery_required'):
            with database_access(Path(current[part+'_path'])):
                pytest.fail('restore intent must guard raw maintenance readers')
    monkeypatch.setattr('app.main.Database',lambda *_args,**_kwargs:pytest.fail('must refuse before opening either database'))
    app=create_app(build_settings(root))
    with pytest.raises(SyncStorageError,match='sync_restore_recovery_required'):
        with TestClient(app):pass


def test_restored_old_material_and_answer_are_scrubbed_before_services_become_ready(tmp_path):
    root = tmp_path / 'workspace'
    with peer(root,'A') as (client,runtime,identity,_):
        _, material, run = completed_source(client,identity)
        current = binding(runtime)
        snapshot = create_snapshot(runtime,tmp_path/'snapshot')
        old_manifest=Path(snapshot['manifest_path']).read_bytes()
        old = {name:(Path(snapshot['manifest_path']).parent/name).read_bytes() for name in ('main.sqlite3','learning.sqlite3')}
        preview = runtime.purges.preview_material(identity,material['material_id'])
        runtime.purges.purge_material(identity,material['material_id'],confirmed_digest=preview['digest'])
        ledger = directory(Path(current['main_path']))/'sync-v3-control'/'ledger.json'
        control = ledger.read_bytes()
    # Simulate an old external copy returning after its managed copy was scrubbed.
    # The restored bytes still exactly match the originally produced pair proof.
    for name, raw in old.items():
        (Path(snapshot['manifest_path']).parent/name).write_bytes(raw)
    Path(snapshot['manifest_path']).write_bytes(old_manifest)
    preview = preview_restore(snapshot['manifest_path'],current)
    result = restore(snapshot['manifest_path'],current,expected_digest=preview['digest'])
    assert ledger.read_bytes()==control
    with restored_app(root,current,result['actor_id']) as (client,runtime):
        assert runtime.gate.ready
        assert client.app.state.database.fetchone('SELECT content FROM message WHERE id=?',(run['response_message_id'],))[0]==''
        original = client.app.state.materials.db.fetchone('SELECT content,purged_at FROM learning_material_original WHERE version_id=?',(material['id'],))
        assert original['content'] is None and original['purged_at']
        for store in runtime.stores.values():
            assert store.db.fetchone('SELECT count(*) FROM sync_redaction')[0] > 0
            for row in store.db.fetchall('SELECT content_cipher FROM sync_payload'):
                assert b'ERASABLE' not in store.cipher.open(row[0])
        assert ledger.read_bytes()==control
        assert all(row['status']=='erased' for row in runtime.purges.ledger.receipts())


def test_scrubbed_registered_pair_refresh_preserves_metadata_and_remains_restorable(tmp_path):
    from app.material_purge import _scrub_snapshot

    with peer(tmp_path/'workspace','A') as (client,runtime,identity,_):
        _,material,run=completed_source(client,identity)
        current=binding(runtime)
        snapshot=create_snapshot(runtime,tmp_path/'snapshot')
        manifest=Path(snapshot['manifest_path']);original=snapshot['manifest']
        files=[manifest.parent/(part+'.sqlite3') for part in ('main','learning')]
        erased_at='2026-10-26T08:00:00Z'
        for path in files:
            _scrub_snapshot(path,identity['id'],[material['material_id']],erased_at,
                source_run_ids=[run['id']],source_message_ids=[run['request_message_id'],run['response_message_id']])
        with pytest.raises(SyncStorageError,match='backup_changed'):
            preview_restore(manifest,current)
        before=fingerprints(current)
        assert refresh_managed_snapshot_manifests(current,files)==[str(manifest)]
        refreshed=parse(manifest.read_bytes())
        assert {key:value for key,value in refreshed.items() if key!='databases'}=={
            key:value for key,value in original.items() if key!='databases'}
        for part,path in zip(('main','learning'),files):
            assert refreshed['databases'][part]==dict(file=path.name,byte_length=path.stat().st_size,
                sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        with sqlite3.connect(files[0]) as connection:
            assert connection.execute('SELECT content FROM message WHERE id=?',(run['response_message_id'],)).fetchone()==('',)
        with sqlite3.connect(files[1]) as connection:
            assert connection.execute('SELECT content,purged_at FROM learning_material_original WHERE version_id=?',
                (material['id'],)).fetchone()==(None,erased_at)
        assert preview_restore(manifest,current)['impact']['snapshot_id']==original['snapshot_id']
        assert fingerprints(current)==before
        assert stat.S_IMODE(manifest.stat().st_mode)==0o600


def test_refresh_rejects_unregistered_incomplete_and_aliased_paths(tmp_path):
    _,current,snapshot,_,_=stopped_snapshot(tmp_path)
    manifest=Path(snapshot['manifest_path']);original=manifest.read_bytes()
    main,learning=(manifest.parent/(part+'.sqlite3') for part in ('main','learning'))
    unregistered=tmp_path/'outside.sqlite3'
    unregistered.write_bytes(main.read_bytes());unregistered.chmod(0o600)
    with pytest.raises(SyncStorageError,match='registered_backup_required'):
        refresh_managed_snapshot_manifests(current,[unregistered])
    # Legacy discovery under backups/ is deliberately not explicit registration.
    discovered=Path(current['main_path']).parent/'backups'/'unregistered.sqlite3'
    discovered.parent.mkdir(exist_ok=True);discovered.write_bytes(main.read_bytes());discovered.chmod(0o600)
    assert discovered in backups(Path(current['main_path']))
    with pytest.raises(SyncStorageError,match='registered_backup_required'):
        refresh_managed_snapshot_manifests(current,[discovered])
    with pytest.raises(SyncStorageError,match='registered_backup_required'):
        refresh_managed_snapshot_manifests(current,[manifest])
    with pytest.raises(SyncStorageError,match='incomplete_pair'):
        refresh_managed_snapshot_manifests(current,[main])
    saved=main.with_suffix('.private')
    main.rename(saved);main.symlink_to(saved.name)
    with pytest.raises(SyncStorageError,match='unsafe_path'):
        refresh_managed_snapshot_manifests(current,[main,learning])
    main.unlink();saved.rename(main)
    alias=tmp_path/'hardlink.sqlite3';os.link(main,alias)
    with pytest.raises(SyncStorageError,match='unsafe_path'):
        refresh_managed_snapshot_manifests(current,[main,learning])
    alias.unlink()
    saved_manifest=manifest.with_suffix('.private')
    manifest.rename(saved_manifest);manifest.symlink_to(saved_manifest.name)
    with pytest.raises(SyncStorageError,match='unsafe_path'):
        refresh_managed_snapshot_manifests(current,[main,learning])
    manifest.unlink();saved_manifest.rename(manifest)
    alias=tmp_path/'hardlink.json';os.link(manifest,alias)
    with pytest.raises(SyncStorageError,match='unsafe_path'):
        refresh_managed_snapshot_manifests(current,[main,learning])
    alias.unlink()
    assert manifest.read_bytes()==original


def test_refresh_rejects_foreign_manifest_filename_and_database_schema(tmp_path):
    _,current,snapshot,_,_=stopped_snapshot(tmp_path)
    manifest=Path(snapshot['manifest_path']);original=manifest.read_bytes()
    files=[manifest.parent/(part+'.sqlite3') for part in ('main','learning')]
    changed=deepcopy(snapshot['manifest']);changed['workspace_id']='foreign-workspace'
    manifest.write_bytes(encode(changed))
    with pytest.raises(SyncStorageError,match='foreign_backup'):
        refresh_managed_snapshot_manifests(current,files)
    assert parse(manifest.read_bytes())==changed
    changed=deepcopy(snapshot['manifest']);changed['databases']['main']['file']='../../outside.sqlite3'
    manifest.write_bytes(encode(changed))
    with pytest.raises(SyncStorageError,match='pair_manifest_required'):
        refresh_managed_snapshot_manifests(current,files)
    assert parse(manifest.read_bytes())==changed
    manifest.write_bytes(original)
    with sqlite3.connect(files[1]) as connection:
        connection.execute('DELETE FROM schema_migrations WHERE version=(SELECT max(version) FROM schema_migrations)')
    with pytest.raises(SyncStorageError,match='schema'):
        refresh_managed_snapshot_manifests(current,files)
    assert manifest.read_bytes()==original
