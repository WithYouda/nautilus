"""The shared scoped tools can execute without owning a provider loop."""
import asyncio
import copy
import json

import httpx
import pytest

from app.function_tools import ToolCall
from app.search_runtime import SearchToolset
from app.search_service import SearchRun, SearchService
from test_knowledge_runtime import LocalKnowledge, PRIVATE


SOURCE = 'https://public.example/source'
USER_URL = 'https://public.example/user-page'


class WebService:
    _catalog = staticmethod(SearchService._catalog)

    def __init__(self, order):
        self.order = order
        self.calls = []

    async def invoke(self, run, params, *, fetch=False, before_request=None):
        if before_request:
            await before_request(httpx.Request('POST', 'https://api.tavily.com/search', json=params))
        self.order.append('execute')
        self.calls.append((copy.deepcopy(params), fetch))
        if fetch:
            return {'retrieved_at': '2026-11-07T00:00:00Z',
                    'urls': [{'url': params['url'], 'content': 'Full public evidence'}]}
        return {'retrieved_at': '2026-11-07T00:00:00Z',
                'items': [{'url': SOURCE, 'title': 'Source', 'text': 'Public evidence'}]}


class Outbound:
    public_query = 'public query'
    denied = False

    def __init__(self, order):
        self.order = order
        self.context = []
        self.requests = []

    def hook(self, run, params, *, fetch, call_id):
        self.order.append('hook')
        self.requests.append((copy.deepcopy(params), fetch, call_id))

        async def approve(request):
            self.order.append('approve')
        return approve

    def received(self, result, *, fetch, call_id):
        self.order.append('received')

    def add_context(self, content, *, private):
        self.order.append('private_context' if private else 'public_context')
        self.context.append((content, private))


def run(budget=1, parameters=None):
    return SearchRun({'mode': 'external', 'parameters': parameters or {}}, {'max_requests': budget},
                     {'kind': 'tavily', 'name': 'Public search', 'options': {}})


def call(name='search_web', params=None, call_id='call-1'):
    return ToolCall(call_id, name, json.dumps({'query': 'public query'} if params is None else params))


async def invoke(toolset, tool_call, order=None):
    events = []
    async for event in toolset.invoke(tool_call):
        events.append(event)
        if order is not None:
            order.append('result' if isinstance(event, dict) else event.kind)
    assert isinstance(events[-1], dict)
    assert sum(isinstance(event, dict) for event in events) == 1
    assert events[-1]['call_id'] == tool_call.id
    return events


def test_policy_preparation_and_strict_finish_do_not_execute_tools():
    order, traces = [], []
    web = WebService(order)
    knowledge = LocalKnowledge()
    messages = [{'role': 'system', 'content': 'Selected material'}, {'role': 'user', 'content': 'Explain'}]
    original = copy.deepcopy(messages)
    toolset = SearchToolset(web, run(), messages, traces.append, knowledge=knowledge, strict_only=True)
    assert messages == original
    assert toolset.messages[0] == messages[0] and toolset.messages[2:] == messages[1:]
    assert knowledge.policy in toolset.messages[1]['content']
    assert '本轮答案依据仅限明确选用的资料和知识库' in toolset.messages[1]['content']
    assert toolset.tools == knowledge.tools and toolset.budget == knowledge.budget
    assert toolset.attempts == 0 and toolset.available_tools() == knowledge.tools
    assert traces[0]['status'] == 'not_used' and '未开放联网工具' in traces[0]['message']
    toolset.finish()
    assert traces[-1] == traces[0] and not web.calls and not knowledge.used
    empty = SearchToolset(web, run(), [], traces.append)
    assert empty.messages[0]['role'] == 'system'
    empty.finish()
    assert traces[-1]['status'] == 'not_used' and traces[-1]['requests'] == []


@pytest.mark.asyncio
async def test_web_events_hooks_filters_and_exhausted_result_keep_original_order():
    order, traces = [], []
    web, outbound = WebService(order), Outbound(order)

    def publish(trace):
        traces.append(trace)
        order.append('publish_' + trace['status'])

    toolset = SearchToolset(web, run(parameters={'topic': 'finance'}),
                            [{'role': 'user', 'content': 'Question'}], publish, outbound=outbound)
    events = await invoke(toolset, call(params={'query': '  public query  ', 'topic': 'general'}), order)
    assert order == ['publish_running', 'publish_running', 'tool_start', 'hook', 'approve', 'execute',
                     'received', 'public_context', 'tool_end', 'publish_succeeded', 'result']
    assert web.calls == [({'query': 'public query', 'topic': 'finance'}, False)]
    assert outbound.requests == [({'query': 'public query', 'topic': 'finance'}, False, 'call-1')]
    assert json.loads(events[-1]['content'])['items'][0]['url'] == SOURCE
    assert outbound.context == [(events[-1]['content'], False)]
    assert traces[0]['requests'][0]['status'] == 'running'
    assert traces[-1]['requests'][0]['status'] == 'succeeded'
    assert toolset.attempts == toolset.budget == 1 and not toolset.available_tools()
    exhausted = await invoke(toolset, call(call_id='extra'))
    assert exhausted == [{'call_id': 'extra', 'content': json.dumps({
        'error': 'Tool budget exhausted. Answer using available evidence.'})}]
    assert len(web.calls) == toolset.attempts == 1


@pytest.mark.asyncio
async def test_denial_filters_only_web_and_local_results_keep_private_context():
    order, traces = [], []
    web, outbound, knowledge = WebService(order), Outbound(order), LocalKnowledge()
    knowledge.budget = 1
    outbound.denied = True
    toolset = SearchToolset(web, run(), [{'role': 'user', 'content': 'Read local'}], traces.append,
                            outbound=outbound, knowledge=knowledge)
    assert [tool['name'] for tool in toolset.tools] == ['search_web', 'scrape_web', 'search_knowledge_base']
    assert toolset.budget == 2 and toolset.available_tools() == knowledge.tools
    events = await invoke(toolset, call('search_knowledge_base', {'query': PRIVATE}))
    assert [event.kind for event in events[:-1]] == ['tool_start', 'tool_end']
    assert PRIVATE not in ''.join(event.text for event in events[:-1])
    assert PRIVATE in events[-1]['content'] and outbound.context == [(events[-1]['content'], True)]
    assert not web.calls and not toolset.available_tools() and toolset.attempts == 1
    knowledge.revoked = True
    with pytest.raises(asyncio.CancelledError):
        toolset.check()


@pytest.mark.asyncio
@pytest.mark.parametrize(('tool_call', 'message'), [
    (call('unknown', {}), '模型请求了未授权的工具'),
    (ToolCall('bad-json', 'search_web', '{not-json'), '模型工具参数不是有效JSON'),
    (call(params={'query': 12}), '检索参数类型或选项不正确'),
    (call(params={}), '模型工具参数缺少必填字段'),
])
async def test_invalid_calls_return_correlated_errors_and_consume_an_attempt(tool_call, message):
    web = WebService([])
    toolset = SearchToolset(web, run(), [], lambda _: None)
    events = await invoke(toolset, tool_call)
    assert [event.kind for event in events[:-1]] == ['tool_start', 'tool_end']
    assert json.loads(events[1].text)['status'] == 'failed'
    assert json.loads(events[-1]['content'])['error'] == message
    assert toolset.attempts == 1 and not web.calls


@pytest.mark.asyncio
async def test_duplicate_and_unprovided_urls_do_not_execute_but_user_url_can():
    web = WebService([])
    toolset = SearchToolset(web, run(4), [{'role': 'user', 'content': f'Read {USER_URL}。'}], lambda _: None)
    await invoke(toolset, call())
    await invoke(toolset, call('scrape_web', {'url': USER_URL}, 'user-page'))
    duplicate = await invoke(toolset, call(call_id='duplicate'))
    invented = await invoke(toolset, call('scrape_web', {'url': SOURCE + '/invented'}, 'invented'))
    assert '请勿重复' in json.loads(duplicate[-1]['content'])['error']
    assert json.loads(invented[-1]['content'])['error'] == '请读取搜索结果或用户提供的网页地址'
    assert web.calls == [({'query': 'public query'}, False), ({'url': USER_URL}, True)]
    assert toolset.attempts == 4 and not toolset.available_tools()


@pytest.mark.asyncio
async def test_revocation_after_local_read_blocks_result_and_tool_end():
    knowledge, emitted = LocalKnowledge(revoke=True), []
    toolset = SearchToolset(None, None, [], lambda _: None, knowledge=knowledge)
    with pytest.raises(asyncio.CancelledError):
        async for event in toolset.invoke(call('search_knowledge_base', {'query': 'matrix'})):
            emitted.append(event)
    assert [event.kind for event in emitted] == ['tool_start']
    assert PRIVATE not in emitted[0].text and toolset.attempts == 1
