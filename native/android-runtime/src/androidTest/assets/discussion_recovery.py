"""Synthetic fixture for the real submitted-question discussion APIs on Android."""
from app.core.commands import CreateLearningAction, CreateOutcome, CreateDelegation, StartSession
from app.core.learning import LearningCore

Q = '说明一个关键步骤。'
A = '安卓检查用的原始作答。'
REPLY = '请把步骤和理由对应起来。'
challenge = {'questions':[{'id':'q1','type':'scenario','prompt':Q,'source_urls':[],'pass_criteria':'说清理由','answer_key':'合成答案'}]}
evaluation = {'passed':True,'stop_condition_met':True,'question_feedback':[{'question_id':'q1','feedback':'合成反馈',
    'reference_answer':'合成参考解','follow_up_questions':[],'unmet_requirements':[]}],'feedback':'已说明','next_step':'复核'}
setup_responses = [challenge,evaluation]


def model(request):
    data = json.loads(request.content)
    assert starting
    if not data.get('stream'):
        value = setup_responses.pop(0) if setup_responses else {'history_query':None}
        return httpx.Response(200,json={'choices':[{'message':{'content':json.dumps(value,ensure_ascii=False)},'finish_reason':'stop'}]})
    wire = json.dumps(data,ensure_ascii=False)
    assert Q in wire and A in wire and not data.get('tools')
    calls.append(1)
    record = json.loads(next(m['content'] for m in data['messages'] if m['content'].startswith('Nautilus 本轮执行上下文')).split('\n',1)[1])
    proposal = dict(step=REPLY,attempt=None,mode=None,help=None,practice=None,project=None,adaptation=None,learning=None)
    envelope = json.dumps(dict(reply=REPLY,teaching=proposal,token=record['token']),ensure_ascii=False)
    body = json.dumps({'choices':[{'delta':{'content':envelope},'finish_reason':'stop'}]},ensure_ascii=False)
    return httpx.Response(200,text='data: '+body+'\n\ndata: [DONE]\n\n')


async def send_case(app,post,identity):
    core = LearningCore(app.state.learning.database)
    owner = app.state.learning.principal(identity)
    action = core.execute(owner,CreateLearningAction(title='合成任务',context_key='讨论检查'),'action')
    outcome = core.execute(owner,CreateOutcome(object_description='合成对象',behavior='解释步骤',context_key='讨论检查'),'outcome')
    delegation = core.execute(owner,CreateDelegation(action_id=action['id'],outcome_id=outcome['id'],criterion_id=None,
        boundaries='仅此题',stop_conditions='说明理由',time_budget_minutes=15,expected_version=1),'delegation')
    session = core.execute(owner,StartSession(delegation_id=delegation['id'],expected_version=2),'session')
    v = await post('/api/learning/verifications',dict(action_id=action['id'],delegation_id=delegation['id'],
        session_id=session['id'],mode='ai_challenge',request_key='start'))
    base='/api/learning/verifications/'+v['id']
    sub = await post(base+'/submit',dict(responses={'q1':A},request_key='submit',evidence_condition='independent'))
    sid = sub['latest_submission_id']
    await post(base+'/evaluate',dict(submission_id=sid,request_key='evaluate'))
    room = await post(base+'/discussions',dict(submission_id=sid,question_id='q1',request_key='open'))
    app.state.conversations.teaching_output = lambda *a,**k: {'format':'json','version':1}
    await post('/api/learning/discussions/'+room['id']+'/messages',dict(content='解释原题',request_key='mobile-cut'))


async def recover_case(app,client,edge,identity,transport):
    db = app.state.learning.database
    turn = db.fetchone("SELECT * FROM learning_discussion_turn WHERE request_key='mobile-cut'")
    snap = json.loads(turn['provider_snapshot_json'])
    assert turn['status']=='failed' and turn['reason']=='interrupted' and snap['attempt_id']==edge['run']
    service = app.state.discussions
    did,tid = turn['discussion_id'],turn['id']
    source = service._source(identity,service._owned(identity['id'],did))
    assert source['question']==Q and source['answer']==A
    reply, teaching = await service.checked_continuation(identity,did,tid,continue_authorized=True)
    assert reply==REPLY and teaching['status']=='applied' and teaching['after']['step']['source_answer_id']==tid
    assert tuple(db.fetchone('SELECT * FROM learning_discussion_turn WHERE id=?',(tid,)))==tuple(turn)
    assert await service.checked_continuation(identity,did,tid,continue_authorized=True) == (reply, teaching)
    assert not calls
    return {'passed':True,'requests_before_kill':edge['requests'],'requests_after_restart':0,'teaching_step_owned':True,
            'original_turn_preserved':True,'source_and_answer_present':True}
