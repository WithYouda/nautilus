"""Native notification snapshots stop only the actual answer jobs they name."""
import json
import time
from app.generation_activity import current,stop
from test_model_control import RecordingProvider,make_client,authorize,configure_provider,make_scope,message_path,message_payload


def test_notification_stop_preserves_partial_text_and_does_not_cancel_new_answer(tmp_path):
    provider=RecordingProvider()
    with make_client(tmp_path,provider) as client:
        authorize(client);configure_provider(client)
        first,_,_=make_scope(client,provider,'conversation')
        second=client.post('/api/ai/conversations',json={}).json()['conversation']['id']
        provider.hold=True
        accepted=client.post(message_path('conversation',first),json=message_payload('conversation','first')).json()
        assert provider.started.wait(2)
        snapshot=json.dumps(current(client.app))
        later=client.post(message_path('conversation',second),json=message_payload('conversation','later')).json()
        until=time.monotonic()+3
        while not client.app.state.ai_runs._runs[accepted['run']['id']].text and time.monotonic()<until:time.sleep(.01)
        client.portal.call(stop,client.app,snapshot)
        run=client.app.state.conversations.owned_run(client.app.state.auth.ensure_local_identity()['id'],accepted['run']['id'])
        assert run['status']=='canceled'
        messages=client.get('/api/ai/conversations/'+first).json()['messages']
        assert any(m['role']=='assistant' and 'answer' in m['content'] for m in messages)
        remaining=current(client.app)
        assert remaining==[{'kind':'conversation','id':later['run']['id']}]
        client.portal.call(stop,client.app,json.dumps(remaining))
        assert current(client.app)==[]


def test_discussion_notification_uses_existing_cancel_and_keeps_partial_answer(tmp_path):
    provider=RecordingProvider()
    with make_client(tmp_path,provider) as client:
        authorize(client);configure_provider(client)
        discussion,_,_=make_scope(client,provider,'discussion')
        provider.hold=True
        accepted=client.post(message_path('discussion',discussion),json=message_payload('discussion','held')).json()
        assert provider.started.wait(2)
        identifier=accepted['turns'][-1]['id']
        until=time.monotonic()+3
        while time.monotonic()<until:
            row=client.app.state.discussions.db.fetchone('SELECT assistant_content FROM learning_discussion_turn WHERE id=?',(identifier,))
            if row and row[0]:break
            time.sleep(.01)
        snapshot=current(client.app)
        assert {'kind':'discussion','id':identifier} in snapshot
        client.portal.call(stop,client.app,json.dumps(snapshot))
        row=client.app.state.discussions.db.fetchone('SELECT status,reason,assistant_content FROM learning_discussion_turn WHERE id=?',(identifier,))
        assert row['status']=='failed' and row['reason']=='cancelled' and 'answer' in row['assistant_content']
        assert current(client.app)==[]
