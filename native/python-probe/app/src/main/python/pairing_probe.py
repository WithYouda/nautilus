"""Fixed Android bilateral check in newly created, disposable workspaces.

This module is excluded from the production APK. The visible check app's
existing history/drafts are only read and never enrolled into these stores.
"""
import asyncio
from contextlib import AsyncExitStack
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
import time


def run(directory,metadata,native_drafts):
    import faulthandler
    with open(Path(directory)/'bilateral-threads.txt','w') as trace:
        faulthandler.dump_traceback_later(15,file=trace)
        try:return _run(directory,metadata,native_drafts)
        finally:faulthandler.cancel_dump_traceback_later()


def _run(directory,metadata,native_drafts):
    def stage(name):(Path(directory)/'bilateral-stage.txt').write_text(name)
    stage('python imports')
    import app
    import device_app
    import local_runtime
    from app.config import Settings
    from app.db import Database
    from app.learning_storage import open_learning_database
    from app.main import create_app
    from app.sync_canonical import encode
    from app.sync_host import HostBinding
    from app.sync_inventory import collect_inventory
    from app.sync_pairing import Pairing
    from app.sync_registry import require_complete_support
    from app.sync_sidecar import SyncTransportService
    stage('parent snapshot')
    state=local_runtime._state
    assert state and state.get('inventory_ready')
    parent=state['application'];credential_factory=type(parent.state.credentials)
    browser={name:deepcopy(state['settings_inventory'][name]) for name in ('local_storage','session_storage')}
    drafts=json.loads(native_drafts)
    options=json.loads(metadata)
    def parent_fingerprint():
        rows=[list(row) for row in parent.state.database.fetchall('SELECT id,content FROM message ORDER BY id')]
        return hashlib.sha256(encode(rows)).hexdigest()
    before=parent_fingerprint()
    stage('temporary workspaces')
    async def check():
        result={'checked_at_ns':time.time_ns()}
        with tempfile.TemporaryDirectory(prefix='bilateral-check-',dir=Path(directory).resolve()) as temporary:
            async with AsyncExitStack() as stack:
                nodes=[]
                for name in ('A','B'):
                    stage('initialize '+name)
                    root=Path(temporary)/name;root.mkdir(mode=0o700)
                    migrations=Path(app.__file__).parent/'migrations'
                    Database(root/'main.sqlite3',migrations).close();open_learning_database(root/'learning.sqlite3').close()
                    settings=Settings(data_dir=root,database_path=root/'main.sqlite3',migrations_dir=migrations,
                        learning_database_path=root/'learning.sqlite3',runtime_token_path=root/'runtime/access-token',host='127.0.0.1',port=0,cookie_secure=False,
                        session_ttl_seconds=28800,session_cookie_max_age_seconds=315360000)
                    application=create_app(settings,credential_store_factory=credential_factory)
                    await stack.enter_async_context(application.router.lifespan_context(application))
                    cleanup=await device_app._configure(application,settings,root,'http://synthetic-local')
                    stack.push_async_callback(asyncio.to_thread,cleanup)
                    credentials=application.state.credentials;materials=application.state.materials
                    identity=application.state.auth.ensure_local_identity()
                    binding=HostBinding(credentials)
                    review=binding.review(materials,workspace_id='synthetic-bilateral-workspace',owner_mapping={identity['id']:'synthetic-owner'})
                    runtime=binding.confirm(materials,review,confirmed_digest=review.digest);application.state.sync_capture=runtime
                    stage('transport '+name)
                    def inventory(credentials=credentials):
                        # Both workspaces have no additional attached UI. The
                        # check screen prevents changes to the main WebView;
                        # include its actual known browser/native stores too.
                        return collect_inventory(credentials,browser=browser,android_drafts=drafts)
                    service=await SyncTransportService.start(runtime,budget_bytes=8*1024*1024,settings_inventory=inventory(),**options)
                    stack.push_async_callback(service.close)
                    async def admission(runtime=runtime,inventory=inventory):
                        actual=inventory()
                        with runtime.access():require_complete_support(runtime.databases['main'].connection,runtime.databases['learning'].connection,actual)
                    manager=Pairing(credentials,service.sidecar,device_name='Synthetic '+name,validate_admission=admission,publish_grants=service.set_grants)
                    await manager.start();stack.push_async_callback(manager.close)
                    nodes.append((application,identity,runtime,service,manager))
                a,b=nodes;aid=a[3].host.device_id;bid=b[3].host.device_id
                stage('bilateral confirmation')
                request=await b[4].join(await a[4].invite());pid=request['pairing_id']
                await a[4].confirm(bid,pid)
                assert not a[3].host.grants and not b[3].host.grants
                result['single_confirmation_denied']=True
                await b[4].confirm(aid,pid)
                for _ in range(60):
                    if aid in b[3].host.grants and bid in a[3].host.grants:break
                    await asyncio.sleep(.1)
                assert aid in b[3].host.grants and bid in a[3].host.grants
                result['both_confirmations_persisted']=True
                chat=a[0].state.conversations
                conversation=chat.create_conversation(a[1]['id'],title='Synthetic bilateral content')['conversation']['id']
                prepared=chat.prepare_run(a[1]['id'],conversation,content='Synthetic question',client_message_id='synthetic-pairing-check')
                run=prepared['run'];chat.finalize_run(run['id'],'succeeded',content='SYNTHETIC BILATERAL ANSWER',reasoning_content='')
                for _ in range(100):
                    row=b[2].databases['main'].fetchone('SELECT content FROM message WHERE id=?',(run['response_message_id'],))
                    if row and row[0]=='SYNTHETIC BILATERAL ANSWER':break
                    await asyncio.sleep(.1)
                assert row and row[0]=='SYNTHETIC BILATERAL ANSWER'
                result['automatic_content_applied']=True
                stage('revocation')
                await a[4].unpair(bid,pid)
                assert not a[3].host.grants and not b[3].host.grants
                assert b[2].databases['main'].fetchone('SELECT content FROM message WHERE id=?',(run['response_message_id'],))[0]=='SYNTHETIC BILATERAL ANSWER'
                result['unpaired_both_sides']=True;result['received_content_preserved']=True
                result['actual_native_draft_keys']=len(drafts)
            result['temporary_children_closed']=all(node[3].sidecar.process.returncode==0 for node in nodes)
        result['temporary_workspaces_removed']=not Path(temporary).exists()
        assert before==parent_fingerprint();result['parent_content_unchanged']=True
        stage('complete')
        return result
    return json.dumps(asyncio.run(check()))
