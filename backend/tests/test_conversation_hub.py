import sqlite3
from contextlib import closing

from app.purge_storage import register_backup
from test_evidence_claims import authorize
from test_home import chat
from test_sync_capture import completed_source
from test_sync_receive import peer

BASE='/api/learning/home/conversation-hub'


def move(client, identifier, action, source='conversation'):
    return client.post(f'{BASE}/{source}/{identifier}/move',json={'action':action})


def test_filing_trash_restore_and_scoped_permanent_delete(client,tmp_path):
    owner=authorize(client)
    first=chat(client,owner,'待整理的对话','2026-11-24T12:00:00Z')
    other=chat(client,owner,'独立保留的对话','2026-11-22T12:00:00Z')
    main=client.app.state.conversations.database
    backup=tmp_path/'managed-main.sqlite3'
    with closing(sqlite3.connect(backup)) as c:
        main.connection.backup(c)
    register_backup(main.database_path,backup)
    client.app.state.learning.principal(owner)
    learning=client.app.state.learning.database
    old_learning=tmp_path/'unmanaged-learning.sqlite3'
    clean_learning=tmp_path/'managed-learning.sqlite3'
    for path in (old_learning,clean_learning):
        with closing(sqlite3.connect(path)) as c:
            learning.connection.backup(c)
    register_backup(learning.database_path,clean_learning)
    category=client.post(BASE+'/categories',json={'name':'数学'}).json()['id']
    path=f'{BASE}/conversation/{first}'
    assert client.patch(path,json={'operation':'category','value':category}).is_success
    assert client.patch(path,json={'operation':'pin','value':True}).is_success
    assert client.patch(path,json={'operation':'rename','value':'新标题'}).is_success
    assert client.put(BASE+'/order',json={'items':[{'id':other,'source':'conversation'},{'id':first,'source':'conversation'}]}).is_success
    assert client.post(path+'/purge',json={'confirm':True}).status_code==409
    assert move(client,first,'archive').is_success
    assert move(client,first,'trash').is_success
    listed=client.get(BASE).json()
    item=next(i for i in listed['items'] if i['id']==first)
    assert (item['collection'],item['status'],item['title'],item['pinned'],item['category_id'],item['rank'])==('trash','archived','新标题',True,category,1)
    assert not client.get('/api/ai/conversations/'+first).is_success
    assert move(client,first,'restore').is_success
    assert len(client.get('/api/ai/conversations/'+first).json()['messages'])==2
    assert next(i for i in client.get(BASE).json()['items'] if i['id']==first)['collection']=='archive'
    assert client.delete(BASE+'/categories/'+category).is_success
    assert move(client,first,'trash').is_success
    assert move(client,'unknown','restore').status_code==404
    response=client.post(path+'/purge',json={'confirm':True})
    assert response.is_success,response.text
    assert move(client,first,'restore').status_code==404
    from app.learning_production import _check_purge_receipts, ProductionLearningDatabaseError
    import pytest
    with pytest.raises(ProductionLearningDatabaseError,match='purged content'):
        _check_purge_receipts(learning.database_path,old_learning)
    _check_purge_receipts(learning.database_path,clean_learning)
    for database in (main.database_path,backup):
        with closing(sqlite3.connect(database)) as c:
            assert not c.execute('SELECT 1 FROM conversation WHERE id=?',(first,)).fetchone()
            assert not c.execute('SELECT 1 FROM message WHERE conversation_id=?',(first,)).fetchone()
            assert c.execute('SELECT COUNT(*) FROM message WHERE conversation_id=?',(other,)).fetchone()[0]==2
            assert c.execute('PRAGMA foreign_key_check').fetchone() is None


def test_enrolled_trash_purge_fences_terminal_history(tmp_path):
    with peer(tmp_path,'A') as (client,runtime,identity,_):
        identifier,_,run=completed_source(client,identity)
        path=f'{BASE}/conversation/{identifier}'
        assert move(client,identifier,'trash').is_success
        assert client.post(path+'/purge',json={'confirm':True}).status_code==409
        preview=client.get(f'/api/sync/purges/ordinary_conversation/{identifier}/preview')
        assert preview.is_success,preview.text
        response=client.post(path+'/purge',json={'confirm':True},headers={'X-Nautilus-Purge-Scope':preview.json()['digest']})
        assert response.is_success,response.text
        assert response.json()['status']=='complete',response.text
        assert move(client,identifier,'restore').status_code==404
        main=runtime.databases['main']
        assert main.fetchone('SELECT error_kind FROM ai_run WHERE id=?',(run['id'],))[0]=='content_purged'
        assert all(r[0]==r[1]=='' for r in main.fetchall('SELECT content,reasoning_content FROM message WHERE conversation_id=?',(identifier,)))
        assert runtime.purges.all_fences()[-1]['target_roots']==[{'kind':'ordinary_conversation','object_id':identifier}]


async def test_discussion_trash_restore_and_purge_keep_question_and_submission(client, monkeypatch):
    import test_learning_verifications as fixtures
    import test_verification_review as review
    from app.question_discussion import QuestionDiscussionService
    owner=authorize(client)
    state=client.app.state
    principal=state.learning.principal(owner)
    monkeypatch.setattr(fixtures,'OWNER',principal)
    monkeypatch.setattr(review,'IDENTITY',owner)
    verification,current=await review.attempt(state.learning.database)
    discussion=QuestionDiscussionService(verification)
    value=discussion.create(owner,current['id'],current['latest_submission_id'],'q1','real-discussion')
    did=value['id']
    verification.transport=fixtures.response_transport(['{"history_query":null}','单独讨论的回答'])
    await discussion.send(owner,did,'待整理的问题','answer')
    assert move(client,did,'archive','discussion').is_success
    assert move(client,did,'trash','discussion').is_success
    from app.learning_domain import DomainError
    import pytest
    with pytest.raises(DomainError):
        discussion.get(owner,did)
    assert move(client,did,'restore','discussion').is_success
    assert discussion.get(owner,did)['turns'][0]['assistant_content']=='单独讨论的回答'
    assert move(client,did,'trash','discussion').is_success
    result=client.post(f'{BASE}/discussion/{did}/purge',json={'confirm':True})
    assert result.is_success,result.text
    assert move(client,did,'restore','discussion').status_code==404
    db=state.learning.database
    assert db.fetchone('SELECT purged_at FROM learning_question_discussion WHERE id=?',(did,))[0]
    row=db.fetchone('SELECT status,user_content,assistant_content,reasoning_content FROM learning_discussion_turn WHERE discussion_id=?',(did,))
    assert tuple(row)==('purged',None,None,None)
    assert db.fetchone('SELECT content_json FROM learning_verification_submission WHERE id=?',(current['latest_submission_id'],))[0]


def test_existing_059_filing_gets_defaults_once_and_preserves_user_membership(client):
    from app.conversation_hub import DEFAULT_CATEGORIES
    owner=authorize(client)
    state=client.app.state
    state.learning.principal(owner)
    cid=chat(client,owner,'自己的对话','2026-11-30T08:00:00Z')
    db=state.learning.database
    with db.transaction(immediate=True) as c:
        c.execute('INSERT INTO learning_hub_category VALUES (?,?,?)',(owner['id'],'custom','自己的分类'))
        c.execute('INSERT INTO learning_hub_item(owner_id,source,item_id,category_id) VALUES (?,?,?,?)',
                  (owner['id'],'conversation',cid,'custom'))
        c.execute('INSERT INTO learning_hub_filter VALUES (?,?)',(owner['id'],'{"categories":["custom"],"types":[],"days":7,"sort":"manual"}'))
    first=client.get(BASE).json()
    names=[item['name'] for item in first['categories']]
    assert names==['自己的分类']+[name for _,name in DEFAULT_CATEGORIES]
    assert first['filters']==dict(categories=['custom'],types=[],days=7,sort='manual')
    assert next(i for i in first['items'] if i['id']==cid)['category_id']=='custom'
    assert client.patch(BASE+'/categories/ai',json={'name':'算法'}).is_success
    assert client.put(BASE+'/filters',json=dict(categories=[],types=[],days=0,sort='recent')).is_success
    renamed=client.get(BASE).json()
    assert next(c for c in renamed['categories'] if c['id']=='ai')['name']=='算法'
    for category in renamed['categories']:
        assert client.delete(BASE+'/categories/'+category['id']).is_success
    empty=client.get(BASE).json()
    assert empty['categories']==[]
    assert next(i for i in empty['items'] if i['id']==cid)['category_id'] is None
