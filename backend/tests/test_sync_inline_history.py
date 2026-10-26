"""Legacy setup plan prose can be removed without changing learning facts."""
import copy
import sqlite3

import pytest

from app.core.events import event_digest
from app.core.learning import LearningCore
from app.core.plan_organization import CLEARED_TITLE
from app.learning_domain import Principal
from app.sync_canonical import encode, parse, revision_id
from app.sync_history_redaction import (finish_dispositions, index_replacement, prepare, project, validate_replacement)
from app.sync_inline_history import affected_inline_roots, erase_inline_plan
from app.sync_storage import SyncStorageError
from test_learning_setup import setup_command
from test_sync_history_redaction import configure, fence, proof, replace_head, store_view
from test_sync_learning_stream import NOW, SOURCE, TARGET, capture, worlds  # noqa: F401
from test_sync_learning_stream_ext import receive, rehash


def setup(source,runtime,key,**changes):
    result=LearningCore(source).execute(Principal.user(SOURCE),setup_command(**changes),key)
    deps=[capture(source,runtime,kind,result[kind+'_id']) for kind in ('outcome','action')]
    original=capture(source,runtime,'setup',result['setup_id'])
    return result,deps,original


def save_safe(db,runtime,original,safe,purge):
    with db.transaction() as c:
        store_view(db,runtime,safe)
        index_replacement(runtime,c,*safe,proof(original,purge,safe[0]),runtime.history_fences)
        replace_head(db,original[0],safe[0])


def receive_safe(db,runtime,original,safe,purge):
    with db.transaction() as c:
        store_view(db,runtime,safe)
        index_replacement(runtime,c,*safe,proof(original,purge,safe[0]),runtime.history_fences)
        project(runtime,c,*safe,TARGET,proof(original,purge,safe[0]),runtime.history_fences)


@pytest.mark.parametrize('version',[1,2])
def test_real_legacy_setup_and_step_clear_only_plan_prose_and_replay(worlds,version):
    (source,runtime),(target,target_runtime)=worlds
    configure(source,runtime,version=version);configure(target,target_runtime)
    first,deps,original=setup(source,runtime,'legacy-first',plan_title='PLAN_PRIVATE_CANARY',plan_description='PLAN_DESCRIPTION_PRIVATE')
    # The old schema-1 contract remains strict; start a second original setup
    # aggregate rather than relying on any newer private organization schema.
    second,second_deps,step=setup(source,runtime,'legacy-step',plan_id=first['plan_id'],action_title='SECOND_TASK_RETAINED')
    other,other_deps,unrelated=setup(source,runtime,'unrelated',plan_title='UNRELATED_PLAN_RETAINED')
    goal_before=dict(source.fetchone('SELECT * FROM learning_goal WHERE id=?',(first['goal_id'],)))
    plans_before={row['id']:dict(row) for row in source.fetchall('SELECT * FROM learning_plan')}
    events_before={row['event_id']:dict(row) for row in source.fetchall('SELECT * FROM learning_event')}
    purge=fence(runtime,first['plan_id'],'inline','plan_content')
    runtime.history_fences=[purge];target_runtime.history_fences=[purge]
    assert affected_inline_roots(purge,original[1])==[dict(kind='plan_content',object_id=first['plan_id'])]
    assert affected_inline_roots(purge,unrelated[1])==[]
    safe=prepare(runtime,purge,*original)
    save_safe(source,runtime,original,safe,purge)
    safe_step=prepare(runtime,purge,*step)
    save_safe(source,runtime,step,safe_step,purge)
    for old,new in ((original,safe),(step,safe_step)):
        old_body=old[1]
        old_event=old_body['events'][0].get('event',old_body['events'][0])
        envelope=new[1]['events'][0]
        old_payload=parse(old_event['payload_json'].encode())
        payload=parse(envelope['event']['payload_json'].encode())
        assert payload==old_payload | {'plan':old_payload['plan'] | {'title':CLEARED_TITLE,'description':''}}
        assert envelope['source_event_hash']==old_event.get('event_hash',old_body['events'][0].get('source_event_hash'))
        assert envelope['event']['previous_hash']==old_event['previous_hash']
        validate_replacement(*new,proof(old,purge,new[0]),[purge],original_revision=old[0],original_body=old[1])
    with source.transaction() as c:
        changed=erase_inline_plan(runtime,c,SOURCE,first['plan_id'],NOW)
        finish_dispositions(c,safe[1],SOURCE)
    assert set(changed)=={safe[1]['events'][0]['event']['event_id'],safe_step[1]['events'][0]['event']['event_id']}
    origins={row['event_id']:dict(row) for row in source.fetchall('SELECT * FROM sync_event_origin')}
    for old in (original,step):
        event=old[1]['events'][0].get('event',old[1]['events'][0])
        origin=origins[event['event_id']]
        assert origin['revision_id']==revision_id(old[0])
        assert origin['source_event_hash']==events_before[event['event_id']]['event_hash']
        assert origin['local_event_hash']!=origin['source_event_hash']
    with source.transaction() as c:
        assert erase_inline_plan(runtime,c,SOURCE,first['plan_id'],NOW)==[]
    assert {row['event_id']:dict(row) for row in source.fetchall('SELECT * FROM sync_event_origin')}==origins
    assert dict(source.fetchone('SELECT * FROM learning_goal WHERE id=?',(first['goal_id'],)))==goal_before
    assert dict(source.fetchone('SELECT * FROM learning_plan WHERE id=?',(other['plan_id'],)))==plans_before[other['plan_id']]
    for old in [*deps,*second_deps,*other_deps]:
        receive(target,target_runtime,old)
    receive_safe(target,target_runtime,original,safe,purge)
    receive_safe(target,target_runtime,step,safe_step,purge)
    receive(target,target_runtime,unrelated)
    assert target.fetchone('SELECT COUNT(*) FROM learning_setup')[0]==3
    assert target.fetchone('SELECT title,description FROM learning_plan WHERE id=?',(first['plan_id'],))[:]==(CLEARED_TITLE,'')
    assert target.fetchone('SELECT title FROM learning_plan WHERE id=?',(other['plan_id'],))[0]=='UNRELATED_PLAN_RETAINED'
    assert target.fetchone('SELECT original_intent FROM learning_goal WHERE id=?',(first['goal_id'],))[0]==goal_before['original_intent']
    assert target.fetchone('SELECT title FROM learning_action WHERE id=?',(second['action_id'],))[0]=='SECOND_TASK_RETAINED'
    assert LearningCore(source).replay(Principal.user(SOURCE),sync_runtime=runtime)['comparison']['matched'] is True
    assert LearningCore(target).replay(Principal.user(TARGET),sync_runtime=target_runtime)['comparison']['matched'] is True
    assert target.fetchone('PRAGMA foreign_key_check') is None


def test_inline_strict_mask_fact_scope_and_cumulative_authority(worlds):
    (source,runtime),_=worlds;configure(source,runtime)
    first,_,original=setup(source,runtime,'inline')
    a=fence(runtime,first['plan_id'],'a','plan_content');runtime.history_fences=[a]
    safe=prepare(runtime,a,*original);save_safe(source,runtime,original,safe,a)
    b=fence(runtime,first['plan_id'],'b','plan_content');runtime.history_fences=[a,b]
    cumulative=prepare(runtime,b,*safe)
    save_safe(source,runtime,original,cumulative,b)
    assert cumulative[1]['replaces']['purge_ids']==['purge-a','purge-b']
    assert cumulative[1]['replaces']['revision_id']==revision_id(original[0])
    with pytest.raises(SyncStorageError,match='nonmonotonic'):
        save_safe(source,runtime,original,safe,a)
    for mutate in (lambda body:body['inline_dispositions'][0].update(fields=['plan.title']),
            lambda body:body['inline_dispositions'][0]['lineage_path'][0].update(object_id='other-plan'),
            lambda body:body['inline_dispositions'][0].update(source_event_id='other-event')):
        bad=copy.deepcopy(safe[1]);mutate(bad);pair=rehash(safe,bad)
        with pytest.raises(SyncStorageError):
            validate_replacement(*pair,proof(original,a,pair[0]),[a])
    bad=copy.deepcopy(safe[1])
    payload=parse(bad['events'][0]['event']['payload_json'].encode());payload['goal']['title']='FORGED_GOAL'
    from app.core.events import canonical
    from app.sync_learning_stream import portable_event_digest
    bad['events'][0]['event']['payload_json']=canonical(payload)
    bad['events'][0]['portable_event_digest']=portable_event_digest(bad['events'][0])
    pair=rehash(safe,bad)
    with pytest.raises(SyncStorageError,match='source_facts_changed'):
        validate_replacement(*pair,proof(original,a,pair[0]),[a],original_revision=original[0],original_body=original[1])
    bad=copy.deepcopy(safe[1]);bad['events'][0]['source_event_hash']='f'*64
    bad['events'][0]['portable_event_digest']=portable_event_digest(bad['events'][0]);pair=rehash(safe,bad)
    with pytest.raises(SyncStorageError,match='source_facts_changed'):
        validate_replacement(*pair,proof(original,a,pair[0]),[a],original_revision=original[0],original_body=original[1])


def test_local_inline_rewrite_requires_current_connection_archive_and_keeps_trigger(worlds,tmp_path):
    (source,runtime),_=worlds;configure(source,runtime)
    first,_,original=setup(source,runtime,'archived')
    backup=sqlite3.connect(tmp_path/'backup.sqlite3');backup.row_factory=sqlite3.Row
    source.connection.backup(backup)
    try:
        backup.execute('BEGIN IMMEDIATE')
        assert erase_inline_plan(runtime,backup,SOURCE,first['plan_id'],NOW)
        event=backup.execute('SELECT * FROM learning_event WHERE event_type=?',('setup.confirmed',)).fetchone()
        assert event_digest(dict(event))==event['event_hash']
        assert parse(event['payload_json'].encode())['plan']['title']==CLEARED_TITLE
        assert parse(source.fetchone('SELECT payload_json FROM learning_event WHERE event_id=?',(event['event_id'],))[0].encode())['plan']['title']!=CLEARED_TITLE
        backup.rollback()
    finally:
        backup.close()
    unarchived=LearningCore(source).execute(Principal.user(SOURCE),setup_command(),'no-archive')
    before=dict(source.fetchone("SELECT * FROM learning_event WHERE event_type='setup.confirmed' AND aggregate_id=?",(unarchived['setup_id'],)))
    with pytest.raises(SyncStorageError,match='archive_required'):
        with source.transaction() as c:
            erase_inline_plan(runtime,c,SOURCE,unarchived['plan_id'],NOW)
    assert dict(source.fetchone('SELECT * FROM learning_event WHERE event_id=?',(before['event_id'],)))==before
    assert source.fetchone("SELECT 1 FROM sqlite_master WHERE name='learning_event_no_update'")


def test_received_original_can_be_replaced_using_verified_view_after_original_payload_removal(worlds):
    (source,runtime),(target,target_runtime)=worlds
    configure(source,runtime);configure(target,target_runtime)
    result,deps,original=setup(source,runtime,'received-first')
    for dependency in deps:
        receive(target,target_runtime,dependency)
    receive(target,target_runtime,original)
    event_id=original[1]['events'][0]['event']['event_id']
    origin=dict(target.fetchone('SELECT * FROM sync_event_origin WHERE event_id=?',(event_id,)))
    purge=fence(runtime,result['plan_id'],'inline','plan_content')
    runtime.history_fences=[purge];target_runtime.history_fences=[purge]
    safe=prepare(runtime,purge,*original)
    with target.transaction() as c:
        store_view(target,target_runtime,safe)
        index_replacement(target_runtime,c,*safe,proof(original,purge,safe[0]),[purge])
        c.execute('DELETE FROM sync_payload WHERE sha256=?',(original[0]['payload']['sha256'],))
        project(target_runtime,c,*safe,TARGET,proof(original,purge,safe[0]),[purge])
    updated=dict(target.fetchone('SELECT * FROM sync_event_origin WHERE event_id=?',(event_id,)))
    assert updated['revision_id']==origin['revision_id'] and updated['source_event_hash']==origin['source_event_hash']
    assert updated['local_event_hash']!=origin['local_event_hash']
    assert LearningCore(target).replay(Principal.user(TARGET),sync_runtime=target_runtime)['comparison']['matched'] is True


def test_two_original_groups_can_project_in_order_after_both_original_payloads_are_removed(worlds):
    (source,runtime),(target,target_runtime)=worlds
    configure(source,runtime);configure(target,target_runtime)
    first,deps,original=setup(source,runtime,'first-group')
    _,step_deps,step=setup(source,runtime,'second-group',plan_id=first['plan_id'])
    for dependency in [*deps,*step_deps]:
        receive(target,target_runtime,dependency)
    receive(target,target_runtime,original);receive(target,target_runtime,step)
    purge=fence(runtime,first['plan_id'],'inline','plan_content')
    runtime.history_fences=[purge];target_runtime.history_fences=[purge]
    safe=prepare(runtime,purge,*original);save_safe(source,runtime,original,safe,purge)
    safe_step=prepare(runtime,purge,*step);save_safe(source,runtime,step,safe_step,purge)
    step_id=step[1]['events'][0]['event']['event_id']
    origins={row['event_id']:dict(row) for row in target.fetchall('SELECT * FROM sync_event_origin')}
    for db in (source,target):
        with db.transaction() as c:
            for pair in (original,step):
                c.execute('DELETE FROM sync_payload_use WHERE sha256=?',(pair[0]['payload']['sha256'],))
                c.execute('DELETE FROM sync_payload WHERE sha256=?',(pair[0]['payload']['sha256'],))
    # The first group's verified view must not need the second group's view,
    # which has not yet been indexed on this receiver.
    receive_safe(target,target_runtime,original,safe,purge)
    assert target.fetchone('SELECT 1 FROM sync_history_event WHERE event_id=?',(step_id,)) is None
    assert parse(target.fetchone('SELECT payload_json FROM learning_event WHERE event_id=?',(step_id,))[0].encode())['plan']['title']!=CLEARED_TITLE
    receive_safe(target,target_runtime,step,safe_step,purge)
    for pair in (original,step):
        event_id=pair[1]['events'][0]['event']['event_id']
        now=dict(target.fetchone('SELECT * FROM sync_event_origin WHERE event_id=?',(event_id,)))
        assert now['revision_id']==origins[event_id]['revision_id']
        assert now['source_event_hash']==origins[event_id]['source_event_hash']
        assert parse(target.fetchone('SELECT payload_json FROM learning_event WHERE event_id=?',(event_id,))[0].encode())['plan']['title']==CLEARED_TITLE
    # Native backup/source rewriting can likewise prove the original event via
    # its verified replacement while preserving the original captured rid.
    with source.transaction() as c:
        assert len(erase_inline_plan(runtime,c,SOURCE,first['plan_id'],NOW))==2
        finish_dispositions(c,safe[1],SOURCE)
    for pair in (original,step):
        event_id=pair[1]['events'][0]['event']['event_id']
        assert source.fetchone('SELECT revision_id FROM sync_event_origin WHERE event_id=?',(event_id,))[0]==revision_id(pair[0])
    assert LearningCore(target).replay(Principal.user(TARGET),sync_runtime=target_runtime)['comparison']['matched'] is True
