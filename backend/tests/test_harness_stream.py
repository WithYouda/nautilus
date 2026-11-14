"""Original execution events feed the existing answer/process projection."""
import asyncio
import json

import pytest

from app.generation_trace import GenerationRecorder
from app.harness_model import HarnessTool, HarnessToolError
from app.harness_stream import _artifact_call_label, _artifact_call_summary, _artifact_check_steps, _artifact_result_summary, harness_stream
from app.artifact_creation import creation_prompt
from app.artifact_revision import MAX_CHECK_STEPS, check_plan, check_schema
from app.providers import ProviderError
from test_harness_bridge import CONTEXT, NODE, SCRIPT, SCHEMA, require_core, response, sse, validate
from test_harness_scheduling import provider
from app.search_runtime import SearchToolset
from test_knowledge_runtime import LocalKnowledge, PRIVATE, local_call
from test_search_runtime import chat_stream
import httpx


@pytest.mark.asyncio
async def test_provider_length_error_remains_specific_in_answer_feedback():
    require_core()
    requests, chunks = [], []
    def handler(request):
        requests.append(request)
        return sse([('', {'choices': [{'delta': {'content': 'partial'}, 'finish_reason': 'length'}]})], done=True)
    with pytest.raises(ProviderError) as error:
        async for chunk in harness_stream(provider(handler), CONTEXT, executable=NODE, script=SCRIPT,
                check=lambda: None, max_model_steps=3):
            chunks.append(chunk)
    assert error.value.kind == 'output_truncated'
    assert '长度上限' in str(error.value)
    assert ''.join(chunk.text for chunk in chunks if chunk.kind == 'content') == 'partial'
    assert len(requests) == 1


def test_artifact_activity_summary_leaves_checks_for_live_results():
    source = "<script>private generated source</script>"
    call = _artifact_call_summary("artifact_create", {
        "spec": {"html": source},
        "checks": [
            {"op": "visible", "selector": "#board"},
            {"op": "text", "selector": ".turn", "value": "黑方先行"},
            {"op": "reload"},
        ],
    })
    assert call == "提交完整作品定义；开始执行作品检查。"
    assert source not in call

    failure = _artifact_result_summary("artifact_create", {"code": "candidate"}, {
        "is_error": True,
        "content": "Error: " + json.dumps({
            "failed_step": "6.text", "steps": ["render", "1.visible", "2.text", "3.visible", "4.click", "5.text"],
            "detail": "预期显示黑方先行，实际显示白方先行。",
        }, ensure_ascii=False),
    })
    assert failure == "浏览器检查未通过：前 5 项通过；第 6 项文字检查未通过。原因：预期显示黑方先行，实际显示白方先行。"
    assert _artifact_result_summary("artifact_create", {"code": "candidate"}, {
        "is_error": False, "content": json.dumps({"contract": "interaction/1", "verification": "actions"}),
    }) == "新作品通过检查并已登记；回答完成后随本轮发布。"
    assert _artifact_result_summary("artifact_verify", {"candidate_digest": "digest"}, {
        "is_error": False, "content": json.dumps({"passed": True, "contract": "interaction/1"}),
    }) == "修改候选通过检查；仍需提交后才会发布。"
    assert _artifact_call_label('artifact_create', {}) == '读取交互内容运行说明'
    assert _artifact_call_label('artifact_create', {'spec': {'title': '中国象棋', 'html': '<h1>忽略标题</h1>'}}) == '制作中国象棋'
    assert _artifact_call_label('artifact_create', {'spec': {'html': '<h1>互动图表</h1><script><h1>私有源码</h1></script>'}}) == '制作互动图表'
    assert _artifact_call_label('artifact_create', {'spec': {'html': '<script>const title="unsafe"</script>'}}) == '制作交互内容'
    checks = [{"op": "click", "selector": "#move"}, {"op": "text", "selector": ".turn", "value": "黑方先行"}, {"op": "reload"}]
    details = _artifact_check_steps("artifact_create", {"checks": checks}, {
        "is_error": True, "content": "Error: " + json.dumps({"passed": False, "steps": ["render", "1.click"],
            "failed_step": "2.text", "detail": "预期显示黑方先行，实际显示白方先行。"}, ensure_ascii=False),
    })
    assert [(step["status"], step["op"]) for step in details] == [
        ("succeeded", "click"), ("failed", "text"), ("not_run", "reload")]
    assert details[1]["feedback"] == "预期显示黑方先行，实际显示白方先行。"
    assert _artifact_check_steps("artifact_create", {"checks": checks}, {
        "is_error": False, "content": json.dumps({"contract": "interaction/1", "verification": "actions"}),
    })[-1]["status"] == "succeeded"
    assert [step["index"] for step in details] == [1, 2, 3]


def test_state_check_and_commit_refusals_are_distinct():
    state = check_schema(['state'], False, typed_actions=True)['anyOf'][0]
    assert set(state['properties']) == set(state['required']) == {'op', 'value'}
    assert state['additionalProperties'] is False
    checks = [{'op': 'state', 'selector': 'body', 'value': '{}'}]
    with pytest.raises(HarnessToolError) as exc:
        check_plan(checks)
    assert _artifact_result_summary('artifact_verify', {'checks': checks},
        {'is_error': True, 'content': str(exc.value)}).startswith('检查参数被拒')
    message = _artifact_result_summary('artifact_commit', {'choice': 2},
        {'is_error': True, 'content': 'Error: 请选择本轮已通过的检查编号，可选：1'})
    assert message.startswith('提交回执未匹配') and '可选：1' in message


def test_artifact_check_plan_uses_task_scope_without_a_sixteen_step_instruction():
    check_plan([{"op": "visible", "selector": "#result"}] * 17)
    prompt = creation_prompt([{"role": "system", "content": ""}], compact=True)[0]["content"]
    assert "1至16" not in prompt
    assert "完成用户要求所需的检查" in prompt
    with pytest.raises(HarnessToolError):
        check_plan([{"op": "visible", "selector": "#result"}] * (MAX_CHECK_STEPS + 1))


@pytest.mark.asyncio
async def test_tool_and_model_activity_project_once_in_original_order():
    require_core()
    requests, chunks, published = [], [], []
    def handler(request):
        requests.append(json.loads(request.content))
        return response('openai_compatible', call=len(requests) == 1)
    async def read(args):
        return '7'
    recorder = GenerationRecorder(published.append)
    async for chunk in harness_stream(provider(handler), CONTEXT, executable=NODE, script=SCRIPT,
            check=lambda: None, max_model_steps=3, tools=[HarnessTool(SCHEMA, validate, read)]):
        chunks.append(chunk)
        recorder.observe(chunk)
    recorder.finish('succeeded')
    assert [chunk.kind for chunk in chunks] == [
        'model_start', 'reasoning', 'turn_end', 'tool_start', 'tool_end', 'model_start',
        'content', 'turn_end', 'model_turn', 'completion']
    parts = published[-1]['parts']
    assert [part['type'] for part in parts] == ['activity', 'reasoning', 'tool', 'activity', 'text']
    assert all(part['status'] == 'succeeded' for part in parts)
    assert parts[2]['name'] == 'read_piece_count' and parts[2]['call_id'] == 'count-1'
    assert json.loads(chunks[-2].text)['messages'][-1]['content'] == 'There are 7 pieces.'


@pytest.mark.asyncio
async def test_projection_consumer_cancellation_drains_the_host():
    require_core()
    started, drained = asyncio.Event(), asyncio.Event()
    async def read(args):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            drained.set()
    async def consume():
        async for chunk in harness_stream(provider(lambda request: response('openai_compatible')), CONTEXT,
                executable=NODE, script=SCRIPT, check=lambda: None, max_model_steps=3,
                tools=[HarnessTool(SCHEMA, validate, read)]):
            pass
    task = asyncio.create_task(consume())
    await asyncio.wait_for(started.wait(), 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 5)
    assert drained.is_set()


@pytest.mark.asyncio
async def test_projection_retains_partial_output_without_success_or_protocol_archive():
    require_core()
    chunks = []
    with pytest.raises(ProviderError):
        async for chunk in harness_stream(
                provider(lambda request: response('openai_compatible', call=False, unknown=True)), CONTEXT,
                executable=NODE, script=SCRIPT, check=lambda: None, max_model_steps=1):
            chunks.append(chunk)
    assert ''.join(chunk.text for chunk in chunks if chunk.kind == 'content') == 'There are 7 pieces.'
    assert not any(chunk.kind in {'completion', 'model_turn'} for chunk in chunks)


@pytest.mark.asyncio
async def test_source_revocation_during_tool_does_not_publish_late_results():
    require_core()
    requests, chunks = [], []
    def handler(request):
        requests.append(request)
        return httpx.Response(200, text=chat_stream(local_call()))
    toolset = SearchToolset(None, None, CONTEXT, lambda trace: None, knowledge=LocalKnowledge(revoke=True))
    with pytest.raises(asyncio.CancelledError):
        async for chunk in harness_stream(provider(handler), CONTEXT, executable=NODE, script=SCRIPT,
                check=lambda: None, max_model_steps=5, toolset=toolset):
            chunks.append(chunk)
    assert len(requests) == 1
    assert not any(chunk.kind in {'tool_end', 'model_turn', 'completion'} for chunk in chunks)
    assert PRIVATE not in json.dumps([chunk.text for chunk in chunks])
