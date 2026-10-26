"""Legacy source timers keep confirmed remote activity outside local slots."""
from contextlib import ExitStack
from copy import deepcopy
from datetime import datetime
import hashlib

import pytest

from app.sync_canonical import encode
from app.sync_legacy import project, remote_activities, snapshot, validate_payload
from app.sync_storage import SyncStorageError
from test_plans import plan_payload
from test_sync_capture import records, body as captured_body
from test_sync_receive import deliver, groups, peer


START='2026-10-26T10:00:00+00:00'
PAUSE='2026-10-26T10:02:00+00:00'
RESUME='2026-10-26T10:10:00+00:00'
FINISH='2026-10-26T10:15:00+00:00'


def action(client,task,operation,at,monkeypatch):
    monkeypatch.setattr('app.plans.utc_now',lambda:datetime.fromisoformat(at))
    value=client.post('/api/tasks/'+task+'/timer',json=dict(action=operation,timer_mode='count_up'))
    assert value.status_code==200,value.text
    return value.json()


def setup_plan(client):
    response=client.post('/api/plans/manual',json=plan_payload())
    assert response.status_code==201,response.text
    return response.json()['subjects'][0]['topics'][0]['tasks'][0]['id']


def transfer(source,target):
    for group in groups(source):deliver(target,source.receiver.export_group('B',group))


def latest(runtime):
    change=records(runtime,'main','legacy_study_session')[-1]
    return change,captured_body(runtime,'main',change)


def apply(runtime,owner,revision,body):
    with runtime.internal(),runtime.databases['main'].transaction() as c:
        project(c,revision,body,owner,lambda _:pytest.fail('No timer blob'))


def rehash(revision,body):
    raw=encode(body)
    return revision|dict(payload=dict(sha256=hashlib.sha256(raw).hexdigest(),byte_length=len(raw),codec='json'))


def local_state(runtime,task):
    db=runtime.databases['main']
    return dict(task=dict(db.fetchone('SELECT * FROM task WHERE id=?',(task,))),
        sessions=[tuple(value) for value in db.fetchall("SELECT * FROM study_session WHERE task_id=? AND status IN ('running','paused') ORDER BY id",(task,))])


def test_real_timer_pause_resume_terminal_keeps_same_task_local_slot_and_forwards_without_recount(tmp_path,monkeypatch):
    with ExitStack() as stack:
        a,source,ai,_=stack.enter_context(peer(tmp_path/'a','A'))
        b,target,bi,_=stack.enter_context(peer(tmp_path/'b','B'))
        c,third,ci,_=stack.enter_context(peer(tmp_path/'c','C'))
        task=setup_plan(a)
        transfer(source,target);transfer(source,third)
        action(b,task,'start',START,monkeypatch)
        before=local_state(target,task)
        action(a,task,'start',START,monkeypatch)
        assert records(source,'main','legacy_study_session')==[]
        action(a,task,'pause',PAUSE,monkeypatch)
        paused,paused_body=latest(source)
        session_id=paused_body['id']
        assert paused['revision']['schema_version']==2
        assert paused_body['origin_device_id']==paused['revision']['origin_device_id']=='device-A'
        assert paused_body['session']['status']=='paused' and paused_body['session']['accumulated_seconds']==120
        transfer(source,target)
        assert local_state(target,task)==before
        mirror=remote_activities(target.databases['main'].connection,bi['id'])
        assert mirror==[paused_body]
        assert remote_activities(target.databases['main'].connection,'foreign-owner')==[]
        assert target.databases['main'].fetchone('SELECT 1 FROM study_session WHERE id=?',(session_id,)) is None
        action(a,task,'resume',RESUME,monkeypatch)
        resumed,resumed_body=latest(source)
        assert resumed_body['session']['accumulated_seconds']==120
        assert resumed_body['session']['status']=='running'
        transfer(source,target)
        assert remote_activities(target.databases['main'].connection,bi['id'])==[resumed_body]
        assert local_state(target,task)==before
        action(a,task,'finish',FINISH,monkeypatch)
        terminal,terminal_body=latest(source)
        assert terminal_body['session']['status']=='completed' and terminal_body['session']['accumulated_seconds']==420
        transfer(source,target)
        assert remote_activities(target.databases['main'].connection,bi['id'])==[]
        assert local_state(target,task)==before
        assert target.databases['main'].fetchone('SELECT identity_id,status,accumulated_seconds FROM study_session WHERE id=?',
            (session_id,))[:]==(bi['id'],'completed',420)
        assert target.databases['main'].fetchone('SELECT source_device_id FROM sync_legacy_session_origin WHERE session_id=?',
            (session_id,))[0]=='device-A'
        with target.internal(),target.databases['main'].transaction() as connection:
            assert snapshot(connection,'legacy_study_session',session_id,'workspace-owner',
                source_device_id=target.device,read_archive=target.read_archive) is None
        assert records(target,'main','legacy_study_session')==[]
        before=local_state(target,task)
        transfer(source,target);assert local_state(target,task)==before
        for group in groups(source):
            expected=source.receiver.export_group('B',group)
            forwarded=target.receiver.export_group('C',group)
            assert forwarded==expected
            deliver(third,forwarded)
        assert remote_activities(third.databases['main'].connection,ci['id'])==[]
        assert third.databases['main'].fetchone('SELECT accumulated_seconds FROM study_session WHERE id=?',(session_id,))[0]==420
        assert third.databases['main'].fetchone('SELECT actual_minutes FROM task WHERE id=?',(task,))[0]==7
        with third.internal(),third.databases['main'].transaction() as connection:
            assert snapshot(connection,'legacy_study_session',session_id,'workspace-owner',
                source_device_id=third.device,read_archive=third.read_archive) is None
        assert records(third,'main','legacy_study_session')==[]


def test_zero_pause_publishes_and_same_origin_return_cannot_change_local_activity(tmp_path,monkeypatch):
    with peer(tmp_path,'A') as (client,runtime,identity,_):
        task=setup_plan(client)
        action(client,task,'start',START,monkeypatch)
        action(client,task,'pause',START,monkeypatch)
        change,body=latest(runtime)
        assert body['session']['accumulated_seconds']==0 and body['session']['status']=='paused'
        action(client,task,'resume',RESUME,monkeypatch)
        before=local_state(runtime,task)
        apply(runtime,identity['id'],change['revision'],body)
        assert local_state(runtime,task)==before
        forged=deepcopy(body);forged['session']['accumulated_seconds']=1
        with pytest.raises(SyncStorageError):
            apply(runtime,identity['id'],rehash(change['revision'],forged),forged)
        forged=deepcopy(body);forged['session'].update(status='completed',ended_at=RESUME,updated_at=RESUME)
        with pytest.raises(SyncStorageError,match='timer_local_fact_unavailable'):
            apply(runtime,identity['id'],rehash(change['revision'],forged),forged)
        assert local_state(runtime,task)==before


@pytest.mark.parametrize('mutation',['regress','task','mode','origin','terminal_rewrite','owner'])
def test_mirror_and_terminal_reject_fact_rewrites_and_source_or_owner_changes(tmp_path,monkeypatch,mutation):
    with peer(tmp_path/'a','A') as (a,source,ai,_),peer(tmp_path/'b','B') as (b,target,bi,_):
        task=setup_plan(a);transfer(source,target)
        action(a,task,'start',START,monkeypatch);action(a,task,'pause',PAUSE,monkeypatch)
        change,body=latest(source);transfer(source,target)
        before=remote_activities(target.databases['main'].connection,bi['id'])
        forged=deepcopy(body);revision=deepcopy(change['revision'])
        if mutation=='regress':forged['session']['accumulated_seconds']=60
        elif mutation=='task':forged['session']['task_id']='different-task'
        elif mutation=='mode':forged['session']['timer_mode']='custom'
        elif mutation=='origin':forged['origin_device_id']='device-C';revision['origin_device_id']='device-C'
        elif mutation=='owner':forged['owner_id']='other-owner'
        else:
            action(a,task,'finish',FINISH,monkeypatch);change,body=latest(source);transfer(source,target)
            before=remote_activities(target.databases['main'].connection,bi['id'])
            forged=deepcopy(body);revision=deepcopy(change['revision']);forged['session']['updated_at']='2026-10-26T10:16:00Z'
        with pytest.raises(SyncStorageError):
            apply(target,bi['id'],rehash(revision,forged),forged)
        assert remote_activities(target.databases['main'].connection,bi['id'])==before


def test_schema_one_terminal_compatibility_and_strict_mirror_payload_read(tmp_path,monkeypatch):
    with peer(tmp_path/'a','A') as (a,source,ai,_),peer(tmp_path/'b','B') as (b,target,bi,_):
        task=setup_plan(a);transfer(source,target)
        action(a,task,'start',START,monkeypatch);action(a,task,'pause',PAUSE,monkeypatch)
        _,active=latest(source);transfer(source,target)
        with target.internal(),target.databases['main'].transaction() as connection:
            corrupted=deepcopy(active);corrupted['extra']='not a timer field'
            connection.execute('UPDATE sync_legacy_active_timer SET snapshot_json=? WHERE session_id=?',
                (encode(corrupted).decode(),active['id']))
            with pytest.raises(SyncStorageError):remote_activities(connection,bi['id'])
            connection.execute('UPDATE sync_legacy_active_timer SET snapshot_json=? WHERE session_id=?',
                (encode(active).decode(),active['id']))
        action(a,task,'finish',FINISH,monkeypatch)
        change,body=latest(source)
        legacy={key:value for key,value in body.items() if key!='origin_device_id'}
        revision=rehash(change['revision']|dict(schema_version=1),legacy)
        validate_payload(revision,legacy)
        before=target.databases['main'].fetchone('SELECT actual_minutes FROM task WHERE id=?',(task,))[0]
        apply(target,bi['id'],revision,legacy)
        apply(target,bi['id'],revision,legacy)
        assert remote_activities(target.databases['main'].connection,bi['id'])==[]
        assert target.databases['main'].fetchone('SELECT actual_minutes FROM task WHERE id=?',(task,))[0]==before


def test_terminal_keeps_origin_after_mirror_removal_and_source_capture_rejects_rewrite(tmp_path,monkeypatch):
    with peer(tmp_path/'a','A') as (a,source,ai,_),peer(tmp_path/'b','B') as (b,target,bi,_):
        task=setup_plan(a);transfer(source,target)
        action(a,task,'start',START,monkeypatch);action(a,task,'pause',PAUSE,monkeypatch)
        action(a,task,'finish',FINISH,monkeypatch)
        change,body=latest(source);transfer(source,target)
        assert remote_activities(target.databases['main'].connection,bi['id'])==[]
        forged=deepcopy(body);forged['origin_device_id']='device-C'
        with pytest.raises(SyncStorageError,match='timer_origin'):
            apply(target,bi['id'],rehash(change['revision']|dict(origin_device_id='device-C'),forged),forged)
        before=dict(source.databases['main'].fetchone('SELECT * FROM study_session WHERE id=?',(body['id'],)))
        with pytest.raises(SyncStorageError,match='immutable_timer'):
            with source.databases['main'].transaction() as connection:
                connection.execute('UPDATE study_session SET accumulated_seconds=? WHERE id=?',(180,body['id']))
        assert dict(source.databases['main'].fetchone('SELECT * FROM study_session WHERE id=?',(body['id'],)))==before
