"""UI invalidation follows applied business changes, never receive-only staging."""
from test_sync_receive import peer, synthetic_bundle, deliver
from test_ai_conversations import make_client, streaming_handler, authorize


def test_revision_auth_staging_apply_and_replay(tmp_path):
    with peer(tmp_path, 'B') as (client, runtime, identity, _):
        response = client.get('/api/sync/revision')
        assert response.status_code == 200
        assert response.headers['cache-control']=='no-store'
        before = response.json()['revision']
        assert len(before)==64
        bundle=synthetic_bundle()
        deliver(runtime,bundle,apply=False)
        assert client.get('/api/sync/revision').json()['revision']==before
        runtime.receiver.apply(bundle[0]['group_id'])
        after=client.get('/api/sync/revision').json()['revision']
        assert after!=before
        assert client.get('/api/ai/conversations/chat').json()['conversation']['title']=='Synthetic'
        runtime.receiver.apply(bundle[0]['group_id'])
        assert client.get('/api/sync/revision').json()['revision']==after
        client.cookies.clear()
        assert client.get('/api/sync/revision').status_code==401


def test_unbound_host_has_no_revision(tmp_path):
    with make_client(tmp_path,streaming_handler) as client:
        authorize(client)
        assert client.get('/api/sync/revision').json()=={'revision':None}
