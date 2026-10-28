"""Real child IPC for pre-enrollment pairing, without any business databases."""
import os

import pytest

from app.sync_sidecar import Sidecar
from app.sync_storage import SyncStorageError
from test_sync_transport_e2e import BIN


@pytest.mark.asyncio
async def test_pairing_only_children_exchange_typed_metadata_without_content_authority():
    received=[]
    async def handle(peer,request):
        received.append((peer,request))
        return dict(type='hello',name='Synthetic B',address=b.address,pairing_id='pair',workspace_id='workspace',owners=['owner'])
    a=Sidecar(BIN);b=Sidecar(BIN,pairing_handler=handle)
    try:
        await a.start(secret=os.urandom(32));await b.start(secret=os.urandom(32))
        hello=dict(type='hello',secret='a'*64,name='Synthetic A',address=a.address)
        with pytest.raises(SyncStorageError):await a.pairing_exchange(b.address,hello)
        assert received==[]
        await b.pairing_listen(True)
        result=await a.pairing_exchange(b.address,hello)
        assert result['type']=='hello' and result['workspace_id']=='workspace'
        assert received==[(a.device_id,hello)]
        with pytest.raises(SyncStorageError,match='business_host_required'):await a.set_grants([])
        with pytest.raises(SyncStorageError,match='unauthorized'):await a.connect(b.device_id)
        await b.pairing_listen(False)
        with pytest.raises(SyncStorageError):await a.pairing_exchange(b.address,hello)
        assert len(received)==1
    finally:
        await a.close();await b.close()
    assert a.process.returncode==b.process.returncode==0


@pytest.mark.asyncio
async def test_missing_or_failed_pairing_handler_never_returns_private_failure_details():
    a=Sidecar(BIN);b=Sidecar(BIN)
    try:
        await a.start(secret=os.urandom(32));await b.start(secret=os.urandom(32));await b.pairing_listen(True)
        request=dict(type='reject',pairing_id='pair')
        assert await a.pairing_exchange(b.address,request)==dict(type='error',code='pairing_disabled')
        async def broken(*_):raise RuntimeError('SYNTHETIC PRIVATE TOKEN')
        b.pairing_handler=broken
        result=await a.pairing_exchange(b.address,request)
        assert result==dict(type='error',code='pairing_rejected')
    finally:
        await a.close();await b.close()
