"""New pairing codes drive real V3 children and actual synthetic dual stores."""
import asyncio
from contextlib import ExitStack,asynccontextmanager

import pytest

from app.sync_host import HostBinding
from app.sync_inventory import collect_inventory
from app.sync_pairing import Pairing
from app.sync_registry import require_complete_support
from app.sync_sidecar import SyncTransportService
from app.sync_storage import SyncStorageError
from test_ai_conversations import make_client,streaming_handler,authorize,configure_provider
from test_sync_capture import completed_source
from test_sync_transport_e2e import BIN


@asynccontextmanager
async def devices(path,names=('A','B'),workspaces=None):
    with ExitStack() as stack:
        values=[]
        try:
            for name in names:
                client=stack.enter_context(make_client(path/name,streaming_handler));authorize(client);configure_provider(client)
                identity=client.app.state.auth.ensure_local_identity();credentials=client.app.state.credentials
                binding=HostBinding(credentials)
                review=binding.review(client.app.state.materials,workspace_id=(workspaces or {}).get(name,'workspace'),owner_mapping={identity['id']:'owner'})
                runtime=binding.confirm(client.app.state.materials,review,confirmed_digest=review.digest)
                client.app.state.sync_capture=runtime
                # These are API-only devices with no browser/native preference
                # stores; read all actual credential values on each admission.
                def inventory(credentials=credentials):
                    return collect_inventory(credentials,browser={'local_storage':{},'session_storage':{}},android_drafts={})
                service=await SyncTransportService.start(runtime,executable=BIN,budget_bytes=8*1024*1024,settings_inventory=inventory())
                async def admission(runtime=runtime,inventory=inventory):
                    actual=inventory()
                    with runtime.access():require_complete_support(runtime.databases['main'].connection,runtime.databases['learning'].connection,actual)
                manager=Pairing(credentials,service.sidecar,device_name=name,validate_admission=admission,publish_grants=service.set_grants)
                await manager.start()
                values.append(dict(client=client,runtime=runtime,credentials=credentials,identity=identity,service=service,manager=manager,admission=admission))
            yield values
        finally:
            for value in reversed(values):
                await value['manager'].close();await value['service'].close()


async def pair(a,b):
    code=await a['manager'].invite()
    request=await b['manager'].join(code)
    aid=a['service'].host.device_id;bid=b['service'].host.device_id;pid=request['pairing_id']
    assert not a['service'].host.grants and not b['service'].host.grants
    await a['manager'].confirm(bid,pid)
    assert not a['service'].host.grants and not b['service'].host.grants
    await b['manager'].confirm(aid,pid)
    for _ in range(50):
        if aid in b['service'].host.grants and bid in a['service'].host.grants:break
        await asyncio.sleep(.1)
    assert aid in b['service'].host.grants and bid in a['service'].host.grants
    return aid,bid,pid


@pytest.mark.asyncio
async def test_both_confirm_then_content_and_persistent_pair_restore_then_revoke(tmp_path):
    async with devices(tmp_path) as (a,b):
        aid,bid,pid=await pair(a,b)
        _,_,run=completed_source(a['client'],a['identity'])
        async def received():
            while b['runtime'].databases['main'].fetchone('SELECT 1 FROM message WHERE id=?',(run['response_message_id'],)) is None:
                await asyncio.sleep(.05)
        await asyncio.wait_for(received(),10)
        assert b['runtime'].databases['main'].fetchone('SELECT content FROM message WHERE id=?',(run['response_message_id'],))[0]=='ERASABLE ANSWER'
        await a['manager'].close()
        a['manager']=Pairing(a['credentials'],a['service'].sidecar,device_name='unused replacement',validate_admission=a['admission'],publish_grants=a['service'].set_grants)
        await a['manager'].start()
        assert (await a['manager'].status())['device_name']=='A'
        assert a['service'].host.grants[bid].pairing_id==pid
        await a['manager'].unpair(bid,pid)
        assert not a['service'].host.grants and not b['service'].host.grants
        assert not (await a['manager'].status())['peers'] and not (await b['manager'].status())['peers']
        assert b['runtime'].databases['main'].fetchone('SELECT content FROM message WHERE id=?',(run['response_message_id'],))[0]=='ERASABLE ANSWER'
        # Re-pairing obtains a new bilateral ID; an old revoke cannot undo it.
        _,_,new=await pair(a,b);assert new!=pid
        await a['service'].sidecar.pairing_exchange(b['service'].sidecar.address,dict(type='revoke',pairing_id=pid))
        assert b['service'].host.grants[aid].pairing_id==new


@pytest.mark.asyncio
async def test_reused_code_wrong_scope_and_stale_confirmation_never_authorize(tmp_path):
    async with devices(tmp_path,names=('A','B','C'),workspaces={'C':'different-workspace'}) as (a,b,c):
        code=await a['manager'].invite();request=await b['manager'].join(code)
        with pytest.raises(SyncStorageError):await c['manager'].join(code)
        bid=b['service'].host.device_id
        with pytest.raises(SyncStorageError,match='request_changed'):await a['manager'].confirm(bid,'stale-pairing')
        await a['manager'].reject(bid,request['pairing_id'])
        assert not (await b['manager'].status())['pending']
        with pytest.raises(SyncStorageError,match='workspace_mismatch'):await c['manager'].join(await a['manager'].invite())
        assert all(not d['service'].host.grants for d in (a,b,c))
        with pytest.raises(SyncStorageError,match='incompatible_code'):await b['manager'].join('nautilus1:old-code')


@pytest.mark.asyncio
async def test_fresh_unknown_setting_stops_second_confirmation(tmp_path):
    async with devices(tmp_path) as (a,b):
        request=await b['manager'].join(await a['manager'].invite())
        aid=a['service'].host.device_id;bid=b['service'].host.device_id
        await a['manager'].confirm(bid,request['pairing_id'])
        b['credentials'].set('unclassified-new-setting','SYNTHETIC')
        from app.sync_registry import SyncRegistryError
        with pytest.raises(SyncRegistryError):await b['manager'].confirm(aid,request['pairing_id'])
        assert not a['service'].host.grants and not b['service'].host.grants
        b['credentials'].delete('unclassified-new-setting')


@pytest.mark.asyncio
async def test_revocation_withdraws_access_even_if_membership_write_fails_then_retry(tmp_path,monkeypatch):
    async with devices(tmp_path) as (a,b):
        aid,bid,pid=await pair(a,b)
        ledger=a['service'].host.purges.ledger;original=ledger.record_pair
        def fail_write(*args,**kwargs):
            if kwargs.get('active') is False:raise OSError('synthetic storage failure')
            return original(*args,**kwargs)
        monkeypatch.setattr(ledger,'record_pair',fail_write)
        with pytest.raises(OSError):await a['manager'].unpair(bid,pid)
        assert not a['service'].host.authorized_owners('workspace',bid)
        assert (await a['manager'].status())['peers'][0]['save_failed']
        monkeypatch.setattr(ledger,'record_pair',original)
        await a['manager'].unpair(bid,pid)
        assert not a['service'].host.retiring_grants and not a['service'].host.grants
        assert not (await a['manager'].status())['peers']


@pytest.mark.asyncio
async def test_offline_revocation_is_durable_and_resumes_without_restoring_access(tmp_path,monkeypatch):
    async with devices(tmp_path) as (a,b):
        aid,bid,pid=await pair(a,b)
        exchange=a['service'].sidecar.pairing_exchange
        async def offline(*_,**__):raise SyncStorageError('synthetic_offline')
        monkeypatch.setattr(a['service'].sidecar,'pairing_exchange',offline)
        await a['manager'].unpair(bid,pid)
        assert (await a['manager'].status())['revocations_pending']==1
        assert not a['service'].host.grants
        await a['manager'].close()
        a['manager']=Pairing(a['credentials'],a['service'].sidecar,device_name='A',validate_admission=a['admission'],publish_grants=a['service'].set_grants)
        await a['manager'].start()
        assert not a['service'].host.grants
        assert (await a['manager'].status())['revocations_pending']==1
        monkeypatch.setattr(a['service'].sidecar,'pairing_exchange',exchange)
        a['manager'].wake.set()
        for _ in range(50):
            if not (await a['manager'].status())['revocations_pending']:break
            await asyncio.sleep(.1)
        assert not (await a['manager'].status())['revocations_pending']
        assert not b['service'].host.grants


@pytest.mark.asyncio
async def test_expired_pending_confirmation_does_not_enable_a_grant(tmp_path):
    async with devices(tmp_path) as (a,b):
        request=await b['manager'].join(await a['manager'].invite())
        bid=b['service'].host.device_id
        a['manager'].pending[bid]['expires']=0
        with pytest.raises(SyncStorageError,match='request_changed'):
            await a['manager'].confirm(bid,request['pairing_id'])
        assert not a['service'].host.grants and not b['service'].host.grants


@pytest.mark.asyncio
async def test_cancel_after_local_confirmation_withdraws_even_if_peer_confirms_while_offline(tmp_path,monkeypatch):
    async with devices(tmp_path) as (a,b):
        request=await b['manager'].join(await a['manager'].invite());pid=request['pairing_id']
        aid=a['service'].host.device_id;bid=b['service'].host.device_id
        await a['manager'].confirm(bid,pid)
        exchange=a['service'].sidecar.pairing_exchange
        async def offline(*_,**__):raise SyncStorageError('synthetic_offline')
        monkeypatch.setattr(a['service'].sidecar,'pairing_exchange',offline)
        await a['manager'].reject(bid,pid)
        assert not (await a['manager'].status())['pending']
        assert (await a['manager'].status())['revocations_pending']==1
        await b['manager'].confirm(aid,pid)
        assert not a['service'].host.grants
        monkeypatch.setattr(a['service'].sidecar,'pairing_exchange',exchange);a['manager'].wake.set()
        for _ in range(50):
            if not b['service'].host.grants:break
            await asyncio.sleep(.1)
        assert not b['service'].host.grants
        # A stale cancel action arriving after promotion still withdraws only
        # that exact pair, retaining all existing business history.
        _,_,new=await pair(a,b)
        await a['manager'].reject(bid,new)
        assert not a['service'].host.grants and not b['service'].host.grants


@pytest.mark.asyncio
async def test_close_during_admission_cannot_publish_late_confirmation(tmp_path):
    async with devices(tmp_path) as (a,b):
        request=await b['manager'].join(await a['manager'].invite())
        started=asyncio.Event();release=asyncio.Event()
        async def waiting_admission():started.set();await release.wait()
        manager=a['manager'];manager.validate_admission=waiting_admission
        confirmation=asyncio.create_task(manager.confirm(b['service'].host.device_id,request['pairing_id']))
        await asyncio.wait_for(started.wait(),1)
        closing=asyncio.create_task(manager.close());await asyncio.sleep(0)
        release.set()
        with pytest.raises(SyncStorageError,match='closed'):await confirmation
        await closing
        assert not a['service'].host.grants and not b['service'].host.grants
