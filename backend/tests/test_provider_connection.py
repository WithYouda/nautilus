import json
import threading

import httpx

from test_ai_conversations import authorize, make_client, read_sse
from test_function_tools import sse


def test_provider_headers_override_export_and_model_selection(tmp_path):
    calls = []

    def transport(request):
        calls.append(request)
        if request.method == 'GET':
            return httpx.Response(200, json={'data':[{'id':'fixture-one'}]})
        body = json.loads(request.content)
        if body.get('stream'):
            return sse(('response.output_text.delta',{'type':'response.output_text.delta','delta':'OK'}),
                       ('response.completed',{'type':'response.completed','response':{'status':'completed','output':[]}}))
        return httpx.Response(200,json={'status':'completed','output':[{'type':'message','content':[{'type':'output_text','text':'OK'}]}]})

    with make_client(tmp_path,transport) as client:
        authorize(client)
        settings = {'headers':{'X-Route-Key':'synthetic-header-only'},'model_urls':{'fixture-one':'https://model.example/v1'}}
        data = {'display_name':'Synthetic', 'api_protocol':'openai_responses', 'model':'fixture-one',
                'model_ids':['fixture-one','fixture-two'], 'base_url':'https://catalog.example/v1',
                'enabled':True,'is_default':True,'api_key':'synthetic-provider-only','connection_settings':settings}
        response=client.post('/api/ai/providers',json=data)
        assert response.status_code == 201,response.text
        profile=response.json()['provider']
        path='/api/ai/providers/'+profile['id']
        assert {m['model_id'] for m in profile['models']} == set(data['model_ids'])
        assert client.get(path+'/connection').json()['headers']=={'x-route-key':None}
        assert 'synthetic-header-only' not in client.get('/api/ai/providers').text
        assert 'synthetic-provider-only' not in response.text
        res=client.post('/api/ai/provider/models',json={'provider_id':profile['id'],'force_refresh':True})
        assert res.is_success,res.text
        assert calls[-1].url.host=='catalog.example' and calls[-1].headers['x-route-key']=='synthetic-header-only'
        cid=client.post('/api/ai/conversations',json={'context_scope':'independent'}).json()['conversation']['id']
        sent=client.post(f'/api/ai/conversations/{cid}/messages',json={'content':'Hello','client_message_id':'routing'})
        assert sent.status_code==202,sent.text
        assert read_sse(client,sent.json()['run']['id'])[-1][0]=='done'
        generation=next(req for req in calls if req.method=='POST' and json.loads(req.content).get('stream'))
        assert str(generation.url)=='https://model.example/v1/responses'
        assert generation.headers['x-route-key']=='synthetic-header-only'
        assert 'synthetic-header-only' not in client.get('/api/ai/conversations/'+cid).text
        saved=client.patch(path,json={'connection_settings':{**settings,'headers':{'x-route-key':None}},'model_ids':['fixture-one']})
        assert saved.is_success,saved.text
        assert [m['model_id'] for m in saved.json()['provider']['models'] if m['enabled']]==['fixture-one']
        shared=client.post(path+'/share',json={})
        assert shared.headers['cache-control']=='no-store'
        assert shared.json()['api_key']=='synthetic-provider-only'
        assert shared.json()['connection']['headers']['x-route-key']=='synthetic-header-only'
        invalid=client.patch(path,json={'connection_settings':{'headers':{'Host':'other.example'}}})
        assert invalid.status_code==400
        assert client.get(path+'/connection').json()['headers']=={'x-route-key':None}


def test_model_settings_catalog_balance_and_hosted_image(tmp_path):
    import base64
    from io import BytesIO
    from PIL import Image

    pixels = BytesIO()
    Image.new('RGB', (8, 8), 'red').save(pixels, 'PNG')
    encoded = base64.b64encode(pixels.getvalue()).decode()
    calls = []
    refreshed = threading.Event()

    def transport(req):
        calls.append(req)
        if req.url.path.endswith('/balance'):
            if sum(r.url.path.endswith('/balance') for r in calls)==2:
                refreshed.set()
            assert req.headers['authorization'] == 'Bearer account-secret'
            return httpx.Response(200,json={'balance_infos':[{'total_balance':'12.30','currency':'CNY'}]})
        if req.method == 'GET':
            return httpx.Response(200,json={'data':[{'id':'gpt-6-astra'}]})
        payload = json.loads(req.content)
        if not payload.get('stream'):
            return httpx.Response(200,json={'output_text':'OK'})
        assert req.url.host == 'model.example' and req.headers['authorization']=='Bearer model-secret'
        assert req.headers['x-model']=='model-header' and payload['temperature']==0.5
        assert any(t['type']=='image_generation' for t in payload['tools'])
        item = {'id':'ig_test','type':'image_generation_call','status':'completed','result':encoded}
        return sse(('response.output_item.done',{'type':'response.output_item.done','output_index':0,'item':item}),
                   ('response.completed',{'type':'response.completed','response':{'status':'completed','output':[item]}}))

    with make_client(tmp_path,transport) as client:
        authorize(client)
        opts = {'type':'chat','name':'Astra custom','inputs':['text','image','audio','video'],'outputs':['text'],
                'abilities':['tools','reasoning'],'context':200000,'headers':{'X-Model':'model-header'},'body':{'temperature':0.5},
                'route':{'protocol':'openai_responses','url':'https://model.example/v1','key':'model-secret'}}
        p=client.post('/api/ai/providers',json={'display_name':'Model options','api_protocol':'openai_responses',
                'model':'gpt-6-astra','model_ids':['gpt-6-astra'],'base_url':'https://api.deepseek.com/v1',
                'api_key':'account-secret','is_default':True,'connection_settings':{'model_options':{'gpt-6-astra':opts}}})
        assert p.status_code==201,p.text
        profile=p.json()['provider']
        model=profile['models'][0]
        assert model['display_name']=='Astra custom' and model['capabilities']['max_context_tokens']==200000
        path='/api/ai/providers/'+profile['id']
        settings=client.get(path+'/connection').json()
        read=settings['model_options']['gpt-6-astra']
        assert read['route']['key'] is None and read['headers']=={'x-model':None}
        assert client.patch(path,json={'connection_settings':settings}).is_success
        args={'provider_id':profile['id'],'prefer_saved':True}
        assert client.post('/api/ai/provider/models',json=args).json()['models']==['gpt-6-astra']
        client.app.state.model_discovery._cache.clear()
        assert client.post('/api/ai/provider/models',json=args).json()['cached'] is True
        assert len(calls)==1 and calls[0].url.host=='api.deepseek.com'
        assert client.post('/api/ai/provider/models',json={**args,'force_refresh':True}).is_success
        assert len(calls)==2
        assert client.get(path+'/balance-settings').json()['path']=='balance_infos[0].total_balance'
        assert client.post(path+'/balance').json()=={'amount':'12.30','currency':'CNY'}
        assert client.get('/api/ai/hosted-tools').json()['image_generation'] is False
        assert client.put('/api/ai/hosted-tools',json={'image_generation':True}).is_success
        cid=client.post('/api/ai/conversations',json={'context_scope':'independent'}).json()['conversation']['id']
        sent=client.post(f'/api/ai/conversations/{cid}/messages',json={'content':'画一个圆','client_message_id':'image-test'})
        assert sent.status_code==202,sent.text
        events=read_sse(client,sent.json()['run']['id'])
        assert events[-1][0]=='done',events[-1]
        assert refreshed.wait(2), 'successful reply should trigger a balance query'
        messages=client.get('/api/ai/conversations/'+cid).json()['messages']
        answer=messages[-1]['content']
        assert answer.count('![生成图片]')==1 and encoded not in answer
        url=answer.split('](')[1].split(')')[0]
        assert client.get(url).headers['content-type']=='image/png'


def test_learning_room_google_url_tool_follows_global_switch(tmp_path):
    calls = []
    def transport(request):
        data = json.loads(request.content)
        if 'streamGenerateContent' in str(request.url):
            calls.append(data)
            return sse(('',{'candidates':[{'content':{'parts':[{'text':'网页答复'}]},'finishReason':'STOP',
                        'urlContextMetadata':{'urlMetadata':[{'retrievedUrl':'https://example.org/page','urlRetrievalStatus':'URL_RETRIEVAL_STATUS_SUCCESS'}]}}]}))
        return httpx.Response(200,json={'candidates':[{'content':{'parts':[{'text':'测试标题'}]}}]})
    with make_client(tmp_path,transport) as client:
        authorize(client)
        profile=client.post('/api/ai/providers',json={'display_name':'Google','api_protocol':'google',
            'model':'gemini-3-pro','base_url':'https://gemini.example/v1beta','api_key':'synthetic-google','is_default':True})
        assert profile.is_success,profile.text
        cid=client.post('/api/ai/conversations',json={'context_scope':'independent'}).json()['conversation']['id']
        for enabled in (True,False):
            assert client.put('/api/ai/hosted-tools',json={'url_context':enabled}).is_success
            sent=client.post(f'/api/ai/conversations/{cid}/messages',json={'content':'请读 https://example.org/page','client_message_id':'url-'+str(enabled)})
            assert sent.status_code==202,sent.text
            assert read_sse(client,sent.json()['run']['id'])[-1][0]=='done'
            assert ({'urlContext':{}} in calls[-1].get('tools',[])) is enabled


def test_three_connection_probes_use_chosen_model_without_executing_tools(tmp_path):
    calls = []
    def transport(req):
        payload = json.loads(req.content)
        calls.append(payload['model'])
        if payload.get('tools'):
            item = {'type':'function_call','id':'fc_1','call_id':'call_1','name':'connection_test','arguments':'{}'}
            return sse(('response.completed',{'type':'response.completed','response':{'status':'completed','output':[item]}}))
        output = [{'type':'message','content':[{'type':'output_text','text':'Hello'}]}]
        if payload.get('stream'):
            return sse(('response.completed',{'type':'response.completed','response':{'status':'completed','output':output}}))
        return httpx.Response(200,json={'output':output,'status':'completed'})
    with make_client(tmp_path,transport) as client:
        authorize(client)
        form = {'model':'chosen','api_protocol':'openai_responses','api_key':'fixture','base_url':'https://fixture.example/v1'}
        for mode,text in [('plain','Hello'),('stream','Hello'),('tools','connection_test()')]:
            result=client.post('/api/ai/provider/connection-probe/'+mode,json=form)
            assert result.json()=={'ok':True,'text':text},result.text
        assert calls==['chosen']*3


def test_balance_foreground_catchup_and_last_success(tmp_path):
    calls = []
    fail = False

    def transport(request):
        calls.append(request)
        return httpx.Response(503) if fail else httpx.Response(200, json={'credit': {'amount':'7.12','currency':'CNY'}})

    with make_client(tmp_path,transport) as client:
        authorize(client)
        settings = {'url':'https://fixture.example/credits','path':'credit.amount','interval_minutes':15,'after_reply':False}
        response = client.post('/api/ai/providers',json={'base_url':'https://fixture.example/v1','model':'fixture',
            'display_name':'fixture','api_key':'synthetic','balance_settings':settings})
        assert response.is_success, response.text
        pid=response.json()['provider']['id']
        path='/api/ai/providers/'+pid
        tick='/api/ai/balance-tick'
        assert client.get(path+'/balance-last').json() is None
        assert client.post(tick).json()['providers']==[pid]
        last=client.get(path+'/balance-last').json()
        assert last['amount']=='7.12' and last['updated_at']>0
        assert client.post(tick).json()['providers']==[]
        assert len(calls)==1
        store=client.app.state.credentials
        key='balance-last:'+pid
        record=json.loads(store.get(key))
        record['result']['updated_at']-=5*3600
        store.set(key,json.dumps(record))
        assert client.post(tick).json()['providers']==[pid]
        assert client.post(tick).json()['providers']==[]
        assert len(calls)==2
        last=client.get(path+'/balance-last').json()
        fail=True
        assert not client.post(path+'/balance').is_success
        assert client.get(path+'/balance-last').json()==last
        assert client.put(path+'/balance-settings',json={**settings,'interval_minutes':0}).is_success
        assert client.post(tick).json()=={'next_seconds':None,'providers':[]}
        assert client.get(path+'/balance-last').json()==last
        assert client.patch(path,json={'base_url':'https://other.example/v1','api_key':'other-key'}).is_success
        assert client.get(path+'/balance-last').json() is None
        assert client.get(path+'/balance-settings').json()['url']==''
        assert client.patch(path,json={'base_url':'https://fixture.example/v1'}).is_success
        assert client.get(path+'/balance-settings').json()['url']==settings['url']
