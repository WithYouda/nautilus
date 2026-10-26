"""Real source commands and remote fences share the business purge closure."""
from app.core.commands import StartSession,SaveTextArtifact,EndSession,PurgeArtifact
from app.learning_domain import DomainError
from app.sync_canonical import parse
from app.sync_restore import create_snapshot,binding,preview_restore
from test_sync_learning_stream import chain
from test_sync_receive import peer
from pathlib import Path
import sqlite3
from contextlib import ExitStack
import pytest


def artifact_history(runtime,identity):
    created=chain(runtime.databases['learning'],identity['id'],'source-purge')
    core,principal=created['core'],created['principal']
    with runtime.source_units.operation():
        session=core.execute(principal,StartSession(delegation_id=created['delegation'],expected_version=2),'start')
        artifact=core.execute(principal,SaveTextArtifact(session_id=session['id'],expected_version=3,content='SOURCE PURGE CANARY'),'save')
        core.execute(principal,EndSession(session_id=session['id'],disposition='ended',expected_version=4),'end')
    return created,artifact,session


def test_source_artifact_purge_validates_once_preserves_facts_and_scrubs_pair(tmp_path):
    with peer(tmp_path,'A') as (_,runtime,identity,_):
        created,artifact,session=artifact_history(runtime,identity)
        snapshot=create_snapshot(runtime,tmp_path/'snapshot')
        coordinator=runtime.purges
        preview=coordinator.preview_domain(identity,'artifact',artifact['id'])
        with pytest.raises(DomainError):
            coordinator.purge_domain(identity,'artifact',artifact['id'],lambda:created['core'].execute(
                created['principal'],PurgeArtifact(artifact_id=artifact['id'],expected_version=3,confirmation='PURGE'),'stale'),
                confirmed_digest=preview['digest'])
        assert coordinator.all_fences()==[] and runtime.gate.ready
        calls=[]
        def clear():
            calls.append(1)
            return created['core'].execute(created['principal'],PurgeArtifact(
                artifact_id=artifact['id'],expected_version=5,confirmation='PURGE'),'purge')
        result=coordinator.purge_domain(identity,'artifact',artifact['id'],clear,confirmed_digest=preview['digest'])
        assert calls==[1] and result['purge']['complete'] and runtime.gate.ready
        db=runtime.databases['learning']
        assert db.fetchone('SELECT status FROM learning_session WHERE id=?',(session['id'],))[0]=='ended'
        assert db.fetchone('SELECT content,purged_at FROM learning_raw_artifact WHERE artifact_id=?',(artifact['id'],))[0] is None
        assert db.fetchone("SELECT count(*) FROM learning_event WHERE event_type='artifact.purged'")[0]==1
        for store in runtime.stores.values():
            for encrypted, in store.db.fetchall('SELECT content_cipher FROM sync_payload'):
                assert b'SOURCE PURGE CANARY' not in store.cipher.open(encrypted)
        proofs=[parse(row[0].encode()) for row in db.fetchall('SELECT proof_json FROM sync_redaction')]
        assert any(p.get('replacement') for p in proofs)
        preview_restore(snapshot['manifest_path'],binding(runtime))
        for part in ('main','learning'):
            with sqlite3.connect(Path(snapshot['manifest_path']).parent/(part+'.sqlite3')) as c:
                for encrypted, in c.execute('SELECT content_cipher FROM sync_payload'):
                    assert b'SOURCE PURGE CANARY' not in runtime.stores[part].cipher.open(encrypted)
        with runtime.source_units.operation():
            created['core'].execute(created['principal'],StartSession(delegation_id=created['delegation'],expected_version=6),'new-session')


def transfer(source,target):
    group_ids=list(dict.fromkeys(row[0] for store in source.stores.values()
        for row in store.db.fetchall('SELECT group_id FROM sync_journal ORDER BY seq')))
    for group in group_ids:
        manifest,changes,blobs=source.receiver.export_group('C',group)
        target.receiver.receive_manifest('A',manifest)
        for proof in source.receiver._proofs(manifest,{'workspace-owner'}):
            target.receiver.receive_redaction('A',proof)
        for change in changes:target.receiver.receive_change('A',change)
        for sha,raw in blobs.items():target.receiver.receive_blob('A',group,sha,raw)
        target.receiver.apply(group)


def test_source_purge_existing_receiver_and_first_receiver_can_continue(tmp_path):
    with ExitStack() as stack:
        _,a,identity,_=stack.enter_context(peer(tmp_path/'a','A'))
        _,b,_,_=stack.enter_context(peer(tmp_path/'b','B'))
        _,c,_,_=stack.enter_context(peer(tmp_path/'c','C'))
        created,artifact,session=artifact_history(a,identity)
        transfer(a,b)
        preview=a.purges.preview_domain(identity,'artifact',artifact['id'])
        a.purges.purge_domain(identity,'artifact',artifact['id'],lambda:created['core'].execute(
            created['principal'],PurgeArtifact(artifact_id=artifact['id'],expected_version=5,confirmation='PURGE'),'purge'),
            confirmed_digest=preview['digest'])
        fence=a.purges.all_fences()[0]
        for target in (b,c):
            target.purges.accept(fence)
            transfer(a,target)
            assert target.databases['learning'].fetchone('SELECT content FROM learning_raw_artifact WHERE artifact_id=?',(artifact['id'],))[0] is None
            assert target.databases['learning'].fetchone('SELECT status FROM learning_session WHERE id=?',(session['id'],))[0]=='ended'
            assert target.databases['learning'].fetchone("SELECT count(*) FROM learning_event WHERE event_type='artifact.purged'")[0]==1
        with a.source_units.operation():
            fresh=created['core'].execute(created['principal'],StartSession(delegation_id=created['delegation'],expected_version=6),'fresh')
        transfer(a,b);transfer(b,c)
        assert c.databases['learning'].fetchone('SELECT status FROM learning_session WHERE id=?',(fresh['id'],))[0]=='running'


@pytest.mark.parametrize('boundary',['fence_durable','source_plan_committed'])
def test_source_purge_interruption_recovers_without_reexecuting_command(tmp_path,boundary):
    with peer(tmp_path,'A') as (_,runtime,identity,_):
        created,artifact,_=artifact_history(runtime,identity)
        preview=runtime.purges.preview_domain(identity,'artifact',artifact['id'])
        def stop(at):
            if at==boundary:raise RuntimeError('synthetic interruption')
        runtime.purges.fault=stop;runtime.source_units.fault=stop
        calls=[]
        def command():
            calls.append(1)
            return created['core'].execute(created['principal'],PurgeArtifact(
                artifact_id=artifact['id'],expected_version=5,confirmation='PURGE'),'purge')
        with pytest.raises(RuntimeError,match='synthetic interruption'):
            runtime.purges.purge_domain(identity,'artifact',artifact['id'],command,confirmed_digest=preview['digest'])
        assert not runtime.gate.ready and calls==[1]
        runtime.purges.fault=lambda _:None;runtime.source_units.fault=lambda _:None
        runtime.source_units.recover();runtime.purges.recover()
        assert runtime.gate.ready
        assert runtime.databases['learning'].fetchone('SELECT content FROM learning_raw_artifact WHERE artifact_id=?',(artifact['id'],))[0] is None
        preview=runtime.purges.preview_domain(identity,'artifact',artifact['id'])
        runtime.purges.purge_domain(identity,'artifact',artifact['id'],lambda:pytest.fail('No command replay'),confirmed_digest=preview['digest'])
        assert len(runtime.purges.all_fences())==1


@pytest.mark.asyncio
async def test_completed_verification_purge_preserves_completion_on_first_receiver(tmp_path):
    from test_learning_verifications import verification_service,CHALLENGE,PASS
    with peer(tmp_path/'a','A') as (_,a,identity,_),peer(tmp_path/'b','B') as (_,b,_,_):
        created=chain(a.databases['learning'],identity['id'],'verification-purge')
        session=created['core'].execute(created['principal'],StartSession(delegation_id=created['delegation'],expected_version=2),'session')
        service=verification_service(a.databases['learning'],[CHALLENGE,PASS])
        current=await service.start(identity,dict(action_id=created['action'],delegation_id=created['delegation'],session_id=session['id'],mode='ai_challenge'),'verification')
        current=await service.submit(identity,current['id'],dict(responses={'q1':'SYNTHETIC SUBMISSION CANARY'},request_key='answer',evidence_condition='independent'))
        current=await service.evaluate(identity,current['id'],current['latest_submission_id'],'evaluation')
        current=service.confirm(identity,current['id'],current['latest_submission_id'],current['evaluation']['id'])
        preview=a.purges.preview_domain(identity,'verification',current['id'])
        a.purges.purge_domain(identity,'verification',current['id'],lambda:service.purge(identity,current['id']),confirmed_digest=preview['digest'])
        b.purges.accept(a.purges.all_fences()[0])
        transfer(a,b)
        for runtime in (a,b):
            assert runtime.databases['learning'].fetchone('SELECT status FROM learning_action WHERE id=?',(created['action'],))[0]=='completed'
            assert runtime.databases['learning'].fetchone('SELECT purged_at FROM learning_verification WHERE id=?',(current['id'],))[0]
            for store in runtime.stores.values():
                for encrypted, in store.db.fetchall('SELECT content_cipher FROM sync_payload'):
                    assert b'SYNTHETIC SUBMISSION CANARY' not in store.cipher.open(encrypted)


def test_received_plan_fence_clears_old_inline_copy_keeps_goal_and_task_on_first_receiver(tmp_path):
    from test_learning_setup import setup_command
    from app.core.organization_commands import CreateModule,PurgePlanContent
    with peer(tmp_path/'a','A') as (client,a,identity,_),peer(tmp_path/'b','B') as (_,b,bi,_):
        learning=client.app.state.learning;core=learning.core;principal=learning.principal(identity)
        first=core.execute(principal,setup_command(plan_title='INLINE PLAN SECRET',plan_description='INLINE DESCRIPTION SECRET'),'legacy')
        core.execute(principal,CreateModule(plan_id=first['plan_id'],title='Retained module',description='',
            parent_module_id=None,expected_revision=0),'module')
        # A managed old copy can predate the plan's private-content format.
        # An installed workspace fence must still erase its inline wording.
        a.purges.accept(dict(purge_id='old-plan-fence',workspace_id=a.workspace,
            initiator_device_id=a.purges.ledger.device_id,target_roots=[dict(kind='plan_content',object_id=first['plan_id'])],
            closure_rule_version=1,confirmed_scope_digest='a'*64,target_devices=[a.purges.ledger.device_id],
            created_at='2026-10-26T08:00:00Z'))
        b.purges.accept(a.purges.all_fences()[0]);transfer(a,b)
        for runtime in (a,b):
            db=runtime.databases['learning']
            assert db.fetchone('SELECT title,description FROM learning_plan WHERE id=?',(first['plan_id'],))[:]==('内容已清除','')
            assert db.fetchone('SELECT title FROM learning_module WHERE plan_id=?',(first['plan_id'],))[0]=='Retained module'
            assert db.fetchone('SELECT 1 FROM learning_goal WHERE id=?',(first['goal_id'],))
            for encrypted, in db.fetchall('SELECT content_cipher FROM sync_payload'):
                assert b'INLINE PLAN SECRET' not in runtime.stores['learning'].cipher.open(encrypted)
