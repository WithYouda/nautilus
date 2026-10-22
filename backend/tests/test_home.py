from datetime import datetime, timedelta, timezone
import uuid
from app.learning_room import LearningRoomService
from test_evidence_claims import authorize
from test_commitments import arranged, save, confirm, item, start

BASE='/api/learning/home'

def chat(client, owner, title, at):
    service=client.app.state.conversations
    value=service.create_conversation(owner['id'],title=title,context_scope='independent')
    cid=value['conversation']['id']
    with service.database.transaction() as c:
        for sequence,role,content in [(1,'user','合成问题'),(2,'assistant','合成回答\n\n```python\nitems[-1]\n```')]:
            c.execute('INSERT INTO message(id,conversation_id,role,content,sequence,status,created_at,updated_at) VALUES (?,?,?,?,?,\'complete\',?,?)',(str(uuid.uuid4()),cid,role,content,sequence,at,at))
        c.execute('UPDATE conversation SET last_message_at=?,updated_at=? WHERE id=?',(at,at,cid))
    return cid

def overview(client):
    response=client.get(BASE+'/overview',params={'timezone':'UTC'})
    assert response.status_code==200,response.text
    assert response.headers['cache-control']=='no-store'
    return response.json()

def test_recent_actual_chat_preview_no_view_or_rename_reordering(client):
    owner=authorize(client)
    first=chat(client,owner,'较早对话','2026-10-20T10:00:00Z')
    second=chat(client,owner,'最近对话','2026-10-21T10:00:00Z')
    service=client.app.state.conversations
    service.database.connection.execute('UPDATE conversation SET title=?,updated_at=? WHERE id=?',('改名不能置顶','2026-10-23T10:00:00Z',first))
    initial=overview(client)
    assert initial['resume']['conversation_id']==second
    assert initial['resume']['preview']['content']=='合成回答\n\n```python\nitems[-1]\n```'
    assert initial['resume']['anchor']['leaf_id']==initial['resume']['preview']['message_id']
    assert client.get(BASE+'/resume/'+first).status_code==200
    assert overview(client)['resume']['conversation_id']==second
    service.database.connection.execute('UPDATE conversation SET deleted_at=? WHERE id=?',('2026-10-23T11:00:00Z',second))
    assert overview(client)['resume']['conversation_id']==first
    assert client.get(BASE+'/resume/'+second).status_code==404
    assert client.get(BASE+'/resume/foreign').status_code==404
    state=client.app.state.conversation_state
    original=state.get
    state.get=lambda *args,**kwargs: {**original(*args,**kwargs), 'issues':['path_unavailable']}
    assert overview(client)['resume'] is None
    assert client.get(BASE+'/resume/'+first).status_code==404
    state.get=original


def test_today_current_arrangements_overdue_undated_and_exact_task_chat(arranged):
    ctx=arranged;client=ctx['client'];owner=ctx['identity'];db=ctx['db']
    version=confirm(ctx,save(ctx,[item(ctx),item(ctx,'second')]))
    items=version['current_version']['items'];today=datetime.now(timezone.utc).replace(hour=12,minute=0,second=0,microsecond=0)
    with db.transaction() as c:
        c.execute('UPDATE learning_commitment_item SET future_due_at=?,future_timezone=\'UTC\' WHERE id=?',(today.isoformat(),items[0]['id']))
    value=overview(client)
    assert [i['id'] for i in value['items']]==[items[0]['id']]
    assert value['overdue']==[]
    with db.transaction() as c:
        c.execute('UPDATE learning_commitment_item SET future_due_at=?,future_timezone=\'UTC\' WHERE id=?',((today-timedelta(days=1)).isoformat(),items[1]['id']))
    value=overview(client)
    assert [i['id'] for i in value['overdue']]==[items[1]['id']]
    session=start(ctx,items[0]['id'])['session_id']
    cid=chat(client,owner,'任务里真正聊过的内容',today.isoformat())
    other=chat(client,owner,'只是打开的另一对话',(today-timedelta(days=2)).isoformat())
    rooms=LearningRoomService(client.app.state.learning,client.app.state.conversations)
    rooms.select(owner,session,cid);rooms.select(owner,session,other)
    value=overview(client)
    assert value['resume']['conversation_id']==cid
    assert value['resume']['brief']['path_anchor']['conversation_id']==cid
    assert value['resume']['brief']['action_id']==ctx['first']['action_id']
    # Opening the read-only overview does not start a timer or new learning session.
    count=len(db.fetchall('SELECT id FROM learning_session'))
    overview(client)
    assert len(db.fetchall('SELECT id FROM learning_session'))==count
    assert client.get(BASE+'/clock').json()['period'] is None
    hub=client.get(BASE+'/conversations').json()['items']
    assert next(i for i in hub if i['id']==cid)['kind']=='task'
    db.connection.execute("UPDATE learning_action SET status='completed' WHERE id=?",(ctx['first']['action_id'],))
    assert overview(client)['resume'] is None
    assert client.get(BASE+'/resume/'+cid).json()['brief']['history_only'] is True
