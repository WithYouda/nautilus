"""Trusted startup/IPC and status boundary, with temporary devices only."""
import asyncio
import hashlib
import os
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.sync_capture import CaptureRuntime
from app.sync_sidecar import Sidecar,SyncTransportService
from app.sync_transport import Grant,frame
from app.sync_storage import SyncStorageError
from test_ai_conversations import build_settings,authorize,make_client,streaming_handler
from test_sync_transport_e2e import BIN,network,peer_id


def test_application_factory_starts_and_closes_child_and_authenticates_status(tmp_path):
    saved=[]
    def bind(materials,gate,identity):
        return CaptureRuntime(materials,gate=gate,workspace_id='synthetic-workspace',actor_id='A',device_id='device-A',owner_mapping={identity['id']:'workspace-owner'})
    async def transport(runtime):
        service=await SyncTransportService.start(runtime,executable=BIN,budget_bytes=4*1024*1024,synthetic_only=True)
        saved.append(service);return service
    app=create_app(build_settings(tmp_path),sync_runtime_factory=bind,sync_transport_factory=transport)
    with TestClient(app) as client:
        assert client.get('/api/sync/status').status_code==401
        authorize(client)
        result=client.get('/api/sync/status')
        assert result.status_code==200
        assert result.json()==dict(enabled=True,complete_sync_supported=False,device_id=saved[0].host.device_id,peers=[])
        assert 'secret' not in result.text and 'pairing_id' not in result.text
    assert saved[0].sidecar.process.returncode==0
    assert saved[0].exchange.stopped


@pytest.mark.asyncio
async def test_unrelated_same_uid_process_cannot_attach_to_private_ipc(tmp_path):
    sidecar=Sidecar(BIN,None)
    sidecar.process=SimpleNamespace(pid=os.getpid()+1,returncode=None)
    sidecar.spawned.set()
    server=await asyncio.start_unix_server(sidecar._accept,path=str(tmp_path/'test.sock'))
    try:
        reader,writer=await asyncio.open_unix_connection(str(tmp_path/'test.sock'))
        assert await asyncio.wait_for(reader.read(1),1)==b''
        assert sidecar.writer is None
        writer.close();await writer.wait_closed()
    finally:
        server.close();await server.wait_closed()


@pytest.mark.asyncio
@pytest.mark.parametrize('writable', [True, False])
async def test_packaged_binary_requires_readonly_location_and_matching_digest(tmp_path,monkeypatch,writable):
    executable=tmp_path/'installed.so';executable.write_bytes(b'not launched')
    executable.chmod(0o555)
    digest=hashlib.sha256(executable.read_bytes()).hexdigest() if writable else '0'*64
    monkeypatch.setattr(os,'access',lambda *_:writable)
    child=Sidecar(executable,None,installed_sha256=digest)
    with pytest.raises(SyncStorageError,match='executable_permissions' if writable else 'executable_digest'):
        await child.start(secret=b'0'*32)
    assert child.process is None
    assert not hasattr(child,'directory')


@pytest.mark.asyncio
async def test_private_ipc_rejects_shared_parent_and_cleans_overlong_path(tmp_path):
    parent=tmp_path/'ipc';parent.mkdir(mode=0o755)
    child=Sidecar(BIN,None,ipc_parent=parent)
    with pytest.raises(SyncStorageError,match='ipc_permissions'):
        await child.start(secret=b'0'*32)
    assert list(parent.iterdir())==[]
    long=tmp_path/('p'*100);long.mkdir(mode=0o700)
    child=Sidecar(BIN,None,ipc_parent=long)
    with pytest.raises(SyncStorageError,match='ipc_path_limit'):
        await child.start(secret=b'0'*32)
    assert child.process is None
    assert list(long.iterdir())==[]


@pytest.mark.asyncio
async def test_ack_pages_merge_but_a_new_pairing_has_no_old_ack(tmp_path):
    async with network(tmp_path) as (a,b):
        aid=peer_id(a);await b['exchange'].handshake(aid)
        entries=[]
        for actor in ('first','second'):
            entry=dict(stream=dict(actor_id=actor,partition='main'),durable_received=1,applied=1,received_ranges=[],applied_ranges=[])
            entries.append(entry)
            result=await b['transport'].exchange(aid,[frame('applied_ack',dict(entries=[entry]))])
            assert not result['frames']
        assert a['host'].status()['peers'][0]['applied']==entries
        grant=next(iter(a['host'].grants.values()))
        await a['transport'].set_grants([Grant(grant.id,grant.address,'new-pair',grant.workspace_id,grant.owners,True,True)])
        assert a['host'].status()['peers'][0]['applied']==[]


def test_ordinary_application_leaves_transport_disabled(tmp_path):
    with make_client(tmp_path,streaming_handler) as client:
        authorize(client)
        assert client.get('/api/sync/status').json()==dict(enabled=False,complete_sync_supported=False,peers=[])


@pytest.mark.asyncio
async def test_new_purge_frontier_blocks_content_and_cannot_be_reset_by_reconnect(tmp_path):
    from app.sync_transport import TransportHost
    async with network(tmp_path) as (a,b):
        aid=peer_id(a);await b['exchange'].handshake(aid)
        result=await b['transport'].exchange(aid,[frame('purge_frontier',dict(known_ids=['1'*64],next_page=None))])
        assert result['frames'][0]['data']['code']=='sync_transport_purge_transport_required'
        result=await b['transport'].exchange(aid,[frame('frontier',dict(entries=[],next_page=None))])
        assert result['frames'][0]['type']=='error'
        assert a['host'].db.fetchone('SELECT reason FROM sync_transport_block')[0]=='purge_transport_required'
        reopened=TransportHost(a['runtime'],budget_bytes=64*1024*1024,synthetic_only=True)
        reopened.set_grants(a['host'].grants.values())
        with pytest.raises(SyncStorageError,match='purge_transport_required'):reopened._clean()


@pytest.mark.asyncio
async def test_explicit_network_wakeup_interrupts_backoff(monkeypatch):
    from app.sync_exchange import Exchange
    import app.sync_exchange as module
    runtime=SimpleNamespace(commit_listeners=[])
    host=SimpleNamespace(runtime=runtime,grants={'peer':object()},changed=None,generation=lambda:(1,1))
    driver=Exchange(host,None);attempts=[];resumed=asyncio.Event()
    async def announce(peer):pass
    async def sync(peer):
        attempts.append(peer)
        if len(attempts)==1:raise SyncStorageError('synthetic_network_down')
        resumed.set()
    driver.announce,driver.sync=announce,sync
    monkeypatch.setattr(module.random,'uniform',lambda *_:60)
    driver.start()
    try:
        await asyncio.sleep(.2)
        assert len(attempts)==1
        driver.wake('peer')
        await asyncio.wait_for(resumed.wait(),1)
        assert len(attempts)==2
    finally:await driver.close()
