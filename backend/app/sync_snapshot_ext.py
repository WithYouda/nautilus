"""Typed, inert history extensions; never Provider wire or execution input.

Sources: PythonExecution, ToolSession.export_turn, KnowledgeRun._evidence,
branch constructors, search_runtime and GenerationRecorder. Vendor signatures,
execution handles and local grants are deliberately outside this history schema.
"""
from __future__ import annotations

import json
import re


SUPPORTED_FIELDS = frozenset({"python_runs", "model_turn", "branch_origin", "branch_merge",
                              "branch_material_version_ids", "knowledge_references",
                              "search_requests", "generation_part"})
FORMAT = "nautilus.model-turn-history"


def _fail(category="invalid_snapshot_value"):
    from .sync_snapshot import SyncSnapshotError
    raise SyncSnapshotError(category)


def _s(value):
    if type(value) is not str:
        _fail()
    return value


def _i(value):
    if type(value) is not int:
        _fail()
    return value


def _b(value):
    if type(value) is not bool:
        _fail()
    return value


def _nullable(check):
    return lambda value: None if value is None else check(value)


def _array(check):
    def validate(value):
        if type(value) is not list:
            _fail()
        return [check(item) for item in value]
    return validate


def _enum(*values):
    def validate(value):
        if type(value) is not str or value not in values:
            _fail()
        return value
    return validate


def _obj(value, fields, *, required=(), omit=()):
    if type(value) is not dict or set(required) - value.keys():
        _fail()
    if value.keys() - fields.keys():
        _fail("unknown_snapshot_field")
    result = {}
    for key, item in value.items():
        checked = fields[key](item)
        if key not in omit:
            result[key] = checked
    return result


def _shape(fields, **options):
    return lambda value: _obj(value, fields, **options)


def _base(name, value):
    # Local import also permits sync_snapshot to call these extensions itself.
    from . import sync_snapshot
    return getattr(sync_snapshot, name)(value)


NS = _nullable(_s)
SS = _array(_s)
URL = lambda value: _base("_web_url", value)
RELATIVE = lambda value: _base("_relative_path", value)


def _positive(value):
    if _i(value) < 1:
        _fail()
    return value


def _nonnegative(value):
    if _i(value) < 0:
        _fail()
    return value


def _sha(value):
    if re.fullmatch(r"[0-9a-f]{64}", _s(value)) is None:
        _fail()
    return value


_KNOWLEDGE_FIELDS = {"version_id": _s, "material_id": _s, "start_line": _positive,
                     "end_line": _positive, "sha256": _sha, "retrieved_at": _s, "marker": _s}


def _reference(value):
    result = _obj(value, _KNOWLEDGE_FIELDS, required=_KNOWLEDGE_FIELDS)
    if result["end_line"] < result["start_line"]:
        _fail()
    return result


def _copy_configuration(value):
    return _obj(value, {"override": lambda item: _base("_OVERRIDE", item),
                        "room": _nullable(_shape({"session_id": _s, "selected_at": _s}, required=("session_id", "selected_at")))})


def _branch_origin(value):
    if type(value) is not dict:
        _fail()
    keys = ("conversation_id", "message_id", "source_message_id") if "conversation_id" in value else ("discussion_id", "turn_id", "source_turn_id")
    return _obj(value, {**{key: _s for key in keys}, "model_config_copy": _copy_configuration},
                required=keys, omit={"model_config_copy"})


def _branch_merge(value):
    return _obj(value, {
        "parents": _array(_shape({"id": _s, "source_id": _s}, required=("id", "source_id"))),
        "request_hash": _s, "references": _array(_shape({"side": _enum("left", "right"), "id": _s, "end": _positive}, required=("side", "id"))),
        "model_config_copy": _copy_configuration,
    }, required=("parents",), omit={"model_config_copy"})


def _figures(value):
    result = SS(value)
    from .python_execution import validate_figures
    try:
        validate_figures(result)
    except Exception:
        _fail()
    return result


def _python_run(value):
    result = _obj(value, {
        "id": _s, "request_key": _s,
        "origin": _shape({"kind": _enum("conversation", "discussion"), "id": _s, "answer_id": _s}, required=("kind", "id", "answer_id")),
        "code": _s, "stdin": _s,
        "status": _enum("queued", "running", "succeeded", "failed", "timed_out", "canceled", "interrupted"),
        "created_at": _s, "finished_at": NS, "reason": NS,
        "result": _nullable(_shape({"exit_code": _i, "stdout": _s, "stderr": _s, "figures": _figures},
                                   required=("exit_code", "stdout", "stderr", "figures"))),
        "environment": _shape({"image": NS, "libraries": SS, "timeout_seconds": _i, "memory_mb": _nullable(_i)},
                               required=("libraries",), omit={"image", "timeout_seconds", "memory_mb"}),
    }, required=("id", "origin", "code", "stdin", "status", "created_at", "finished_at", "result", "reason"), omit={"request_key"})
    if result["status"] in {"queued", "running"}:
        return None
    if result["finished_at"] is None or result["status"] == "succeeded" and (result["result"] is None or result["result"]["exit_code"] != 0):
        _fail()
    return result


def _python_runs(value):
    return [run for run in _array(_python_run)(value) if run is not None]


_LOOKUP_FIELDS = {'model_step':_positive, 'calls_in_step':_positive, 'request_ref':_s, 'based_on':_s, 'source_term':_s,
                  'observed_match':_shape({'term':_s,'ref':_s}, required=('term','ref'))}


def _search_requests(value):
    return _array(_shape({"action": _enum("search", "scrape"), "status": _enum("running", "succeeded", "failed"),
        "call_id": _s, "query": _s, "url": URL, "retrieved_at": _s, "message": _s, **_LOOKUP_FIELDS},
        required=("action", "status", "call_id"), omit=_LOOKUP_FIELDS))(value)


def _search_trace(value):
    return _obj(value, {"mode": _s, "status": _s, "service_name": NS,
        "items": _array(lambda item: _base("_SEARCH_ITEM", item)), "retrieved_at": _s, "message": _s,
        "query": NS, "answer": _s, "images": _array(URL), "search_suggestions_html": _s, "requests": _search_requests})


def _knowledge_summary(value):
    return _obj(value, {"references": _array(_reference), "count": _nonnegative, "has_more": _b,
                        "complete": _b, "unreadable_count": _nonnegative}, required=("references", "count", "has_more"))


def _number(value):
    if type(value) not in (int, float):
        _fail()
    return value


def _commit_args(value):
    if isinstance(value, dict) and 'choice' in value:
        return _obj(value, {'choice': _i}, required=('choice',))
    return _obj(value, {'candidate_digest': _s, 'receipt': _s}, required=('candidate_digest', 'receipt'))


_CHECK_PLAN = _array(_shape({"op": _s, "selector": _s, "relative_to": _s, "value": _s,
                            "start": _number, "end": _number}, required=("op",)))


def _generation_part(value):
    if type(value) is not dict:
        _fail()
    if value.get("type") in {"text", "reasoning"}:
        return _base("_generation_part", value)
    if value.get("type") == "code":
        return _obj(value, {"id": _s, "type": _enum("code"), "call_id": _s, "name": _s, "label": _s, "text": _s, "offset": _nonnegative,
                            "status": _s, "started_at": _s, "finished_at": _s, "duration_ms": _nonnegative},
                    required=("id", "type", "call_id", "text", "offset", "started_at", "status", "duration_ms"))
    if value.get("type") == "activity":
        if value.get('name') == 'context_compaction':
            label = _s(value.get('label'))
            if label not in ('正在压缩较早上下文…', '上下文压缩失败') and not re.fullmatch(r'已压缩上下文 · [0-9]+\.[0-9]s', label):
                _fail()
            return _obj(value, {"id": _s, "type": _enum("activity"), "name": _enum("context_compaction"),
                                "label": _s, "status": _s, "started_at": _s, "finished_at": _s,
                                "before_tokens": _nonnegative, "after_tokens": _nonnegative, "duration_ms": _nonnegative},
                        required=("id", "type", "name", "label", "status", "started_at", "duration_ms", "before_tokens"))
        return _obj(value, {"id": _s, "type": _enum("activity"), "label": _enum("模型调用", "本轮未完成", "联网内容核对"),
                            "status": _s, "started_at": _s, "finished_at": _s, "message": _s,
                            "duration_ms": _nonnegative},
                    required=("id", "type", "label", "status", "started_at", "duration_ms"))
    if value.get("type") != "tool":
        _fail("unsupported_snapshot_section")
    name = value.get("name")
    from .harness_study_tools import Chart, study_tool_label
    if name in {"generate_image", "auto_ocr"} or study_tool_label(name):
        def call_args(args):
            from .tool_trace_args import safe_call_args
            if not isinstance(args, dict) or safe_call_args(args, image=name == 'generate_image') != args:
                _fail()
            return args

        def chart(value):
            try:
                return Chart.model_validate(value).model_dump(exclude_none=True)
            except ValueError:
                _fail()
        return _obj(value, {"id": _s, "type": _enum("tool"), "name": _s, "status": _s, "call_id": _s,
                            "started_at": _s, "finished_at": _s, "duration_ms": _nonnegative,
                            **({"summary": _s} if name == "auto_ocr" else {"call_args": call_args}),
                            **({"chart": chart} if name == "chart_display" else {}),
                            **({"question": _s, "answer": _shape({"selections": SS, "text": _s}, required=("selections", "text"))}
                               if name == "ask_user" else {}),
                            "label": _s, "message": _s},
                    required=("id", "type", "name", "status", "started_at", "duration_ms"))
    if name in {"harness_recall", "artifact_read", "artifact_create", "artifact_repair", "artifact_propose", "artifact_inspect", "artifact_edit", "artifact_verify", "artifact_commit"}:
        return _obj(value, {"id": _s, "type": _enum("tool"), "name": _s, "status": _s, "call_id": _s,
                            "started_at": _s, "finished_at": _s, "duration_ms": _nonnegative,
                            "summary": _s, "message": _s, "label": _s,
                            **({"code_ref": _s} if name == "artifact_create" else {}),
                            **({"check_plan": _CHECK_PLAN} if name in {"artifact_create", "artifact_repair"} else {}),
                            **({"call_args": _shape({})} if name == "artifact_read" else {}),
                            **({"call_args": _shape({
                                "candidate_digest": _s, "checks": _CHECK_PLAN
                            }, required=("candidate_digest", "checks"))} if name == "artifact_verify" else {}),
                            **({"call_args": _shape({"parent_digest": _s, "code": _s, "checks": _CHECK_PLAN},
                                                   required=("parent_digest", "code", "checks"))}
                               if name == "artifact_propose" else {}),
                            **({"call_args": _commit_args} if name == "artifact_commit" else {}),
                            **({"edit_file": _s,
                                "edit_args": _shape({"base_digest": _s, "checks": _CHECK_PLAN, "edits": _array(_shape(
                                    {"field": _s, "old_string": _s, "new_string": _s},
                                    required=("field", "old_string", "new_string")))}, required=("base_digest", "edits")),
                                "edit_rows": _array(_shape({"kind": _enum("context", "add", "del", "gap"),
                                    "number": _positive, "text": _s}, required=("kind", "text")))}
                               if name == "artifact_edit" else {}),
                            "check_steps": _array(_shape({
                                "index": _positive, "op": _s, "status": _enum("pending", "running", "succeeded", "failed", "not_run", "interrupted"),
                                "selector": _s, "relative_to": _s, "value": _s, "start": _number, "end": _number, "feedback": _s,
                            }, required=("op", "status")))},
                    required=("id", "type", "name", "status", "started_at", "duration_ms"))
    if name not in {"search_web", "scrape_web", "native_search", "search_knowledge_base", "read_knowledge_note"}:
        _fail("unsupported_snapshot_section")
    return _obj(value, {
        "id": _s, "type": _enum("tool"), "name": _s, "status": _s,
        "started_at": _s, "finished_at": _s, "duration_ms": _nonnegative,
        "call_id": _s, "query": NS, "url": _nullable(URL), "service_name": NS, "message": _s,
        "result": _knowledge_summary if name in {"search_knowledge_base", "read_knowledge_note"} else _search_trace,
    }, required=("id", "type", "name", "status", "started_at", "duration_ms"))


def _domain(value):
    if re.fullmatch(r"[A-Za-z0-9.-]+", _s(value)) is None:
        _fail()
    return value


def _age(value):
    if not -1 <= _i(value) <= 720:
        _fail()
    return value


def _arguments(name, value):
    value = _json_object(value)
    if name == "search_web":
        return _obj(value, {"query": _s, "topic": _enum("general", "news", "finance"), "type": _enum("fast", "auto", "deep"),
            "startPublishedDate": _s, "endPublishedDate": _s, "includeDomains": _array(_domain), "excludeDomains": _array(_domain),
            "need_content": _b, "maxAgeHours": _age, "sources": _array(_enum("web", "news")), "categories": _array(_enum("github", "research")),
            "source_ref":_s, "source_term":_s}, required=("query",), omit=("source_ref","source_term"))
    if name == "scrape_web":
        result = _obj(value, {"url": URL, "urls": _array(URL), "maxAgeHours": _age, "onlyMainContent": _b})
        if ("url" in result) == ("urls" in result):
            _fail()
        return result
    if name == "search_knowledge_base":
        return _obj(value, {"query": _s, "after": _nullable(RELATIVE)}, required=("query",), omit={"after"})
    if name == "read_knowledge_note":
        result = _obj(value, {"version_id": _s, "start_line": _positive, "end_line": _positive}, required=("version_id", "start_line", "end_line"))
        if result["end_line"] < result["start_line"]:
            _fail()
        return result
    _fail("unsupported_snapshot_section")


def _json_object(value):
    if type(value) is str:
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            _fail()
    if type(value) is not dict:
        _fail()
    return value


def _tool_result(name, value):
    if isinstance(value,str) and value.startswith('Error: '):
        # The original loop adds this prefix to a typed domain failure.
        value = _json_object(value.removeprefix('Error: '))
        if 'error' not in value:
            _fail()
    value = _json_object(value)
    lookup = _shape(_LOOKUP_FIELDS, required=('model_step','calls_in_step','request_ref'))
    if "error" in value:
        return _obj(value, {"error": _s, "instruction": _s, "lookup":lookup}, required=("error",), omit=("lookup",))
    if name in {"search_web", "scrape_web"}:
        field, text = ("items", "text") if name == "search_web" else ("pages", "content")
        return _obj(value, {"retrieved_at": _s, "untrusted_external_data": _b, "answer": _s,
            field: _array(_shape({"url": URL, "title": _s, text: _s, "published_date": NS, "ref":_s, "highlights":SS},
                         required=("url", "title", text), omit=("ref","highlights"))),
            "images": _array(URL),"lookup":lookup}, required=("retrieved_at", "untrusted_external_data", field), omit=("lookup",))
    fields = {**_KNOWLEDGE_FIELDS, "title": _s, "version": _positive, "relative_path": RELATIVE, "text": _s, "total_lines": _positive}
    item = _shape(fields, required=fields)
    if name == "search_knowledge_base":
        return _obj(value, {"items": _array(item), "has_more": _b, "next_after": _nullable(RELATIVE),
            "complete": _b, "unreadable_count": _nonnegative}, required=("items", "has_more", "complete", "unreadable_count"), omit={"next_after"})
    if name == "read_knowledge_note":
        return _obj(value, {**fields, "has_more": _b, "next_start_line": _positive}, required=(*fields, "has_more"))
    _fail("unsupported_snapshot_section")


def _teaching_metadata(value):
    ns = NS
    return _obj(value, {
        "step": ns, "attempt": _nullable(_shape({"quote": _s, "needs_help": _nullable(_b)})),
        "mode": _nullable(_shape({"value": _s, "scope": _s, "quote": _s, "persistence_quote": ns})),
        "help": _nullable(_shape({"kind": _s, "quote": _s})),
        "practice": _nullable(_shape({"question": ns, "feedback": ns})),
        "project": _nullable(_shape({"goal": ns, "instruction": ns, "feedback": ns, "change_quote": ns})),
        "adaptation": _nullable(_shape({"method": ns, "reason": ns, "rule_id": ns,
            "draft": _nullable(_shape({"scenario": _s, "method": _s, "start": _s, "help": _s, "quote": _s, "reason": _s}))})),
        "learning": _nullable(_shape({"observations": _array(_shape({"point_id": ns, "topic": _s, "state": _s, "quote": _s, "feedback": _s})), "used": SS})),
    })


def _public_text(text, output):
    text = _s(text)
    if not text or output == "plain":
        return text
    if output != "json":
        _fail("unsupported_snapshot_section")
    envelope = _obj(_json_object(text), {"reply": _s, "teaching": _teaching_metadata, "token": _s}, required=("reply", "teaching", "token"))
    return envelope["reply"]


def _model_turn(value):
    if type(value) is not dict:
        _fail()
    normalized = "format" in value
    fields = {"provider_kind": _enum("openai_compatible", "openai_responses", "google", "anthropic"),
              "model": _s, "messages": lambda item: item,
              "teaching_output": _enum("plain", "json", "legacy"),
              "teaching_input": _shape({"role": _enum("user"), "content": _s}, required=("role", "content"))}
    if normalized:
        fields.update(format=_enum(FORMAT), schema_version=lambda item: 1 if type(item) is int and item == 1 else _fail())
    else:
        fields["base_url"] = _s
    source = _obj(value, fields, required=("provider_kind", "model", "messages"), omit={"base_url", "teaching_input"})
    if normalized and ("format" not in source or source.get("schema_version") != 1) or type(source["messages"]) is not list:
        _fail()
    output = source.get("teaching_output", "legacy" if "teaching_input" in value else "plain")
    result = dict(format=FORMAT, schema_version=1, provider_kind=source["provider_kind"], model=source["model"], teaching_output=output, messages=[])
    pending = {}

    def call(call_id, name, arguments):
        call_id, name = _s(call_id), _s(name)
        if call_id in pending:
            _fail()
        args = _arguments(name, arguments)
        pending[call_id] = name
        return dict(call_id=call_id, name=name, arguments=args)

    def tool(call_id, content, name=None):
        call_id = _s(call_id)
        known = pending.pop(call_id, None)
        if known is None or name is not None and name != known:
            _fail()
        return dict(call_id=call_id, content=_tool_result(known, content))

    def message(role, content="", *, reasoning=None, tool_calls=None, tool_results=None):
        item = dict(role=role, content=_s(content) if normalized else _public_text(content, output))
        if reasoning is not None:
            item["reasoning_content"] = _s(reasoning)
        if tool_calls:
            item["tool_calls"] = tool_calls
        if tool_results:
            item["tool_results"] = tool_results
        result["messages"].append(item)

    for raw in source["messages"]:
        if normalized:
            item = _obj(raw, {"role": _enum("assistant", "user", "tool"), "content": _s, "reasoning_content": _s,
                "tool_calls": _array(_shape({"call_id": _s, "name": _s, "arguments": _json_object}, required=("call_id", "name", "arguments"))),
                "tool_results": _array(_shape({"call_id": _s, "content": _json_object}, required=("call_id", "content")))}, required=("role", "content"))
            message(item["role"], item["content"], reasoning=item.get("reasoning_content"),
                tool_calls=[call(entry["call_id"], entry["name"], entry["arguments"]) for entry in item.get("tool_calls", [])],
                tool_results=[tool(entry["call_id"], entry["content"]) for entry in item.get("tool_results", [])])
        elif source["provider_kind"] == "openai_compatible":
            item = _obj(raw, {"role": _enum("assistant", "tool"), "content": NS, "reasoning_content": _s, "tool_call_id": _s,
                "tool_calls": _array(_shape({"id": _s, "type": _enum("function"), "function": _shape({"name": _s, "arguments": _s}, required=("name", "arguments"))}, required=("id", "type", "function")))}, required=("role", "content"))
            if item["role"] == "tool":
                message("tool", tool_results=[tool(item.get("tool_call_id"), item["content"])])
            else:
                message("assistant", item["content"] or "", reasoning=item.get("reasoning_content"),
                    tool_calls=[call(entry["id"], entry["function"]["name"], entry["function"]["arguments"]) for entry in item.get("tool_calls", [])])
        elif source["provider_kind"] == "openai_responses":
            kind = raw.get("type") if type(raw) is dict else None
            if kind == "function_call":
                item = _obj(raw, {"type": _s, "id": _s, "status": _s, "call_id": _s, "name": _s, "arguments": _s}, required=("type", "call_id", "name", "arguments"))
                message("assistant", tool_calls=[call(item["call_id"], item["name"], item["arguments"])])
            elif kind == "function_call_output":
                item = _obj(raw, {"type": _s, "call_id": _s, "output": _s}, required=("type", "call_id", "output"))
                message("tool", tool_results=[tool(item["call_id"], item["output"])])
            elif kind == "reasoning":
                item = _obj(raw, {"type": _s, "id": _s, "status": _s, "encrypted_content": NS,
                    "summary": _array(_shape({"type": _enum("summary_text"), "text": _s}, required=("type", "text")))}, required=("type",))
                text = "\n".join(part["text"] for part in item.get("summary", []))
                if text:
                    message("assistant", reasoning=text)
            elif kind == "message":
                item = _obj(raw, {"type": _s, "id": _s, "status": _s, "role": _enum("assistant"),
                    "content": _array(_shape({"type": _enum("output_text"), "text": _s, "annotations": _empty_array}, required=("type", "text")))}, required=("type", "content"))
                message("assistant", "".join(part["text"] for part in item["content"]))
            else:
                _fail("unsupported_snapshot_section")
        elif source["provider_kind"] == "google":
            item = _obj(raw, {"role": _enum("model", "user"), "parts": _array(lambda part: part)}, required=("role", "parts"))
            text, reasoning, invocations, responses = [], [], [], []
            for index, part in enumerate(item["parts"]):
                part = _obj(part, {"text": _s, "thought": _b, "thoughtSignature": _s,
                    "functionCall": _shape({"id": _s, "name": _s, "args": _json_object}, required=("name", "args")),
                    "functionResponse": _shape({"id": _s, "name": _s, "response": _shape({"result": _s}, required=("result",))}, required=("name", "response"))})
                if sum(key in part for key in ("text", "functionCall", "functionResponse")) > 1:
                    _fail()
                if "text" in part:
                    (reasoning if part.get("thought") else text).append(part["text"])
                elif "functionCall" in part:
                    fc = part["functionCall"]
                    invocations.append(call(fc.get("id", "google-local-" + str(index)), fc["name"], fc["args"]))
                elif "functionResponse" in part:
                    fr = part["functionResponse"]
                    candidates = [key for key, name in pending.items() if name == fr["name"]]
                    if "id" not in fr and not candidates:
                        _fail()
                    responses.append(tool(fr.get("id", candidates[0] if candidates else None), fr["response"]["result"], fr["name"]))
            message("assistant" if item["role"] == "model" else "tool", "".join(text),
                    reasoning="".join(reasoning) if reasoning else None, tool_calls=invocations, tool_results=responses)
        else:
            item = _obj(raw, {"role": _enum("assistant", "user"), "content": _array(lambda block: block)}, required=("role", "content"))
            text, reasoning, invocations, responses = [], [], [], []
            for block in item["content"]:
                kind = block.get("type") if type(block) is dict else None
                if kind == "text":
                    text.append(_obj(block, {"type": _s, "text": _s}, required=("type", "text"))["text"])
                elif kind == "thinking":
                    checked = _obj(block, {"type": _s, "thinking": _s, "signature": _s}, required=("type", "thinking"))
                    reasoning.append(checked["thinking"])
                elif kind == "redacted_thinking":
                    _obj(block, {"type": _s, "data": _s}, required=("type", "data"))
                elif kind == "tool_use":
                    checked = _obj(block, {"type": _s, "id": _s, "name": _s, "input": _json_object}, required=("type", "id", "name", "input"))
                    invocations.append(call(checked["id"], checked["name"], checked["input"]))
                elif kind == "tool_result":
                    checked = _obj(block, {"type": _s, "tool_use_id": _s, "content": _s}, required=("type", "tool_use_id", "content"))
                    responses.append(tool(checked["tool_use_id"], checked["content"]))
                else:
                    _fail("unsupported_snapshot_section")
            message("assistant" if item["role"] == "assistant" else "tool", "".join(text),
                    reasoning="".join(reasoning) if reasoning else None, tool_calls=invocations, tool_results=responses)
    if pending:
        _fail()
    return result


def _empty_array(value):
    if type(value) is not list:
        _fail()
    if value:
        _fail("unsupported_snapshot_section")
    return []


def export_extension(name: str, value):
    """Validate one known source section and return inert, filtered history."""
    exporters = {"python_runs": _python_runs, "model_turn": _model_turn,
        "branch_origin": _branch_origin, "branch_merge": _branch_merge,
        "branch_material_version_ids": SS, "knowledge_references": _array(_reference),
        "search_requests": _search_requests, "generation_part": _generation_part}
    if type(name) is not str or name not in exporters:
        _fail("unsupported_snapshot_section")
    return exporters[name](value)


def history_dependencies(snapshot):
    """Exact references in supported ordinary-answer history, never a key scan.

    Discussion turn IDs need their own aggregate mapping. They must not be passed
    off as main-store message IDs just because both are strings.
    """
    if type(snapshot) is not dict:
        _fail()
    result = {"material_version_ids": set(), "message_ids": set(), "run_ids": set(), "conversation_ids": set()}
    materials, messages, conversations = (result[key] for key in ("material_version_ids", "message_ids", "conversation_ids"))
    if snapshot.get("artifact_revision"):
        messages.add(_base("_artifact_revision", snapshot["artifact_revision"])["parent_answer_id"])
    if snapshot.get("branch_origin"):
        origin = _branch_origin(snapshot["branch_origin"])
        if "discussion_id" in origin:
            _fail("unsupported_snapshot_history_workflow")
        conversations.add(origin["conversation_id"])
        messages.update((origin["message_id"], origin["source_message_id"]))
    if snapshot.get("branch_merge"):
        reply = snapshot.get("reply") or {}
        if type(reply) is not dict:
            _fail()
        if "parent_answer_id" not in reply or "parent_turn_id" in reply or "history_turn_ids" in reply:
            _fail("unsupported_snapshot_history_workflow")
        merge = _branch_merge(snapshot["branch_merge"])
        for parent in merge["parents"]:
            conversations.add(parent["id"])
            messages.add(parent["source_id"])
        messages.update(reference["id"] for reference in merge.get("references", []))
    if "branch_material_version_ids" in snapshot:
        materials.update(SS(snapshot["branch_material_version_ids"]))
    for reference in _array(_reference)(snapshot.get('knowledge_references',[])):
        materials.add(reference['version_id'])
    scope = snapshot.get("source_scope")
    if scope is not None:
        if type(scope) is not dict:
            _fail()
        for reference in _array(_reference)(scope.get("knowledge_references", [])):
            materials.add(reference["version_id"])
    for run in _python_runs(snapshot.get("python_runs", [])):
        origin = run["origin"]
        if origin["kind"] != "conversation":
            _fail("unsupported_snapshot_history_workflow")
        conversations.add(origin["id"])
        messages.add(origin["answer_id"])
    if snapshot.get("model_turn"):
        history = _model_turn(snapshot["model_turn"])
        calls = {}
        for message in history["messages"]:
            for call in message.get("tool_calls", []):
                calls[call["call_id"]] = call
            for output in message.get("tool_results", []):
                call = calls.pop(output["call_id"])
                body = output["content"]
                if "error" in body:
                    continue  # A failed request did not disclose a version.
                if call["name"] == "search_knowledge_base":
                    materials.update(item["version_id"] for item in body["items"])
                elif call["name"] == "read_knowledge_note":
                    if call["arguments"]["version_id"] != body["version_id"]:
                        _fail()
                    materials.add(body["version_id"])
    trace = snapshot.get("generation_trace")
    if trace is not None:
        if type(trace) is not dict:
            _fail()
        for value in _array(_generation_part)(trace.get("parts", [])):
            if value.get("name") in {"search_knowledge_base", "read_knowledge_note"} and "result" in value:
                materials.update(reference["version_id"] for reference in value["result"]["references"])
    return result
