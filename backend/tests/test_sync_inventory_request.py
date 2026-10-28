"""Only the matching current native reply can unlock an admission request."""
import asyncio
import json
import threading
from types import SimpleNamespace

import pytest

from app.sync_inventory_request import InventoryRequests
from app.sync_storage import SyncStorageError


def credentials():return SimpleNamespace(_lock=threading.RLock(),_load=lambda:{'provider:p':'SYNTHETIC-PRIVATE-KEY'})


@pytest.mark.asyncio
async def test_requests_use_matching_replies_and_reread_actual_credentials():
    tokens=[];store=credentials();bridge=InventoryRequests(store,lambda token:tokens.append(token) or True)
    a=asyncio.create_task(bridge.read());b=asyncio.create_task(bridge.read());await asyncio.sleep(0)
    assert not bridge.deliver('startup-snapshot','{}','{}')
    empty=json.dumps(dict(local_storage={},session_storage={}))
    assert bridge.deliver(tokens[1],empty,'{}')
    assert (await b)['credential_store']=={'provider:p':['$']}
    assert not a.done()
    assert not bridge.deliver(tokens[1],empty,'{}')
    store._load=lambda:{'provider:p':'SYNTHETIC-PRIVATE-KEY','future-setting':'PRIVATE'}
    bridge.deliver(tokens[0],empty,'{}')
    with pytest.raises(SyncStorageError,match='inventory_rejected'):await a
    assert bridge.pending=={}


@pytest.mark.asyncio
async def test_timeout_unavailable_and_late_reply_never_reuse_old_snapshot():
    tokens=[];bridge=InventoryRequests(credentials(),lambda token:tokens.append(token) or True,timeout_seconds=.01)
    with pytest.raises(SyncStorageError,match='inventory_timeout'):await bridge.read()
    assert bridge.pending=={}
    assert not bridge.deliver(tokens[0],json.dumps(dict(local_storage={},session_storage={})),'{}')
    absent=InventoryRequests(credentials(),lambda _:False)
    with pytest.raises(SyncStorageError,match='inventory_unavailable'):await absent.read()
    assert absent.pending=={}
    task=asyncio.create_task(bridge.read());await asyncio.sleep(0)
    bridge.deliver(tokens[-1],'null','{}')
    with pytest.raises(SyncStorageError,match='inventory_unavailable'):await task


@pytest.mark.asyncio
async def test_shutdown_and_cancellation_invalidate_pending_tokens():
    tokens=[];bridge=InventoryRequests(credentials(),lambda token:tokens.append(token) or True)
    canceled=asyncio.create_task(bridge.read());await asyncio.sleep(0);canceled.cancel()
    with pytest.raises(asyncio.CancelledError):await canceled
    assert not bridge.deliver(tokens[0],'{}','{}')
    task=asyncio.create_task(bridge.read());await asyncio.sleep(0);bridge.close()
    with pytest.raises(SyncStorageError,match='inventory_closed'):await task
    with pytest.raises(SyncStorageError,match='inventory_closed'):await bridge.read()
    assert not bridge.pending
