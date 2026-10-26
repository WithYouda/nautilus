from app.sync_canonical import encode
from app.routers.conversation_state import CurrentStatePut
from test_sync_receive import peer, deliver, groups
from test_sync_capture import records, body
from test_search_runtime import save_tavily


def test_reading_choices_wait_for_terminal_answer_and_keep_local_services(tmp_path):
    with peer(tmp_path/'a','A') as (a,ar,ai,_), peer(tmp_path/'b','B') as (b,br,bi,_):
        chat=a.app.state.conversations.create_conversation(ai['id'],title='Synthetic')['conversation']['id']
        material=a.app.state.materials.create(ai,'conversation',chat,title='Synthetic',content='SYNTHETIC')
        save_tavily(a)
        service=a.app.state.conversation_state
        scope={'mode':'only','version_ids':[material['id']]}
        state=service.put(ai,'conversation',chat,CurrentStatePut(expected_revision=0,leaf_id=None,paths={},
            source_scope=scope,search_override={'mode':'external','service_id':'tavily-test','parameters':{'query':'LOCAL ONLY'}}))
        for group in groups(ar):deliver(br,ar.receiver.export_group('B',group))
        received=b.app.state.conversation_state.get(bi,'conversation',chat)
        assert received['source_scope']==scope
        assert received['search_override']=={'mode':'external'}
        assert 'search_unavailable' in received['issues']
        exported=body(ar,'learning',records(ar,'learning','reading_state')[-1])
        assert b'LOCAL ONLY' not in encode(exported) and b'tavily-test' not in encode(exported)
        before=len(records(ar,'learning','reading_state'))
        prepared=a.app.state.conversations.prepare_run(ai['id'],chat,content='Synthetic question',client_message_id='read-test',
            source_scope=scope,current_state_revision=state['revision'])
        assert len(records(ar,'learning','reading_state'))==before
        a.app.state.conversations.finalize_run(prepared['run']['id'],'succeeded',content='Synthetic answer')
        changes=records(ar,'learning','reading_state')
        assert len(changes)==before+1
        assert changes[-1]['group_id']==records(ar,'main','ordinary_answer')[-1]['group_id']
        for group in groups(ar):deliver(br,ar.receiver.export_group('B',group))
        received=b.app.state.conversation_state.get(bi,'conversation',chat)
        assert received['leaf_id']==prepared['run']['response_message_id']
        assert received['revision']>1
        assert received['issues']==['search_unavailable']


def test_imported_reading_choice_increments_local_revision_and_preserves_connection(tmp_path):
    from app.sync_reading import project
    from test_sync_projection import revision
    with peer(tmp_path,'B') as (client,runtime,identity,_):
        chat=client.app.state.conversations.create_conversation(identity['id'],title='Synthetic')['conversation']['id']
        key=encode(['conversation',chat]).decode()
        value=dict(id=key,owner_id='workspace-owner',scope_kind='conversation',scope_id=chat,
            state=dict(revision=1,leaf_id=None,paths={},source_scope={'mode':'reference','version_ids':[],
                'knowledge_base':{'kind':'obsidian_local'}},search_override={'mode':'external'},updated_at='now'))
        # Existing service choices are local configuration, not remote grants.
        with runtime.internal(),runtime.databases['learning'].transaction() as c:
            c.execute('INSERT INTO learning_conversation_current_state VALUES (?,?,?,?,?,?,?,?,?)',
                (identity['id'],'conversation',chat,50,None,'{}',encode({'mode':'reference','version_ids':[],
                 'knowledge_base':{'kind':'obsidian_local','connection_id':'LOCAL','connection_revision':4}}).decode(),
                 '{"mode":"external","service_id":"LOCAL_SERVICE","parameters":{"query":"LOCAL"}}','before'))
            project(c,revision('reading_state',value),value,identity['id'],lambda _:None)
            row=c.execute('SELECT * FROM learning_conversation_current_state WHERE scope_id=?',(chat,)).fetchone()
            assert row['revision']==51
            assert 'LOCAL_SERVICE' in row['search_override_json']
            assert 'LOCAL' in row['source_scope_json']
