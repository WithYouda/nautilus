from datetime import date
from app.study_clock import StudyClock
from test_evidence_claims import authorize
from test_study_clock import at, command, BASE


def start(client, revision=0, key='countdown', duration=300, operation='start'):
    return client.post(BASE+'/clock', json=dict(operation=operation, expected_revision=revision, request_key=key, duration_seconds=duration))


def test_pause_restart_process_and_expiration_preserve_exact_active_time(client):
    owner=authorize(client); service=client.app.state.study_clock
    at(service,'2026-11-04T10:00:00Z')
    p=start(client).json()['period']; assert p['duration_seconds']==300
    at(service,'2026-11-04T10:01:00Z'); assert command(client,'pause',1,'pause').json()['period']['seconds']==60
    at(service,'2026-11-04T11:00:00Z'); assert service.get(owner)['period']['status']=='paused'
    assert command(client,'resume',2,'resume').json()['period']['deadline_at'].startswith('2026-11-04T11:04:00')
    # Recreated service reconciles a deadline missed while the application was absent.
    restored=StudyClock(service.learning); at(restored,'2026-11-04T12:00:00Z')
    state=restored.get(owner); assert state['period'] is None and state['revision']==4
    assert state['completed']['period_id']==p['id']
    assert state['completed']['completed_at'].startswith('2026-11-04T11:04:00')
    assert restored.stats(owner,'day',date(2026,11,4),'UTC')['seconds']==300
    assert restored.get(owner)['revision']==4
    assert service.db.fetchall('PRAGMA foreign_key_check')==[]


def test_switch_is_atomic_preserves_old_time_and_retry_does_not_start_again(client):
    owner=authorize(client); s=client.app.state.study_clock; at(s,'2026-11-04T10:00:00Z')
    command(client,'start',0,'start')
    at(s,'2026-11-04T10:02:00Z'); new=start(client,1,'switch',60,'restart'); assert new.status_code==200
    pid=new.json()['period']['id']
    assert s.stats(owner,'day',date(2026,11,4),'UTC')['seconds']==120
    assert start(client,1,'switch',60,'restart').json()['period']['id']==pid
    assert start(client,1,'switch',300,'restart').status_code==409
    assert start(client,1,'stale',60,'restart').status_code==409
    at(s,'2026-11-04T10:03:00Z'); assert s.get(owner)['period'] is None
    assert s.stats(owner,'day',date(2026,11,4),'UTC')['seconds']==180
    assert start(client,1,'switch',60,'restart').json()['period'] is None


def test_early_finish_keeps_actual_time_and_remote_timer_never_expires(client):
    owner=authorize(client); s=client.app.state.study_clock; at(s,'2026-11-04T10:00:00Z')
    p=start(client).json()['period']
    at(s,'2026-11-04T10:00:30Z'); assert command(client,'finish',1,'end').status_code==200
    assert s.stats(owner,'day',date(2026,11,4),'UTC')['seconds']==30
    assert s.get(owner)['completed'] is None
    p=start(client,2,'remote',60).json()['period']
    with s.db.transaction() as c: c.execute("UPDATE study_clock_period SET execution_device_id='other-device' WHERE id=?",(p['id'],))
    at(s,'2026-11-04T11:00:00Z'); s.expire()
    assert s.db.fetchone('SELECT status FROM study_clock_period WHERE id=?',(p['id'],))['status']=='running'
    assert s.get({**owner,'id':'another-owner','device_id':'another-device'})['period'] is None
    for invalid in (0,59,86341,True,90.5): assert start(client,3,'invalid',invalid).status_code==422


def test_native_schedule_tracks_committed_pause_resume_and_survives_notification_failure(client):
    owner=authorize(client); s=client.app.state.study_clock; at(s,'2026-11-04T10:00:00Z')
    snapshots=[]
    s.on_change=lambda: s.native_state(owner['id'], snapshots.append)
    p=start(client,duration=60).json()['period']
    assert snapshots[-1]['period']==p['id'] and snapshots[-1]['deadline']==1793786460000
    at(s,'2026-11-04T10:00:20Z'); command(client,'pause',1,'pause')
    assert snapshots[-1]['period']=='' and snapshots[-1]['deadline']==0
    at(s,'2026-11-04T10:05:00Z'); command(client,'resume',2,'resume')
    assert snapshots[-1]['deadline']==1793786740000
    def unavailable(): raise RuntimeError('synthetic platform unavailable')
    s.on_change=unavailable
    at(s,'2026-11-04T10:05:40Z'); s.expire()
    result=s.get(owner)
    assert result['period'] is None and result['completed']['period_id']==p['id']
    assert s.native_state(owner['id'])['completed']==p['id']
