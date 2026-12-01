import json

import httpx
import pytest

from app.providers import ProviderConfig, build_provider
from test_function_tools import sse


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['openai_responses', 'openai_compatible'])
@pytest.mark.parametrize('outcome', ['completed', 'failed', None])
async def test_flash_native_search_uses_the_declared_tool_and_actual_receipt(kind, outcome):
    source = {'url':'https://example.org/story', 'title':'Result'}
    def handle(request):
        payload = json.loads(request.content)
        assert payload['tools'] == [{'type':'deepseek_web_search'}]
        if kind == 'openai_responses':
            call = {'type':'web_search_call','kind':'search','status':outcome,'action':{'sources':[source]}}
            output = ([call] if outcome else []) + [{'type':'message','content':[{'type':'output_text','text':'Answer'}]}]
            return sse(('response.completed',{'type':'response.completed','response':{'status':'completed','output':output}}))
        call = {'type':'deepseek_web_search','status':outcome,'sources':[source]}
        delta = {'content':'Answer','server_tool_calls':[{'calls':[call]}] if outcome else []}
        return sse(('',{'choices':[{'delta':delta,'finish_reason':'stop'}]}))
    config = ProviderConfig('https://api.deepseek.com','deepseek-flash','test',provider_kind=kind,web_search=True)
    provider = build_provider(config, transport=httpx.MockTransport(handle))
    chunks = [c async for c in provider.stream_chat([{'role':'user','content':'public news'}])]
    status = [json.loads(c.text)['status'] for c in chunks if c.kind=='search_status']
    assert status[-1] == {'completed':'succeeded','failed':'failed',None:'not_used'}[outcome]
    items = [i for c in chunks if c.kind=='search_sources' for i in json.loads(c.text)['items']]
    assert items == ([{**source,'favicon_url':'https://example.org/favicon.ico'}] if outcome=='completed' else [])
