"""Typed adapters for the retained main-store plan and personal layout records."""
from __future__ import annotations

import hashlib
from datetime import datetime

from .sync_canonical import encode, parse, normalize_revision
from .sync_projection import _object, _string, _identifier, _integer, _nullable, _enum
from .sync_storage import SyncStorageError

KINDS=frozenset({'legacy_plan','legacy_study_session','display_profile','dashboard_layout'})
PARTITION='main'
S,ID,I=_string,_identifier,_integer
NS,NI=_nullable(S),_nullable(I)
GOAL=dict(id=ID,title=S,description=S,start_date=S,end_date=S,
          status=_enum('draft','active','completed','archived'),created_at=S,updated_at=S,deleted_at=NS)
SUBJECT=dict(id=ID,goal_id=ID,title=S,position=I,created_at=S,updated_at=S,deleted_at=NS)
TOPIC=dict(id=ID,subject_id=ID,title=S,position=I,created_at=S,updated_at=S,deleted_at=NS)
TIMER=_enum('pomodoro_25_5','pomodoro_50_10','custom','count_up')
TASK=dict(id=ID,topic_id=ID,title=S,task_type=_enum('study','practice','review','output'),
          schedule_mode=_enum('fixed','flexible'),start_date=S,due_date=S,planned_start=NS,planned_end=NS,
          estimate_minutes=I,actual_minutes=I,progress=I,status=_enum('pending','in_progress','completed','canceled'),
          timer_mode=TIMER,work_minutes=I,break_minutes=I,position=I,completed_at=NS,created_at=S,updated_at=S,deleted_at=NS,
          completion_restore_status=_nullable(_enum('pending','in_progress','completed','canceled')),completion_restore_progress=NI)
SESSION=dict(id=ID,task_id=ID,timer_mode=TIMER,work_minutes=I,break_minutes=I,status=_enum('completed','canceled'),
             started_at=S,resumed_at=S,paused_at=NS,ended_at=S,accumulated_seconds=I,created_at=S,updated_at=S)
SESSION2=SESSION|dict(status=_enum('running','paused','completed','canceled'),ended_at=NS)
ACTIVE=frozenset({'running','paused'})
TIMER_FIXED=('id','task_id','timer_mode','work_minutes','break_minutes','started_at','created_at')


def fail(code='payload'):
    raise SyncStorageError('sync_legacy_'+code)


def row(c,sql,args=()):
    cursor=c.execute(sql,args);value=cursor.fetchone()
    return dict(zip([field[0] for field in cursor.description],value)) if value else None


def rows(c,sql,args=()):
    cursor=c.execute(sql,args);names=[field[0] for field in cursor.description]
    return [dict(zip(names,value)) for value in cursor.fetchall()]


def _instant(value):
    if type(value) is not str:fail('timer_time')
    try:
        result=datetime.fromisoformat(value.replace('Z','+00:00'))
        if result.tzinfo is None or result.utcoffset() is None:fail('timer_time')
        return result
    except (ValueError,OverflowError):fail('timer_time')


def _timer_times(value):
    start,resume,created,updated=(_instant(value[key]) for key in ('started_at','resumed_at','created_at','updated_at'))
    pause=_instant(value['paused_at']) if value['paused_at'] is not None else None
    end=_instant(value['ended_at']) if value['ended_at'] is not None else None
    if start>resume or resume>updated or created>updated or pause is not None and not resume<=pause<=updated:
        fail('timer_time')
    if value['status'] in ACTIVE:
        if end is not None or value['status']=='running' and pause is not None or value['status']=='paused' and pause is None:
            fail('timer_time')
        confirmed=pause if value['status']=='paused' else resume
    else:
        if end is None or not resume<=end<=updated or pause is not None and pause>end:fail('timer_time')
        confirmed=end
    if value['accumulated_seconds']>(confirmed-start).total_seconds():fail('timer_time')


def _timer_successor(previous,current):
    if any(previous[key]!=current[key] for key in TIMER_FIXED):fail('immutable_timer')
    if previous['status'] not in ACTIVE:
        if previous!=current:fail('immutable_timer')
        return
    if current['accumulated_seconds']<previous['accumulated_seconds']:fail('timer_regression')
    if _instant(current['resumed_at'])<_instant(previous['resumed_at']):fail('immutable_timer')
    if previous['status']=='paused' and current['status']=='running' and _instant(current['resumed_at'])<_instant(previous['paused_at']):
        fail('immutable_timer')


def _claim_timer_origin(c,owner,identifier,origin):
    existing=row(c,'SELECT * FROM sync_legacy_session_origin WHERE session_id=?',(identifier,))
    if existing:
        if existing['owner_id']!=owner:fail('owner')
        if existing['source_device_id']!=origin:fail('timer_origin')
    else:
        c.execute('INSERT INTO sync_legacy_session_origin VALUES (?,?,?)',(owner,identifier,origin))


def _timer_heads(c,identifier,read_archive):
    heads=[value[0] for value in c.execute("SELECT revision_id FROM sync_head WHERE kind='legacy_study_session' AND object_id=?",(identifier,))]
    if heads and read_archive is None:fail('timer_history_required')
    result=[]
    for head in heads:
        value=read_archive(head);validate('legacy_study_session',value)
        result.append((head,value))
    return result


def modules(value):
    if type(value) is not list or len(value)!=4:fail('modules')
    seen=set()
    for item in value:
        if type(item) is not dict or set(item)!={'id','visible'} or type(item['visible']) is not bool:fail('modules')
        if item['id'] not in {'summary','tasks','timer','context'} or item['id'] in seen:fail('modules')
        seen.add(item['id'])


def validate(kind,body):
    common={'id','owner_id'}
    if type(body) is not dict:fail()
    ID(body.get('id'));ID(body.get('owner_id'))
    if kind=='legacy_plan':
        if set(body)!=common|{'goal','subjects','topics','tasks'}:fail()
        _object(body['goal'],GOAL)
        if body['goal']['id']!=body['id']:fail('identity')
        parent={body['id']}
        for name,schema,parent_key in [('subjects',SUBJECT,'goal_id'),('topics',TOPIC,'subject_id'),('tasks',TASK,'topic_id')]:
            if type(body[name]) is not list:fail()
            found=set()
            for item in body[name]:
                _object(item,schema)
                if item['id'] in found or item[parent_key] not in parent:fail('relationship')
                if name=='tasks' and (item['progress']>100 or not item['work_minutes'] or not item['estimate_minutes']):fail()
                found.add(item['id'])
            parent=found
    elif kind=='legacy_study_session':
        second='origin_device_id' in body
        if set(body)!=common|{'session'}|({'origin_device_id'} if second else set()):fail()
        if second:ID(body['origin_device_id'])
        _object(body['session'],SESSION2 if second else SESSION)
        if body['session']['id']!=body['id'] or not body['session']['work_minutes']:fail()
        if second:_timer_times(body['session'])
    elif kind=='display_profile':
        if set(body)!=common|{'display_name','timezone','created_at','updated_at'} or body['id']!=body['owner_id']:fail()
        for key in ('display_name','timezone','created_at','updated_at'):S(body[key])
        from zoneinfo import ZoneInfo,ZoneInfoNotFoundError
        try:ZoneInfo(body['timezone'])
        except (ValueError,ZoneInfoNotFoundError):fail('timezone')
    elif kind=='dashboard_layout':
        if set(body)!=common|{'config','templates'} or body['id']!=body['owner_id'] or type(body['templates']) is not list:fail()
        seen=set()
        for item in body['templates']:
            _object(item,dict(id=ID,name=S,modules=modules,created_at=S,updated_at=S))
            if item['id'] in seen or item['id'].startswith('system-'):fail('template')
            seen.add(item['id'])
        if body['config'] is not None:
            _object(body['config'],dict(modules=modules,source_template_id=NS,updated_at=S))
            source=body['config']['source_template_id']
            if source is not None and source not in seen|{'system-today-cockpit','system-focus','system-review'}:fail('template')
    else:fail('kind')


def snapshot(c,kind,object_id,workspace_owner,*,source_device_id=None,read_archive=None):
    mapping=c.execute('SELECT local_owner FROM sync_owner_map WHERE workspace_owner=?',(workspace_owner,)).fetchone()
    if mapping is None:fail('owner')
    owner=mapping[0];body=dict(id=object_id,owner_id=workspace_owner)
    if kind=='legacy_plan':
        goal=row(c,'SELECT * FROM learning_goal WHERE id=?',(object_id,))
        if goal is None:return None
        if goal.pop('identity_id')!=owner:fail('owner')
        body['goal']=goal
        body['subjects']=rows(c,'SELECT * FROM subject WHERE goal_id=? ORDER BY id',(object_id,))
        body['topics']=rows(c,'SELECT t.* FROM topic t JOIN subject s ON s.id=t.subject_id WHERE s.goal_id=? ORDER BY t.id',(object_id,))
        body['tasks']=rows(c,'SELECT t.* FROM task t JOIN topic p ON p.id=t.topic_id JOIN subject s ON s.id=p.subject_id WHERE s.goal_id=? ORDER BY t.id',(object_id,))
    elif kind=='legacy_study_session':
        value=row(c,'SELECT * FROM study_session WHERE id=?',(object_id,))
        if value is None:return None
        if value.pop('identity_id')!=owner:fail('owner')
        ID(source_device_id)
        if not c.in_transaction:fail('transaction')
        origin=row(c,'SELECT * FROM sync_legacy_session_origin WHERE session_id=?',(object_id,))
        if origin and origin['owner_id']!=owner:fail('owner')
        if origin and origin['source_device_id']!=source_device_id:return None
        history=_timer_heads(c,object_id,read_archive)
        local_actor=c.execute("SELECT actor_id FROM sync_identity WHERE partition='main'").fetchone()[0]
        for head,previous in history:
            if previous.get('origin_device_id',source_device_id)!=source_device_id:return None
            if 'origin_device_id' not in previous:
                actors={item[0] for item in c.execute('SELECT actor_id FROM sync_journal WHERE revision_id=?',(head,))}
                if actors and local_actor not in actors:return None
            _timer_successor(previous['session'],value)
        _claim_timer_origin(c,owner,object_id,source_device_id)
        if value['status']=='running' and value['accumulated_seconds']==0 and not history:return None
        body['session']=value
        body['origin_device_id']=source_device_id
    elif kind=='display_profile':
        value=row(c,'SELECT * FROM local_identity WHERE id=?',(owner,))
        if value is None:fail('owner')
        body.update({key:value[key] for key in ('display_name','timezone','created_at','updated_at')})
    elif kind=='dashboard_layout':
        config=row(c,'SELECT modules_json,source_template_id,updated_at FROM layout_config WHERE identity_id=?',(owner,))
        if config:config['modules']=parse(config.pop('modules_json').encode())
        templates=rows(c,'SELECT id,name,modules_json,created_at,updated_at FROM layout_template WHERE identity_id=? AND is_system=0 ORDER BY id',(owner,))
        for value in templates:value['modules']=parse(value.pop('modules_json').encode())
        body.update(config=config,templates=templates)
    else:fail('kind')
    validate(kind,body)
    return body


def validate_payload(revision,body):
    revision=normalize_revision(revision)
    if (revision['kind'] not in KINDS or revision['operation']!='put'
            and not (revision['operation']=='resolve' and revision['kind'] in {'display_profile','dashboard_layout'})):fail('revision')
    schema=payload_schema(body) if revision['kind']=='legacy_study_session' else 1
    if revision['schema_version']!=schema:fail('revision')
    validate(revision['kind'],body)
    if schema==2 and body['origin_device_id']!=revision['origin_device_id']:fail('timer_origin')
    raw=encode(body)
    if body['id']!=revision['object_id'] or revision['payload']!=dict(sha256=hashlib.sha256(raw).hexdigest(),byte_length=len(raw),codec='json'):fail('digest')


def required_blobs(revision,body):
    validate_payload(revision,body)
    return []


def payload_schema(body):
    return 2 if type(body) is dict and 'session' in body and 'origin_device_id' in body else 1


def dependencies(kind,body):
    validate(kind,body)
    return [('legacy_task',body['session']['task_id'],'organization')] if kind=='legacy_study_session' else []


def represented_objects(kind,body):
    result={(kind,body['id'])}
    if kind=='legacy_plan':
        result.add(('legacy_goal',body['id']))
        for name,logical in [('subjects','legacy_subject'),('topics','legacy_topic'),('tasks','legacy_task')]:
            result.update((logical,item['id']) for item in body[name])
    return result


def save(c,table,values,*,immutable=False):
    old=row(c,'SELECT * FROM '+table+' WHERE id=?',(values['id'],))
    if old and immutable and old!=values:fail('immutable')
    if old:
        c.execute('UPDATE '+table+' SET '+','.join(key+'=?' for key in values if key!='id')+' WHERE id=?',
                  (*[value for key,value in values.items() if key!='id'],values['id']))
    else:
        c.execute('INSERT INTO '+table+'('+','.join(values)+') VALUES('+','.join('?' for _ in values)+')',tuple(values.values()))


def _mirror(c,owner,identifier):
    record=row(c,'SELECT * FROM sync_legacy_active_timer WHERE session_id=?',(identifier,))
    if record is None:return None
    if record['owner_id']!=owner:fail('owner')
    value=parse(record['snapshot_json'].encode());validate('legacy_study_session',value)
    mapping=c.execute('SELECT workspace_owner FROM sync_owner_map WHERE local_owner=?',(owner,)).fetchone()
    origin=row(c,'SELECT * FROM sync_legacy_session_origin WHERE session_id=?',(identifier,))
    if (payload_schema(value)!=2 or value['session']['status'] not in ACTIVE or value['id']!=identifier
            or value['origin_device_id']!=record['source_device_id'] or mapping is None or value['owner_id']!=mapping[0]
            or origin!=dict(owner_id=owner,session_id=identifier,source_device_id=record['source_device_id'])):
        fail('timer_mirror')
    return value


def remote_activities(c,owner):
    """Strict schema-2 body snapshots; never extrapolate elapsed running time."""
    ID(owner)
    identifiers=[item[0] for item in c.execute('SELECT session_id FROM sync_legacy_active_timer WHERE owner_id=? ORDER BY session_id',(owner,))]
    return [_mirror(c,owner,identifier) for identifier in identifiers]


def _project_timer(c,revision,body,local_owner):
    session=body['session'];identifier=body['id']
    owner=c.execute('SELECT g.identity_id FROM task t JOIN topic p ON p.id=t.topic_id JOIN subject s ON s.id=p.subject_id JOIN learning_goal g ON g.id=s.goal_id WHERE t.id=?',(session['task_id'],)).fetchone()
    if owner is None or owner[0]!=local_owner:fail('owner')
    identity=c.execute("SELECT device_id FROM sync_identity WHERE partition='main'").fetchone()
    if identity is None:fail('timer_identity')
    origin=body.get('origin_device_id',revision['origin_device_id'])
    provenance=row(c,'SELECT * FROM sync_legacy_session_origin WHERE session_id=?',(identifier,))
    if provenance and provenance['owner_id']!=local_owner:fail('owner')
    if provenance and provenance['source_device_id']!=origin:fail('timer_origin')
    native=row(c,'SELECT * FROM study_session WHERE id=?',(identifier,))
    if native and native['identity_id']!=local_owner:fail('owner')
    if origin==identity[0]:
        if native is None:fail('timer_local_fact_unavailable')
        facts={key:value for key,value in native.items() if key!='identity_id'}
        if (any(facts[key]!=session[key] for key in TIMER_FIXED)
                or facts['accumulated_seconds']!=session['accumulated_seconds']
                or session['status'] not in ACTIVE and facts!=session):
            fail('timer_local_fact_unavailable')
        _claim_timer_origin(c,local_owner,identifier,origin)
        return
    previous=_mirror(c,local_owner,identifier)
    if previous:
        if previous['origin_device_id']!=origin:fail('timer_origin')
        _timer_successor(previous['session'],session)
    if native:
        if provenance is None or native!={**session,'identity_id':local_owner}:fail('immutable_timer')
        if previous:c.execute('DELETE FROM sync_legacy_active_timer WHERE session_id=?',(identifier,))
        return
    _claim_timer_origin(c,local_owner,identifier,origin)
    if session['status'] in ACTIVE:
        saved=encode(body).decode()
        if previous==body:return
        c.execute('''INSERT INTO sync_legacy_active_timer VALUES (?,?,?,?) ON CONFLICT(session_id) DO UPDATE SET
            snapshot_json=excluded.snapshot_json''',(local_owner,identifier,origin,saved))
        return
    save(c,'study_session',session|dict(identity_id=local_owner),immutable=True)
    c.execute('DELETE FROM sync_legacy_active_timer WHERE session_id=?',(identifier,))


def project(c,revision,body,local_owner,read_blob):
    validate_payload(revision,body)
    if not c.in_transaction:fail('transaction')
    mapping=c.execute('SELECT workspace_owner FROM sync_owner_map WHERE local_owner=?',(local_owner,)).fetchone()
    if mapping is None or mapping[0]!=body['owner_id']:fail('owner')
    kind=revision['kind']
    if kind=='legacy_plan':
        old=c.execute('SELECT identity_id FROM learning_goal WHERE id=?',(body['id'],)).fetchone()
        if old and old[0]!=local_owner:fail('owner')
        save(c,'learning_goal',body['goal']|dict(identity_id=local_owner))
        for name,table,parent in [('subjects','subject','goal_id'),('topics','topic','subject_id'),('tasks','task','topic_id')]:
            for value in body[name]:
                existing=c.execute('SELECT '+parent+' FROM '+table+' WHERE id=?',(value['id'],)).fetchone()
                if existing and existing[0]!=value[parent]:fail('relationship')
                save(c,table,value)
        # The legacy service uses soft removal. Missing children must not cause
        # a hard delete or erase a local completion/session fact.
        for name,table,sql in [
            ('subjects','subject','SELECT id FROM subject WHERE goal_id=?'),
            ('topics','topic','SELECT t.id FROM topic t JOIN subject s ON s.id=t.subject_id WHERE s.goal_id=?'),
            ('tasks','task','SELECT t.id FROM task t JOIN topic p ON p.id=t.topic_id JOIN subject s ON s.id=p.subject_id WHERE s.goal_id=?')]:
            if {r[0] for r in c.execute(sql,(body['id'],))}!={r['id'] for r in body[name]}:fail('missing_history')
    elif kind=='legacy_study_session':
        _project_timer(c,revision,body,local_owner)
    elif kind=='display_profile':
        c.execute('UPDATE local_identity SET display_name=?,timezone=?,updated_at=? WHERE id=?',
                  (body['display_name'],body['timezone'],body['updated_at'],local_owner))
    else:
        wanted={item['id'] for item in body['templates']}
        for value in body['templates']:
            old=c.execute('SELECT identity_id,is_system FROM layout_template WHERE id=?',(value['id'],)).fetchone()
            if old and (old[0]!=local_owner or old[1]):fail('owner')
            data={key:item for key,item in value.items() if key!='modules'}
            save(c,'layout_template',data|dict(identity_id=local_owner,is_system=0,modules_json=encode(value['modules']).decode()))
        for identifier, in c.execute('SELECT id FROM layout_template WHERE identity_id=? AND is_system=0',(local_owner,)).fetchall():
            if identifier not in wanted:c.execute('DELETE FROM layout_template WHERE id=?',(identifier,))
        value=body['config']
        if value is None:c.execute('DELETE FROM layout_config WHERE identity_id=?',(local_owner,))
        else:c.execute('INSERT INTO layout_config VALUES (?,?,?,?) ON CONFLICT(identity_id) DO UPDATE SET modules_json=excluded.modules_json,source_template_id=excluded.source_template_id,updated_at=excluded.updated_at',
                       (local_owner,encode(value['modules']).decode(),value['source_template_id'],value['updated_at']))
