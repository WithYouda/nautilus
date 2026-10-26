"""Real clock capture and receipt keep each device's active timer independent."""
from contextlib import ExitStack
from copy import deepcopy
from datetime import date, datetime
import hashlib

import pytest

from app.learning_domain import DomainError
from app.sync_canonical import encode
from app.sync_clock import capture, project, validate_payload
from app.sync_storage import SyncStorageError
from test_sync_capture import records, body as captured_body
from test_sync_receive import deliver, peer


START='2026-10-25T10:00:00+00:00'
PAUSE='2026-10-25T10:05:00+00:00'
RESUME='2026-10-25T10:10:00+00:00'
FINISH='2026-10-25T10:15:00+00:00'


def change(client,identity,operation,revision,at):
    service=client.app.state.study_clock;service.now=lambda:datetime.fromisoformat(at)
    return service.change(identity,operation,revision,operation+str(revision))


def latest(runtime):
    change=records(runtime,'learning','study_clock_period')[-1]
    return change,captured_body(runtime,'learning',change),runtime.receiver.export_group('B',change['group_id'])


def apply(runtime,owner,revision,body):
    with runtime.internal(),runtime.databases['learning'].transaction() as c:
        project(c,revision,body,owner,lambda _:pytest.fail('Clock has no blobs'))


def rehash(revision,body):
    raw=encode(body)
    return revision|dict(payload=dict(codec='json',byte_length=len(raw),sha256=hashlib.sha256(raw).hexdigest()))


def saved(runtime):
    return {table:[tuple(row) for row in runtime.databases['learning'].fetchall('SELECT * FROM '+table+' ORDER BY 1')]
        for table in ('study_clock','study_clock_period','study_clock_interval','study_clock_request')}


def test_two_running_devices_receive_closed_prefixes_then_finish_and_forward_without_double_count(tmp_path):
    with ExitStack() as stack:
        a,ar,ai,_=stack.enter_context(peer(tmp_path/'a','A'))
        b,br,bi,_=stack.enter_context(peer(tmp_path/'b','B'))
        c,cr,ci,_=stack.enter_context(peer(tmp_path/'c','C'))
        ap=change(a,ai,'start',0,START)['period']['id']
        bp=change(b,bi,'start',0,START)['period']['id']
        cp=change(c,ci,'start',0,START)['period']['id']
        assert records(ar,'learning','study_clock_period')==[]
        bundles=[];bodies=[]
        for operation,revision,at in (('pause',1,PAUSE),('resume',2,RESUME),('pause',3,FINISH),('finish',4,FINISH)):
            change(a,ai,operation,revision,at)
            ch,body,bundle=latest(ar);bundles.append(bundle);bodies.append(body)
            assert ch['revision']['schema_version']==2 and body['origin_device_id']==ch['revision']['origin_device_id']=='device-A'
            assert all(interval['ended_at'] is not None for interval in body['intervals'])
            deliver(br,bundle)
            assert b.app.state.study_clock.get(bi)['period']['id']==bp
            remote=br.databases['learning'].fetchone('SELECT status,finished_at,execution_device_id FROM study_clock_period WHERE id=?',(ap,))
            assert tuple(remote)==(body['status'],body['finished_at'],'device-A')
        assert [body['status'] for body in bodies]==['paused','running','paused','finished']
        assert [len(body['intervals']) for body in bodies]==[1,1,2,2]
        assert b.app.state.study_clock.get(bi)['revision']==1
        assert b.app.state.study_clock.stats(bi,'day',date(2026,10,25),'UTC')['seconds']==600
        before=saved(br)
        deliver(br,bundles[-1]);assert saved(br)==before
        with br.internal(),br.databases['learning'].transaction() as connection:
            assert capture(br,connection,'forbidden-recapture',ap) is None
        assert records(br,'learning','study_clock_period')==[]
        change(b,bi,'finish',1,FINISH)
        b_finished=latest(br)[2]
        for bundle in [*bundles,b_finished]:
            forwarded=br.receiver.export_group('C',bundle[0]['group_id'])
            assert forwarded==bundle
            deliver(cr,forwarded)
        assert c.app.state.study_clock.get(ci)['period']['id']==cp
        assert c.app.state.study_clock.get(ci)['revision']==1
        assert c.app.state.study_clock.stats(ci,'day',date(2026,10,25),'UTC')['seconds']==900
        assert cr.databases['learning'].fetchone('SELECT count(*) FROM study_clock_interval')[0]==4
        assert br.databases['learning'].fetchone('SELECT ended_at FROM study_clock_interval WHERE period_id=?',(bp,))[0]==FINISH


def test_same_origin_return_only_verifies_existing_closed_facts_and_cannot_control_local_timer(tmp_path):
    with peer(tmp_path,'A') as (client,runtime,identity,_):
        period=change(client,identity,'start',0,START)['period']['id']
        change(client,identity,'pause',1,PAUSE)
        old,body,_=latest(runtime)
        change(client,identity,'resume',2,RESUME)
        before=saved(runtime)
        apply(runtime,identity['id'],old['revision'],body)
        assert saved(runtime)==before
        assert client.app.state.study_clock.get(identity)['period']['status']=='running'
        open_interval=runtime.databases['learning'].fetchone('SELECT * FROM study_clock_interval WHERE period_id=? AND ended_at IS NULL',(period,))
        assert open_interval['started_at']==RESUME
        forged=deepcopy(body)
        forged['intervals'].append(dict(open_interval)|dict(ended_at=FINISH))
        with pytest.raises(SyncStorageError,match='local_execution_unavailable'):
            apply(runtime,identity['id'],rehash(old['revision'],forged),forged)
        forged=deepcopy(body);forged.update(status='finished',finished_at=FINISH)
        with pytest.raises(SyncStorageError,match='local_execution_unavailable'):
            apply(runtime,identity['id'],rehash(old['revision'],forged),forged)
        forged=deepcopy(body);forged['id']='missing-local-period'
        for interval in forged['intervals']:interval['period_id']=forged['id']
        with pytest.raises(SyncStorageError,match='local_execution_unavailable'):
            apply(runtime,identity['id'],rehash(old['revision']|dict(object_id=forged['id']),forged),forged)
        assert saved(runtime)==before


def test_remote_active_timer_cannot_be_paused_or_finished_as_local_and_source_identity_is_immutable(tmp_path):
    with peer(tmp_path/'a','A') as (a,ar,ai,_),peer(tmp_path/'b','B') as (b,br,bi,_):
        period=change(a,ai,'start',0,START)['period']['id']
        change(a,ai,'pause',1,PAUSE)
        ch,body,bundle=latest(ar);deliver(br,bundle)
        assert b.app.state.study_clock.get(bi)['period'] is None
        for operation in ('pause','finish'):
            with pytest.raises(DomainError,match='clock_state_conflict'):
                change(b,bi,operation,0,FINISH)
        before=saved(br)
        forged=deepcopy(body);forged['origin_device_id']='device-C'
        with pytest.raises(SyncStorageError,match='origin_mismatch'):
            apply(br,bi['id'],rehash(ch['revision']|dict(origin_device_id='device-C'),forged),forged)
        with pytest.raises(SyncStorageError,match='origin_mismatch'):
            validate_payload(ch['revision'],forged)
        forged=deepcopy(body);forged['intervals'][0]['ended_at']='2026-10-25T10:04:00+00:00'
        with pytest.raises(SyncStorageError,match='immutable_content'):
            apply(br,bi['id'],rehash(ch['revision'],forged),forged)
        forged=deepcopy(body);forged.update(status='finished',finished_at=START)
        with pytest.raises(SyncStorageError,match='time_relationship'):
            apply(br,bi['id'],rehash(ch['revision'],forged),forged)
        assert saved(br)==before
        assert br.databases['learning'].fetchone('SELECT execution_device_id FROM study_clock_period WHERE id=?',(period,))[0]=='device-A'
