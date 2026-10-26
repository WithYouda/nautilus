import pytest

from app.core.commands import StartSession
from test_sync_receive import peer, deliver, groups
from test_sync_learning_stream import chain
from test_learning_verifications import verification_service, CHALLENGE, PASS


@pytest.mark.asyncio
async def test_service_verification_submission_completion_flows_through_real_capture_and_receive(tmp_path):
    with peer(tmp_path/'a','A') as (a,ar,ai,_), peer(tmp_path/'b','B') as (b,br,bi,_):
        created=chain(a.app.state.learning.database,ai['id'])
        session=created['core'].execute(created['principal'],StartSession(delegation_id=created['delegation'],expected_version=2),'session')
        service=verification_service(a.app.state.learning.database,[CHALLENGE,PASS])
        current=await service.start(ai,dict(action_id=created['action'],delegation_id=created['delegation'],session_id=session['id'],mode='ai_challenge'),'verification')
        current=await service.submit(ai,current['id'],dict(responses={'q1':'合成作答'},request_key='answer',evidence_condition='independent'))
        current=await service.evaluate(ai,current['id'],current['latest_submission_id'],'evaluation')
        current=service.confirm(ai,current['id'],current['latest_submission_id'],current['evaluation']['id'])
        for group in groups(ar):deliver(br,ar.receiver.export_group('B',group))
        db=b.app.state.learning.database
        assert db.fetchone('SELECT status FROM learning_action WHERE id=?',(created['action'],))[0]=='completed'
        assert db.fetchone('SELECT COUNT(*) FROM learning_verification_submission')[0]==1
        assert db.fetchone('PRAGMA foreign_key_check') is None
        assert db.fetchone('SELECT execution_device_id FROM learning_session WHERE id=?',(session['id'],))[0]=='device-A'
        state=b.app.state.learning.overview(bi)
        assert next(item for item in state['sessions'] if item['id']==session['id'])['local_execution'] is False
