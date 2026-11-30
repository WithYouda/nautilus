"""Study tools driven by the real model protocol with synthetic room data."""
from datetime import datetime, timedelta
from dataclasses import replace
import json
import time

import httpx
import pytest
from pydantic import ValidationError

from app.dependencies import current_identity
from app.harness_model import StructuredToolError
from app.harness_study_tools import Chart, evaluate_javascript, local_time
from app.sync_snapshot_ext import _generation_part
from test_ai_conversations import create_task, read_sse, start_conversation
from test_harness_bridge import require_core
from test_harness_discussion_search import BASE, SearchProvider, app_client, finish, post, saved, submitted_discussion
from test_learning_verifications import IDENTITY
from test_search_runtime import answer_chunk, chat_stream, send


CHART = {'type': 'scatter', 'title': '实验记录', 'x_axis': '摆长', 'x_unit': 'cm', 'y_axis': '周期',
         'y_unit': 's', 'series': [{'name': '测量一', 'x_values': [10, 20], 'values': [0.64, 0.89]}]}
QUESTION = {'mode': 'single', 'question': '需要哪组实验记录？', 'options': ['摆长', '角度']}
NAMES = {'get_time_info', 'eval_javascript', 'chart_display', 'ask_user'}


def call(name, args):
    delta = {'tool_calls': [{'index': 0, 'id': name, 'type': 'function',
                             'function': {'name': name, 'arguments': json.dumps(args, ensure_ascii=False)}}]}
    return httpx.Response(200, text=chat_stream({'delta': delta, 'finish_reason': 'tool_calls'}))


def pending(client, kind, scope):
    end = time.monotonic() + 5
    params = {'kind': kind, 'scope_id': scope}
    while time.monotonic() < end:
        response = client.get('/api/study-questions', params=params)
        assert response.status_code == 200
        if items := response.json()['items']:
            return items[0]
        time.sleep(.02)
    pytest.fail('tool never requested input')


@pytest.mark.parametrize('kind,cancel', [('conversation', False), ('discussion', True)])
def test_pending_question_is_bound_to_the_live_owner_and_run(tmp_path, kind, cancel):
    require_core()
    prepare = SearchProvider()
    answers = []

    def provider(request):
        body = json.loads(request.content)
        if not body.get('stream'):
            return prepare(request) if kind == 'discussion' else httpx.Response(200, json={'choices': [
                {'message': {'content': '实验'}}]})
        names = {item['function']['name'] for item in body.get('tools', [])}
        assert NAMES - {'chart_display'} <= names
        assert ('chart_display' in names) == (not cancel)
        receipts = [message for message in body['messages'] if message['role'] == 'tool']
        if not receipts:
            return call('ask_user', QUESTION)
        replies = [json.loads(message['content']) for message in receipts]
        if len(receipts) == 1:
            answers.append(replies[0])
            return call('eval_javascript', {'code': '[1,2,3].reduce((a,b)=>a+b,0)'})
        if len(receipts) == 2:
            assert replies[-1] == {'ok': True, 'value': 6}
            return call('get_time_info', {})
        if len(receipts) == 3:
            assert datetime.fromisoformat(replies[-1]['iso']).utcoffset() is not None
            return call('chart_display', CHART)
        assert replies[-1] == {'ok': True, 'chart': CHART}
        return httpx.Response(200, text=chat_stream(answer_chunk('已绘制实验记录。')))

    with app_client(tmp_path, provider) as client:
        client.headers['X-Nautilus-Study-Questions'] = '1'
        if not cancel:
            client.headers['X-Nautilus-Study-Charts'] = '1'
        if kind == 'conversation':
            scope = start_conversation(client, create_task(client))
            run_id = send(client, scope, 'study').json()['run']['id']
        else:
            _, scope = submitted_discussion(client)
            turn_id = post(client, BASE + f'/discussions/{scope}/messages',
                           {'content': '查看实验记录', 'request_key': 'study'})['turns'][-1]['id']
        question = pending(client, kind, scope)
        assert {k: question[k] for k in QUESTION} == QUESTION and question['call_id'] == 'ask_user'
        if kind == 'conversation':
            assert question['run_id'] == run_id
        path = '/api/study-questions/' + question['id']
        client.app.dependency_overrides[current_identity] = lambda: {**IDENTITY, 'id': 'other'}
        assert not client.get('/api/study-questions', params={'kind': kind, 'scope_id': scope}).json()['items']
        assert client.post(path + '/answer', json={'text': '代答'}).status_code == 404
        client.app.dependency_overrides[current_identity] = lambda: IDENTITY
        assert client.post(path + '/answer', json={'selections': ['不存在']}).status_code == 422
        if cancel:
            assert client.delete(path).is_success
            finish(client, scope, turn_id)
            turn, _, _ = saved(client, scope, turn_id)
            assert turn['status'] == 'failed' and turn['reason'] == 'cancelled'
            assert answers == []
        else:
            assert client.post(path + '/answer', json={'selections': ['摆长'], 'text': '用厘米'}).is_success
            done = read_sse(client, run_id)[-1][1]
            assert done['status'] == 'succeeded', done
            assert answers == [{'ok': True, 'selections': ['摆长'], 'text': '用厘米'}]
            parts = [p for p in done['generation_trace']['parts'] if p['type'] == 'tool']
            assert [p['name'] for p in parts] == ['ask_user', 'eval_javascript', 'get_time_info', 'chart_display']
            assert all(p['status'] == 'succeeded' and _generation_part(p)['label'] == p['label'] for p in parts)
            assert _generation_part(parts[0])['answer'] == {'selections':['摆长'], 'text':'用厘米'}
            assert parts[0]['question'] == QUESTION['question']
            assert parts[-1]['chart'] == CHART
            snapshot = client.app.state.conversations.owned_run(IDENTITY['id'], run_id)['config_snapshot_json']
            assert 'model_turn' not in json.loads(snapshot)
        assert client.post(path + '/answer', json={'text': '过期回答'}).status_code == 404


@pytest.mark.parametrize('version', [25, 26])
def test_chat_only_offers_tools_supported_by_the_client(tmp_path, version):
    require_core()
    catalogs = []
    def provider(request):
        body = json.loads(request.content)
        if not body.get('stream'):
            return httpx.Response(200, json={'choices': [{'message': {'content': '实验'}}]})
        catalogs.append({s['function']['name'] for s in body['tools']})
        return httpx.Response(200, text=chat_stream(answer_chunk('旧版回答')))
    with app_client(tmp_path, provider) as client:
        manager = client.app.state.ai_runs
        manager.harness = replace(manager.harness, adapter_version=version)
        scope = start_conversation(client, create_task(client))
        done = read_sse(client, send(client, scope, 'v25').json()['run']['id'])[-1][1]
        assert done['status'] == 'succeeded' and len(catalogs) == 1
        assert 'ask_user' not in catalogs[0] and 'generate_image' in catalogs[0]
        assert (NAMES & catalogs[0]) == (NAMES - {'ask_user', 'chart_display'} if version >= 26 else set())
        assert not {'read_clipboard', 'write_clipboard', 'get_screen_time', 'text_to_speech',
                    'calendar_query', 'calendar_create', 'phone_use'} & catalogs[0]


def test_javascript_uses_a_fresh_bounded_guest_and_returns_json():
    code = 'globalThis.temporary = 5; [temporary,...[typeof fetch,typeof process,typeof require,typeof std]]'
    assert json.loads(evaluate_javascript(code))['value'] == [5, 'undefined', 'undefined', 'undefined', 'undefined']
    assert json.loads(evaluate_javascript('typeof temporary'))['value'] == 'undefined'
    with pytest.raises(StructuredToolError):
        evaluate_javascript('while(true){}')
    with pytest.raises(StructuredToolError):
        evaluate_javascript('Promise.resolve(1)')


def test_local_clock_and_chart_coordinates():
    result = local_time()
    now = datetime.now().astimezone()
    assert abs(datetime.fromisoformat(result['iso']) - now) < timedelta(seconds=2)
    assert result['date'] == now.date().isoformat() and result['timezone']
    categorical = {**CHART, 'labels': ['甲', '乙'], 'series': [{'name': '测量', 'values': [1, 2]}]}
    for kind in ('bar', 'line'):
        assert Chart.model_validate({**categorical, 'type': kind}).labels == ['甲', '乙']
    for invalid in [{**CHART, 'type': 'bar'}, {**CHART, 'labels': ['甲', '乙']},
                    {**categorical, 'type': 'bar', 'labels': ['甲']},
                    {**CHART, 'series': [{'name': '测量', 'values': [True], 'x_values': [1]}]},
                    {**CHART, 'series': [{'name': '测量', 'values': [float('inf')], 'x_values': [1]}]}]:
        with pytest.raises(ValidationError):
            Chart.model_validate(invalid)


async def test_continued_discussion_keeps_a_chart_with_the_answer():
    from app.harness_discussion import _continued_output
    from app.providers import ProviderChunk
    from app.study_tool_client import accepted_client_tools

    async def chunks():
        yield ProviderChunk('tool_start', json.dumps({'call_id': 'draw', 'name': 'chart_display', 'label': '绘制图表'}))
        yield ProviderChunk('tool_end', json.dumps({'call_id': 'draw', 'status': 'succeeded', 'chart': CHART}))
        yield ProviderChunk('content', '实验数据见图。')

    token = accepted_client_tools.set(frozenset({'chart_display'}))
    try:
        result = await _continued_output(chunks(), None, {'executor': {'client_tools': ['chart_display']}})
    finally:
        accepted_client_tools.reset(token)
    chart, text = result['generation_trace']['parts']
    assert _generation_part(chart)['chart'] == CHART and chart['status'] == 'succeeded'
    assert text['text'] == result['reply'] == '实验数据见图。'
