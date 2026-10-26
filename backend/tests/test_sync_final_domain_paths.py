"""Remaining S4 service -> captured group -> receiver paths, synthetic only."""
from datetime import datetime, timedelta
import json

import pytest

from app.coach_reminders import ReminderSettings, CoachReminders
from app.continuity import ContinuityService
from app.core.commands import EndSession, StartSession
from app.core.learning import LearningCore
from app.learning_service import LearningService
from app.material_files import prepare_material_file
from app.material_ocr import MaterialOCR
from app.providers import ProviderConfig
from app.sync_storage import validate_sync_schema
from test_learning_verifications import response_transport
from test_material_file_inputs import image_bytes
from test_sync_capture import records
from test_sync_learning_stream import chain
from test_sync_receive import deliver, groups, peer


def transfer(source,target):
    for group in groups(source):deliver(target,source.receiver.export_group('B',group))


def current_namespace(runtime):
    for store in runtime.stores.values():
        assert len(validate_sync_schema(store.db.connection))==44
        assert store.db.fetchone('SELECT max(version) FROM sync_schema_version')[0]==15


@pytest.mark.asyncio
async def test_ocr_confirmation_captures_derived_version_and_confirmed_job_in_one_receivable_group(tmp_path,monkeypatch):
    with peer(tmp_path/'a','A') as (a,source,ai,_),peer(tmp_path/'b','B') as (b,target,bi,_):
        current_namespace(source);current_namespace(target)
        materials=a.app.state.materials
        chat=a.app.state.conversations.create_conversation(ai['id'],title='OCR confirmation')['conversation']['id']
        raw=image_bytes();metadata=prepare_material_file('source.png',raw)
        version=materials.create(ai,'conversation',chat,title='OCR source',content=metadata['content'],
            original=(raw,'source.png',metadata['media_type']),file_metadata=metadata)
        config=ProviderConfig(base_url='https://synthetic.invalid/v1',model='synthetic-ocr',api_key='SYNTHETIC_PRIVATE_KEY')
        ocr=MaterialOCR(materials,None,transport=response_transport(['Synthetic OCR draft']))
        monkeypatch.setattr(ocr,'_runtime',lambda _: (dict(id='SYNTHETIC_LOCAL_PROFILE',config_version=1),config,'SYNTHETIC_LOCAL_MODEL'))
        job=(await ocr.start(ai,'conversation',chat,version['id']))['job']['id']
        await ocr.tasks[job]
        assert source.databases['learning'].fetchone('SELECT status FROM learning_material_ocr WHERE id=?',(job,))[0]=='review'
        reviewed=ocr.confirm(ai,'conversation',chat,version['id'],job,[dict(number=1,text='Confirmed OCR source text')])
        derived_change=next(value for value in records(source,'learning','material_version') if value['revision']['object_id']==reviewed['id'])
        ocr_change=records(source,'learning','material_ocr')[-1]
        assert derived_change['group_id']==ocr_change['group_id']
        bundle=source.receiver.export_group('B',derived_change['group_id'])
        assert {'material_version','material_ocr'}<={value['revision']['kind'] for value in bundle[1]}
        with monkeypatch.context() as patch:
            patch.setattr('app.material_ocr.build_provider',lambda *_a,**_k:pytest.fail('Receiver cannot execute OCR'))
            patch.setattr('app.material_ocr.render_material_page',lambda *_a,**_k:pytest.fail('Receiver cannot render OCR'))
            transfer(source,target)
        db=target.databases['learning']
        assert db.fetchone('SELECT owner_id,status,result_version_id FROM learning_material_ocr WHERE id=?',(job,))[:]==(
            bi['id'],'confirmed',reviewed['id'])
        row=db.fetchone('SELECT content,provenance_json FROM learning_task_material WHERE id=?',(reviewed['id'],))
        assert 'Confirmed OCR source text' in row['content']
        provenance=json.loads(row['provenance_json'])
        assert provenance['source_version_id']==version['id'] and provenance['ocr_job_id']==job
        assert b.app.state.materials.original(bi,'conversation',chat,reviewed['id'])['content']==raw
        assert db.fetchone("SELECT count(*) FROM learning_material_ocr WHERE status='running'")[0]==0
        before=db.fetchone('SELECT count(*) FROM learning_task_material')[0]
        deliver(target,bundle)
        assert db.fetchone('SELECT count(*) FROM learning_task_material')[0]==before


def test_library_member_removal_is_captured_and_keeps_other_scope_links_and_originals(tmp_path):
    with peer(tmp_path/'a','A') as (a,source,ai,_),peer(tmp_path/'b','B') as (b,target,bi,_):
        chats=a.app.state.conversations;materials=a.app.state.materials
        source_chat=chats.create_conversation(ai['id'],title='Original scope')['conversation']['id']
        borrower=chats.create_conversation(ai['id'],title='Borrowed scope')['conversation']['id']
        version=materials.create(ai,'conversation',source_chat,title='Shared original',content='Shared source text',
            original=(b'SYNTHETIC SHARED ORIGINAL','source.txt','text/plain'))
        materials.store_in_library(ai,'conversation',source_chat,version['material_id'])
        materials.use_library(ai,'conversation',borrower,version['id'])
        transfer(source,target)
        assert b.app.state.materials.library_visible(bi['id'],version['material_id'])
        materials.remove_from_library(ai,version['material_id'])
        change=records(source,'learning','material_membership')[-1]
        bundle=source.receiver.export_group('B',change['group_id'])
        deliver(target,bundle)
        assert b.app.state.materials.in_library(bi['id'],version['material_id'])
        assert not b.app.state.materials.library_visible(bi['id'],version['material_id'])
        assert b.app.state.materials.linked_versions(bi['id'],'conversation',borrower)=={version['id']}
        assert b.app.state.materials.original(bi,'conversation',borrower,version['id'])['content']==b'SYNTHETIC SHARED ORIGINAL'
        assert target.databases['learning'].fetchone('SELECT purged_at FROM learning_task_material WHERE id=?',(version['id'],))[0] is None
        deliver(target,bundle)
        assert target.receiver.frontier(change['actor_id'],'learning')['applied']>=change['seq']


def test_real_reminder_occurrence_return_review_and_usage_groups_receive_without_scheduling_or_execution(tmp_path,monkeypatch):
    with peer(tmp_path/'a','A') as (a,source,ai,_),peer(tmp_path/'b','B') as (b,target,bi,_):
        reminders=a.app.state.coach_reminders
        clock=[datetime.fromisoformat('2027-03-17T08:59:00+00:00')]
        reminders.clock=lambda:clock[0].isoformat()
        settings=ReminderSettings(enabled=True,quiet_enabled=False,followup_enabled=False,
            study_times=[dict(id='morning',time='09:00',weekdays=[1,2,3,4,5,6,7])]).model_dump(mode='json')
        reminders.save(ai,settings,0,'e2e-settings')
        clock[0]+=timedelta(minutes=1)
        due=reminders.view(ai)['due'][0]
        assert reminders.dispatch(ai,due['id'],due['revision'],'e2e-dispatch')['claimed']
        created=chain(source.databases['learning'],ai['id'],'activity-e2e')
        session=created['core'].execute(created['principal'],StartSession(delegation_id=created['delegation'],expected_version=2),'e2e-start')
        created['core'].execute(created['principal'],EndSession(session_id=session['id'],disposition='interrupted',expected_version=3),'e2e-interrupt')
        continuity=ContinuityService(LearningService(source.databases['learning']))
        card=continuity.get(ai)
        continuity.decide(ai,card['id'],'review_card_shown','e2e-shown')
        resumed=continuity.decide(ai,card['id'],'continue','e2e-continue')
        continuity.decide(ai,card['id'],'entered','e2e-entered',session_id=resumed['session_id'])
        expected_usage={value['id'] for value in source.databases['learning'].fetchall('SELECT id FROM learning_usage_event')}
        assert expected_usage
        for kind in ('coach_reminder','learning_return_review','learning_usage_event'):assert records(source,'learning',kind)
        with monkeypatch.context() as patch:
            patch.setattr(CoachReminders,'_sync',lambda *_a,**_k:pytest.fail('Receiver cannot schedule reminders'))
            patch.setattr(LearningCore,'execute',lambda *_a,**_k:pytest.fail('Receiver cannot execute Core commands'))
            patch.setattr(LearningCore,'execute_in_transaction',lambda *_a,**_k:pytest.fail('Receiver cannot execute Core commands'))
            transfer(source,target)
        db=target.databases['learning']
        assert db.fetchone('SELECT owner_id,status,execution_device_id FROM learning_coach_reminder WHERE id=?',(due['id'],))[:]==(
            bi['id'],'dispatched','device-A')
        assert db.fetchone('SELECT count(*) FROM learning_coach_reminder_budget')[0]==0
        assert db.fetchone('SELECT owner_id FROM learning_return_review WHERE id=?',(card['id'],))[0]==bi['id']
        assert {value['id'] for value in db.fetchall('SELECT id FROM learning_usage_event')}==expected_usage
        assert db.fetchone('SELECT status,execution_device_id FROM learning_session WHERE id=?',(resumed['session_id'],))[:]==('running','device-A')
        before=db.fetchone('SELECT count(*) FROM learning_event')[0]
        transfer(source,target)
        assert db.fetchone('SELECT count(*) FROM learning_event')[0]==before
