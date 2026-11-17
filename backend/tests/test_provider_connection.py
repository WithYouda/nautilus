import json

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
