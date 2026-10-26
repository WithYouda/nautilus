"""Original group positions carry separately authorized safe history bytes."""
from copy import deepcopy
from contextlib import ExitStack
import hashlib

import pytest

from app.core.commands import CompleteLearningAction, EndSession, SaveTextArtifact, StartSession
from app.purge_content import erase
from app.sync_canonical import encode, parse, revision_id
from app.sync_history_redaction import prepare
from app import sync_history_store
from app.sync_learning_stream import stream_id
from app.sync_redaction import make_proof
from app.sync_storage import SyncStorageError
from test_sync_learning_stream import chain
from test_sync_receive import deliver, groups, peer


NOW = '2026-10-25T08:00:00Z'


def source_history(client, runtime, identity, *, mixed=False, complete=True):
    db=runtime.databases['learning']
    created=chain(db,identity['id'],'receiver-history')
    prefix=[runtime.receiver.export_group('B',group) for group in groups(runtime)]
    core,principal=created['core'],created['principal']
    with runtime.source_units.operation():
        session=core.execute(principal,StartSession(delegation_id=created['delegation'],expected_version=2),'history-start')
        artifact=core.execute(principal,SaveTextArtifact(session_id=session['id'],expected_version=3,content='ERASED HISTORY CANARY'),'history-artifact')
        core.execute(principal,EndSession(session_id=session['id'],disposition='ended',expected_version=4),'history-end')
        if complete:
            core.execute(principal,CompleteLearningAction(action_id=created['action'],delegation_id=created['delegation'],expected_version=5),'history-complete')
        if mixed:
            client.app.state.conversations.create_conversation(identity['id'],title='Surviving conversation')
    group=next(row[0] for row in db.fetchall('SELECT group_id FROM sync_journal ORDER BY seq DESC LIMIT 1'))
    manifest,changes,blobs=runtime.receiver.export_group('B',group)
    change=next(value for value in changes if value['revision']['kind']=='learning_stream' and value['revision']['object_id']==stream_id('action',created['action']))
    body=parse(blobs[change['revision']['payload']['sha256']])
    fence=dict(purge_id='history-fence',workspace_id=runtime.workspace,initiator_device_id=runtime.purges.ledger.device_id,
        target_roots=[dict(kind='learning_artifact',object_id=artifact['id'])],closure_rule_version=1,
        confirmed_scope_digest='a'*64,target_devices=[runtime.purges.ledger.device_id],created_at=NOW)
    # Source retains its original archive to construct the test's safe view.
    # It deliberately does not issue any source-side erased receipt.
    runtime.purges.ledger.accept_fence(fence)
    safe=prepare(runtime,fence,change['revision'],body)
    proof=make_proof(change,fence,manifest)
    proof.update(proof_version=2,replacement=dict(source_revision_id=change['revision_id'],revision=safe[0],source_revision=change['revision']))
    return dict(prefix=prefix,manifest=manifest,changes=changes,blobs=blobs,change=change,safe=safe,proof=proof,
                fence=fence,created=created,session=session,artifact=artifact)


def empty_target_fence(runtime,fence):
    """Controlled fixture: first check this never-seen target has no copy.

    This models completed checks on an empty holder, not production root purge.
    """
    root=fence['target_roots'][0]['object_id']
    assert runtime.databases['learning'].fetchone('SELECT 1 FROM learning_raw_artifact WHERE artifact_id=?',(root,)) is None
    for store in runtime.stores.values():
        assert store.db.fetchone('SELECT 1 FROM sync_lineage WHERE root_id=?',(root,)) is None
    runtime.purges.ledger.accept_fence(fence)
    for store in runtime.stores.values():
        with store.db.transaction() as c:
            c.execute('INSERT OR REPLACE INTO sync_purge_applied VALUES (?,?)',(fence['purge_id'],fence['confirmed_scope_digest']))
    runtime.purges.ledger.record_local_receipt(fence['purge_id'],'erased')


def stage(runtime,value,*,safe_bytes=True,proof=None,peer_id='A'):
    receiver=runtime.receiver;manifest=value['manifest']
    receiver.receive_manifest(peer_id,manifest)
    receiver.receive_redaction(peer_id,proof or value['proof'])
    for change in value['changes']:
        if change['revision_id']!=value['change']['revision_id']:
            receiver.receive_change(peer_id,change)
    for change in value['changes']:
        if change['revision_id']!=value['change']['revision_id']:
            descriptor=change['revision']['payload']
            receiver.receive_blob(peer_id,manifest['group_id'],descriptor['sha256'],value['blobs'][descriptor['sha256']])
    if safe_bytes:
        raw=encode(value['safe'][1])
        receiver.receive_blob(peer_id,manifest['group_id'],value['safe'][0]['payload']['sha256'],raw)


def prefix(runtime,value):
    for bundle in value['prefix']:
        deliver(runtime,bundle)
    empty_target_fence(runtime,value['fence'])


@pytest.mark.parametrize('source_metadata',[False,True])
def test_first_receiver_preserves_ended_completed_suffix_and_third_peer_forward(tmp_path,source_metadata):
    with ExitStack() as stack:
        a,source,identity,_=stack.enter_context(peer(tmp_path/'a','A'))
        _,target,_,_=stack.enter_context(peer(tmp_path/'b','B'))
        _,third,_,_=stack.enter_context(peer(tmp_path/'c','C'))
        value=source_history(a,source,identity)
        if not source_metadata:value['proof']['replacement'].pop('source_revision')
        for runtime in (target,third):prefix(runtime,value)
        stage(target,value)
        target.receiver.apply(value['manifest']['group_id'])
        db=target.databases['learning'];safe_id=revision_id(value['safe'][0])
        assert db.fetchone('SELECT status FROM learning_session WHERE id=?',(value['session']['id'],))[0]=='ended'
        assert db.fetchone('SELECT status FROM learning_action WHERE id=?',(value['created']['action'],))[0]=='completed'
        assert db.fetchone('SELECT content,purged_at FROM learning_raw_artifact WHERE artifact_id=?',(value['artifact']['id'],))[:]==(None,NOW)
        assert target.stores['learning'].heads('learning_stream',value['change']['revision']['object_id'])=={safe_id}
        assert target.receiver._lookup(value['change']['revision_id'],{})[0]==value['safe'][0]
        forwarded=target.receiver.export_group('C',value['manifest']['group_id'])
        survivors=[change for change in value['changes'] if change!=value['change']]
        assert forwarded[0]==value['manifest'] and forwarded[1]==survivors
        assert set(forwarded[2])=={value['safe'][0]['payload']['sha256'],*(change['revision']['payload']['sha256'] for change in survivors)}
        stage(third,{**value,'changes':forwarded[1],'blobs':forwarded[2]},peer_id='B')
        third.receiver.apply(value['manifest']['group_id'])
        for runtime in (target,third):
            row=runtime.databases['learning'].fetchone('SELECT change_digest,change_cipher FROM sync_journal WHERE actor_id=? AND partition=? AND seq=?',
                (value['change']['actor_id'],'learning',value['change']['seq']))
            assert row[0]==value['manifest']['members'][value['proof']['group_member_index']]['change_digest'] and row[1]==b''
            with pytest.raises(SyncStorageError,match='blob_unauthorized'):
                runtime.receiver.export_blob('A',value['manifest']['group_id'],value['change']['revision']['payload']['sha256'])


def test_proof_one_waits_for_upgrade_and_missing_or_corrupt_safe_bytes_never_apply(tmp_path):
    with peer(tmp_path/'a','A') as (client,source,identity,_), peer(tmp_path/'b','B') as (_,target,_,_):
        value=source_history(client,source,identity)
        prefix(target,value)
        legacy={key:item for key,item in value['proof'].items() if key not in {'proof_version','replacement'}}
        stage(target,value,safe_bytes=False,proof=legacy)
        with pytest.raises(SyncStorageError,match='history_replacement_required'):
            target.receiver.apply(value['manifest']['group_id'])
        target.receiver.receive_redaction('A',value['proof'])
        with pytest.raises(SyncStorageError,match='incomplete_payloads'):
            target.receiver.apply(value['manifest']['group_id'])
        with pytest.raises(SyncStorageError,match='blob_mismatch'):
            target.receiver.receive_blob('A',value['manifest']['group_id'],value['safe'][0]['payload']['sha256'],b'{}')
        assert target.receiver.frontier('A','learning')['applied']<value['change']['seq']
        assert target.databases['learning'].fetchone('SELECT 1 FROM learning_session WHERE id=?',(value['session']['id'],)) is None
        stage(target,value)
        target.receiver.apply(value['manifest']['group_id'])
        target.receiver.receive_redaction('A',legacy)
        assert target.receiver.export_group('C',value['manifest']['group_id'])[2]


@pytest.mark.parametrize('boundary',['receive_planned','receive_partition_main','receive_partition_learning'])
def test_mixed_history_group_recovery_projects_before_publishing_all_cursors(tmp_path,boundary):
    with peer(tmp_path/'a','A') as (client,source,identity,_), peer(tmp_path/'b','B') as (_,target,_,options):
        value=source_history(client,source,identity,mixed=True)
        prefix(target,value);stage(target,value)
        class Cut(Exception):pass
        def cut(at):
            if at==boundary:raise Cut()
        target.receiver.fault=cut
        with pytest.raises(Cut):target.receiver.apply(value['manifest']['group_id'])
        assert not target.gate.ready
        target.receiver.fault=lambda _:None
        target.receiver.recover()
        assert target.gate.ready
        assert target.databases['main'].fetchone("SELECT 1 FROM conversation WHERE title='Surviving conversation'")
        assert target.databases['learning'].fetchone('SELECT status FROM learning_session WHERE id=?',(value['session']['id'],))[0]=='ended'
        for member in value['manifest']['members']:
            pos=member['position']
            assert target.receiver.frontier(pos['stream']['actor_id'],pos['stream']['partition'])['applied']>=pos['seq']


def test_normal_successor_can_stage_before_safe_parent_applies_and_new_session_survives(tmp_path):
    with peer(tmp_path/'a','A') as (client,source,identity,_), peer(tmp_path/'b','B') as (_,target,_,_):
        value=source_history(client,source,identity,complete=False)
        prefix(target,value);stage(target,value)
        db=source.databases['learning'];created=value['created']
        with source.internal(),db.transaction() as c:
            erase(c,identity['id'],'artifact',value['artifact']['id'],NOW)
            sync_history_store.store(source,c,value['proof'],value['safe'][1],identity['id'],replace_head=True)
        cutoff=max(change['seq'] for change in value['changes'] if change['partition']=='learning')
        session=created['core'].execute(created['principal'],StartSession(delegation_id=created['delegation'],expected_version=5),'next-start')
        later_groups=list(dict.fromkeys(row[0] for row in db.fetchall('SELECT group_id FROM sync_journal WHERE actor_id=? AND seq>? ORDER BY seq',('A',cutoff))))
        later=[source.receiver.export_group('B',group) for group in later_groups]
        # Admission retains an unfenced child while its separately transferred
        # safe parent is not indexed yet. Projection still requires that parent.
        for bundle in later:deliver(target,bundle,apply=False)
        with pytest.raises(SyncStorageError,match='dependency_missing|continuation_parent_unavailable'):
            target.receiver.apply(later[0][0]['group_id'])
        target.receiver.apply(value['manifest']['group_id'])
        for bundle in later:target.receiver.apply(bundle[0]['group_id'])
        assert target.databases['learning'].fetchone('SELECT status,execution_device_id FROM learning_session WHERE id=?',(session['id'],))[:]==('running','device-A')
        assert target.databases['learning'].fetchone('SELECT content FROM learning_raw_artifact WHERE artifact_id=?',(value['artifact']['id'],))[0] is None
        forged=deepcopy(value['change'])
        forged['revision']=value['safe'][0];forged['revision_id']=revision_id(forged['revision'])
        with pytest.raises(SyncStorageError,match='unsupported_change'):
            target.receiver.receive_change('A',forged)


@pytest.mark.asyncio
async def test_real_sidecar_safe_history_successor_and_third_peer_forward(tmp_path):
    from app.core.learning import LearningCore
    from app.learning_domain import Principal
    from test_sync_transport_e2e import network, peer_id

    # The separate fixture author keeps its original bytes and never claims
    # erasure. Network A is a first receiver of only the authorized safe view.
    with peer(tmp_path/'origin','origin') as (client,author,identity,_):
        value=source_history(client,author,identity,complete=False,mixed=True)
        async with network(tmp_path/'network',('A','B','C'),edges=(('A','B'),('B','C'))) as (a,b,c):
            source=a['runtime'];sender=peer_id(b)
            for manifest,changes,blobs in value['prefix']:
                source.receiver.receive_manifest(sender,manifest)
                for change in changes:source.receiver.receive_change(sender,change)
                for sha,raw in blobs.items():source.receiver.receive_blob(sender,manifest['group_id'],sha,raw)
                source.receiver.apply(manifest['group_id'])
            for node in (a,b,c):empty_target_fence(node['runtime'],value['fence'])
            stage(source,value,peer_id=sender)
            source.receiver.apply(value['manifest']['group_id'])
            wire=[]
            for node in (a,b):
                handle=node['host'].handle
                def observe(*args,_handle=handle,**kwargs):
                    result=_handle(*args,**kwargs)
                    wire.extend(proof for response in result[0] if response['type']=='redacted_range'
                                for proof in response['data']['entries'])
                    return result
                node['host'].handle=observe
            await b['exchange'].sync(peer_id(a))
            assert b['runtime'].databases['learning'].fetchone('SELECT status FROM learning_session WHERE id=?',
                (value['session']['id'],))[0]=='ended'
            core=LearningCore(source.databases['learning'])
            later=core.execute(Principal.user(a['identity']['id']),StartSession(
                delegation_id=value['created']['delegation'],expected_version=5),'wire-next-start')
            await b['exchange'].sync(peer_id(a))
            await c['exchange'].sync(peer_id(b))
            assert len(wire)==2
            assert all(proof['replacement']['source_revision']==value['change']['revision'] for proof in wire)
            for node in (a,b,c):
                runtime=node['runtime'];db=runtime.databases['learning']
                assert db.fetchone('SELECT status,execution_device_id FROM learning_session WHERE id=?',
                    (later['id'],))[:]==('running','' if node is a else 'device-A')
                assert db.fetchone('SELECT content,purged_at FROM learning_raw_artifact WHERE artifact_id=?',
                    (value['artifact']['id'],))[:]==(None,NOW)
                row=db.fetchone('SELECT change_digest,change_cipher FROM sync_journal WHERE actor_id=? AND partition=? AND seq=?',
                    (value['change']['actor_id'],'learning',value['change']['seq']))
                assert row[:]==(value['manifest']['members'][value['proof']['group_member_index']]['change_digest'],b'')
                assert runtime.receiver.frontier('origin','learning')['applied']>=value['change']['seq']
                for store in runtime.stores.values():
                    assert all(b'ERASED HISTORY CANARY' not in store.cipher.open(row[0])
                               for row in store.db.fetchall('SELECT content_cipher FROM sync_payload'))
            assert author.databases['learning'].fetchone('SELECT content FROM learning_raw_artifact WHERE artifact_id=?',
                (value['artifact']['id'],))[0]=='ERASED HISTORY CANARY'
            assert not author.purges.ledger.receipts(value['fence']['purge_id'])


@pytest.mark.asyncio
async def test_applied_group_retries_safe_payload_after_interrupted_upgrade(tmp_path):
    from types import SimpleNamespace
    from app.sync_exchange import Exchange
    from app.sync_transport import frame

    with peer(tmp_path/'a','A') as (client,source,identity,_),peer(tmp_path/'b','B') as (_,target,_,_):
        value=source_history(client,source,identity)
        prefix(target,value)
        legacy_metadata=deepcopy(value['proof'])
        legacy_metadata['replacement'].pop('source_revision')
        stage(target,value,proof=legacy_metadata)
        target.receiver.apply(value['manifest']['group_id'])
        # Model an applied group's new proof being durable while its separately
        # authorized archive download is interrupted. Business facts stay safe.
        with target.internal(),target.databases['learning'].transaction() as connection:
            connection.execute('DELETE FROM sync_payload_use WHERE sha256=?',(value['safe'][0]['payload']['sha256'],))
            connection.execute('DELETE FROM sync_payload WHERE sha256=?',(value['safe'][0]['payload']['sha256'],))
        host=SimpleNamespace(runtime=target,receiver=target.receiver,limits={'batch_changes':128})
        exchange=Exchange(host,None)
        async def rpc(*_args):
            return dict(frames=[frame('redacted_range',dict(entries=[value['proof']]))],raw=None)
        async def manifest(*_args):return None
        attempts=[]
        class Cut(Exception):pass
        async def blob(_peer,_connection,group,payload):
            attempts.append(payload)
            if len(attempts)==1:raise Cut()
            target.receiver.receive_blob('A',group,payload['sha256'],encode(value['safe'][1]))
        exchange._rpc=rpc;exchange._manifest=manifest;exchange._blob=blob
        change=value['change'];stream=dict(actor_id=change['actor_id'],partition=change['partition'])
        with pytest.raises(Cut):
            await exchange._range('A','connection',stream,change['seq'],change['seq'])
        await exchange._range('A','connection',stream,change['seq'],change['seq'])
        assert len(attempts)==2
        assert target.receiver._archived_safe(value['proof'])==value['safe'][1]
