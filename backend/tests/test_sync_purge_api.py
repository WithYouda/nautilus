"""Existing authenticated purge routes bind displayed scope to all holders."""
from test_sync_receive import peer
from test_sync_capture import completed_source
from test_sync_purge_domains import artifact_history


def test_material_route_requires_scope_and_reports_offline_holder(tmp_path):
    with peer(tmp_path,'A') as (client,runtime,identity,_):
        chat,material,_=completed_source(client,identity)
        root=material['material_id']
        endpoint=f"/api/materials/conversation/{chat}/{root}/purge"
        assert client.post(endpoint).status_code==409
        assert not runtime.purges.all_fences()
        preview=client.get(f'/api/sync/purges/material/{root}/preview').json()
        runtime.purges.ledger.record_pair('offline-device','synthetic-pair')
        assert client.post(endpoint,headers={'X-Nautilus-Purge-Scope':preview['digest']}).status_code==409
        assert not runtime.purges.all_fences()
        preview=client.get(f'/api/sync/purges/material/{root}/preview').json()
        result=client.post(endpoint,headers={'X-Nautilus-Purge-Scope':preview['digest']})
        assert result.status_code==200,result.text
        report=result.json()['purge']
        assert report['status']=='pending' and not report['sync']['complete']
        assert report['sync']['devices']['offline-device']=='pending'
        assert report['sync']['devices'][runtime.purges.ledger.device_id]=='erased'
        refreshed=client.get(f'/api/sync/purges/material/{root}').json()
        assert refreshed['sync']==report['sync']


def test_managed_artifact_route_uses_existing_confirmation_and_command_once(tmp_path):
    with peer(tmp_path,'A') as (client,runtime,identity,_):
        _,artifact,_=artifact_history(runtime,identity)
        identifier=artifact['id']
        preview=client.get(f'/api/sync/purges/artifact/{identifier}/preview').json()
        body=dict(expected_version=5,confirmation='PURGE',idempotency_key='api-purge')
        response=client.post(f'/api/learning/artifacts/{identifier}/purge',json=body,
                            headers={'X-Nautilus-Purge-Scope':preview['digest']})
        assert response.status_code==200,response.text
        assert response.json()['purge']['status']=='complete'
        report=client.get(f'/api/learning/purges/artifact/{identifier}').json()
        assert report['sync']['complete']
        assert runtime.databases['learning'].fetchone("SELECT count(*) FROM learning_event WHERE event_type='artifact.purged'")[0]==1
