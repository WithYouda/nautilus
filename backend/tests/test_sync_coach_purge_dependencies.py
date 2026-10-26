"""Exact answer dependency erasure through actual signals and Core private rows."""
import asyncio
import copy
import json
from uuid import uuid4

from app.coach_integrations import erase_answer_dependencies
from app.coach_sources import input_state
from app.core.background_coach import original
from app.core.coach_commands import ClaimCoachRun, FinishCoachRun
from app.learning_domain import Principal
from app.material_purge import erase_ordinary
from app.sync_purge_scope import before, changed
from test_ai_conversations import configure_provider, make_client
from test_background_coach_signals import bound_room
from test_learning_verifications import IDENTITY
from test_project_runtime import ready_discussion
from test_teaching_output_runtime import StructuredTeachingProvider, checked, proposal
from test_teaching_runtime import chat_turn


NOW = '2026-10-26T07:00:00Z'


def coach_copy(service,identity,answer_id,kind,label):
    """Use the production signal collector and audited Core commands.

    The source answer itself comes from a real MockTransport run; an exact
    ref makes related/unrelated copies independent of automatic batch order.
    """
    owner=identity['id'];service.sync_signals(owner)
    signal=service.db.fetchone('SELECT * FROM learning_coach_signal WHERE owner_id=? AND answer_kind=? AND answer_id=?',
        (owner,kind,answer_id))
    assert signal is not None
    ref=dict(kind='answer',id=signal['id'],revision=signal['revision'],action_id=signal['action_id'],
        delegation_id=signal['delegation_id'],session_id=signal['session_id'],plan_id=signal['plan_id'])
    with service.db.transaction() as c:
        inputs=input_state(c,owner,'global',None,[ref],service.chats)
    run_id=str(uuid4());core=service.learning.core;principal=Principal.user(owner)
    core.execute(principal,ClaimCoachRun(run_id=run_id,scope='global',trigger='manual',inputs=inputs,
        provider_snapshot={}),label+'-claim')
    target=next((item for item in inputs['targets'] if item['kind']=='task'),inputs['targets'][0])
    core.execute(principal,FinishCoachRun(run_id=run_id,expected_revision=1,status='succeeded',candidates=[dict(
        title=label,explanation=label+'_PRIVATE_COPY',unknowns=[],source_refs=[ref],
        target={key:target[key] for key in ('kind','plan_id','action_id','delegation_id','object_id')})]),label+'-finish')
    assert service.db.fetchone('SELECT COUNT(*) FROM learning_coach_private WHERE owner_id=? AND run_id=?',(owner,run_id))[0]==2
    return run_id,dict(signal)


def saved_copy(db,owner,run_id):
    return {table:[dict(row) for row in db.fetchall('SELECT * FROM '+table+' WHERE owner_id=? AND '+column+'=? ORDER BY rowid',
        (owner,run_id))] for table,column in (('learning_coach_private','run_id'),('learning_coach_run','id'),
        ('learning_coach_tombstone','run_id'),('learning_coach_run_source','run_id'))}


def assert_erased(db,owner,run_id):
    rows=db.fetchall('SELECT * FROM learning_coach_private WHERE owner_id=? AND run_id=?',(owner,run_id))
    assert rows and all(row['content_json'] is None and row['content_hash'] is None and row['purged_at']==NOW for row in rows)
    run=db.fetchone('SELECT * FROM learning_coach_run WHERE owner_id=? AND id=?',(owner,run_id))
    assert run['status']=='purged' and run['reason']=='content_purged' and run['provider_snapshot_json']=='{}'
    assert db.fetchone('SELECT purged_at FROM learning_coach_tombstone WHERE owner_id=? AND run_id=?',(owner,run_id))[0]==NOW
    with db.transaction() as c:
        assert original(c,owner,run_id) is None


def test_material_answer_erases_only_its_real_coach_copies_and_durable_retry(tmp_path):
    provider=StructuredTeachingProvider()
    with make_client(tmp_path,provider) as client:
        identity,_,_,cid=bound_room(client);owner=identity['id']
        checked(client,configure_provider(client))
        material=client.post('/api/materials/conversation/'+cid,json={'title':'Synthetic source','content':'MATERIAL_PRIVATE'}).json()
        provider.next={'body':'可把这项工作单独安排。','proposal':proposal(assignment_signal={
            'kind':'separate_work_requested','quote':'单独安排一个任务'})}
        first=chat_turn(client,cid,'请单独安排一个任务',source_scope={'mode':'reference','version_ids':[material['id']]})
        service=client.app.state.background_coach;db=service.db
        dependent,signal=coach_copy(service,identity,first['id'],'conversation','dependent')
        second=chat_turn(client,cid,'另外单独安排一个任务',source_scope={'mode':'unspecified','version_ids':[]})
        unrelated,_=coach_copy(service,identity,second['id'],'conversation','unrelated')
        unrelated_before=copy.deepcopy(saved_copy(db,owner,unrelated))
        events=db.fetchone('SELECT COUNT(*) FROM learning_event')[0]
        # Same plan, same session and same chat are not erasure dependencies.
        with db.transaction() as c:
            assert erase_answer_dependencies(c,owner,NOW,source_message_ids=[signal['source_id']])==[]
            assert erase_answer_dependencies(c,owner,NOW,source_turn_ids=[first['id']])==[]
            assert erase_answer_dependencies(c,'unrelated-owner',NOW,source_message_ids=[first['id']])==[]
        # Clear the actual ordinary source first; retry must not read it back.
        ordinary=client.app.state.conversations.database
        with ordinary.transaction() as c:
            targets=erase_ordinary(c,owner,material['material_id'],NOW)
        assert targets and ordinary.fetchone('SELECT content FROM message WHERE id=?',(first['id'],))[0]==''
        with db.transaction() as c:
            previous=before(c,owner)
            assert erase_answer_dependencies(c,owner,NOW,source_message_ids=[first['id'],first['id']])==[dependent]
            scope=changed(c,owner,dict(kind='material_root',object_id=material['material_id']),previous)
        assert_erased(db,owner,dependent)
        assert saved_copy(db,owner,unrelated)==unrelated_before
        assert {item['key']['run_id'] for item in scope['private'] if item['source_table']=='learning_coach_private'}=={dependent}
        assert db.fetchone('SELECT COUNT(*) FROM learning_event')[0]==events
        assert db.fetchone('SELECT answer_id FROM learning_coach_signal WHERE owner_id=? AND id=?',(owner,signal['id']))[0]==first['id']
        assert db.fetchone("SELECT COUNT(*) FROM learning_coach_run_source WHERE owner_id=? AND run_id=? AND source_kind='answer'",(owner,dependent))[0]==1
        after=copy.deepcopy(saved_copy(db,owner,dependent))
        with db.transaction() as c:
            assert erase_answer_dependencies(c,owner,'2026-10-27T07:00:00Z',source_message_ids=[first['id']])==[dependent]
        assert saved_copy(db,owner,dependent)==after and saved_copy(db,owner,unrelated)==unrelated_before


def test_discussion_turn_dependency_uses_turn_identity_and_preserves_sibling_run(tmp_path):
    provider=StructuredTeachingProvider()
    with make_client(tmp_path,provider) as client:
        async def journey():
            discussions,did,_,_=await ready_discussion(client,provider)
            provider.next={'body':'先核对当前工作中的阻塞。','proposal':proposal(assignment_signal={
                'kind':'cannot_continue','quote':'暂时无法继续'})}
            first=(await discussions.send(IDENTITY,did,'我暂时无法继续','first-signal'))['turns'][-1]
            service=client.app.state.background_coach
            dependent,_=coach_copy(service,IDENTITY,first['id'],'discussion','discussion-dependent')
            second=(await discussions.send(IDENTITY,did,'另一处暂时无法继续','second-signal'))['turns'][-1]
            unrelated,_=coach_copy(service,IDENTITY,second['id'],'discussion','discussion-unrelated')
            return first,second,dependent,unrelated
        first,second,dependent,unrelated=asyncio.run(journey())
        db=client.app.state.learning.database;owner=IDENTITY['id']
        unaffected=copy.deepcopy(saved_copy(db,owner,unrelated))
        with db.transaction() as c:
            assert erase_answer_dependencies(c,owner,NOW,source_message_ids=[first['id']])==[]
            assert erase_answer_dependencies(c,owner,NOW,source_turn_ids=[first['id']])==[dependent]
        assert_erased(db,owner,dependent)
        assert saved_copy(db,owner,unrelated)==unaffected
        assert db.fetchone('SELECT status FROM learning_discussion_turn WHERE id=?',(second['id'],))[0]=='succeeded'
