def model(request):
    data = json.loads(request.content)
    if not data.get('stream'):
        return httpx.Response(200,json={'choices':[{'message':{'content':'合成教练'}}]})
    calls.append(1)
    assert starting and not data.get('tools')
    body = json.dumps({'choices':[{'delta':{'content':'先核对加法练习计划。'},'finish_reason':'stop'}]},ensure_ascii=False)
    return httpx.Response(200,text='data: '+body+'\n\ndata: [DONE]\n\n')

async def send_case(app,post,identity):
    await post('/api/learning/plans',{'title':'合成加法计划','request_key':'mobile-plan'})
    cid = (await post('/api/learning/coach/conversations',{'request_key':'mobile-open'}))['conversation']['id']
    await post('/api/ai/conversations/'+cid+'/messages',{'content':'如何开始今天的加法练习？','client_message_id':'mobile-coach-cut'})


async def recover_case(app,client,edge,identity,transport):
    rid = edge['run']
    res = await client.get('/api/ai/runs/'+rid+'/stream')
    res.raise_for_status()
    chats = app.state.conversations
    owner = identity['id']
    run = chats.owned_run(owner,rid)
    assert run['status']=='failed' and run['error_kind']=='interrupted' and not calls
    cid = run['conversation_id']
    restored = reload(chats,owner,rid)
    _,cfg,_ = chats.runtime_for_conversation(owner,cid,None)
    state = SimpleNamespace(identity_id=owner,conversation_id=cid,run_id=rid,artifact_revision=None)
    before = chats.list_messages(owner,cid)
    reply,meta = await app.state.ai_runs.harness.checked_coach_continuation(build_provider(cfg,transport=transport),
        restored['messages'],conversation=(chats,state),check=lambda:None,continue_authorized=True)
    assert reply=='先核对加法练习计划。' and meta['actions'] and all(a['available'] for a in meta['actions'])
    assert chats.list_messages(owner,cid)==before and not calls
    return {'passed':True,'requests_before_kill':edge['requests'],'requests_after_restart':len(calls),
            'actions':len(meta['actions']),'original_messages_preserved':True,
            'persistence':restored['snapshot']['executor']['persistence']}
