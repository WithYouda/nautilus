"""Real captured groups, staged inboxes and typed body-free dispositions."""
from copy import deepcopy

import pytest

from app.sync_canonical import parse
from app.sync_redaction import erase_partition, make_proof, validate_proof
from app.sync_storage import SyncStorageError
from test_sync_capture import records
from test_sync_receive import peer, deliver


def fence(root):
    return dict(purge_id='purge', workspace_id='synthetic-workspace', initiator_device_id='device-A',
                target_roots=[dict(kind='material_root', object_id=root)], closure_rule_version=1,
                confirmed_scope_digest='a'*64, target_devices=['device-A','device-B'], created_at='now')


def fixture(client, runtime, identity):
    chat = client.app.state.conversations.create_conversation(identity['id'], title='Synthetic')['conversation']['id']
    with runtime.source_units.operation():
        doomed = client.app.state.materials.create(identity, 'conversation', chat, title='Erase', content='ERASE THIS')
        keep = client.app.state.materials.create(identity, 'conversation', chat, title='Keep', content='RETAIN THIS')
    changes = records(runtime, 'learning', 'material_version')
    assert changes[-1]['group_id'] == changes[-2]['group_id']
    bundle = runtime.receiver.export_group('B', changes[-1]['group_id'])
    return doomed, keep, bundle


def test_mixed_group_keeps_original_manifest_and_unrelated_payload(tmp_path):
    with peer(tmp_path, 'A') as (client, runtime, identity, _):
        doomed, keep, (manifest, changes, blobs) = fixture(client, runtime, identity)
        store = runtime.stores['learning']
        target = next(ch for ch in changes if ch['revision']['object_id'] == doomed['id'])
        surviving = next(ch for ch in changes if ch['revision']['object_id'] == keep['id'])
        with runtime.internal(), store.db.transaction() as c:
            result = erase_partition(c, store.cipher, fence(doomed['material_id']), identity['id'], lambda _: manifest)
        assert result['revisions'] == [target['revision_id']]
        assert store.db.fetchone('SELECT 1 FROM sync_revision WHERE revision_id=?', (target['revision_id'],)) is None
        assert store.db.fetchone('SELECT 1 FROM sync_payload WHERE sha256=?', (target['revision']['payload']['sha256'],)) is None
        raw = store.db.fetchone('SELECT content_cipher FROM sync_payload WHERE sha256=?', (surviving['revision']['payload']['sha256'],))[0]
        assert b'RETAIN THIS' in store.cipher.open(raw)
        plan = parse(store.cipher.open(store.db.fetchone('SELECT plan_cipher FROM sync_group WHERE group_id=?', (manifest['group_id'],))[0]))
        assert plan == dict(manifest=manifest, receive_only=True)
        proof = result['proofs'][0]
        assert proof['group_member_index'] == next(i for i,m in enumerate(manifest['members']) if m['revision_id']==target['revision_id'])
        validate_proof(proof, fence(doomed['material_id']), manifest=manifest)
        with runtime.internal(), store.db.transaction() as c:
            again = erase_partition(c, store.cipher, fence(doomed['material_id']), identity['id'], lambda _: manifest)
        assert again['revisions'] == []


def test_pending_inbox_content_erased_without_advancing_applied_early(tmp_path):
    with peer(tmp_path/'a', 'A') as (client, source, identity, _), peer(tmp_path/'b', 'B') as (_, target, other, _):
        doomed, keep, bundle = fixture(client, source, identity)
        manifest, changes, _ = bundle
        deliver(target, bundle, apply=False)
        store = target.stores['learning']
        ch = next(v for v in changes if v['revision']['object_id']==doomed['id'])
        with target.internal(), store.db.transaction() as c:
            result = erase_partition(c, store.cipher, fence(doomed['material_id']), other['id'], lambda _: manifest)
        assert result['proofs']
        assert store.db.fetchone('SELECT change_cipher FROM sync_inbox WHERE seq=?', (ch['seq'],))[0] == b''
        assert target.receiver.frontier('A','learning')['applied'] == 0


def test_proof_cannot_skip_unrelated_unknown_member_or_root(tmp_path):
    with peer(tmp_path, 'A') as (client, runtime, identity, _):
        doomed, _, (manifest, changes, _) = fixture(client, runtime, identity)
        ch = next(v for v in changes if v['revision']['object_id']==doomed['id'])
        f = fence(doomed['material_id']); good = make_proof(ch, f, manifest)
        for field, value in [('purge_id','unknown'), ('group_member_index',999), ('revision_id','f'*64)]:
            bad = deepcopy(good); bad[field] = value
            with pytest.raises(SyncStorageError): validate_proof(bad, f, manifest=manifest)
        bad = deepcopy(good); bad['lineage_path'][0]['object_id']='unrelated'
        with pytest.raises(SyncStorageError): validate_proof(bad, f, manifest=manifest)
        bad = deepcopy(good); bad['object']['kind']='unregistered'; bad['lineage_path'][-1]['kind']='unregistered'
        with pytest.raises(SyncStorageError): validate_proof(bad, f, manifest=manifest)
