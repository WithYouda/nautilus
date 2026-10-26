"""Permanent fence before erasure; current stores, backups and staged copies."""
import sqlite3

import pytest

from app.purge_storage import register_backup, storage_lock
from app.sync_purge import PurgeCoordinator
from app.sync_storage import SyncStorageError
from test_sync_capture import completed_source
from test_sync_receive import peer, groups, deliver


def test_scope_recheck_includes_new_holder_and_keeps_data_on_stale_confirm(tmp_path):
    with peer(tmp_path,'A') as (client,runtime,identity,_):
        _,material,run=completed_source(client,identity)
        coordinator=PurgeCoordinator(runtime)
        preview=coordinator.preview_material(identity,material['material_id'])
        coordinator.ledger.record_pair('B','AB')
        with pytest.raises(SyncStorageError,match='preview_changed'):
            coordinator.purge_material(identity,material['material_id'],confirmed_digest=preview['digest'])
        assert coordinator.all_fences()==[]
        assert client.app.state.database.fetchone('SELECT content FROM message WHERE id=?',(run['response_message_id'],))[0]=='ERASABLE ANSWER'


def test_material_erasure_scrubs_backup_and_all_revision_copies(tmp_path):
    with peer(tmp_path,'A') as (client,runtime,identity,_):
        _,material,run=completed_source(client,identity)
        coordinator=PurgeCoordinator(runtime)
        coordinator.ledger.record_pair('B','AB')
        copies=[]
        for partition,store in runtime.stores.items():
            path=tmp_path/(partition+'-backup.sqlite3')
            with sqlite3.connect(path) as target:
                store.db.connection.backup(target)
            with storage_lock(store.db.database_path):
                register_backup(store.db.database_path,path)
            copies.append(path)
        preview=coordinator.preview_material(identity,material['material_id'])
        result=coordinator.purge_material(identity,material['material_id'],confirmed_digest=preview['digest'])
        assert not result['complete']
        assert result['devices'][coordinator.ledger.device_id]=='erased'
        assert result['devices']['B']=='pending'
        assert runtime.gate.ready
        assert client.app.state.database.fetchone('SELECT content FROM message WHERE id=?',(run['response_message_id'],))[0]==''
        for store in runtime.stores.values():
            assert store.db.fetchone('SELECT count(*) FROM sync_purge_applied')[0]==1
            for raw, in store.db.fetchall('SELECT content_cipher FROM sync_payload'):
                assert b'ERASABLE' not in store.cipher.open(raw)
        for path in copies:
            assert b'ERASABLE' not in path.read_bytes()
            with sqlite3.connect(path) as c:
                for raw, in c.execute('SELECT content_cipher FROM sync_payload'):
                    assert b'ERASABLE' not in coordinator.cipher.open(raw)


def test_durable_fence_closes_gate_until_recovery_and_late_revision_blocked(tmp_path):
    with peer(tmp_path,'A') as (client,runtime,identity,_):
        _,material,_=completed_source(client,identity)
        prior=next(ch['revision'] for ch in runtime.export_range('learning',1,999) if ch['revision']['kind']=='material_version')
        coordinator=PurgeCoordinator(runtime)
        def stop(boundary):
            if boundary=='fence_durable': raise RuntimeError('synthetic_exit')
        coordinator.fault=stop
        preview=coordinator.preview_material(identity,material['material_id'])
        with pytest.raises(RuntimeError,match='synthetic_exit'):
            coordinator.purge_material(identity,material['material_id'],confirmed_digest=preview['digest'])
        assert not runtime.gate.ready
        assert not coordinator.ledger.receipts()
        restarted=PurgeCoordinator(runtime)
        restarted.recover()
        assert runtime.gate.ready
        with pytest.raises(SyncStorageError,match='content_purged'):
            runtime.check_revision(prior,identity['id'])
