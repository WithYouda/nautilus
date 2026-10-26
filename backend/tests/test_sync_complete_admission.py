"""Complete capability requires actual inventory, never a positive flag alone."""
from copy import deepcopy

import pytest

from app.sync_canonical import parse
from app.sync_registry import load_registry, _setting_paths, SyncRegistryError
from app.sync_storage import SyncStorageError
from app.sync_transport import TransportHost, PARTIAL_CAP
from test_sync_receive import peer


def inventory(client,registry):
    result={name:{} for name in registry['persistent_settings']}
    for key,raw in client.app.state.credentials._load().items():
        try:value=parse(raw.encode())
        except ValueError:value=raw
        result['credential_store'][key]=list(_setting_paths(value))
    # These API-only fixtures have no browser storage. Real application hosts
    # supply the attached client's actual store inventory before admission.
    return result


def test_complete_host_advertises_all_registered_capabilities_and_rejects_unknown_inventory(tmp_path,monkeypatch):
    registry=deepcopy(load_registry())
    registry.update(complete_sync_supported=True,support_level='complete')
    monkeypatch.setattr('app.sync_transport.load_registry',lambda:registry)
    with peer(tmp_path,'A') as (client,runtime,_,__):
        actual=inventory(client,registry)
        with pytest.raises(SyncStorageError,match='complete_inventory_required'):
            TransportHost(runtime,budget_bytes=1024*1024)
        bad=deepcopy(actual);bad['credential_store']['future-unclassified-business-setting']=['$']
        with pytest.raises(SyncRegistryError,match='unclassified_setting'):
            TransportHost(runtime,budget_bytes=1024*1024,settings_inventory=bad)
        host=TransportHost(runtime,budget_bytes=1024*1024,settings_inventory=actual)
        assert host.status()['complete_sync_supported'] is True
        assert host.capabilities=={value['required'] for value in registry['capabilities'].values()}
        assert PARTIAL_CAP not in host.capabilities
        with runtime.internal():
            runtime.databases['learning'].connection.execute('CREATE TABLE future_unclassified_fact(id TEXT PRIMARY KEY)')
        with pytest.raises(SyncRegistryError,match='unclassified_table'):
            TransportHost(runtime,budget_bytes=1024*1024,settings_inventory=actual)


@pytest.mark.asyncio
async def test_complete_capability_profile_connects_real_sidecars_and_delivers_purge(tmp_path,monkeypatch):
    from test_sync_transport_e2e import network,peer_id
    from test_sync_capture import completed_source
    registry=deepcopy(load_registry());registry.update(complete_sync_supported=True,support_level='complete')
    monkeypatch.setattr('app.sync_transport.load_registry',lambda:registry)
    async with network(tmp_path,complete=True) as (a,b):
        _,material,run=completed_source(a['client'],a['identity'])
        await b['exchange'].sync(peer_id(a))
        assert b['runtime'].databases['main'].fetchone('SELECT content FROM message WHERE id=?',(run['response_message_id'],))[0]=='ERASABLE ANSWER'
        preview=a['host'].purges.preview_material(a['identity'],material['material_id'])
        status=a['host'].purges.purge_material(a['identity'],material['material_id'],confirmed_digest=preview['digest'])
        assert not status['complete']
        await b['exchange'].sync(peer_id(a))
        await a['exchange'].sync(peer_id(b))
        assert a['host'].purges.ledger.status(status['purge_id'])['complete']
        assert all(node['host'].status()['complete_sync_supported'] for node in (a,b))
        assert b['runtime'].databases['main'].fetchone('SELECT content FROM message WHERE id=?',(run['response_message_id'],))[0]==''
