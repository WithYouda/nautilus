"""Native-host controls: real HTTP authorization, review, and bilateral sidecars."""
from contextlib import ExitStack
import time

from app.sync_control import DeviceSyncControl
from app.sync_inventory import collect_inventory
from test_ai_conversations import make_client, streaming_handler, authorize
from test_sync_transport_e2e import BIN

BASE='/api/sync/devices'


def attach(client,name):
    async def create():
        async def inventory():
            return collect_inventory(client.app.state.credentials,
                browser={'local_storage':{},'session_storage':{}},android_drafts={})
        control=DeviceSyncControl(client.app,launch_options=lambda:{'executable':BIN},
            device_name=name,read_inventory=inventory,budget_bytes=lambda:8*1024*1024)
        client.app.state.sync_control=control
        return control
    return client.portal.call(create)


def command(client,action,**values):
    response=client.post(BASE,json={'action':action,**values})
    assert response.status_code==200,(action,response.status_code,response.text[:300])
    return response.json()


def wait_for(read,predicate):
    until=time.monotonic()+15
    while time.monotonic()<until:
        value=read()
        if predicate(value):return value
        time.sleep(.05)
    raise AssertionError('device control condition not reached')


def test_first_binding_preview_bilateral_join_restart_and_unpair(tmp_path):
    with ExitStack() as stack:
        a=stack.enter_context(make_client(tmp_path/'A',streaming_handler))
        b=stack.enter_context(make_client(tmp_path/'B',streaming_handler))
        for client in (a,b):authorize(client)
        ca,cb=attach(a,'A'),attach(b,'B')
        aowner=a.app.state.auth.ensure_local_identity()['id']
        first=a.app.state.conversations.create_conversation(aowner,title='Synthetic before review')['conversation']['id']
        review=command(a,'review')['review']
        assert review['conversations']==1 and ca.binding.load() is None
        assert a.get(BASE).headers['Cache-Control']=='no-store'
        # Changing current content invalidates the exact approval, with no capture installed.
        a.app.state.conversations.create_conversation(aowner,title='New during review')
        stale=a.post(BASE,json={'action':'confirm-review','digest':review['digest']})
        assert stale.status_code==409 and ca.binding.load() is None
        review=command(a,'review')['review']
        invite=command(a,'confirm-review',digest=review['digest'])['status']['invitation']
        review_b=command(b,'join',code=invite)['review']
        assert review_b['peer_name']=='A' and cb.binding.load() is None
        ap=a.get(BASE).json()['pending'][0]
        command(a,'confirm',peer_id=ap['id'],pairing_id=ap['pairing_id'])
        assert not ca.transport.host.grants
        joined=command(b,'confirm-review',digest=review_b['digest'])['status']
        assert cb.binding.load()['workspace_id']==ca.binding.load()['workspace_id']
        wait_for(lambda:a.get(BASE).json(),lambda value:len(value['peers'])==1)
        wait_for(lambda:b.app.state.database.fetchone('SELECT title FROM conversation WHERE id=?',(first,)),lambda row:row and row[0]=='Synthetic before review')
        # Device permissions survive a transport restart, without rebinding or a new approval.
        actor=ca.binding.load()['actor_id']
        status=command(a,'retry')['status']
        assert ca.binding.load()['actor_id']==actor and len(status['peers'])==1
        p=status['peers'][0]
        command(a,'unpair',peer_id=p['id'],pairing_id=p['pairing_id'])
        assert not ca.transport.host.grants
        wait_for(lambda:b.get(BASE).json(),lambda value:not value['peers'])
        assert b.app.state.database.fetchone('SELECT title FROM conversation WHERE id=?',(first,))[0]=='Synthetic before review'


def test_controls_require_session_native_host_and_saved_review(tmp_path):
    with make_client(tmp_path,streaming_handler) as client:
        assert client.get(BASE).status_code==401
        authorize(client)
        assert client.get(BASE).json()=={'available':False}
        assert client.post(BASE,json={'action':'review'}).status_code==409
        control=attach(client,'Only local')
        assert client.post(BASE,json={'action':'review','workspace_id':'untrusted'}).status_code==422
        assert client.post(BASE,json={'action':'confirm-review','digest':'0'*64}).status_code==409
        assert control.binding.load() is None
        assert not client.app.state.database.fetchone("SELECT 1 FROM sqlite_master WHERE name='sync_identity'")
