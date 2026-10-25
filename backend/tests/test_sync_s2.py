"""S2 host boundaries and typed event history on synthetic workspaces only."""
from contextlib import ExitStack
import os
import subprocess
import sys

import pytest

from app.core.commands import StartSession,EndSession,SaveTextArtifact,CorrectArtifact
from app.core.learning import LearningCore
from app.learning_domain import Principal
from app.sync_canonical import parse
from app.sync_storage import SyncStorageError
from test_sync_receive import peer,deliver,groups
from test_sync_learning_stream import chain,CONTENT
from test_ai_conversations import make_client,streaming_handler


def test_real_core_capture_increment_receive_replay_and_forward(tmp_path):
    with ExitStack() as stack:
        a,ar,ai,_=stack.enter_context(peer(tmp_path/'a','A'))
        b,br,bi,_=stack.enter_context(peer(tmp_path/'b','B'))
        c,cr,ci,_=stack.enter_context(peer(tmp_path/'c','C'))
        db=ar.databases['learning'];target=br.databases['learning']
        created=chain(db,ai['id'])
        known=set()
        for group in groups(ar):
            deliver(br,ar.receiver.export_group('B',group));known.add(group)
        local=chain(target,bi['id'],key='local')
        active=local['core'].execute(local['principal'],StartSession(delegation_id=local['delegation'],expected_version=2),'local-start')
        core=created['core'];p=created['principal']
        session=core.execute(p,StartSession(delegation_id=created['delegation'],expected_version=2),'start')
        artifact=core.execute(p,SaveTextArtifact(session_id=session['id'],content=CONTENT,expected_version=3),'save')
        assert set(groups(ar))==known
        core.execute(p,EndSession(session_id=session['id'],disposition='ended',expected_version=4),'end')
        for group in groups(ar):
            if group not in known:
                deliver(br,ar.receiver.export_group('B',group));known.add(group)
        assert target.fetchone('SELECT content FROM learning_raw_artifact WHERE artifact_id=?',(artifact['id'],))[0]==CONTENT
        assert target.fetchone('SELECT status FROM learning_session WHERE id=?',(active['id'],))[0]=='running'
        assert target.fetchone('SELECT status FROM learning_session WHERE id=?',(session['id'],))[0]=='ended'
        LearningCore(target).replay(Principal.user(bi['id']))
        assert target.fetchone('SELECT status FROM learning_session WHERE id=?',(active['id'],))[0]=='running'
        assert target.fetchone('SELECT count(*) FROM sync_event_origin')[0]>0
        # Send A's exact groups through B, without changing actor/sequence.
        for group in groups(ar):
            bundle=br.receiver.export_group('C',group)
            assert all(ch['actor_id']=='A' for ch in bundle[1])
            deliver(cr,bundle)
        assert cr.databases['learning'].fetchone('SELECT content FROM learning_raw_artifact WHERE artifact_id=?',(artifact['id'],))[0]==CONTENT


def test_settings_actual_process_exit_recovers_before_app_services(tmp_path):
    script='''
from pathlib import Path
import os,sys
from test_sync_receive import peer
with peer(Path(sys.argv[1]),'A') as (client,runtime,identity,_):
    prefs=client.app.state.preferences
    prefs.save(identity['id'],dict(conflict_policy='ask',search={'mode':'off'},teacher_display_name='Before'))
    runtime.settings_store.fault=lambda at: os._exit(73) if at=='settings_database_committed' else None
    prefs.save(identity['id'],dict(conflict_policy='ask',search={'mode':'off'},teacher_display_name='After',show_answer_metrics=True))
'''
    result=subprocess.run([sys.executable,'-c',script,str(tmp_path)],env={**os.environ,'PYTHONPATH':os.pathsep.join(['backend','backend/tests'])},capture_output=True,text=True,timeout=30)
    assert result.returncode==73,result.stderr
    with pytest.raises(SyncStorageError,match='requires_bound_runtime'):
        with make_client(tmp_path,streaming_handler):pass
    with peer(tmp_path,'A') as (client,runtime,identity,_):
        saved=client.app.state.preferences.get(identity['id'])
        assert saved['teacher_display_name']=='After' and saved['show_answer_metrics']
        assert runtime.gate.ready
        assert runtime.databases['main'].fetchone('SELECT count(*) FROM sync_settings_file_plan')[0]==0
        assert not list(client.app.state.credentials.credentials_dir.glob('.sync-business-*.enc'))


def test_failed_app_binding_releases_writer_lock_and_closes_databases(tmp_path):
    from app.main import create_app
    from test_ai_conversations import build_settings
    from fastapi.testclient import TestClient
    held=[]
    def broken(materials,gate,identity):
        held.extend([materials.db,materials.conversations.database])
        raise RuntimeError('synthetic-bind-failure')
    app=create_app(build_settings(tmp_path),sync_runtime_factory=broken)
    with pytest.raises(RuntimeError,match='synthetic-bind-failure'):
        with TestClient(app):pass
    import sqlite3
    for db in held:
        with pytest.raises(sqlite3.ProgrammingError):db.connection.execute('SELECT 1')
    with peer(tmp_path,'A') as (_,runtime,_,_):assert runtime.gate.ready


def test_actual_cross_store_source_crash_recovers_one_group_without_reinvocation(tmp_path):
    script='''
from pathlib import Path
import os,sys
from test_sync_receive import peer
with peer(Path(sys.argv[1]),'A') as (client,runtime,identity,_):
    runtime.source_units.fault=lambda at: os._exit(73) if at=='source_partition_main' else None
    with runtime.source_units.operation():
        chat=client.app.state.conversations.create_conversation(identity['id'],title='Atomic source')['conversation']['id']
        client.app.state.materials.create(identity,'conversation',chat,title='Original',content='Synthetic unit',original=(b'Synthetic original','original.txt','text/plain'))
'''
    result=subprocess.run([sys.executable,'-c',script,str(tmp_path/'a')],env={**os.environ,'PYTHONPATH':os.pathsep.join(['backend','backend/tests'])},capture_output=True,text=True,timeout=30)
    assert result.returncode==73,result.stderr
    from app.learning_production import inspect_learning_database
    with pytest.raises(SyncStorageError,match='recovery_required'):
        inspect_learning_database(tmp_path/'a'/'learning.sqlite3')
    with ExitStack() as stack:
        _,ar,_,_=stack.enter_context(peer(tmp_path/'a','A'))
        _,br,_,_=stack.enter_context(peer(tmp_path/'b','B'))
        batches=[ar.receiver.export_group('B',group) for group in groups(ar)]
        mixed=[batch for batch in batches if {ch['partition'] for ch in batch[1]}=={'main','learning'}]
        assert len(mixed)==1
        assert sum(ch['revision']['kind']=='material_version' for ch in mixed[0][1])==1
        deliver(br,mixed[0])
        assert br.databases['learning'].fetchone('SELECT content FROM learning_material_original')[0]==b'Synthetic original'
        assert all(db.fetchone("SELECT count(*) FROM sync_local_group WHERE state='planned'")[0]==0 for db in ar.databases.values())


def test_extended_answer_history_is_readable_and_does_not_execute_tools(tmp_path):
    import json
    import asyncio
    from test_sync_capture import completed_source
    from test_sync_receive import bundle_for
    from test_sync_snapshot_ext import native_turn,SECRET,LOCAL
    with ExitStack() as stack:
        a,ar,ai,_=stack.enter_context(peer(tmp_path/'a','A'))
        b,br,bi,_=stack.enter_context(peer(tmp_path/'b','B'))
        chat,material,run=completed_source(a,ai)
        pending=[ar.receiver.export_group('B',group) for group in groups(ar)]
        while pending:
            for batch in list(pending):
                try:deliver(br,batch)
                except SyncStorageError as error:
                    if str(error) not in {'sync_receive_dependency_missing','sync_receive_history_dependency_missing'}:raise
                else:pending.remove(batch)
        origin=dict(kind='conversation',id=chat,answer_id=run['response_message_id'])
        historical=dict(id='completed-python',origin=origin,request_key='local-request',code='print(1)',stdin='',status='succeeded',created_at='then',finished_at='now',reason=None,result=dict(exit_code=0,stdout='1\n',stderr='',figures=[]),environment=dict(image=LOCAL,libraries=['Python'],timeout_seconds=30,memory_mb=512))
        db=ar.databases['main']
        with db.transaction() as c:
            snapshot=json.loads(c.execute('SELECT config_snapshot_json FROM ai_run WHERE id=?',(run['id'],)).fetchone()[0])
            snapshot.update(python_runs=[historical],model_turn=native_turn('openai_responses',teaching=True))
            c.execute('UPDATE ai_run SET config_snapshot_json=? WHERE id=?',(json.dumps(snapshot),run['id']))
        bundle=bundle_for(ar,'main','ordinary_answer')
        assert SECRET.encode() not in b''.join(bundle[2].values()) and LOCAL.encode() not in b''.join(bundle[2].values())
        execution=b.app.state.python_execution
        deliver(br,bundle)
        history=execution.history(bi['id'],origin)
        assert history[0]['id']=='completed-python' and history[0]['result']==historical['result']
        assert 'request_key' not in history[0] and not execution.jobs
        # Reading/canceling a completed imported result never creates a job.
        assert asyncio.run(execution.cancel(bi['id'],origin,'completed-python'))==history[0]
        # An explicit new request reaches current local permission checking, not
        # an imported request-key lookup or a silent replay.
        from app.learning_domain import DomainError
        with pytest.raises(DomainError,match='python_disabled'):
            asyncio.run(execution.start(bi['id'],origin,dict(request_key='local-request',code='print(1)',stdin='')))


def test_unimplemented_domain_purge_never_reports_success_or_mutates(tmp_path):
    from app.managed_purge import ManagedPurge
    with peer(tmp_path,'A') as (client,runtime,identity,_):
        before=runtime.databases['learning'].fetchone('SELECT count(*) FROM sync_journal')[0]
        with pytest.raises(SyncStorageError,match='domain_purge_unimplemented'):
            ManagedPurge(client.app.state.learning).run(identity,'artifact','synthetic',lambda:pytest.fail('must not erase'))
        assert runtime.databases['learning'].fetchone('SELECT count(*) FROM sync_journal')[0]==before


def test_lazy_raw_export_cannot_escape_recovery_gate(tmp_path):
    with peer(tmp_path,'A') as (_,runtime,_,_):
        for db in runtime.databases.values():
            with pytest.raises(SyncStorageError,match='raw_export_unimplemented'):
                db.connection.iterdump()
        runtime.gate.ready=False
        with pytest.raises(SyncStorageError,match='recovery_required'):
            runtime.databases['main'].connection.cursor()
        runtime.gate.ready=True


def test_partial_attachment_does_not_authorize_uncaptured_main_history(tmp_path):
    from app.sync_capture import CaptureRuntime
    from test_ai_conversations import authorize,identity_id
    from app.study_clock import StudyClock
    with make_client(tmp_path,streaming_handler) as client:
        authorize(client);identity=client.app.state.auth.ensure_local_identity()
        StudyClock(client.app.state.learning).change(identity,'start',0,'old-clock')
        options=dict(workspace_id='synthetic-workspace',actor_id='A',device_id='A',owner_mapping={identity['id']:'workspace-owner'})
        with pytest.raises(SyncStorageError,match='baseline_preview_required'):
            CaptureRuntime(client.app.state.materials,**options)
        client.app.state.conversations.create_conversation(identity['id'],title='Uncaptured after failure')
        with pytest.raises(SyncStorageError,match='baseline_preview_required'):
            CaptureRuntime(client.app.state.materials,**options)
        assert not client.app.state.database.fetchone("SELECT 1 FROM sync_capture_scope WHERE kind='conversation'")
