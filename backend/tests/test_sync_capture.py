"""Real service writes in isolated synthetic workspaces; no real model/network."""
import json
from contextlib import contextmanager

import pytest
from cryptography.fernet import Fernet

from app.sync_capture import CaptureRuntime
from app.sync_storage import PayloadCipher, SyncStorageError
from app.sync_canonical import parse
from test_ai_conversations import authorize, configure_provider, identity_id, make_client, streaming_handler


@contextmanager
def captured_app(tmp_path):
    with make_client(tmp_path,streaming_handler) as client:
        authorize(client); configure_provider(client)
        owner=identity_id(client)
        runtime=CaptureRuntime(client.app.state.materials,workspace_id="synthetic-workspace",actor_id="actor",device_id="synthetic-device",owner_mapping={owner:"workspace-owner"},cipher=PayloadCipher(Fernet.generate_key()))
        try:
            yield client,runtime,client.app.state.auth.ensure_local_identity()
        finally:
            runtime.close()


def records(runtime, partition, kind):
    return [c for c in runtime.export_range(partition,1,99999) if c["revision"]["kind"]==kind]


def body(runtime,partition,change):
    store=runtime.stores[partition]
    row=store.db.fetchone("SELECT content_cipher FROM sync_payload WHERE sha256=?",(change["revision"]["payload"]["sha256"],))
    return parse(store.cipher.open(row[0]))


def test_actual_material_answer_and_post_terminal_snapshot_capture_atomically(tmp_path):
    with captured_app(tmp_path) as (client,runtime,identity):
        chats,materials=client.app.state.conversations,client.app.state.materials
        chat=chats.create_conversation(identity["id"],title="Synthetic")['conversation']['id']
        material=materials.create(identity,"conversation",chat,title="Source",content="SYNTHETIC SOURCE")
        saved=records(runtime,"learning","material_version")
        assert len(saved)==1
        assert body(runtime,"learning",saved[0])["content"]=="SYNTHETIC SOURCE"
        prepared=chats.prepare_run(identity["id"],chat,content="Explain source",client_message_id="synthetic",source_scope={"mode":"reference","version_ids":[material["id"]]})
        run_id=prepared['run']['id']
        assert records(runtime,"main","ordinary_answer")==[]
        chats.finalize_run(run_id,"succeeded",content="SYNTHETIC ANSWER【资料1】",reasoning_content="SYNTHETIC REASONING")
        first=records(runtime,"main","ordinary_answer")
        assert len(first)==1
        exported=body(runtime,"main",first[0])
        assert exported['messages'][-1]['content']=="SYNTHETIC ANSWER【资料1】"
        assert exported['snapshot']['source_scope']['version_ids']==[material['id']]
        assert 'credential' not in exported['snapshot']
        assert 'base_url' not in exported['snapshot']['provider']
        assert saved[0]['revision_id'] in [r['revision_id'] for r in first[0]['revision']['refs']]
        chats.record_help_display(identity['id'],chat,prepared['run']['response_message_id'],7)
        second=records(runtime,"main","ordinary_answer")
        assert len(second)==2
        assert second[-1]['revision']['parents']==[first[0]['revision_id']]
        assert body(runtime,"main",second[-1])['snapshot']['help_display']['characters']==7
        assert body(runtime,"main",first[0])['messages'][-1]['content']=="SYNTHETIC ANSWER【资料1】"
        assert 'help_display' not in body(runtime,"main",first[0])['snapshot']
        # Opening history initializes a reading position after a post-terminal
        # annotation has given the answer a parent revision.
        state = client.get(f'/api/conversation-state/conversation/{chat}').json()
        reading = client.put(f'/api/conversation-state/conversation/{chat}', json={
            'expected_revision': state['revision'], 'leaf_id': prepared['run']['response_message_id'],
            'paths': {}, 'source_scope': state['source_scope'], 'search_override': None})
        assert reading.status_code == 200, reading.text
        assert reading.json()['leaf_id'] == prepared['run']['response_message_id']


def test_capture_failure_rolls_back_business_and_journal_without_seq_hole(tmp_path):
    with captured_app(tmp_path) as (client,runtime,identity):
        chat=client.app.state.conversations.create_conversation(identity['id'],title="Synthetic")['conversation']['id']
        store=runtime.stores['learning']
        before=store.next_seq()
        def fail(boundary):
            raise RuntimeError('synthetic_capture_failure')
        runtime.fault=fail
        with pytest.raises(RuntimeError,match='synthetic_capture_failure'):
            client.app.state.materials.create(identity,'conversation',chat,title='Synthetic',content='NOT COMMITTED')
        runtime.fault=lambda _:None
        assert store.next_seq()==before
        assert store.db.fetchone('SELECT count(*) FROM learning_task_material')[0]==0
        assert store.db.fetchone('SELECT count(*) FROM sync_journal')[0]==0
        assert store.db.fetchone('SELECT count(*) FROM sync_payload')[0]==0
        client.app.state.materials.create(identity,'conversation',chat,title='Synthetic',content='COMMITTED')
        assert records(runtime,'learning','material_version')[0]['seq']>=before
        assert [r['seq'] for r in runtime.export_range('learning',before,99999)]==list(range(before,store.next_seq()))


def test_original_bytes_have_separate_payload_and_manifest_dependency(tmp_path):
    with captured_app(tmp_path) as (client,runtime,identity):
        chat=client.app.state.conversations.create_conversation(identity['id'],title='Synthetic')['conversation']['id']
        raw=b'SYNTHETIC ORIGINAL BYTES'
        material=client.app.state.materials.create(identity,'conversation',chat,title='File',content='Synthetic extracted text',original=(raw,'source.txt','text/plain'))
        change=records(runtime,'learning','material_version')[0]
        exported=body(runtime,'learning',change)
        assert exported['original']['version_id']==material['id']
        sha=exported['original']['sha256']
        row=runtime.stores['learning'].db.fetchone('SELECT content_cipher FROM sync_payload WHERE sha256=?',(sha,))
        assert runtime.stores['learning'].cipher.open(row[0])==raw
        plan=runtime.stores['learning'].db.fetchone('SELECT plan_cipher FROM sync_group WHERE group_id=?',(change['group_id'],))
        manifest=parse(runtime.stores['learning'].cipher.open(plan[0]))['manifest']
        assert sha in [p['sha256'] for p in manifest['required_payloads']]
        assert b'SYNTHETIC ORIGINAL' not in plan[0]


def completed_source(client,identity):
    chats,materials=client.app.state.conversations,client.app.state.materials
    chat=chats.create_conversation(identity['id'],title='Synthetic')['conversation']['id']
    material=materials.create(identity,'conversation',chat,title='Source',content='ERASABLE SYNTHETIC TEXT',original=(b'ERASABLE ORIGINAL','source.txt','text/plain'))
    prepared=chats.prepare_run(identity['id'],chat,content='Explain',client_message_id='synthetic',source_scope={'mode':'reference','version_ids':[material['id']]})
    chats.finalize_run(prepared['run']['id'],'succeeded',content='ERASABLE ANSWER',reasoning_content='ERASABLE REASONING')
    return chat,material,prepared['run']


def test_purge_scrubs_journal_payloads_originals_and_registered_backups_and_rejects_late_write(tmp_path):
    import sqlite3
    from app.purge_storage import register_backup,storage_lock
    with captured_app(tmp_path) as (client,runtime,identity):
        chat,material,run=completed_source(client,identity)
        client.app.state.conversations.record_help_display(identity['id'],chat,run['response_message_id'],5)
        backups=[]
        for partition,store in runtime.stores.items():
            path=tmp_path/(partition+'-backup.sqlite3')
            with sqlite3.connect(path) as target:
                store.db.connection.backup(target)
            backups.append(path)
            with storage_lock(client.app.state.materials.db.database_path):
                register_backup(client.app.state.materials.db.database_path,path)
        result=client.app.state.materials.purge(identity,material['material_id'])
        assert result['purge']['status']=='complete',result
        assert runtime.gate.ready
        assert client.app.state.database.fetchone('SELECT content FROM message WHERE id=?',(run['response_message_id'],))[0]==''
        for partition,store in runtime.stores.items():
            assert store.db.fetchone('SELECT count(*) FROM sync_redaction')[0]>0
            assert store.db.fetchone('SELECT count(*) FROM sync_payload p JOIN sync_payload_use u ON u.sha256=p.sha256 JOIN sync_lineage l ON l.revision_id=u.revision_id WHERE l.root_id=?',(material['material_id'],))[0]==0
            assert store.db.fetchone('SELECT count(*) FROM sync_revision WHERE kind IN (\'material_version\',\'ordinary_answer\')')[0]==0
            with pytest.raises(SyncStorageError,match='redaction_protocol'):
                runtime.export_range(partition,1,99999)
            for row in store.db.fetchall('SELECT content_cipher FROM sync_payload'):
                assert b'ERASABLE' not in store.cipher.open(row[0])
        for path in backups:
            with sqlite3.connect(path) as c:
                assert c.execute('SELECT count(*) FROM sync_redaction').fetchone()[0]>0
                assert all(not raw for raw, in c.execute('SELECT change_cipher FROM sync_journal WHERE revision_id IN (SELECT json_extract(proof_json,\'$.revision_id\') FROM sync_redaction)'))
                for raw, in c.execute('SELECT content_cipher FROM sync_payload'):
                    assert b'ERASABLE' not in runtime.stores['main'].cipher.open(raw)
            assert b'ERASABLE' not in path.read_bytes()
        before=runtime.stores['main'].next_seq()
        with pytest.raises(SyncStorageError,match='write_to_purged_answer'):
            with client.app.state.database.transaction() as c:
                row=c.execute('SELECT config_snapshot_json FROM ai_run WHERE id=?',(run['id'],)).fetchone()
                snapshot=json.loads(row[0]);snapshot['next_suggestion']={'content':'ERASABLE LATE'}
                c.execute('UPDATE ai_run SET config_snapshot_json=? WHERE id=?',(json.dumps(snapshot),run['id']))
        assert runtime.stores['main'].next_seq()==before
        assert 'ERASABLE LATE' not in client.app.state.conversations.owned_run(identity['id'],run['id'])['config_snapshot_json']


def test_interrupted_purge_blocks_direct_reads_backups_and_resumes_existing_receipt(tmp_path):
    import sqlite3
    class Crash(BaseException):
        pass
    with captured_app(tmp_path) as (client,runtime,identity):
        _,material,run=completed_source(client,identity)
        def crash(at):
            if at=='purge_partition_committed':
                raise Crash()
        runtime.fault=crash
        with pytest.raises(Crash):
            client.app.state.materials.purge(identity,material['material_id'])
        assert not runtime.gate.ready
        db=client.app.state.database
        for read in [lambda:db.fetchone('SELECT * FROM ai_run'),lambda:db.connection.execute('SELECT * FROM message').fetchall(),lambda:db.connection.cursor().execute('SELECT * FROM message').fetchall(),lambda:runtime.export_range('main',1,99999)]:
            with pytest.raises(SyncStorageError,match='recovery_required'):
                read()
        with sqlite3.connect(tmp_path/'blocked-backup.sqlite3') as target:
            with pytest.raises(SyncStorageError,match='recovery_required'):
                db.connection.backup(target)
        runtime.fault=lambda _:None
        runtime.recover_purges()
        assert runtime.gate.ready
        assert db.fetchone('SELECT content FROM message WHERE id=?',(run['response_message_id'],))[0]==''
        assert db.fetchone('PRAGMA integrity_check')[0]=='ok'
        assert runtime.stores['learning'].db.fetchone('PRAGMA integrity_check')[0]=='ok'


def test_unknown_snapshot_rolls_back_business_and_direct_autocommit_cannot_bypass_capture(tmp_path):
    import sqlite3
    from app.sync_snapshot import SyncSnapshotError
    with captured_app(tmp_path) as (client,runtime,identity):
        chat,material,run=completed_source(client,identity)
        before=runtime.stores['main'].next_seq()
        with pytest.raises(SyncSnapshotError):
            with client.app.state.database.transaction() as c:
                snapshot=json.loads(c.execute('SELECT config_snapshot_json FROM ai_run WHERE id=?',(run['id'],)).fetchone()[0])
                snapshot['unknown_credentials']={'api_key':'SYNTHETIC SECRET'}
                c.execute('UPDATE ai_run SET config_snapshot_json=? WHERE id=?',(json.dumps(snapshot),run['id']))
        assert runtime.stores['main'].next_seq()==before
        with pytest.raises(sqlite3.OperationalError):
            client.app.state.database.connection.execute('UPDATE message SET content=? WHERE id=?',('UNCAPTURED',run['response_message_id']))
        assert client.app.state.database.fetchone('SELECT content FROM message WHERE id=?',(run['response_message_id'],))[0]=='ERASABLE ANSWER'


def test_real_suggestion_write_is_captured_after_main_terminal_without_active_job(tmp_path):
    from app.next_suggestion import NextSuggestionService
    from app.model_control import public_snapshot
    with captured_app(tmp_path) as (client,runtime,identity):
        chat,material,run=completed_source(client,identity)
        context=client.app.state.next_suggestions._context(identity['id'],'conversation',chat,run['response_message_id'])
        snapshot=json.loads(client.app.state.conversations.owned_run(identity['id'],run['id'])['config_snapshot_json'])
        pending=dict(job_id='local-job',context_key=context['context_key'],status='pending',created_at='now',model_config=public_snapshot(snapshot))
        before=len(records(runtime,'main','ordinary_answer'))
        assert NextSuggestionService._write(context,pending)
        assert len(records(runtime,'main','ordinary_answer'))==before
        ready={**pending,'status':'ready','content':'尝试一个边界例子。','finished_at':'later'}
        assert NextSuggestionService._write(context,ready,'local-job')
        saved=records(runtime,'main','ordinary_answer')
        assert len(saved)==before+1
        value=body(runtime,'main',saved[-1])['snapshot']['next_suggestion']
        assert value['content']=='尝试一个边界例子。'
        assert 'job_id' not in value
        assert 'layers' not in value['model_config']


def test_purge_keeps_identical_original_bytes_still_used_by_unrelated_material(tmp_path):
    with captured_app(tmp_path) as (client,runtime,identity):
        chats,materials=client.app.state.conversations,client.app.state.materials
        chat=chats.create_conversation(identity['id'],title='Synthetic')['conversation']['id']
        raw=b'SHARED SYNTHETIC ORIGINAL'
        first=materials.create(identity,'conversation',chat,title='First',content='First',original=(raw,'first.txt','text/plain'))
        second=materials.create(identity,'conversation',chat,title='Second',content='Second',original=(raw,'second.txt','text/plain'))
        assert materials.purge(identity,first['material_id'])['purge']['status']=='complete'
        assert materials.original(identity,'conversation',chat,second['id'])['content']==raw
        import hashlib
        store=runtime.stores['learning']
        row=store.db.fetchone('SELECT content_cipher FROM sync_payload WHERE sha256=?',(hashlib.sha256(raw).hexdigest(),))
        assert store.cipher.open(row[0])==raw
        assert store.db.fetchone("SELECT count(*) FROM sync_revision WHERE kind='material_version'")[0]==1


@pytest.mark.parametrize('commit', [lambda c:c.commit(),lambda c:c.execute('COMMIT'),lambda c:c.cursor().execute('/* boundary */ END;'),lambda c:c.executescript('COMMIT;')])
def test_manual_commit_inside_service_transaction_cannot_publish_without_journal(tmp_path,commit):
    with captured_app(tmp_path) as (client,runtime,identity):
        chat=client.app.state.conversations.create_conversation(identity['id'],title='Original')['conversation']['id']
        before=runtime.stores['main'].next_seq()
        with pytest.raises(SyncStorageError):
            with client.app.state.database.transaction() as c:
                c.execute('UPDATE conversation SET title=? WHERE id=?',('SHOULD ROLLBACK',chat))
                commit(c)
        assert client.app.state.database.fetchone('SELECT title FROM conversation WHERE id=?',(chat,))[0]=='Original'
        assert runtime.stores['main'].next_seq()==before


def test_inbox_not_yet_supported_by_purge_cannot_be_reported_erased(tmp_path):
    with captured_app(tmp_path) as (client,runtime,identity):
        _,material,_=completed_source(client,identity)
        db=runtime.stores['main'].db
        with db.transaction() as c:
            c.execute("INSERT INTO sync_inbox VALUES ('remote','main',1,'digest',?,0)",(runtime.stores['main'].cipher.seal(b'SYNTHETIC INCOMING'),))
        result=client.app.state.materials.purge(identity,material['material_id'])
        assert result['purge']['status']=='partial'
        assert not runtime.gate.ready
        assert any(f['status']=='failed' for f in result['purge']['files'])


def test_reopen_uses_device_key_and_finishes_pending_purge_before_access(tmp_path):
    class Crash(BaseException):
        pass
    def attach(client):
        owner=identity_id(client)
        return CaptureRuntime(client.app.state.materials,workspace_id='synthetic-workspace',actor_id='actor',device_id='synthetic-device',owner_mapping={owner:'workspace-owner'})
    with make_client(tmp_path,streaming_handler) as client:
        authorize(client);configure_provider(client)
        runtime=attach(client)
        try:
            identity=client.app.state.auth.ensure_local_identity()
            _,material,run=completed_source(client,identity)
            def crash(at):
                if at=='purge_partition_committed':
                    raise Crash()
            runtime.fault=crash
            with pytest.raises(Crash):
                client.app.state.materials.purge(identity,material['material_id'])
        finally:
            runtime.close()
    from fastapi.testclient import TestClient
    from app.main import create_app
    from test_ai_conversations import build_settings
    import httpx
    def bind(materials,gate,identity):
        return CaptureRuntime(materials,gate=gate,workspace_id='synthetic-workspace',actor_id='actor',device_id='synthetic-device',owner_mapping={identity['id']:'workspace-owner'})
    with TestClient(create_app(build_settings(tmp_path),provider_transport=httpx.MockTransport(streaming_handler),sync_runtime_factory=bind)) as client:
        authorize(client)
        runtime=client.app.state.sync_capture
        try:
            assert runtime.gate.ready
            assert client.app.state.database.fetchone('SELECT content FROM message WHERE id=?',(run['response_message_id'],))[0]==''
            for store in runtime.stores.values():
                assert store.db.fetchone('SELECT count(*) FROM sync_redaction')[0]>0
        finally:
            runtime.close()


def test_sync_metadata_upgrade_keeps_existing_v1_journal_and_payload(tmp_path):
    import hashlib
    from pathlib import Path
    from app.db import Database
    from app.sync_storage import VERSION_TABLE_SQL,install_sync_schema,validate_sync_schema
    app=Path(__file__).parents[1]/'app'
    db=Database(tmp_path/'old-sync.sqlite3',app/'migrations')
    try:
        sql=(app/'sync_migrations/001_sync_v3.sql').read_text()
        db.connection.execute(VERSION_TABLE_SQL)
        db.connection.executescript(sql)
        db.connection.execute('INSERT INTO sync_schema_version VALUES (1,?)',(hashlib.sha256(sql.encode()).hexdigest(),))
        db.connection.execute("INSERT INTO sync_identity VALUES (1,'workspace','actor','device','main',2)")
        db.connection.execute("INSERT INTO sync_journal VALUES ('actor','main',1,'group','revision','digest',?,1)",(b'EXISTING SYNTHETIC CIPHERTEXT',))
        db.connection.execute("INSERT INTO sync_payload VALUES ('hash',5,'raw',?)",(b'EXISTING PAYLOAD CIPHERTEXT',))
        install_sync_schema(db)
        validate_sync_schema(db.connection)
        assert db.fetchone('SELECT max(version) FROM sync_schema_version')[0]==7
        assert db.fetchone('SELECT next_seq FROM sync_identity')[0]==2
        assert db.fetchone('SELECT change_cipher FROM sync_journal')[0]==b'EXISTING SYNTHETIC CIPHERTEXT'
        assert db.fetchone('SELECT content_cipher FROM sync_payload')[0]==b'EXISTING PAYLOAD CIPHERTEXT'
        assert len(db.fetchall('SELECT * FROM schema_migrations'))==10
    finally:
        db.close()


def test_material_url_cannot_export_embedded_credentials(tmp_path):
    from app.sync_snapshot import SyncSnapshotError
    with captured_app(tmp_path) as (client,runtime,identity):
        chat=client.app.state.conversations.create_conversation(identity['id'],title='Synthetic')['conversation']['id']
        material=client.app.state.materials.create(identity,'conversation',chat,title='Source',content='Source')
        store=runtime.stores['learning'];before=store.next_seq()
        with pytest.raises(SyncSnapshotError):
            with store.db.transaction() as c:
                c.execute('UPDATE learning_task_material SET url=? WHERE id=?',('https://user:SYNTHETIC-SECRET@example.test/source',material['id']))
        assert store.next_seq()==before
        assert store.db.fetchone('SELECT url FROM learning_task_material WHERE id=?',(material['id'],))[0] is None


def test_startup_recovery_failure_does_not_return_unguarded_database_handles(tmp_path,monkeypatch):
    from pathlib import Path
    from app.db import Database
    from app.learning_storage import open_learning_database
    from app.learning_service import LearningService
    from app.plans import PlanService
    from app.conversations import ConversationService
    from app.credentials import CredentialStore
    from app.materials import MaterialService
    # Attach before any application background workers or business routes start.
    main=Database(tmp_path/'main.sqlite3',Path(__file__).parents[1]/'app/migrations')
    learning=open_learning_database(tmp_path/'learning.sqlite3')
    main.connection.execute("INSERT INTO local_identity VALUES ('owner','device','Synthetic','UTC','before','before')")
    chats=ConversationService(main,PlanService(main),CredentialStore(tmp_path/'credentials'))
    materials=MaterialService(LearningService(learning),chats)
    def fail(_runtime):
        raise SyncStorageError('synthetic_recovery_failure')
    monkeypatch.setattr(CaptureRuntime,'recover_purges',fail)
    try:
        with pytest.raises(SyncStorageError,match='synthetic_recovery_failure'):
            CaptureRuntime(materials,workspace_id='synthetic-workspace',actor_id='actor',device_id='synthetic-device',owner_mapping={'owner':'workspace-owner'},cipher=PayloadCipher(Fernet.generate_key()))
        with pytest.raises(SyncStorageError,match='recovery_required'):
            main.fetchone('SELECT * FROM conversation')
    finally:
        main.close();learning.close()


def test_mock_streaming_api_finishes_with_capture_enabled(tmp_path):
    from test_ai_conversations import read_sse,FAKE_API_KEY
    with captured_app(tmp_path) as (client,runtime,identity):
        chat=client.post('/api/ai/conversations',json={'title':'Synthetic'}).json()['conversation']['id']
        material=client.app.state.materials.create(identity,'conversation',chat,title='Source',content='SYNTHETIC MATRIX SOURCE')
        sent=client.post(f'/api/ai/conversations/{chat}/messages',json={'content':'请解释矩阵乘法','client_message_id':'synthetic-stream','source_scope':{'mode':'reference','version_ids':[material['id']]}})
        assert sent.status_code==202,sent.text
        run=sent.json()['run']
        read_sse(client,run['id'])
        assert client.app.state.conversations.owned_run(identity['id'],run['id'])['status']=='succeeded'
        saved=records(runtime,'main','ordinary_answer')
        assert saved
        exported=body(runtime,'main',saved[-1])
        assert exported['messages'][-1]['content']=='矩阵乘法的核心是行列对应相乘再求和。'
        assert FAKE_API_KEY not in json.dumps(exported,ensure_ascii=False)
        assert exported['snapshot']['generation_trace']['status']=='succeeded'


@pytest.mark.parametrize('status', ['succeeded', 'failed', 'canceled'])
def test_first_question_title_waits_for_its_answer_source(tmp_path, status):
    with captured_app(tmp_path) as (client, runtime, identity):
        chats = client.app.state.conversations
        cid = chats.create_conversation(identity['id'])['conversation']['id']
        before = records(runtime, 'main', 'conversation')
        assert body(runtime, 'main', before[-1])['title_proof'] == {'kind': 'placeholder'}
        pending = chats.prepare_run(identity['id'], cid, content='Synthetic first question',
                                    client_message_id='first-question')
        run = pending['run']['id']
        assert records(runtime, 'main', 'ordinary_answer') == []
        assert records(runtime, 'main', 'conversation') == before
        assert chats.owned_conversation(identity['id'], cid)['title_source'] == 'fallback'
        chats.finalize_run(run, status, content='Saved partial or complete answer',
                           error_kind='interrupted' if status == 'failed' else None)
        answer = records(runtime, 'main', 'ordinary_answer')[-1]
        title = records(runtime, 'main', 'conversation')[-1]
        proof = body(runtime, 'main', title)['title_proof']
        assert proof['kind'] == 'question'
        assert proof['question_id'] == pending['run']['request_message_id']
        assert any(ref['revision_id'] == answer['revision_id'] and ref['role'] == 'content'
                   for ref in title['revision']['refs'])
        assert title['group_id'] == answer['group_id']
