"""100k shared positions, not 100k business bodies or an Android benchmark.

The controlled fixture repeats one already validated conversation revision at
distinct legal journal positions/groups. Each Change and immutable manifest has
its real canonical digest; both stores retain their own encrypted metadata and
reference the one existing payload. This seeds agreed metadata, not user history
or real peer receipts, and does not measure baseline ingestion throughput.
"""
from collections import Counter
from contextlib import contextmanager
import asyncio
import json
import re
from time import perf_counter

import pytest

from app.sync_canonical import encode,parse
from app.sync_storage import PayloadCipher, _hash, validate_sync_schema
from app.sync_transport import frame_size
from test_sync_capture import records
from test_sync_transport_e2e import network, peer_id


POSITIONS=100000


def seed_shared_positions(node,template,count):
    runtime=node['runtime'];store=runtime.stores['main'];db=store.db
    first=db.fetchone('SELECT max(seq)+1 FROM sync_journal WHERE actor_id=? AND partition=?',('A','main'))[0]
    revision=template['revision'];rid=template['revision_id'];payload=revision['payload']
    revision_cipher=db.fetchone('SELECT revision_cipher FROM sync_revision WHERE revision_id=?',(rid,))[0]
    with runtime.internal(),db.transaction(immediate=True) as c:
        journal=[];groups=[];uses=[]
        for seq in range(first,count+1):
            group='scale-history-'+str(seq)
            change=template|dict(actor_id='A',partition='main',seq=seq,group_id=group)
            digest=_hash(b'nautilus/change/3\0',change)
            manifest=dict(workspace_id=runtime.workspace,group_id=group,
                members=[dict(position=dict(stream=dict(actor_id='A',partition='main'),seq=seq),
                    revision_id=rid,change_digest=digest)],required_payloads=[payload])
            plan=_hash(b'nautilus/receive-manifest/3\0',manifest)
            journal.append(('A','main',seq,group,rid,digest,store.cipher.seal(encode(change)),1))
            groups.append((group,plan,store.cipher.seal(encode(dict(manifest=manifest,receive_only=True))),'published'))
            uses.append((group,payload['sha256'],rid,revision_cipher,1))
            if len(journal)==1000 or seq==count:
                c.executemany('INSERT INTO sync_journal VALUES (?,?,?,?,?,?,?,?)',journal)
                c.executemany('INSERT INTO sync_group VALUES (?,?,?,?)',groups)
                c.executemany('INSERT INTO sync_payload_use VALUES (?,?,?,?,?)',uses)
                journal.clear();groups.clear();uses.clear()
        if runtime.actor=='A':
            c.execute("UPDATE sync_identity SET next_seq=? WHERE partition='main'",(count+1,))
        else:
            c.execute("INSERT INTO sync_cursor(actor_id,partition,received,applied) VALUES ('A','main',?,?) ON CONFLICT(actor_id,partition) DO UPDATE SET received=excluded.received,applied=excluded.applied",
                (count,count))
    assert db.fetchone("SELECT count(*) FROM sync_journal WHERE actor_id='A' AND partition='main'")[0]==count


@contextmanager
def audit(nodes,monkeypatch):
    results={node['name']:dict(sql_statements=0,selects=0,business_selects=0,business_tables=Counter(),payload_reads=0,
        vm_steps_approx=0,decryptions=0,payload_decryptions=0) for node in nodes}
    names={};cipher_nodes={}
    for node in nodes:
        runtime=node['runtime'];name=node['name']
        for part,db in runtime.databases.items():
            names[name,part]={value[0] for value in db.fetchall("SELECT name FROM sqlite_master WHERE type='table'") if not value[0].startswith('sync_')}
        for store in runtime.stores.values():cipher_nodes[id(store.cipher)]=name
    original=PayloadCipher.open
    def decrypt(cipher,value):
        name=cipher_nodes.get(id(cipher))
        decoded=original(cipher,value)
        if name:
            results[name]['decryptions']+=1
            try:body=parse(decoded)
            except (ValueError,UnicodeError):body=None
            if type(body) is dict and 'owner_id' in body:results[name]['payload_decryptions']+=1
        return decoded
    with monkeypatch.context() as patch:
        patch.setattr(PayloadCipher,'open',decrypt)
        for node in nodes:
            name=node['name']
            for part,db in node['runtime'].databases.items():
                business=names[name,part]
                def trace(sql,_name=name,_business=business):
                    results[_name]['sql_statements']+=1
                    if sql.lstrip().upper().startswith('SELECT'):
                        results[_name]['selects']+=1
                        tables=re.findall(r'\b(?:FROM|JOIN)\s+(?:\w+\.)?["`\[]?(\w+)',sql,re.I)
                        if 'content_cipher' in sql.lower() and {'sync_payload','sync_receive_blob'}&set(tables):
                            results[_name]['payload_reads']+=1
                        if set(tables)&_business:
                            results[_name]['business_selects']+=1
                            results[_name]['business_tables'].update(set(tables)&_business)
                def progress(_name=name):
                    results[_name]['vm_steps_approx']+=1000
                    return 0
                db.connection.set_trace_callback(trace)
                db.connection.set_progress_handler(progress,1000)
        try:yield results
        finally:
            for node in nodes:
                for db in node['runtime'].databases.values():
                    db.connection.set_trace_callback(None);db.connection.set_progress_handler(None,0)


def wire_counter():
    return dict(frames_out=Counter(),frames_in=Counter(),protocol_bytes=0,raw_bytes=0,change_groups=set(),manifest_groups=set())


def wire_summary(value):
    return {key:(len(item) if isinstance(item,set) else dict(item) if isinstance(item,Counter) else item) for key,item in value.items()}


@pytest.mark.asyncio
async def test_shared_100000_positions_idle_is_metadata_only_and_one_real_change_transfers_one_group(tmp_path,monkeypatch,record_property):
    async with network(tmp_path) as (a,b):
        chat=a['client'].app.state.conversations.create_conversation(a['identity']['id'],title='Scale baseline')['conversation']['id']
        await b['exchange'].sync(peer_id(a))
        template=records(a['runtime'],'main','conversation')[-1]
        for node in (a,b):
            for store in node['runtime'].stores.values():
                assert len(validate_sync_schema(store.db.connection))==44
                assert store.db.fetchone('SELECT max(version) FROM sync_schema_version')[0]==15
        started=perf_counter()
        # CPU-heavy setup must not starve the live sidecars' IPC event loop.
        for node in (a,b):await asyncio.to_thread(seed_shared_positions,node,template,POSITIONS)
        setup_seconds=perf_counter()-started
        sample='scale-history-'+str(POSITIONS)
        assert a['runtime'].receiver.export_group(peer_id(b),sample)==b['runtime'].receiver.export_group(peer_id(a),sample)
        assert a['runtime'].databases['main'].fetchone('SELECT count(*) FROM conversation')[0]==1
        assert b['runtime'].databases['main'].fetchone('SELECT count(*) FROM conversation')[0]==1
        assert b['runtime'].receiver.frontier('A','main')['applied']==POSITIONS
        await verify_idle_delta(a,b,chat,monkeypatch,record_property,setup_seconds)


async def verify_idle_delta(a,b,chat,monkeypatch,record_property,setup_seconds=None):
    """Also usable to resume the unchanged, already-built metadata fixture."""
    for node in (a,b):
        assert node["runtime"].databases["main"].fetchone("SELECT count(*) FROM sync_journal WHERE actor_id='A' AND partition='main'")[0]==POSITIONS
    active_wire=[wire_counter()]
    actual_exchange=b['transport'].exchange
    async def exchange(peer,frames,raw=None):
        counter=active_wire[0]
        counter['protocol_bytes']+=sum(frame_size(frame) for frame in frames)
        counter['raw_bytes']+=len(raw) if raw else 0
        counter['frames_out'].update(frame['type'] for frame in frames)
        result=await actual_exchange(peer,frames,raw)
        counter['protocol_bytes']+=sum(frame_size(frame) for frame in result['frames'])
        counter['raw_bytes']+=len(result['raw']) if result['raw'] else 0
        counter['frames_in'].update(frame['type'] for frame in result['frames'])
        for frame in result['frames']:
            if frame['type']=='change_batch':counter['change_groups'].update(item['group_id'] for item in frame['data']['changes'])
            if frame['type']=='group_manifest':counter['manifest_groups'].add(frame['data']['group_id'])
        return result
    monkeypatch.setattr(b['transport'],'exchange',exchange)
    before=dict(b['exchange'].metrics)
    with audit((a,b),monkeypatch) as idle:
        started=perf_counter();await b['exchange'].sync(peer_id(a));idle_seconds=perf_counter()-started
    assert b['exchange'].metrics==before
    assert all(value['business_selects']==value['payload_reads']==value['payload_decryptions']==0
        and value['decryptions']<POSITIONS for value in idle.values()),idle
    assert not active_wire[0]['change_groups'] and not active_wire[0]['manifest_groups'] and active_wire[0]['raw_bytes']==0
    idle_wire=wire_summary(active_wire[0])
    started=perf_counter()
    a['client'].app.state.conversations.rename_conversation(a['identity']['id'],chat,'One actual change after shared metadata')
    edit_seconds=perf_counter()-started
    newest=a['runtime'].export_range('main',POSITIONS+1,POSITIONS+1)[0]
    assert newest['seq']==POSITIONS+1
    active_wire[0]=wire_counter()
    with audit((a,b),monkeypatch) as delta:
        started=perf_counter();await b['exchange'].sync(peer_id(a));delta_seconds=perf_counter()-started
    assert b['exchange'].metrics['changes']-before['changes']==1
    assert b['exchange'].metrics['groups_applied']-before['groups_applied']==1
    assert active_wire[0]['change_groups']==active_wire[0]['manifest_groups']=={newest['group_id']}
    assert b['runtime'].databases['main'].fetchone('SELECT title FROM conversation WHERE id=?',(chat,))[0]=='One actual change after shared metadata'
    assert b['runtime'].receiver.frontier('A','main')['applied']==POSITIONS+1
    result=dict(positions=POSITIONS,namespace=15,metadata_tables=44,fixture_seed_seconds=round(setup_seconds,6) if setup_seconds is not None else None,fixture_reused=setup_seconds is None,
        source_edit_seconds=round(edit_seconds,6),idle=dict(seconds=round(idle_seconds,6),sql=idle,wire=idle_wire),
        one_change=dict(seconds=round(delta_seconds,6),sql=delta,wire=wire_summary(active_wire[0]),
            changes=b['exchange'].metrics['changes']-before['changes'],groups=b['exchange'].metrics['groups_applied']-before['groups_applied']))
    record_property('metadata_scale',json.dumps(result,sort_keys=True))
    print('S4_METADATA_SCALE '+json.dumps(result,sort_keys=True))
    return result
