import asyncio
import json
import threading
import time
from contextlib import suppress

import httpx
import pytest

from app.outbound import OutboundApprovals, RunOutbound, OutboundDenied
from app.outbound_request import prepared_request
from app.outbound_review import OutboundReview
from app.providers import ProviderConfig
from test_ai_conversations import make_client, read_sse, authorize, configure_provider
from test_outbound_runtime import _setup, _pending, _decide, SEARCH_URL
from test_outbound_policy import run
from test_search_runtime import chat_stream, search_call, answer_chunk
from test_learning_domain_schema import learning_database  # noqa: F401


MARKER = '独立的搜索外发内容核对器'


def handler(query, decision='public', reason='public_information', response=None):
    calls = []
    def handle(request):
        payload = json.loads(request.content) if request.content else {}
        calls.append((str(request.url), payload))
        if str(request.url) == SEARCH_URL:
            return httpx.Response(200, json={'results': [{'title': '公开来源', 'url': 'https://source.example/a', 'content': '公开内容'}]})
        if MARKER in str(payload.get('messages', [])):
            value = response if response is not None else json.dumps({'decision': decision, 'reason': reason})
            return httpx.Response(200, json={'choices': [{'message': {'content': value}}]})
        if payload.get('stream') and payload.get('tools') and not any(m.get('role')=='tool' for m in payload['messages']):
            return httpx.Response(200, text=chat_stream(search_call(query)))
        if payload.get('stream'):
            return httpx.Response(200, text=chat_stream(answer_chunk('依据公开来源回答。')))
        return httpx.Response(200, json={'choices': [{'message': {'content': '合成辅助结果'}}]})
    return handle, calls


def send(client, cid, **extra):
    response = client.post(f'/api/ai/conversations/{cid}/messages', json={
        'content': '上海天气如何？', 'client_message_id': 'review',
        'search': {'mode': 'external', 'service_id': 'tavily-test'}, **extra})
    assert response.status_code == 202, response.text
    return response.json()['run']


@pytest.mark.parametrize('query', ['上海天气', 'Shanghai weather tomorrow', '梯度下降原理', 'Python documentation'])
def test_public_queries_with_private_context_need_no_manual_query_or_confirmation(tmp_path, query):
    transport, calls = handler(query)
    with make_client(tmp_path, transport) as client:
        cid = _setup(client)
        material = client.post(f'/api/materials/conversation/{cid}', json={'title':'内部资料', 'content':'PRIVATE-CUSTOMER-4821'}).json()
        accepted = send(client, cid, content='请搜索'+query, source_scope={'mode':'reference','version_ids':[material['id']]})
        read_sse(client, accepted['id'])
        requests = [p for url,p in calls if url==SEARCH_URL]
        assert len(requests)==1 and requests[0]['query']==query
        assert 'PRIVATE-CUSTOMER-4821' not in json.dumps(requests)
        reviews = [p for _,p in calls if MARKER in str(p.get('messages'))]
        assert len(reviews)==1 and reviews[0]['model']=='gpt-4o' and not reviews[0].get('tools')
        reviewed = json.loads(reviews[0]['messages'][-1]['content'])
        assert reviewed['request']['parameters']['query']==query
        assert 'fake-search-key' not in reviews[0]['messages'][-1]['content']
        assert 'PRIVATE-CUSTOMER-4821' in str(reviewed['context'])
        assert not client.get(f'/api/outbound/requests?kind=conversation&scope_id={cid}').json()['items']


@pytest.mark.parametrize('reason', ['personal_data','private_material','private_association','uncertain'])
def test_private_or_ambiguous_semantics_pause_before_http(tmp_path, reason):
    transport, calls = handler('某位同事的病历和住址关联', 'confirm', reason)
    with make_client(tmp_path, transport) as client:
        cid=_setup(client); accepted=send(client,cid)
        item=_pending(client,cid)
        assert item['query']=='某位同事的病历和住址关联'
        assert not any(url==SEARCH_URL for url,_ in calls)
        assert _decide(client,item,'deny').status_code==200
        read_sse(client,accepted['id'])
        assert not any(url==SEARCH_URL for url,_ in calls)


def test_malformed_review_falls_back_to_confirmation_without_calling_it_sensitive(tmp_path):
    transport,calls=handler('上海天气',response='not JSON')
    with make_client(tmp_path,transport) as client:
        cid=_setup(client);accepted=send(client,cid);item=_pending(client,cid)
        assert '核对未能完成' in item['reason']
        assert not any(url==SEARCH_URL for url,_ in calls)
        _decide(client,item,'approve');read_sse(client,accepted['id'])
        assert sum(url==SEARCH_URL for url,_ in calls)==1


@pytest.mark.parametrize('action',['cancel','purge'])
def test_cancel_or_purge_during_model_review_cannot_send_after_late_result(tmp_path,action):
    entered=threading.Event();release=threading.Event()
    normal,calls=handler('上海天气')
    async def delayed(request):
        if MARKER in request.content.decode():
            entered.set()
            while not release.is_set():await asyncio.sleep(.005)
        return normal(request)
    with make_client(tmp_path,delayed) as client:
        cid=_setup(client)
        base=f'/api/materials/conversation/{cid}'
        m=client.post(base,json={'title':'资料','content':'PRIVATE-CONTEXT'}).json()
        accepted=send(client,cid,source_scope={'mode':'reference','version_ids':[m['id']]})
        assert entered.wait(2)
        if action=='cancel':
            assert client.post(f"/api/ai/runs/{accepted['id']}/cancel").status_code==200
        else:
            assert client.post(base+'/'+m['material_id']+'/purge').status_code==200
        release.set();read_sse(client,accepted['id'])
        assert not any(url==SEARCH_URL for url,_ in calls)
        assert not client.get(f'/api/outbound/requests?kind=conversation&scope_id={cid}').json()['items']


class Reviewer:
    def __init__(self,answer='public'):self.calls=[];self.answer=answer
    async def review(self,request,context):self.calls.append((request,context));return self.answer


@pytest.mark.asyncio
@pytest.mark.parametrize('mutation',['body','target','header'])
async def test_actual_request_mismatch_is_not_hidden_by_a_public_candidate(mutation):
    registry=OutboundApprovals();reviewer=Reviewer()
    boundary=RunOutbound(registry,owner='o',kind='conversation',scope_id='c',run_id='r',active=lambda:True,
                         public_query='上海天气',reviewer=reviewer)
    params={'query':'上海天气'};request=await prepared_request(run(),params,fetch=False)
    if mutation=='body':
        request=httpx.Request('POST',request.url,headers=request.headers,json={'query':'上海天气','private':'hidden'})
    elif mutation=='target':request.url=httpx.URL('https://other.example/search')
    else:request.headers['X-Private-Context']='hidden'
    task=asyncio.create_task(boundary.hook(run(),params,fetch=False,call_id='x')(request))
    for _ in range(50):
        if registry.pending:break
        await asyncio.sleep(.005)
    item=registry.list('o','conversation','c')[0]
    assert '不一致' in item['reason'] and item['query'] is None
    assert reviewer.calls==[]
    registry.decide('o',item['id'],item['digest'],'deny')
    with pytest.raises(OutboundDenied):await task
    # Denial is enforced even if the next attempt is explicitly public.
    with pytest.raises(OutboundDenied):
        await boundary.hook(run(),params,fetch=False,call_id='new')(await prepared_request(run(),params,fetch=False))
    assert not registry.pending


@pytest.mark.asyncio
async def test_public_review_cache_is_run_scoped_and_changed_context_requires_review():
    registry=OutboundApprovals();reviewer=Reviewer()
    boundary=RunOutbound(registry,owner='o',kind='conversation',scope_id='c',run_id='r',active=lambda:True,reviewer=reviewer)
    params={'query':'上海天气'}
    for call in ['a','b']:
        await boundary.hook(run(),params,fetch=False,call_id=call)(await prepared_request(run(),params,fetch=False))
    assert len(reviewer.calls)==1
    boundary.add_context('新的私有关联',private=True)
    await boundary.hook(run(),params,fetch=False,call_id='c')(await prepared_request(run(),params,fetch=False))
    assert len(reviewer.calls)==2


@pytest.mark.asyncio
async def test_review_timeout_and_sensitive_url_never_auto_allow():
    async def slow(request):await asyncio.sleep(.1);return httpx.Response(200)
    config=ProviderConfig(base_url='https://model.example/v1',model='model',api_key='fake',timeout_seconds=.01)
    reviewer=OutboundReview(config,transport=httpx.MockTransport(slow),owner='o',kind='conversation',check=lambda:None)
    assert await reviewer.review({'parameters':{'query':'上海天气'}},[])=='review_failed'
    registry=OutboundApprovals();boundary=RunOutbound(registry,owner='o',kind='conversation',scope_id='c',run_id='r',active=lambda:True,reviewer=Reviewer())
    url='https://public.example/doc?access_token=private-value'
    boundary.public_urls.add(url);params={'url':url}
    task=asyncio.create_task(boundary.hook(run(),params,fetch=True,call_id='x')(await prepared_request(run(),params,fetch=True)))
    for _ in range(50):
        if registry.pending:break
        await asyncio.sleep(.005)
    assert '凭据' in registry.list('o','conversation','c')[0]['reason']
    task.cancel()
    with suppress(asyncio.CancelledError):await task


@pytest.mark.asyncio
async def test_bing_review_wait_preserves_network_budget_and_public_region_redirect():
    from app.search_adapters import search
    from app.search_service import SearchRun
    from urllib.parse import quote
    class SlowReview(Reviewer):
        async def review(self,request,context):
            await asyncio.sleep(.06)
            return await super().review(request,context)
    registry=OutboundApprovals();reviewer=SlowReview()
    boundary=RunOutbound(registry,owner='o',kind='conversation',scope_id='c',run_id='r',active=lambda:True,reviewer=reviewer)
    query='上海天气 multiple words';params={'query':query}
    selection=SearchRun({'mode':'external'},{'timeout_seconds':.04},{'id':'bing','kind':'bing','name':'Bing','options':{}})
    requests=[]
    def transport(request):
        requests.append(request)
        if len(requests)==1:return httpx.Response(302,headers={'Location':'https://cn.bing.com/search?q='+quote(query)})
        return httpx.Response(200,text='<li class="b_algo"><h2><a href="https://example.com/a">天气</a></h2><p>天气信息</p></li>')
    result=await search('bing',params,selection.common,{},transport=httpx.MockTransport(transport),
                       before_request=boundary.hook(selection,params,fetch=False,call_id='bing'))
    assert result['items'] and len(requests)==2 and len(reviewer.calls)==1 and not registry.pending


@pytest.mark.asyncio
async def test_review_stays_on_frozen_model_and_cancel_does_not_return_a_public_verdict():
    started=asyncio.Event()
    async def delayed(request):
        started.set()
        await asyncio.sleep(10)
        return httpx.Response(200)
    reviewer=OutboundReview(ProviderConfig(base_url='https://model.example/v1',model='frozen-model',api_key='fake'),
        transport=httpx.MockTransport(delayed),owner='o',kind='conversation',check=lambda:None)
    task=asyncio.create_task(reviewer.review({'parameters':{'query':'上海天气'}},[]))
    await started.wait();task.cancel()
    with pytest.raises(asyncio.CancelledError):await task


def test_native_uncertain_review_never_enables_provider_web_tools(tmp_path):
    calls=[]
    def handle(request):
        payload=json.loads(request.content);calls.append(payload)
        return httpx.Response(200,json={'status':'completed','output':[{'type':'message','content':[{'type':'output_text',
            'text':'{"decision":"confirm","reason":"private_association"}'}]}]})
    with make_client(tmp_path,handle) as client:
        authorize(client)
        assert client.put('/api/ai/provider',json={'display_name':'Native','api_protocol':'openai_responses',
            'base_url':'https://model.example/v1','model':'native-model','api_key':'synthetic-key'}).status_code==200
        cid=client.post('/api/ai/conversations',json={'context_scope':'independent'}).json()['conversation']['id']
        accepted=send(client,cid,search={'mode':'native'},content='关联我的具体健康经历查询')
        events=read_sse(client,accepted['id'])
        assert events[-1][1]['kind']=='native_private_search'
        assert calls and all('tools' not in p for p in calls)


@pytest.mark.asyncio
async def test_discussion_public_query_uses_same_review_before_external_service(learning_database,tmp_path):
    from app.question_discussion import QuestionDiscussionService
    from app.credentials import CredentialStore
    from app.search_service import SearchService
    from test_verification_review import attempt, IDENTITY
    verification,original=await attempt(learning_database)
    calls=[]
    def handle(request):
        payload=json.loads(request.content) if request.content else {}
        calls.append((str(request.url),payload))
        if str(request.url)==SEARCH_URL:return httpx.Response(200,json={'results':[{'title':'天气','url':'https://example.com','content':'公开天气'}]})
        if MARKER in str(payload):return httpx.Response(200,json={'choices':[{'message':{'content':'{"decision":"public","reason":"public_information"}'}}]})
        if payload.get('stream'):
            if payload.get('tools') and not any(m.get('role')=='tool' for m in payload['messages']):return httpx.Response(200,text=chat_stream(search_call('上海天气')))
            return httpx.Response(200,text=chat_stream(answer_chunk('公开天气说明')))
        return httpx.Response(200,json={'choices':[{'message':{'content':'{"history_query":null}'}}]})
    verification.transport=httpx.MockTransport(handle)
    service=QuestionDiscussionService(verification)
    search=SearchService(CredentialStore(tmp_path/'credentials'),transport=verification.transport)
    search.save(IDENTITY['id'],{**search.get(IDENTITY['id']),'services':[{'id':'t','kind':'tavily','name':'Test',
        'options':{},'secret_updates':{'api_key':'fake'}}],'selected_service_id':'t','max_requests':1})
    service.chats.search_service=search
    discussion=service.create(IDENTITY,original['id'],original['latest_submission_id'],'q1','public-discussion')
    result=await service.send(IDENTITY,discussion['id'],'另问上海天气如何','public-question',search={'mode':'external','service_id':'t'})
    assert result['turns'][-1]['status']=='succeeded'
    assert len([p for url,p in calls if url==SEARCH_URL])==1
    assert len([p for _,p in calls if MARKER in str(p)])==1
    assert not service.outbound.pending


def test_transient_tls_disconnect_during_review_does_not_show_confirmation(tmp_path,monkeypatch):
    import ssl
    monkeypatch.setattr('app.provider_network.RETRY_DELAYS',(0,0))
    normal,calls=handler('上海天气');review_attempts=[]
    def flaky(request):
        if MARKER in request.content.decode():
            review_attempts.append(1)
            if len(review_attempts)==1:
                raise httpx.ConnectError('synthetic disconnect') from ssl.SSLEOFError(ssl.SSL_ERROR_EOF,'EOF')
        return normal(request)
    with make_client(tmp_path,flaky) as client:
        cid=_setup(client)
        client.put('/api/diagnostics/settings',json={'enabled':True})
        accepted=send(client,cid)
        events=read_sse(client,accepted['id'])
        assert events[-1][0]=='done'
        assert len(review_attempts)==2
        assert sum(url==SEARCH_URL for url,_ in calls)==1
        assert not client.get(f'/api/outbound/requests?kind=conversation&scope_id={cid}').json()['items']
        logs=client.get('/api/diagnostics').json()['entries']
        verdicts=[e for e in logs if e['event']=='outbound.review_decided']
        assert len(verdicts)==1 and verdicts[0]['code']=='public'
        assert not any('上海天气' in json.dumps(e,ensure_ascii=False) for e in logs)


def test_native_public_review_is_visible_before_search_and_retained_in_trace(tmp_path):
    from app.sync_snapshot import export_run_snapshot

    async def handle(request):
        payload = json.loads(request.content)
        text = '辅助回答'
        if MARKER in str(payload.get('input')):
            await asyncio.sleep(.15)
            text = '{"decision":"public","reason":"public_information"}'
        answer = {'status':'completed', 'output':[{'type':'message', 'content':[{'type':'output_text','text':text}]}]}
        if payload.get('stream'):
            assert payload['tools'][0]['type'] == 'web_search'
            return httpx.Response(200, text='event: response.completed\ndata: ' + json.dumps({
                'type':'response.completed', 'response':answer}) + '\n\n')
        return httpx.Response(200, json=answer)

    with make_client(tmp_path,handle) as client:
        authorize(client)
        assert client.put('/api/ai/provider',json={'display_name':'Native','api_protocol':'openai_responses',
            'base_url':'https://model.example/v1','model':'native-model','api_key':'synthetic-key'}).is_success
        cid=client.post('/api/ai/conversations',json={'context_scope':'independent'}).json()['conversation']['id']
        accepted=send(client,cid,search={'mode':'native'},content='唐诗的常见意象')
        events=read_sse(client,accepted['id'])
        progress=[data['progress'] for event,data in events if event in {'start','progress'} and data.get('progress')]
        assert 'reviewing' in [p['phase'] for p in progress]
        t=progress[-1]['timings']
        assert t['native_review_started'] < t['native_review_finished'] <= t['provider_requested'] <= t['first_content']
        trace=events[-1][1]['generation_trace']
        review=next(p for p in trace['parts'] if p.get('label')=='联网内容核对')
        assert review['status']=='succeeded' and review['duration_ms']>=140
        assert export_run_snapshot({'generation_trace':trace})['generation_trace']['parts']==trace['parts']
