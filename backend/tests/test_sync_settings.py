"""Synthetic CredentialStore -> SQL/outbox migration and recovery integration."""
from contextlib import ExitStack
import json

import pytest

from app.sync_capture import CaptureRuntime
from app.sync_settings import preview_business_settings
from app.sync_canonical import parse
from app.sync_storage import SyncStorageError
from app.search_adapters import SearchError
from test_sync_settings_codec import settings_samples,CANARY,LOCAL_PATH
from test_sync_receive import peer,deliver,bundle_for
from test_sync_capture import records
from test_ai_conversations import make_client,streaming_handler,authorize,identity_id


def test_four_real_service_values_migrate_without_putting_secrets_in_sql(tmp_path,settings_samples):
    with make_client(tmp_path/'runtime',streaming_handler) as client:
        authorize(client);owner=identity_id(client);creds=client.app.state.credentials
        for family,value in settings_samples.items():creds.set(family+':'+owner,json.dumps(value))
        mapping={owner:'workspace-owner'}
        preview=preview_business_settings(creds,mapping)
        assert preview['count']==4 and CANARY not in json.dumps(preview)
        runtime=CaptureRuntime(client.app.state.materials,workspace_id='synthetic-workspace',actor_id='A',device_id='A',owner_mapping=mapping,settings_migration_digest=preview['digest'])
        try:
            assert runtime.gate.ready
            for family,value in settings_samples.items():
                assert json.loads(creds.get(family+':'+owner))==value
            assert len(records(runtime,'main','business_setting'))==4
            for row in runtime.stores['main'].db.fetchall('SELECT content_cipher FROM sync_payload'):
                raw=runtime.stores['main'].cipher.open(row[0])
                assert CANARY.encode() not in raw and LOCAL_PATH.encode() not in raw
            assert runtime.databases['main'].fetchone('SELECT count(*) FROM sync_settings_file_plan')[0]==0
            assert not list(creds.credentials_dir.glob('.sync-business-*.enc'))
            local=json.loads(creds._load()['search-settings:'+owner])
            assert 'result_size' not in local and 'services' in local
            assert 'revision' in local
        finally:runtime.close()


def test_source_preferences_and_target_no_service_preserve_external_mode(tmp_path):
    with ExitStack() as stack:
        a,ar,ai,_=stack.enter_context(peer(tmp_path/'a','A'))
        b,br,bi,_=stack.enter_context(peer(tmp_path/'b','B'))
        a.app.state.preferences.save(ai['id'],dict(conflict_policy='ask',search={'mode':'external'},teacher_display_name='Synthetic'))
        deliver(br,bundle_for(ar,'main','business_setting'))
        saved=b.app.state.preferences.get(bi['id'])
        assert saved['search']=={'mode':'external'}
        assert saved['teacher_display_name']=='Synthetic'
        with pytest.raises(SearchError,match='配置本机'):
            b.app.state.search.prepare(bi['id'],saved['search'])
        assert br.stores['main'].next_seq()==1
        b.app.state.preferences.save(bi['id'],saved|{'show_answer_metrics':True})
        assert br.stores['main'].next_seq()==1
        assert b.app.state.preferences.get(bi['id'])['show_answer_metrics']


@pytest.mark.parametrize('boundary',['settings_file_prepared','settings_database_committed','settings_file_promoted'])
def test_file_and_sql_crash_boundaries_restore_consistent_settings(tmp_path,boundary):
    class Crash(BaseException):pass
    with peer(tmp_path,'A') as (client,runtime,identity,options):
        preferences=client.app.state.preferences
        initial=dict(conflict_policy='ask',search={'mode':'off'},teacher_display_name='Before')
        preferences.save(identity['id'],initial)
        initial_sequence=runtime.stores['main'].next_seq()
        def crash(at):
            if at==boundary:raise Crash()
        runtime.settings_store.fault=crash
        with pytest.raises(Crash):preferences.save(identity['id'],initial|{'teacher_display_name':'After','show_answer_metrics':True})
        if boundary!='settings_file_prepared':
            assert not runtime.gate.ready
            with pytest.raises(SyncStorageError,match='recovery_required'):preferences.get(identity['id'])
        runtime.close()
        reopened=CaptureRuntime(client.app.state.materials,**options)
        try:
            current=preferences.get(identity['id'])
            assert current['teacher_display_name']==('Before' if boundary=='settings_file_prepared' else 'After')
            assert current['show_answer_metrics']==(boundary!='settings_file_prepared')
            assert reopened.stores['main'].next_seq()==initial_sequence+(boundary!='settings_file_prepared')
            assert reopened.databases['main'].fetchone('SELECT count(*) FROM sync_settings_file_plan')[0]==0
        finally:reopened.close()


def test_business_capture_failure_keeps_old_credential_file_and_preferences(tmp_path):
    with peer(tmp_path,'A') as (client,runtime,identity,_):
        preferences=client.app.state.preferences
        preferences.save(identity['id'],dict(conflict_policy='ask',search={'mode':'off'},show_answer_metrics=False))
        before=client.app.state.credentials.store_path.read_bytes()
        runtime.fault=lambda _:(_ for _ in ()).throw(RuntimeError('synthetic_capture_failure'))
        with pytest.raises(RuntimeError,match='synthetic_capture_failure'):
            preferences.save(identity['id'],dict(conflict_policy='ask',search={'mode':'off'},teacher_display_name='Changed',show_answer_metrics=True))
        runtime.fault=lambda _:None
        assert client.app.state.credentials.store_path.read_bytes()==before
        assert not preferences.get(identity['id'])['show_answer_metrics']


def test_actual_adaptive_service_uses_file_sql_coordinator_without_nested_source_unit(tmp_path):
    with peer(tmp_path,'A') as (client,runtime,identity,_):
        service=client.app.state.conversations.adaptive_preferences
        result=service.change(identity['id'],dict(action='restore',version=0,expected_revision=0,request_key='synthetic-change'))
        assert result['revision']==1
        assert len(records(runtime,'main','business_setting'))==1
        assert runtime.databases['main'].fetchone('SELECT count(*) FROM sync_settings_file_plan')[0]==0
        assert service.change(identity['id'],dict(action='restore',version=0,expected_revision=0,request_key='synthetic-change'))['revision']==1
