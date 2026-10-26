"""Isolated Python stores + real Rust/iroh children; no existing devices/data."""
import asyncio
from contextlib import ExitStack,asynccontextmanager
from pathlib import Path

import pytest

from app.sync_transport import TransportHost,Grant,frame
from app.sync_sidecar import Sidecar,local_identity_secret
from app.sync_exchange import Exchange
from app.sync_storage import SyncStorageError
from test_sync_receive import peer
from test_sync_capture import completed_source

BIN=Path(__file__).resolve().parents[2]/'native/target/debug/nautilus-sync-v3'


@asynccontextmanager
async def network(tmp_path,names=('A','B'),*,limits=None,budget=64*1024*1024,edges=None,complete=False):
    with ExitStack() as stack:
        nodes=[]
        try:
            for name in names:
                client,runtime,identity,_=stack.enter_context(peer(tmp_path/name,name))
                if complete:
                    from test_sync_complete_admission import inventory
                    from app.sync_registry import load_registry
                    settings=inventory(client,load_registry())
                else:settings=None
                host=TransportHost(runtime,budget_bytes=budget,synthetic_only=not complete,limits=limits,settings_inventory=settings)
                transport=Sidecar(BIN,host)
                info=await transport.start(secret=local_identity_secret(client.app.state.credentials))
                nodes.append(dict(name=name,client=client,runtime=runtime,identity=identity,host=host,transport=transport,exchange=Exchange(host,transport),info=info))
            for node in nodes:
                grants=[Grant(other['info']['device_id'],other['info']['address'],'pair-'+''.join(sorted((node['name'],other['name']))),node['runtime'].workspace,frozenset({'workspace-owner'}),True,True) for other in nodes if other is not node and (edges is None or frozenset((node['name'],other['name'])) in {frozenset(edge) for edge in edges})]
                await node['transport'].set_grants(grants)
            yield nodes
        finally:
            for node in nodes:
                await node['exchange'].close()
                await node['transport'].close()


def peer_id(node):return node['info']['device_id']


@pytest.mark.asyncio
async def test_real_three_peer_material_answer_bidirectional_forward_and_idle(tmp_path):
    async with network(tmp_path,('A','B','C')) as (a,b,c):
        _,material,run=completed_source(a['client'],a['identity'])
        await b['exchange'].sync(peer_id(a))
        assert b['runtime'].databases['main'].fetchone('SELECT content FROM message WHERE id=?',(run['response_message_id'],))[0]=='ERASABLE ANSWER'
        assert b['runtime'].databases['learning'].fetchone('SELECT content FROM learning_material_original WHERE version_id=?',(material['id'],))[0]==b'ERASABLE ORIGINAL'
        # A local independent reply flows in the other direction.
        _,_,back=completed_source(b['client'],b['identity'])
        await a['exchange'].sync(peer_id(b))
        assert a['runtime'].databases['main'].fetchone('SELECT content FROM message WHERE id=?',(back['response_message_id'],))[0]=='ERASABLE ANSWER'
        await c['exchange'].sync(peer_id(b))
        assert c['runtime'].databases['main'].fetchone('SELECT count(*) FROM ai_run')[0]==2
        assert c['runtime'].databases['main'].fetchone("SELECT count(*) FROM sync_journal WHERE actor_id='A'")[0]>0
        before=dict(c['exchange'].metrics);queries=[]
        for db in c['runtime'].databases.values():db.connection.set_trace_callback(queries.append)
        await c['exchange'].sync(peer_id(b))
        for db in c['runtime'].databases.values():db.connection.set_trace_callback(None)
        assert c['exchange'].metrics==before
        assert not any(' FROM message ' in q or ' FROM ai_run ' in q or ' FROM learning_task_material ' in q for q in queries)
        assert not a['client'].app.state.python_execution.jobs
        assert b['host'].status()['peers']


@pytest.mark.asyncio
async def test_large_attachment_restart_requests_only_missing_chunks_and_small_group_applies(tmp_path):
    import hashlib
    from app.sync_transport import LIMITS
    limits={**LIMITS,'chunk_bytes':64*1024}
    async with network(tmp_path,limits=limits) as (a,b):
        chats=a['client'].app.state.conversations;materials=a['client'].app.state.materials;identity=a['identity']
        chat=chats.create_conversation(identity['id'],title='Synthetic large transfer')['conversation']['id']
        raw=b'SYNTHETIC-LARGE-BLOB\n'*(105000)+b'end'
        large=materials.create(identity,'conversation',chat,title='Large',content='Large text',original=(raw,'large.txt','text/plain'))
        small=materials.create(identity,'conversation',chat,title='Small',content='Small text')
        sha=hashlib.sha256(raw).hexdigest();received=[]
        class Cut(Exception):pass
        def cut(group,value,index):
            if value==sha:
                received.append(index)
                if index==1:raise Cut()
        b['exchange'].after_chunk=cut
        with pytest.raises(Cut):await b['exchange'].sync(peer_id(a))
        target=b['runtime'].databases['learning']
        assert target.fetchone('SELECT 1 FROM learning_task_material WHERE id=?',(small['id'],))
        assert not target.fetchone('SELECT 1 FROM learning_task_material WHERE id=?',(large['id'],))
        frontier=b['host'].frontier()['entries']
        stream=next(e for e in frontier if e['stream']==dict(actor_id='A',partition='learning'))
        assert stream['durable_received']>stream['applied'] and stream['applied_ranges']
        assert received==[0,1]
        # Lose all host/session memory and the transport child; retain only the
        # actual encrypted staging files and durable inbox in this workspace.
        await b['exchange'].close();await b['transport'].close()
        b['host']=TransportHost(b['runtime'],budget_bytes=64*1024*1024,synthetic_only=True,limits=limits)
        b['transport']=Sidecar(BIN,b['host'])
        old_id=peer_id(b)
        b['info']=await b['transport'].start(secret=local_identity_secret(b['client'].app.state.credentials))
        assert peer_id(b)==old_id
        for node,other in ((a,b),(b,a)):
            await node['transport'].set_grants([Grant(peer_id(other),other['info']['address'],'pair-AB',node['runtime'].workspace,frozenset({'workspace-owner'}),True,True)])
        b['exchange']=Exchange(b['host'],b['transport']);resumed=[]
        b['exchange'].after_chunk=lambda group,value,index:resumed.append(index) if value==sha else None
        await b['exchange'].sync(peer_id(a))
        assert resumed==list(range(2,(len(raw)+limits['chunk_bytes']-1)//limits['chunk_bytes']))
        assert b['exchange'].metrics['blob_bytes']==len(raw)-2*limits['chunk_bytes']
        assert target.fetchone('SELECT content FROM learning_material_original WHERE version_id=?',(large['id'],))[0]==raw
        assert b['host'].db.fetchone('SELECT count(*) FROM sync_transport_cache')[0]==0


@pytest.mark.asyncio
async def test_large_group_manifest_uses_blob_with_negotiated_small_frames(tmp_path):
    from app.sync_transport import LIMITS
    limits={**LIMITS,'frame_bytes':4096,'batch_changes':2,'chunk_bytes':32768}
    async with network(tmp_path,limits=limits) as (a,b):
        with a['runtime'].source_units.operation():
            for index in range(24):a['client'].app.state.conversations.create_conversation(a['identity']['id'],title=f'Synthetic {index}')
        observed=[];handle=a['host'].handle
        def observe(*args,**kwargs):
            frames,raw=handle(*args,**kwargs);observed.extend(f['type'] for f in frames)
            return frames,raw
        a['host'].handle=observe
        await b['exchange'].sync(peer_id(a))
        assert 'group_manifest_blob' in observed
        assert b['runtime'].databases['main'].fetchone('SELECT count(*) FROM conversation')[0]==24
        assert b['host'].db.fetchone('SELECT count(*) FROM sync_transport_manifest')[0]==0


@pytest.mark.asyncio
async def test_handshake_scope_order_revocation_and_no_hash_oracle(tmp_path):
    async with network(tmp_path) as (a,b):
        aid=peer_id(a);connection=(await b['transport'].connect(aid))['connection_id']
        reply=await b['transport'].exchange(aid,[frame('frontier',dict(entries=[],next_page=None))])
        assert reply['frames'][0]['type']=='error'
        assert a['host'].db.fetchone('SELECT count(*) FROM sync_receive_group')[0]==0
        bad=b['host'].hello(aid);bad['data']['workspace_id']='not-this-workspace'
        reply=await b['transport'].exchange(aid,[bad])
        assert reply['frames'][0]['data']['code']=='sync_transport_hello_identity'
        bad=b['host'].hello(aid);bad['data']['capabilities']=[]
        reply=await b['transport'].exchange(aid,[bad])
        assert reply['frames'][0]['data']['code']=='sync_transport_capability'
        await b['exchange'].handshake(aid)
        reply=await b['transport'].exchange(aid,[frame('want_blob_manifest',dict(sha256='a'*64))])
        assert reply['frames'][0]['data']['code']=='sync_transport_blob_unavailable'
        await a['transport'].set_grants([])
        with pytest.raises(SyncStorageError):await b['exchange'].sync(aid)
        assert b['host'].status()['peers'][0]['error']=='sync_paused'
        assert a['host'].db.fetchone('SELECT count(*) FROM sync_transport_ack')[0]==0
        with pytest.raises(SyncStorageError,match='complete_capability_unavailable'):
            TransportHost(b['runtime'],budget_bytes=1024*1024)


@pytest.mark.asyncio
async def test_corrupt_chunk_and_staging_budget_do_not_ack_then_resume(tmp_path):
    async with network(tmp_path) as (a,b):
        _,_,run=completed_source(a['client'],a['identity'])
        original=b['transport'].exchange;bad_once=True
        async def corrupted(*args,**kwargs):
            nonlocal bad_once
            result=await original(*args,**kwargs)
            if bad_once and result['raw']:
                bad_once=False;result['raw']=bytes([result['raw'][0]^1])+result['raw'][1:]
            return result
        b['transport'].exchange=corrupted
        with pytest.raises(SyncStorageError,match='sync_blob_'):await b['exchange'].sync(peer_id(a))
        assert not b['host'].db.fetchone('SELECT 1 FROM ai_run WHERE id=?',(run['id'],))
        assert a['host'].db.fetchone('SELECT count(*) FROM sync_transport_ack')[0]==0
        b['transport'].exchange=original
        b['host'].stage_budget=1
        with pytest.raises(SyncStorageError,match='staging_budget'):await b['exchange'].sync(peer_id(a))
        assert a['host'].db.fetchone('SELECT count(*) FROM sync_transport_ack')[0]==0
        b['host'].stage_budget=32*1024*1024
        await b['exchange'].sync(peer_id(a))
        assert b['host'].db.fetchone('SELECT 1 FROM ai_run WHERE id=?',(run['id'],))
        assert a['host'].db.fetchone('SELECT count(*) FROM sync_transport_ack')[0]==1


@pytest.mark.asyncio
async def test_commit_notification_syncs_and_idle_runner_does_not_poll_business(tmp_path):
    async with network(tmp_path) as (a,b):
        for node in (a,b):node['exchange'].start()
        # Let the initial empty handshake settle, then change real source data.
        await asyncio.sleep(.3)
        chat=a['client'].app.state.conversations.create_conversation(a['identity']['id'],title='Automatic synthetic')['conversation']['id']
        for _ in range(100):
            if b['host'].db.fetchone('SELECT 1 FROM conversation WHERE id=?',(chat,)):break
            await asyncio.sleep(.05)
        else:pytest.fail('commit notification did not deliver the new group')
        await asyncio.sleep(.3)
        before=dict(b['exchange'].metrics)
        statements=[]
        b['host'].db.connection.set_trace_callback(statements.append)
        await asyncio.sleep(.3)
        b['host'].db.connection.set_trace_callback(None)
        assert b['exchange'].metrics==before
        assert not any('FROM conversation ' in sql for sql in statements)


@pytest.mark.asyncio
async def test_chunk_hash_manifest_is_paginated_without_rejecting_large_blob(tmp_path):
    from app.sync_transport import LIMITS
    limits={**LIMITS,'frame_bytes':4096,'chunk_bytes':1024}
    async with network(tmp_path,limits=limits) as (a,b):
        chat=a['client'].app.state.conversations.create_conversation(a['identity']['id'],title='Paged hashes')['conversation']['id']
        raw=b'SYNTHETIC CHUNKS\n'*8192
        material=a['client'].app.state.materials.create(a['identity'],'conversation',chat,title='Many chunks',content='Synthetic content',original=(raw,'chunks.txt','text/plain'))
        observed=[];handle=a['host'].handle
        def observe(*args,**kwargs):
            result=handle(*args,**kwargs)
            observed.extend(f['type'] for f in result[0])
            return result
        a['host'].handle=observe
        await b['exchange'].sync(peer_id(a))
        assert observed.count('blob_manifest_page')>1
        assert b['runtime'].databases['learning'].fetchone('SELECT content FROM learning_material_original WHERE version_id=?',(material['id'],))[0]==raw
