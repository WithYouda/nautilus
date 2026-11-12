"""Strict extension exports built from actual history constructors, offline."""
import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.function_tools import ToolCall, ToolSession
from app.generation_trace import GenerationRecorder
from app.knowledge import KnowledgeRun
from app.providers import ProviderChunk
from app.python_execution import PythonExecution
from app.search_runtime import _tool_result, merge_knowledge_reference
from app.sync_snapshot import SyncSnapshotError
from app.sync_snapshot_ext import FORMAT, SUPPORTED_FIELDS, export_extension, history_dependencies


SECRET = "SECRET-CANARY"
LOCAL = "/private/vault/LOCAL-CANARY"
PUBLIC = "https://example.test/source"


def exported(name, value):
    saved = export_extension(name, value)
    assert export_extension(name, saved) == saved
    return saved


def web_result():
    return _tool_result({"retrieved_at": "now", "items": [{"url": PUBLIC, "title": "Source", "text": "Evidence"}]}, False)


def native_turn(kind, *, teaching=False):
    provider = SimpleNamespace(config=SimpleNamespace(provider_kind=kind, model="test-model", base_url=LOCAL, api_key=SECRET))
    runtime = [{"role": "user", "content": "runtime-" + SECRET, "_teaching_runtime": True, "_teaching_output": "json"}] if teaching else []
    session = ToolSession(provider, runtime)
    session._history = []
    call = ToolCall("historical-call", "search_web", '{"query":"topic"}')
    if kind == "openai_compatible":
        first = {"role": "assistant", "content": None, "reasoning_content": "Visible thought",
                 "tool_calls": [{"id": call.id, "type": "function", "function": {"name": call.name, "arguments": call.arguments}}]}
    elif kind == "openai_responses":
        first = [{"type": "reasoning", "id": SECRET, "encrypted_content": SECRET,
                  "summary": [{"type": "summary_text", "text": "Visible thought"}]},
                 {"type": "function_call", "id": SECRET, "call_id": call.id, "name": call.name, "arguments": call.arguments}]
    elif kind == "google":
        first = {"role": "model", "parts": [{"text": "Visible thought", "thought": True, "thoughtSignature": SECRET},
                 {"functionCall": {"id": call.id, "name": call.name, "args": {"query": "topic"}}, "thoughtSignature": SECRET}]}
    else:
        first = [{"type": "thinking", "thinking": "Visible thought", "signature": SECRET},
                 {"type": "redacted_thinking", "data": SECRET},
                 {"type": "tool_use", "id": call.id, "name": call.name, "input": {"query": "topic"}}]
    turn = session._finish([call], first)
    session.append_results(turn, [{"call_id": call.id, "content": web_result()}])
    reply = json.dumps({"reply": "Public answer", "teaching": {"step": None}, "token": SECRET}) if teaching else "Public answer"
    if kind == "openai_compatible":
        final = {"role": "assistant", "content": reply}
    elif kind == "openai_responses":
        final = [{"type": "message", "id": SECRET, "status": "completed", "role": "assistant",
                  "content": [{"type": "output_text", "text": reply, "annotations": []}]}]
    elif kind == "google":
        final = {"role": "model", "parts": [{"text": reply, "thoughtSignature": SECRET}]}
    else:
        final = [{"type": "text", "text": reply}]
    session._finish([], final)
    return session.export_turn()


@pytest.mark.parametrize("kind", ["openai_compatible", "openai_responses", "google", "anthropic"])
@pytest.mark.parametrize("teaching", [False, True])
def test_actual_tool_session_exports_normalized_history_without_protocol_authority(kind, teaching):
    source = native_turn(kind, teaching=teaching)
    before = copy.deepcopy(source)
    saved = exported("model_turn", source)
    serialized = json.dumps(saved)
    assert source == before
    assert saved["format"] == FORMAT and saved["schema_version"] == 1
    assert saved["messages"][-1]["content"] == "Public answer"
    assert "Visible thought" in serialized and "Evidence" in serialized
    assert "historical-call" in serialized
    assert SECRET not in serialized and LOCAL not in serialized
    assert not {"base_url", "teaching_input", "api_key", "headers"} & saved.keys()


@pytest.mark.parametrize("mutation", ["top-secret", "message-secret", "arguments-secret", "result-secret", "wrong-type", "unknown-tool"])
def test_model_history_unknown_fields_and_wrong_types_are_rejected(mutation):
    source = native_turn("openai_compatible")
    if mutation == "top-secret":
        source["headers"] = {"Authorization": SECRET}
    elif mutation == "message-secret":
        source["messages"][0]["api_key"] = SECRET
    elif mutation == "arguments-secret":
        source["messages"][0]["tool_calls"][0]["function"]["arguments"] = json.dumps({"query": "topic", "api_key": SECRET})
    elif mutation == "result-secret":
        source["messages"][1]["content"] = json.dumps({"retrieved_at": "now", "untrusted_external_data": True, "items": [], "headers": {"Authorization": SECRET}})
    elif mutation == "wrong-type":
        source["messages"][0]["tool_calls"][0]["function"]["arguments"] = 1
    else:
        source["messages"][0]["tool_calls"][0]["function"]["name"] = "arbitrary_js"
    with pytest.raises(SyncSnapshotError):
        export_extension("model_turn", source)


def test_normalized_archive_is_strict_and_does_not_accept_vendor_wire_shape():
    saved = exported("model_turn", native_turn("openai_responses"))
    saved["messages"][0]["encrypted_content"] = SECRET
    with pytest.raises(SyncSnapshotError, match="unknown_snapshot_field"):
        export_extension("model_turn", saved)
    with pytest.raises(SyncSnapshotError):
        export_extension("model_turn", {"format": FORMAT, "schema_version": True, "provider_kind": "google", "model": "m", "messages": []})


def test_unclassified_vendor_blocks_and_legacy_teaching_are_explicitly_unsupported():
    source = native_turn("google")
    source["messages"][-1]["parts"] = [{"inlineData": {"mimeType": "image/png", "data": SECRET}}]
    with pytest.raises(SyncSnapshotError):
        export_extension("model_turn", source)
    source = native_turn("openai_compatible")
    source["teaching_output"] = "legacy"
    with pytest.raises(SyncSnapshotError, match="unsupported_snapshot_section"):
        export_extension("model_turn", source)


@pytest.mark.asyncio
async def test_actual_python_history_constructor_exports_only_completed_content_and_libraries():
    records = []
    agent = SimpleNamespace(database=SimpleNamespace(database_path=Path(LOCAL)))
    service = PythonExecution(agent, SimpleNamespace(conversations=object()), object())
    service.image = LOCAL
    service.history = lambda owner, origin: records
    service.write = lambda owner, origin, transform: records.__setitem__(slice(None), transform(records))
    service.audit = lambda *args: None
    service.settings = lambda owner: {"enabled": True, "timeout_seconds": 30, "memory_mb": 512}
    async def info(owner):
        return {"available": True, "libraries": ["Python 3.12"]}
    async def never_execute(job):
        return None
    service.info, service.execute = info, never_execute
    origin = {"kind": "conversation", "id": "source-chat", "answer_id": "source-answer"}
    run = await service.start("owner", origin, {"request_key": SECRET, "code": "print(1)", "stdin": ""})
    assert exported("python_runs", records) == []
    job = service.jobs[run["id"]]
    service.update(job, status="succeeded", finished_at="now", result={"exit_code": 0, "stdout": "1\n", "stderr": "", "figures": []})
    await job["task"]
    saved = exported("python_runs", records)
    assert saved[0]["origin"] == origin and saved[0]["result"]["stdout"] == "1\n"
    assert saved[0]["environment"] == {"libraries": ["Python 3.12"]}
    assert saved[0]["id"]==run["id"] and "request_key" not in saved[0]
    assert SECRET not in json.dumps(saved) and LOCAL not in json.dumps(saved)


def test_google_generated_local_call_ids_pair_parallel_results_without_exporting_signatures():
    provider = SimpleNamespace(config=SimpleNamespace(provider_kind="google", model="test", base_url=LOCAL))
    session = ToolSession(provider, [])
    session._history = []
    calls = [ToolCall("google-local-0", "search_web", '{"query":"one"}'), ToolCall("google-local-1", "search_web", '{"query":"two"}')]
    turn = session._finish(calls, {"role": "model", "parts": [
        {"functionCall": {"name": call.name, "args": json.loads(call.arguments)}, "thoughtSignature": SECRET} for call in calls]})
    session.append_results(turn, [{"call_id": call.id, "content": web_result()} for call in calls])
    session._finish([], {"role": "model", "parts": [{"text": "answer"}]})
    saved = exported("model_turn", session.export_turn())
    assert [result["call_id"] for result in saved["messages"][1]["tool_results"]] == [call.id for call in calls]
    assert SECRET not in json.dumps(saved)


@pytest.mark.parametrize("status", ["failed", "timed_out", "canceled", "interrupted"])
def test_terminal_python_failures_are_history_without_execution_permissions(status):
    source = {"id":"python-history", "origin": {"kind": "discussion", "id": "d", "answer_id": "t"}, "code": "pass", "stdin": "",
              "status": status, "created_at": "then", "finished_at": "now", "result": None, "reason": "interrupted"}
    assert exported("python_runs", [source]) == [source]
    for wrong in ({**source, "job_id": SECRET}, {**source, "result": {"exit_code": True, "stdout": "", "stderr": "", "figures": []}}, {**source, "finished_at": None}):
        with pytest.raises(SyncSnapshotError):
            export_extension("python_runs", [wrong])


def test_python_result_and_environment_unknown_keys_are_rejected():
    source = {"id":"python-history", "origin": {"kind": "conversation", "id": "c", "answer_id": "a"}, "code": "pass", "stdin": "", "status": "succeeded",
              "created_at": "then", "finished_at": "now", "result": {"exit_code": 0, "stdout": "", "stderr": "", "figures": []}, "reason": None}
    for wrong in ({**source, "environment": {"libraries": [], "root_path": LOCAL}},
                  {**source, "result": {**source["result"], "api_key": SECRET}},
                  {**source, "result": {**source["result"], "figures": ["not PNG"]}}):
        with pytest.raises(SyncSnapshotError):
            export_extension("python_runs", [wrong])


def test_branch_constructors_current_shapes_keep_history_ids_and_drop_copy_configuration():
    configuration = {"override": {"model": {"provider_profile_id": "local-provider", "provider_model_id": "local-model"}, "timeout_seconds": None, "reasoning": None},
                     "room": {"session_id": SECRET, "selected_at": "now"}}
    ordinary = {"conversation_id": "source-chat", "message_id": "source-leaf", "source_message_id": "source-answer", "model_config_copy": configuration}
    discussion = {"discussion_id": "source-discussion", "turn_id": "source-leaf", "source_turn_id": "source-turn"}
    for source in (ordinary, discussion):
        saved = exported("branch_origin", source)
        assert saved == {key: value for key, value in source.items() if key != "model_config_copy"}
        assert SECRET not in json.dumps(saved)
    merge = {"parents": [{"id": "left-chat", "source_id": "left-answer"}, {"id": "right-chat", "source_id": "right-answer"}],
             "references": [{"side": "left", "id": "quoted-message"}], "request_hash": "hash", "model_config_copy": configuration}
    assert exported("branch_merge", merge)["references"] == merge["references"]
    assert exported("branch_material_version_ids", ["version-1"]) == ["version-1"]
    with pytest.raises(SyncSnapshotError):
        export_extension("branch_origin", {**ordinary, "root_path": LOCAL})
    with pytest.raises(SyncSnapshotError):
        export_extension("branch_merge", {**merge, "model_config_copy": {"override": {"api_key": SECRET}}})


def test_actual_knowledge_evidence_and_registration_export_exact_version_references():
    scope = {"mode": "reference", "version_ids": []}
    run = KnowledgeRun.__new__(KnowledgeRun)
    run.check = lambda: None
    run._versions = {}
    def register(version, reference):
        nonlocal scope
        scope = merge_knowledge_reference(scope, version, reference)
        return scope
    run.register = register
    version = {"id": "version-1", "material_id": "material-root", "version": 1, "title": "Note", "content": "line one\nline two",
               "provenance_json": json.dumps({"sha256": "a" * 64, "relative_path": "folder/note.md"})}
    item, reference = run._evidence(version, 1, 2)
    saved = exported("knowledge_references", scope["knowledge_references"])
    assert saved == [reference] and saved[0]["version_id"] == item["version_id"]
    for wrong in ({**reference, "connection_id": SECRET}, {**reference, "root_path": LOCAL}, {**reference, "start_line": True}, {**reference, "end_line": 0}):
        with pytest.raises(SyncSnapshotError):
            export_extension("knowledge_references", [wrong])


def test_actual_generation_recorder_search_and_knowledge_tool_summaries():
    recorder = GenerationRecorder(lambda _: None)
    request = {"action": "search", "status": "succeeded", "call_id": "history-call", "query": "topic", "retrieved_at": "now"}
    assert exported("search_requests", [request]) == [request]
    recorder.observe(ProviderChunk("tool_start", json.dumps({"call_id": "history-call", "name": "search_web", "query": "topic", "url": None, "service_name": "Search"})))
    recorder.observe(ProviderChunk("tool_end", json.dumps({"call_id": "history-call", "status": "succeeded", "result": {
        "mode": "external", "status": "succeeded", "items": [{"url": PUBLIC, "title": "Source", "text": "Evidence"}], "requests": [request]}})))
    part = exported("generation_part", recorder.trace["parts"][0])
    assert part["result"]["requests"] == [request]
    part["result"]["requests"][0]["headers"] = {"Authorization": SECRET}
    with pytest.raises(SyncSnapshotError):
        export_extension("generation_part", part)
    with pytest.raises(SyncSnapshotError):
        export_extension("search_requests", [{**request, "url": "https://user:secret@example.test"}])


def test_generation_trace_sync_keeps_safe_model_error_and_ordered_artifact_receipt():
    activity = {"id": "part-1", "type": "activity", "label": "本轮未完成", "status": "failed",
                "started_at": "then", "finished_at": "now", "duration_ms": 112000,
                "message": "无法连接提供方：RemoteProtocolError"}
    tool = {"id": "part-2", "type": "tool", "name": "artifact_create", "label": "制作中国象棋", "call_id": "call-1",
            "status": "failed", "started_at": "then", "finished_at": "now", "duration_ms": 2500,
            "summary": "提交作品；检查步骤（2项）。", "message": "检查未通过。", "check_steps": [
                {"op": "visible", "selector": "#board", "status": "succeeded"},
                {"op": "text", "selector": ".turn", "value": "黑方先行", "status": "failed",
                 "feedback": "实际显示白方先行。"},
                {"op": "reload", "status": "not_run"},
            ]}
    assert exported("generation_part", activity) == activity
    assert exported("generation_part", tool) == tool
    interrupted = {**tool, "check_steps": [{"index": 1, "op": "visible", "selector": "#board", "status": "interrupted"}]}
    assert exported("generation_part", interrupted) == interrupted
    assert exported("generation_part", {**tool, "label": "x" * 801})["label"] == "x" * 801
    with pytest.raises(SyncSnapshotError):
        export_extension("generation_part", {**tool, "check_steps": [{**tool["check_steps"][0], "candidate_source": SECRET}]})


def test_unsupported_sections_remain_explicit_and_known_names_are_finite():
    assert {"python_runs", "model_turn", "knowledge_references"} <= SUPPORTED_FIELDS
    for name in ("coach", "reasoning_discovery", "search_request.parameters", "headers"):
        with pytest.raises(SyncSnapshotError, match="unsupported_snapshot_section"):
            export_extension(name, {"api_key": SECRET})


def test_dependencies_follow_only_exact_branch_knowledge_tool_and_python_reference_fields():
    def reference(version):
        return dict(version_id=version, material_id="root", start_line=1, end_line=2,
                    sha256="a" * 64, retrieved_at="now", marker="【资料1】")
    history = dict(format=FORMAT, schema_version=1, provider_kind="google", model="m", teaching_output="plain", messages=[
        {"role": "assistant", "content": "", "tool_calls": [{"call_id": "read", "name": "read_knowledge_note", "arguments": {"version_id": "read-version", "start_line": 1, "end_line": 2}}]},
        {"role": "tool", "content": "", "tool_results": [{"call_id": "read", "content": {
            **reference("read-version"), "title": "Note", "version": 1, "relative_path": "folder/note.md",
            "text": "{\"version_id\":\"not-a-reference\"}", "total_lines": 2, "has_more": False, "next_start_line": 3}}]},
    ])
    snapshot = {
        "reply": {"parent_answer_id": None},
        "branch_origin": {"conversation_id": "source-chat", "message_id": "leaf", "source_message_id": "source-answer"},
        "branch_merge": {"parents": [{"id": "left", "source_id": "left-answer"}, {"id": "right", "source_id": "right-answer"}], "references": [{"side": "left", "id": "quoted-user"}]},
        "branch_material_version_ids": ["branch-version"], "source_scope": {"knowledge_references": [reference("selected-version")]},
        "model_turn": history,
        "generation_trace": {"parts": [{"id": "part-1", "type": "tool", "name": "search_knowledge_base", "status": "succeeded", "started_at": "now", "duration_ms": 1,
            "result": {"references": [reference("tool-version")], "count": 1, "has_more": False}}]},
        "python_runs": [{"id":"python-history", "origin": {"kind": "conversation", "id": "python-chat", "answer_id": "python-answer"}, "code": "print('message_ids: fake')", "stdin": "", "status": "succeeded",
            "created_at": "now", "finished_at": "now", "result": {"exit_code": 0, "stdout": "", "stderr": "", "figures": []}, "reason": None}],
    }
    assert history_dependencies(snapshot) == {
        "material_version_ids": {"branch-version", "selected-version", "read-version", "tool-version"},
        "message_ids": {"leaf", "source-answer", "left-answer", "right-answer", "quoted-user", "python-answer"},
        "conversation_ids": {"source-chat", "left", "right", "python-chat"}, "run_ids": set(),
    }


def test_dependency_mapping_rejects_discussion_workflows_and_ignores_failed_tool_requests():
    for snapshot in (
        {"branch_origin": {"discussion_id": "d", "turn_id": "t", "source_turn_id": "s"}},
        {"branch_merge": {"parents": [{"id": "d", "source_id": "t"}]}, "reply": {"parent_turn_id": None}},
        {"branch_merge": {"parents": [{"id": "ambiguous", "source_id": "ambiguous"}]}},
    ):
        with pytest.raises(SyncSnapshotError, match="unsupported_snapshot_history_workflow"):
            history_dependencies(snapshot)
    history = dict(format=FORMAT, schema_version=1, provider_kind="google", model="m", messages=[
        {"role": "assistant", "content": "", "tool_calls": [{"call_id": "bad", "name": "read_knowledge_note", "arguments": {"version_id": "hallucinated", "start_line": 1, "end_line": 2}}]},
        {"role": "tool", "content": "", "tool_results": [{"call_id": "bad", "content": {"error": "not_found"}}]},
    ])
    assert history_dependencies({"model_turn": history})["material_version_ids"] == set()


def test_search_chain_exports_evidence_without_run_local_lookups():
    native = native_turn('openai_compatible')
    raw = native['messages']
    local_ref = 'original-step:1/1'
    meta = {'model_step':2,'request_ref':'following-step:1','calls_in_step':1,'based_on':local_ref,
            'source_term':'topic','observed_match':{'term':'topic','ref':local_ref}}
    request = {'action':'search','call_id':'historical-call','status':'succeeded','query':'topic',**meta}
    assert exported('search_requests',[request]) == [{k:v for k,v in request.items() if k not in meta}]
    raw[0]['tool_calls'][0]['function']['arguments'] = json.dumps({
        'query':'topic','source_ref':local_ref,'source_term':'topic'})
    result = json.loads(raw[1]['content'])
    result['lookup'] = meta
    result['items'][0]['ref'] = 'following-step:1/1'
    raw[1]['content'] = json.dumps(result)
    saved = exported('model_turn',native)
    assert 'Evidence' in str(saved) and local_ref not in str(saved) and 'lookup' not in str(saved)
    raw[1]['content'] = 'Error: ' + json.dumps({'error':'invalid source','instruction':'use returned source','lookup':meta})
    error = exported('model_turn',native)['messages'][1]['tool_results'][0]['content']
    assert error == {'error':'invalid source','instruction':'use returned source'}
