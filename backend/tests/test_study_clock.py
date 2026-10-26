from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, date, timezone
import uuid
import pytest
from app.study_clock import instant, union
from app.learning_domain import DomainError
from test_evidence_claims import authorize

BASE='/api/learning/home'

def at(service, value): service.now=lambda:instant(value)
def command(client, operation, revision, key):
    return client.post(BASE+'/clock',json={'operation':operation,'expected_revision':revision,'request_key':key})

def test_timer_pause_recovery_idempotency_and_no_learning_effects(client):
    assert client.get(BASE+'/clock').status_code==401
    owner=authorize(client); service=client.app.state.study_clock
    db=client.app.state.learning.database
    before=client.get('/api/learning/state').json()
    at(service,'2026-10-22T23:58:00Z')
    assert command(client,'start',0,'start').json()['period']['status']=='running'
    at(service,'2026-10-23T00:02:00Z')
    assert command(client,'pause',1,'pause').json()['period']['seconds']==240
    assert command(client,'pause',1,'pause').status_code==200
    assert command(client,'finish',1,'pause').status_code==409
    assert command(client,'resume',0,'stale').status_code==409
    assert service.stats(owner,'week',date(2026,10,23),'UTC')['seconds']==0
    at(service,'2026-10-23T00:12:00Z')
    assert command(client,'resume',2,'resume').status_code==200
    at(service,'2026-10-23T00:14:30Z')
    assert command(client,'finish',3,'finish').json()['period'] is None
    result=service.stats(owner,'week',date(2026,10,23),'UTC')
    assert result['seconds']==390 and result['days']==2 and len(result['bins'])==42
    assert result['bins'][3*6+5]['seconds']==120 and result['bins'][4*6]['seconds']==270
    assert command(client,'finish',3,'finish').status_code==200
    assert client.get('/api/learning/state').json()==before
    assert db.fetchall('PRAGMA foreign_key_check')==[]
    assert client.get(BASE+'/statistics',params={'kind':'day','anchor':'2026-10-23','timezone':'Bad/Zone'}).status_code==422
    assert client.get(BASE+'/statistics',params={'kind':'day','anchor':'2026-10-23','timezone':'UTC'}).headers['cache-control']=='no-store'


def test_owner_isolation_atomic_start_and_clock_regression(client):
    owner=authorize(client);service=client.app.state.study_clock;at(service,'2026-10-23T00:00:00Z')
    def start(key):
        try:return service.change(owner,'start',0,key)
        except DomainError as e:return e.code
    with ThreadPoolExecutor(2) as pool: values=list(pool.map(start,['a','b']))
    assert len([v for v in values if isinstance(v,dict)])==1
    assert 'version_conflict' in values
    other={**owner,'id':'other-owner','device_id':'other-device'}
    assert service.get(other)['period'] is None
    assert service.stats(other,'year',date(2026,10,23),'UTC')['seconds']==0
    at(service,'2026-10-22T23:59:59Z')
    with pytest.raises(DomainError,match='clock_regression'): service.change(owner,'pause',1,'past')
    assert service.get(owner)['period']['seconds']==0


def insert(service,owner,start,end):
    pid=str(uuid.uuid4())
    with service.db.transaction() as conn:
        conn.execute("INSERT INTO study_clock_period(id,owner_id,status,started_at,finished_at) VALUES (?,?,'finished',?,?)",(pid,owner,instant(start).isoformat(),instant(end).isoformat()))
        conn.execute('INSERT INTO study_clock_interval VALUES (?,?,?,?)',(str(uuid.uuid4()),pid,instant(start).isoformat(),instant(end).isoformat()))

@pytest.mark.parametrize('zone,anchor,start,end,hour,seconds',[
 ('America/New_York','2026-11-01','2026-11-01T05:00:00Z','2026-11-01T07:00:00Z',1,7200),
 ('America/New_York','2026-03-08','2026-03-08T06:30:00Z','2026-03-08T07:30:00Z',2,0),
 ('Australia/Lord_Howe','2026-04-05','2026-04-04T14:30:00Z','2026-04-04T15:30:00Z',1,3600),
])
def test_dst_bins_preserve_real_seconds(client,zone,anchor,start,end,hour,seconds):
    owner=authorize(client);service=client.app.state.study_clock;service.get(owner)
    insert(service,owner['id'],start,end)
    result=service.stats(owner,'day',date.fromisoformat(anchor),zone)
    assert result['seconds']==(instant(end)-instant(start)).total_seconds()
    assert result['bins'][hour]['seconds']==seconds
    assert len(result['bins'])==24 and result['days']==1
    expected_span={'2026-11-01':25*3600,'2026-03-08':23*3600,'2026-04-05':24.5*3600}[anchor]
    assert result['span_seconds']==expected_span


def test_overlap_union_month_year_and_seconds_before_rounding(client):
    owner=authorize(client);service=client.app.state.study_clock;service.get(owner)
    insert(service,owner['id'],'2026-10-01T00:00:00Z','2026-10-01T00:00:40Z')
    insert(service,owner['id'],'2026-10-01T00:00:30Z','2026-10-01T00:01:10Z')
    month=service.stats(owner,'month',date(2026,10,1),'UTC')
    year=service.stats(owner,'year',date(2026,10,1),'UTC')
    assert month['seconds']==year['seconds']==70
    assert len(month['bins'])==31 and len(year['bins'])==12
    assert month['days']==year['days']==1


def test_custom_date_range_clips_inclusive_dates_preserves_dst_and_owner(client):
    owner = authorize(client); service = client.app.state.study_clock; service.get(owner)
    insert(service, owner['id'], '2026-10-31T03:30:00Z', '2026-10-31T04:30:00Z')
    insert(service, owner['id'], '2026-11-01T05:00:00Z', '2026-11-01T07:00:00Z')
    insert(service, owner['id'], '2026-11-01T05:30:00Z', '2026-11-01T06:30:00Z')
    insert(service, owner['id'], '2026-11-02T04:30:00Z', '2026-11-02T05:30:00Z')
    params = {'kind': 'range', 'anchor': '2026-10-31', 'end': '2026-11-01', 'timezone': 'America/New_York'}
    result = client.get(BASE + '/statistics', params=params)
    assert result.status_code == 200
    data = result.json()
    assert data['first'] == '2026-10-31' and data['last'] == '2026-11-02'
    assert data['days'] == 2 and data['seconds'] == 10800
    assert [b['seconds'] for b in data['bins']] == [1800, 9000]
    assert all('-04:00' in b['start'] or '-05:00' in b['start'] for day in data['bins'] for b in day['segments'])
    single = client.get(BASE + '/statistics', params={**params, 'end': '2026-10-31'}).json()
    assert len(single['bins']) == 1 and single['seconds'] == 1800
    other = {**owner, 'id': 'range-other-owner', 'device_id': 'range-other-device'}
    assert service.stats(other, 'range', date(2026, 10, 31), 'America/New_York', date(2026, 11, 1))['seconds'] == 0
    for invalid in ({**params, 'end': '2026-10-30'}, {k:v for k,v in params.items() if k != 'end'}):
        assert client.get(BASE + '/statistics', params=invalid).status_code == 422
