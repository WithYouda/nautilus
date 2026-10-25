"""Current-service capture -> durable receive -> SQL projection, synthetic only."""
from contextlib import contextmanager, ExitStack
from copy import deepcopy
import hashlib

import pytest

from app.sync_capture import CaptureRuntime
from app.sync_canonical import encode, revision_id
from app.sync_storage import SyncStorageError, _hash
from app.sync_keys import load_payload_cipher
from test_ai_conversations import authorize, configure_provider, identity_id, make_client, streaming_handler
from test_sync_capture import completed_source, records
from test_sync_projection import conversation, revision


@contextmanager
def peer(path, actor):
    from app.main import create_app
    from test_ai_conversations import build_settings
    from fastapi.testclient import TestClient
    import httpx
    options={}
    def bind(materials,gate,identity):
        options.update(workspace_id='synthetic-workspace',actor_id=actor,device_id='device-'+actor,
                       owner_mapping={identity['id']:'workspace-owner'},cipher=load_payload_cipher(materials.conversations.credentials),
                       receive_authorizer=lambda workspace,device: {'workspace-owner'} if workspace=='synthetic-workspace' and device in {'A','B','C'} else set())
        return CaptureRuntime(materials,gate=gate,**options)
    app=create_app(build_settings(path),provider_transport=httpx.MockTransport(streaming_handler),sync_runtime_factory=bind)
    with TestClient(app) as client:
        authorize(client);configure_provider(client)
        runtime=client.app.state.sync_capture
        try:
            yield client,runtime,client.app.state.auth.ensure_local_identity(),options
        finally:
            runtime.close()


def deliver(target,bundle,*,apply=True):
    manifest,changes,blobs=bundle
    target.receiver.receive_manifest('A',manifest)
    for change in reversed(changes):
        target.receiver.receive_change('A',change)
    for sha,raw in blobs.items():
        target.receiver.receive_blob('A',manifest['group_id'],sha,raw)
    if apply:
        target.receiver.apply(manifest['group_id'])


def groups(runtime):
    result=[]
    for partition in ('main','learning'):
        result.extend((ch['seq'],partition,ch['group_id']) for ch in runtime.export_range(partition,1,99999))
    # Dependency order is handled by the test caller where cross-store sources
    # were authored in different commits.
    return list(dict.fromkeys(g for _,_,g in result))


def bundle_for(runtime,partition,kind):
    return runtime.receiver.export_group('B',records(runtime,partition,kind)[-1]['group_id'])


def synthetic_bundle(title='Synthetic', seq=1, *, parents=(), group=None, actor='A', object_id='chat'):
    body=conversation(object_id);body['title']=title
    r=revision('conversation',body);r['parents']=list(parents)
    ch=dict(actor_id=actor,partition='main',seq=seq,group_id=group or f'group-{actor}-{seq}',revision_id=revision_id(r),revision=r)
    manifest=dict(workspace_id='synthetic-workspace',group_id=ch['group_id'],members=[dict(position=dict(stream=dict(actor_id=actor,partition='main'),seq=seq),revision_id=ch['revision_id'],change_digest=_hash(b'nautilus/change/3\0',ch))],required_payloads=[r['payload']])
    return manifest,[ch],{r['payload']['sha256']:encode(body)}


def test_current_capture_answer_original_postprocessing_and_third_peer_forward(tmp_path):
    with ExitStack() as stack:
        a,ar,ai,_=stack.enter_context(peer(tmp_path/'a','A'))
        b,br,bi,_=stack.enter_context(peer(tmp_path/'b','B'))
        c,cr,ci,_=stack.enter_context(peer(tmp_path/'c','C'))
        chat,material,run=completed_source(a,ai)
        pending=[ar.receiver.export_group('B',group) for group in groups(ar)]
        batches=[]
        while pending:
            progress=False
            for batch in pending[:]:
                try:
                    deliver(br,batch)
                except SyncStorageError as error:
                    if 'dependency_missing' in str(error):
                        continue
                    raise
                batches.append(batch);pending.remove(batch);progress=True
            assert progress
        for batch in batches:
            forwarded=br.receiver.export_group('C',batch[0]['group_id'])
            assert forwarded==batch
            deliver(cr,forwarded)
            deliver(cr,forwarded)
        for client,runtime,identity in ((b,br,bi),(c,cr,ci)):
            assert client.app.state.database.fetchone('SELECT content FROM message WHERE id=?',(run['response_message_id'],))[0]=='ERASABLE ANSWER'
            assert client.app.state.materials.db.fetchone('SELECT content FROM learning_material_original WHERE version_id=?',(material['id'],))[0]==b'ERASABLE ORIGINAL'
            assert client.app.state.database.fetchone('SELECT identity_id,provider_profile_id,credential_version FROM ai_run WHERE id=?',(run['id'],))[:] == (identity['id'],None,None)
            assert all(store.next_seq()==1 for store in runtime.stores.values())
            assert client.app.state.database.fetchone("SELECT count(*) FROM ai_run WHERE status IN ('queued','running')")[0]==0
        a.app.state.conversations.record_help_display(ai['id'],chat,run['response_message_id'],9)
        later=bundle_for(ar,'main','ordinary_answer')
        deliver(br,later)
        deliver(cr,br.receiver.export_group('C',later[0]['group_id']))
        assert 'help_display' in c.app.state.conversations.owned_run(ci['id'],run['id'])['config_snapshot_json']
        assert cr.stores['main'].next_seq()==1
        # Applied inbox no longer retains payload-bearing envelope; existing
        # material purge also erases received copies and forwarding bodies.
        result=b.app.state.materials.purge(bi,material['material_id'])
        assert result['purge']['status']=='complete'
        assert br.gate.ready
        material_batch=next(batch for batch in batches if any(ch['revision']['kind']=='material_version' for ch in batch[1]))
        with pytest.raises(SyncStorageError,match='unavailable|redaction'):
            br.receiver.export_group('C',material_batch[0]['group_id'])
        deliver(br,material_batch)  # same applied position cannot resurrect bytes
        assert b.app.state.materials.db.fetchone('SELECT content FROM learning_material_original WHERE version_id=?',(material['id'],))[0] is None


def test_received_and_applied_holes_and_repeated_delivery(tmp_path):
    with peer(tmp_path,'B') as (_,runtime,_,_):
        later=synthetic_bundle(seq=2,object_id='later')
        deliver(runtime,later,apply=False)
        assert runtime.receiver.frontier('A','main')==dict(received=0,applied=0,ranges=[dict(phase='received',first_seq=2,last_seq=2)])
        runtime.receiver.apply(later[0]['group_id'])
        assert runtime.receiver.frontier('A','main')['applied']==0
        deliver(runtime,synthetic_bundle(seq=1))
        assert runtime.receiver.frontier('A','main')==dict(received=2,applied=2,ranges=[])
        deliver(runtime,later)
        assert runtime.stores['main'].db.fetchone('SELECT count(*) FROM sync_journal')[0]==2


def test_same_position_different_bytes_quarantines_durably(tmp_path):
    with peer(tmp_path,'B') as (_,runtime,_,_):
        deliver(runtime,synthetic_bundle())
        other=synthetic_bundle('Different',group='other')
        with pytest.raises(SyncStorageError,match='sequence_collision'):
            runtime.receiver.receive_change('A',other[1][0])
        with pytest.raises(SyncStorageError,match='quarantined'):
            runtime.receiver.frontier('A','main')
        with runtime.internal():
            assert runtime.stores['main'].db.fetchone('SELECT quarantined FROM sync_cursor')[0]==1
        assert runtime.gate.ready


def test_concurrent_revision_preserves_local_choice_and_causal_update_uses_parent(tmp_path):
    with peer(tmp_path,'B') as (client,runtime,_,_):
        base=synthetic_bundle()
        deliver(runtime,base)
        aid=base[1][0]['revision_id']
        child=synthetic_bundle('Causal',seq=2,parents=[aid])
        deliver(runtime,child)
        other=synthetic_bundle('Different device clock 2099',actor='C',seq=1,parents=[aid])
        deliver(runtime,other)
        assert client.app.state.database.fetchone("SELECT title FROM conversation WHERE id='chat'")[0]=='Causal'
        assert runtime.stores['main'].heads('conversation','chat')=={child[1][0]['revision_id'],other[1][0]['revision_id']}
        with pytest.raises(SyncStorageError,match='conflict_resolution_required'):
            with client.app.state.database.transaction() as conn:
                conn.execute("UPDATE conversation SET title='Silent resolution' WHERE id='chat'")
        assert client.app.state.database.fetchone("SELECT title FROM conversation WHERE id='chat'")[0]=='Causal'


def test_missing_blob_and_parent_leave_business_and_applied_untouched(tmp_path):
    with peer(tmp_path,'B') as (client,runtime,_,_):
        batch=synthetic_bundle(parents=['1'*64])
        manifest,changes,blobs=batch
        runtime.receiver.receive_manifest('A',manifest)
        runtime.receiver.receive_change('A',changes[0])
        with pytest.raises(SyncStorageError,match='incomplete_payloads'):
            runtime.receiver.apply(manifest['group_id'])
        for sha,raw in blobs.items():
            with pytest.raises(SyncStorageError,match='blob_mismatch'):
                runtime.receiver.receive_blob('A',manifest['group_id'],sha,b'wrong')
            runtime.receiver.receive_blob('A',manifest['group_id'],sha,raw)
        with pytest.raises(SyncStorageError,match='dependency_missing'):
            runtime.receiver.apply(manifest['group_id'])
        assert runtime.gate.ready
        assert client.app.state.database.fetchone('SELECT count(*) FROM conversation')[0]==0
        assert runtime.receiver.frontier('A','main')['applied']==0


@pytest.mark.parametrize('bad', ['peer','workspace','owner','kind','schema','local_actor','extra_field'])
def test_authorization_and_supported_contract_gate(tmp_path,bad):
    with peer(tmp_path,'B') as (_,runtime,_,_):
        manifest,changes,blobs=synthetic_bundle()
        ch=changes[0]
        if bad=='peer':
            with pytest.raises(SyncStorageError,match='unauthorized_peer'):
                runtime.receiver.receive_manifest('unknown',manifest)
            return
        if bad=='workspace':manifest['workspace_id']='other'
        if bad=='local_actor':manifest['members'][0]['position']['stream']['actor_id']='B'
        if bad=='extra_field':manifest['private_extra']='secret'
        if bad in {'workspace','local_actor','extra_field'}:
            with pytest.raises((SyncStorageError,ValueError)):
                runtime.receiver.receive_manifest('A',manifest)
            return
        if bad=='kind':ch['revision']['kind']='unimplemented'
        if bad=='schema':ch['revision']['schema_version']=99
        if bad=='owner':
            body=conversation();body['owner_id']='other-owner'
            raw=encode(body);ch['revision']['payload']=dict(sha256=hashlib.sha256(raw).hexdigest(),byte_length=len(raw),codec='json')
            blobs={ch['revision']['payload']['sha256']:raw};manifest['required_payloads']=[ch['revision']['payload']]
        ch['revision_id']=revision_id(ch['revision'])
        manifest['members'][0]['revision_id']=ch['revision_id'];manifest['members'][0]['change_digest']=_hash(b'nautilus/change/3\0',ch)
        with pytest.raises(SyncStorageError,match='unsupported_change|owner_unauthorized'):
            deliver(runtime,(manifest,changes,blobs))
        assert runtime.gate.ready


def mixed_bundle():
    from test_sync_projection import material
    manifest,changes,blobs=synthetic_bundle()
    raw=b'SYNTHETIC CROSS-STORE ORIGINAL'
    body=material(raw=raw)
    r=revision('material_version',body)
    r['refs']=[dict(kind='conversation',object_id='chat',revision_id=changes[0]['revision_id'],role='organization')]
    r['lineage']=[dict(kind='material_root',object_id=body['material_id'])]
    ch=dict(actor_id='A',partition='learning',seq=1,group_id=manifest['group_id'],revision_id=revision_id(r),revision=r)
    changes.append(ch)
    manifest['members'].append(dict(position=dict(stream=dict(actor_id='A',partition='learning'),seq=1),revision_id=ch['revision_id'],change_digest=_hash(b'nautilus/change/3\0',ch)))
    manifest['required_payloads'].extend([r['payload'],dict(sha256=hashlib.sha256(raw).hexdigest(),byte_length=len(raw),codec='raw')])
    blobs.update({r['payload']['sha256']:encode(body),hashlib.sha256(raw).hexdigest():raw})
    return manifest,changes,blobs


@pytest.mark.parametrize('boundary',['receive_planned','receive_partition_main','receive_partition_learning','receive_publish_main','receive_publish_learning','receive_complete'])
def test_crash_boundaries_keep_gate_closed_and_recover_without_recapture(tmp_path,boundary):
    class Crash(BaseException): pass
    with peer(tmp_path,'B') as (client,runtime,_,options):
        bundle=mixed_bundle()
        def crash(at):
            if at==boundary: raise Crash()
        runtime.receiver.fault=crash
        with pytest.raises(Crash):deliver(runtime,bundle)
        assert not runtime.gate.ready
        for store in runtime.stores.values():
            with pytest.raises(SyncStorageError,match='recovery_required'):
                store.db.fetchone('SELECT count(*) FROM sync_journal')
        runtime.close()
        recovered=CaptureRuntime(client.app.state.materials,**options)
        try:
            assert recovered.gate.ready
            for partition in ('main','learning'):
                assert recovered.receiver.frontier('A',partition)['applied']==1
                assert recovered.stores[partition].next_seq()==1
                assert recovered.stores[partition].db.fetchone('SELECT count(*) FROM sync_journal')[0]==1
                assert recovered.stores[partition].db.fetchone('PRAGMA integrity_check')[0]=='ok'
            assert recovered.receiver.export_group('C',bundle[0]['group_id'])==bundle
            assert client.app.state.materials.db.fetchone('SELECT content FROM learning_material_original')[0]==b'SYNTHETIC CROSS-STORE ORIGINAL'
        finally:
            recovered.close()


def test_real_process_exit_between_database_commits_recovers_from_wal(tmp_path):
    import os,subprocess,sys
    from app.sync_keys import load_payload_cipher
    script='''
import os,sys
from test_sync_receive import peer,mixed_bundle,deliver
from pathlib import Path
with peer(Path(sys.argv[1]),'B') as (_,runtime,_,_):
    runtime.receiver.fault=lambda at: os._exit(73) if at=='receive_partition_main' else None
    deliver(runtime,mixed_bundle())
'''
    result=subprocess.run([sys.executable,'-c',script,str(tmp_path)],env={**os.environ,'PYTHONPATH':os.pathsep.join(['backend','backend/tests'])},capture_output=True,text=True,timeout=30)
    assert result.returncode==73,result.stderr
    with peer(tmp_path,'B') as (client,runtime,_,_):
        assert runtime.gate.ready
        assert runtime.receiver.export_group('C','group-A-1')==mixed_bundle()
        assert client.app.state.materials.db.fetchone('SELECT count(*) FROM learning_task_material')[0]==1
        assert all(store.next_seq()==1 for store in runtime.stores.values())


def test_semantic_projection_failure_does_not_start_recovery_or_change_business(tmp_path):
    with peer(tmp_path,'B') as (client,runtime,_,_):
        deliver(runtime,synthetic_bundle())
        with runtime.internal(),client.app.state.database.transaction() as c:
            c.execute("UPDATE conversation SET title_generation_status='running' WHERE id='chat'")
        prior=next(iter(runtime.stores['main'].heads('conversation','chat')))
        child=synthetic_bundle('incoming',seq=2,parents=[prior])
        with pytest.raises(SyncStorageError,match='local_activity'):
            deliver(runtime,child)
        assert runtime.gate.ready
        assert client.app.state.database.fetchone("SELECT title FROM conversation WHERE id='chat'")[0]=='Synthetic'
        assert client.app.state.database.fetchone("SELECT state FROM sync_receive_group WHERE group_id='group-A-2'")[0]=='staged'
        assert runtime.receiver.frontier('A','main')==dict(received=2,applied=1,ranges=[])


def test_unexpected_manifest_payload_and_missing_lineage_are_not_applied(tmp_path):
    with peer(tmp_path,'B') as (_,runtime,_,_):
        batch=mixed_bundle()
        ch=batch[1][1];ch['revision']['lineage']=[];ch['revision_id']=revision_id(ch['revision'])
        batch[0]['members'][1]['revision_id']=ch['revision_id'];batch[0]['members'][1]['change_digest']=_hash(b'nautilus/change/3\0',ch)
        with pytest.raises(SyncStorageError,match='lineage_incomplete'):
            deliver(runtime,batch)
        assert runtime.gate.ready
        assert runtime.stores['main'].db.fetchone('SELECT count(*) FROM conversation')[0]==0


def test_finished_clock_fact_does_not_touch_receivers_active_clock(tmp_path):
    from datetime import datetime,timedelta,timezone
    from app.study_clock import StudyClock
    from app.sync_keys import load_payload_cipher
    with ExitStack() as stack:
        a,ar,ai,_=stack.enter_context(peer(tmp_path/'a','A'))
        b,br,bi,_=stack.enter_context(peer(tmp_path/'b','B'))
        clocks=[]
        for client,identity in ((a,ai),(b,bi)):
            clock=StudyClock(client.app.state.learning)
            clock.now=lambda:datetime(2026,10,25,10,0,tzinfo=timezone.utc)
            clock.change(identity,'start',0,'start')
            clocks.append(clock)
        assert records(ar,'learning','study_clock_period')==[]
        clocks[0].now=lambda:datetime(2026,10,25,10,5,tzinfo=timezone.utc)
        clocks[0].change(ai,'finish',1,'finish')
        local_before=clocks[1].get(bi)
        seq_before=br.stores['learning'].next_seq()
        deliver(br,bundle_for(ar,'learning','study_clock_period'))
        local_after=clocks[1].get(bi)
        assert local_before==local_after
        assert b.app.state.materials.db.fetchone("SELECT count(*) FROM study_clock_period WHERE status='finished'")[0]==1
        assert br.stores['learning'].next_seq()==seq_before


def test_same_ancestor_revision_from_another_stream_does_not_become_a_head(tmp_path):
    with peer(tmp_path,'B') as (client,runtime,_,_):
        base=synthetic_bundle()
        deliver(runtime,base)
        child=synthetic_bundle('Later',seq=2,parents=[base[1][0]['revision_id']])
        deliver(runtime,child)
        forwarded=deepcopy(base)
        ch=forwarded[1][0];ch['actor_id']='C';ch['group_id']='same-baseline-C'
        forwarded[0]['group_id']=ch['group_id'];member=forwarded[0]['members'][0]
        member['position']['stream']['actor_id']='C';member['change_digest']=_hash(b'nautilus/change/3\0',ch)
        deliver(runtime,forwarded)
        assert runtime.stores['main'].heads('conversation','chat')=={child[1][0]['revision_id']}
        assert client.app.state.database.fetchone("SELECT title FROM conversation WHERE id='chat'")[0]=='Later'


def save_reminder(client,identity,**changes):
    service=client.app.state.coach_reminders
    old=service.settings(identity)
    settings={k:v for k,v in old.items() if k!='revision'}|changes
    return service.save(identity,settings,old['revision'],'synthetic-settings-'+str(old['revision']))['settings']


def test_reminder_preferences_keep_local_activation_and_never_backfill_past_slots(tmp_path):
    from app.sync_canonical import parse
    with ExitStack() as stack:
        a,ar,ai,_=stack.enter_context(peer(tmp_path/'a','A'))
        b,br,bi,_=stack.enter_context(peer(tmp_path/'b','B'))
        for client in (a,b):client.app.state.coach_reminders.clock=lambda:'2026-10-25T08:00:00Z'
        first=[dict(id='early',weekdays=[7],time='08:30')]
        save_reminder(a,ai,study_times=first,quiet_enabled=False)
        br.receiver.now=lambda:'2026-10-25T08:00:00Z'
        deliver(br,bundle_for(ar,'learning','reminder_preferences'))
        assert not b.app.state.coach_reminders.settings(bi)['enabled']
        save_reminder(b,bi,enabled=True,browser_enabled=True)
        assert records(br,'learning','reminder_preferences')==[]
        original=b.app.state.materials.db.fetchone('SELECT settings_json FROM learning_coach_reminder_settings')[0]
        slots=[dict(id='past',weekdays=[7],time='09:00'),dict(id='future',weekdays=[7],time='11:00')]
        save_reminder(a,ai,study_times=slots)
        batch=bundle_for(ar,'learning','reminder_preferences')
        body=parse(batch[2][batch[1][0]['revision']['payload']['sha256']])
        assert not {'enabled','browser_enabled','activated_at'} & body['settings'].keys()
        br.receiver.now=lambda:'2026-10-25T10:00:00Z'
        deliver(br,batch)
        current=b.app.state.coach_reminders.settings(bi)
        assert current['enabled'] and current['browser_enabled'] and current['study_times']==slots
        after=b.app.state.materials.db.fetchone('SELECT settings_json FROM learning_coach_reminder_settings')[0]
        assert parse(original.encode())['activated_at']==parse(after.encode())['activated_at']
        assert b.app.state.materials.db.fetchone('SELECT count(*) FROM learning_coach_reminder')[0]==0
        service=b.app.state.coach_reminders;service.clock=lambda:'2026-10-25T10:00:00Z'
        assert service.view(bi)['due']==[]
        assert b.app.state.materials.db.fetchone("SELECT count(*) FROM learning_coach_reminder WHERE scheduled_at<'2026-10-25T10:00:00Z'")[0]==0
        service.clock=lambda:'2026-10-25T11:00:00Z'
        due=service.view(bi)['due'];assert len(due)==1
        service.dispatch(bi,due[0]['id'],due[0]['revision'],'synthetic-dispatch')
        delivered=b.app.state.materials.db.fetchone('SELECT count(*) FROM learning_coach_reminder WHERE dispatched_at IS NOT NULL')[0]
        deliver(br,batch)
        assert b.app.state.materials.db.fetchone('SELECT count(*) FROM learning_coach_reminder WHERE dispatched_at IS NOT NULL')[0]==delivered==1
        # Reception fence remains effective even after detaching capture.
        br.close();service.clock=lambda:'2026-10-25T10:30:00Z'
        assert service.view(bi)['due']==[]


def test_unresolved_preferences_conflict_does_not_block_device_only_toggle(tmp_path):
    with ExitStack() as stack:
        a,ar,ai,_=stack.enter_context(peer(tmp_path/'a','A'))
        b,br,bi,_=stack.enter_context(peer(tmp_path/'b','B'))
        slots=[dict(id='evening',weekdays=[7],time='20:00')]
        save_reminder(a,ai,study_times=slots)
        deliver(br,bundle_for(ar,'learning','reminder_preferences'))
        save_reminder(b,bi,max_per_day=4)
        save_reminder(a,ai,max_per_day=5)
        deliver(br,bundle_for(ar,'learning','reminder_preferences'))
        assert b.app.state.coach_reminders.settings(bi)['max_per_day']==4
        before=br.stores['learning'].next_seq()
        heads=br.stores['learning'].heads('reminder_preferences','workspace-owner')
        assert len(heads)==2
        save_reminder(b,bi,enabled=True)
        assert b.app.state.coach_reminders.settings(bi)['enabled']
        assert br.stores['learning'].next_seq()==before
        assert br.stores['learning'].heads('reminder_preferences','workspace-owner')==heads
        with pytest.raises(SyncStorageError,match='conflict_resolution_required'):
            save_reminder(b,bi,max_per_day=7)
        assert b.app.state.coach_reminders.settings(bi)['max_per_day']==4


def test_capture_enrollment_survives_restart_with_local_active_clock(tmp_path):
    from app.study_clock import StudyClock
    with peer(tmp_path,'B') as (client,runtime,identity,options):
        clock=StudyClock(client.app.state.learning)
        active=clock.change(identity,'start',0,'synthetic-start')
        seq_before=runtime.stores['learning'].next_seq()
        runtime.close()
        reopened=CaptureRuntime(client.app.state.materials,**options)
        try:
            assert clock.get(identity)['period']['id']==active['period']['id']
            assert reopened.stores['learning'].next_seq()==seq_before
        finally:reopened.close()


def test_existing_uncaptured_clock_requires_history_preview_before_enrollment(tmp_path):
    from app.study_clock import StudyClock
    with make_client(tmp_path,streaming_handler) as client:
        authorize(client)
        identity=client.app.state.auth.ensure_local_identity()
        StudyClock(client.app.state.learning).change(identity,'start',0,'synthetic-prior-start')
        with pytest.raises(SyncStorageError,match='baseline_preview_required'):
            CaptureRuntime(client.app.state.materials,workspace_id='synthetic-workspace',actor_id='B',device_id='device-B',owner_mapping={identity['id']:'workspace-owner'})
        assert client.app.state.materials.db.fetchone("SELECT status FROM study_clock_period")[0]=='running'
