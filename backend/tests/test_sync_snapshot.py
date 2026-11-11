"""Synthetic historical exports: source fidelity and fail-closed nested fields."""
import copy
import json

import pytest

from app import teaching_runtime as teaching
from app import learning_observations
from app.conversations import DEFAULT_CAPABILITIES
from app.generation_trace import GenerationRecorder
from app.material_files import prepare_material_file
from app.providers import ProviderChunk
from app.source_runtime import public_scope
from app.sync_snapshot import SyncSnapshotError, export_material_provenance, export_run_snapshot
from test_ai_conversations import authorize, configure_provider, identity_id, make_client, streaming_handler


def synthetic_snapshot():
    """Representative source data, with teaching/source objects built by production code."""
    frozen = teaching.freeze([], answer_id="answer", message_id="question", kind="conversation",
                             scope_id="chat", output={"format": "legacy", "version": 1})
    teaching.adopt(frozen, {"step": "记录输入。", "attempt": None, "mode": None},
                   body="记录输入。", user_text="如何开始？", at="2026-10-25T00:00:00Z")
    scope = public_scope({"mode": "reference", "version_ids": ["version"], "material_ids": ["material"],
                          "materials": [{"id": "version", "material_id": "material", "version": 1,
                                         "title": "合成资料", "url": None, "content_kind": "text",
                                         "content": "保留在资料对象中的合成正文"}],
                          "conflict_policy": "ask", "fingerprint": "synthetic-fingerprint"})
    return {
        "schema_version": 1,
        "provider": {"id": "provider-history", "kind": "openai_compatible",
                     "base_url": "https://user:synthetic-endpoint-secret@example.test/v1",
                     "config_version": 2},
        "model": {"id": "model-history", "model_id": "historical-model", "display_name": "历史模型",
                  "capabilities": copy.deepcopy(DEFAULT_CAPABILITIES)},
        "effective": {"timeout_seconds": 600, "conversation_config_version": 0},
        "credential": {"ref": "synthetic-device-credential-ref", "version": 3},
        "model_override": {"model": None, "timeout_seconds": None, "reasoning": None},
        "source_scope": scope, "source_request": {"mode": "reference", "version_ids": ["version"]},
        "search_request": {"mode": "off"}, "search_trace": {"mode": "off", "status": "off", "items": []},
        "teaching": frozen, "source_history_message_ids": ["old-answer"],
        "reply": {"schema_version": 1, "question_id": "question", "question_version_id": "question-version",
                  "parent_answer_id": "old-answer", "retry_of": None, "requested_parent": None, "edit_of": None},
        "learning_position": [{"current": "讨论输入边界", "next": "尝试一个例子", "source": "user",
                               "created_at": "2026-10-25T00:00:00Z", "basis_message_ids": ["old-answer"],
                               "provider_model": None}],
    }


def test_real_prepare_finalize_material_answer_and_later_snapshot_update(tmp_path):
    # Existing fixtures create isolated databases and fake credentials only.
    with make_client(tmp_path, streaming_handler) as client:
        authorize(client)
        provider = configure_provider(client)
        owner = identity_id(client)
        chat = client.post("/api/ai/conversations", json={"title": "合成同步检查"}).json()["conversation"]["id"]
        chats, materials = client.app.state.conversations, client.app.state.materials
        identity = client.app.state.auth.ensure_local_identity()
        material = materials.create(identity, "conversation", chat, title="合成资料", content="合成资料事实")
        source_request = {"mode": "reference", "version_ids": [material["id"]]}
        prepared = chats.prepare_run(owner, chat, content="讨论这份资料", client_message_id="synthetic-sync",
                                     source_scope=source_request)
        run_id = prepared["run"]["id"]
        chats.finalize_run(run_id, "succeeded", content="基于资料的合成回答【资料1】")
        original = json.loads(chats.owned_run(owner, run_id)["config_snapshot_json"])
        exported = export_run_snapshot(original)
        assert exported["model"]["model_id"] == provider["default_model"]["model_id"]
        assert exported["provider"]["kind"] == original["provider"]["kind"]
        assert exported["source_scope"] == original["source_scope"]
        assert exported["reply"] == original["reply"]
        assert exported["teaching"]["before"] == original["teaching"]["before"]
        assert exported["model_control"]["reasoning"] == original["model_control"]["reasoning"]
        assert "layers" not in exported["model_control"]
        assert "base_url" not in exported["provider"]
        assert "credential" not in exported and "model_override" not in exported
        assert "token" not in exported["teaching"]
        original["help_display"] = {"characters": 8, "at": "2026-10-25T00:00:01Z", "basis": "client_report"}
        assert export_run_snapshot(original)["help_display"] == original["help_display"]


def test_history_and_usage_survive_without_local_configuration_or_shared_mutability():
    original = synthetic_snapshot()
    recorder = GenerationRecorder(lambda _trace: None)
    recorder.observe(ProviderChunk("model_start", ""))
    recorder.observe(ProviderChunk("reasoning", "合成思考"))
    recorder.observe(ProviderChunk("content", "合成回答"))
    recorder.record_usage(1, {"input_tokens": 12, "output_tokens": 5, "cached_tokens": 2}, 14)
    recorder.finish("succeeded")
    original["generation_trace"] = recorder.trace
    original["teaching_attempt_corrections"] = [{"revision": 1, "is_attempt": False,
                                                "at": "now", "request_key": "request-history"}]
    before = copy.deepcopy(original)
    exported = export_run_snapshot(original)
    assert original == before
    assert exported["generation_trace"] == original["generation_trace"]
    assert exported["teaching"]["result"] == original["teaching"]["result"]
    assert exported["source_scope"] == original["source_scope"]
    assert exported["source_history_message_ids"] == ["old-answer"]
    assert exported["learning_position"] == original["learning_position"]
    assert exported["teaching_attempt_corrections"] == original["teaching_attempt_corrections"]
    serialized = json.dumps(exported, ensure_ascii=False)
    for local_value in (original["credential"]["ref"], original["provider"]["base_url"], original["teaching"]["token"]):
        assert local_value not in serialized
    exported["source_scope"]["version_ids"].append("changed-copy")
    exported["teaching"]["result"]["after"]["step"]["text"] = "changed-copy"
    assert original == before


def test_actual_attempt_observations_and_append_only_corrections_survive():
    snapshot = synthetic_snapshot()
    path = [{"id": "answer", "teaching": teaching.public(snapshot, "complete")}]
    frozen = teaching.freeze(path, answer_id="answer-2", message_id="question-2", kind="conversation",
                             scope_id="chat", output={"format": "legacy", "version": 1})
    teaching.adopt(frozen, {
        "step": None, "attempt": {"quote": "输入为整数", "needs_help": False}, "mode": None,
        "learning": {"observations": [{"point_id": None, "topic": "输入类型", "state": "progress",
                                        "quote": "输入为整数", "feedback": "类型已说明"}], "used": []},
    }, body="类型已说明", user_text="输入为整数", at="2026-10-25T00:00:01Z")
    snapshot["teaching"] = frozen
    assert frozen["result"]["learning_observations"]
    teaching.correct(snapshot, expected_revision=0, is_attempt=True, needs_help=None,
                     request_key="attempt-correction", at="2026-10-25T00:00:02Z")
    learning_observations.correct(snapshot, observation_id="answer-2:0", expected_revision=0,
                                  topic="整数输入", state="uncertain", note="保留不确定性", excluded=False,
                                  request_key="observation-correction", at="2026-10-25T00:00:03Z")
    exported = export_run_snapshot(snapshot)
    assert exported["teaching"]["result"] == frozen["result"]
    assert exported["teaching_attempt_corrections"] == snapshot["teaching_attempt_corrections"]
    assert exported["learning_observation_corrections"] == snapshot["learning_observation_corrections"]
    path.append({"id": "answer-2", "teaching": teaching.public(snapshot, "complete")})
    snapshot["teaching"] = teaching.freeze(path, answer_id="answer-3", message_id="question-3",
                                           kind="conversation", scope_id="chat")
    exported = export_run_snapshot(snapshot)
    assert exported["teaching"]["learning_context"] == snapshot["teaching"]["learning_context"]
    assert exported["teaching"]["learning_context"][0]["observations"][0]["state"] == "uncertain"


@pytest.mark.parametrize("section,field,value", [
    (None, "synthetic-secret-field-name", "synthetic-secret-value"),
    ("provider", "api_key", "synthetic-key"),
    ("model", "cookie", "synthetic-cookie"),
    ("credential", "api_key", "synthetic-key"),
    ("source_scope", "directory", "/home/synthetic/vault"),
    ("search_request", "approval_token", "synthetic-approval"),
    ("teaching", "saf_permission", "content://synthetic/tree/vault"),
])
def test_unknown_fields_are_rejected_without_echoing_input(section, field, value):
    snapshot = synthetic_snapshot()
    target = snapshot if section is None else snapshot[section]
    target[field] = value
    with pytest.raises(SyncSnapshotError) as error:
        export_run_snapshot(snapshot)
    assert str(error.value) == "unknown_snapshot_field"
    assert value not in str(error.value) and field not in str(error.value)


def test_nested_secret_in_known_container_is_not_implicitly_copied():
    snapshot = synthetic_snapshot()
    snapshot["model"]["capabilities"]["input_modalities"] = [{"api_key": "synthetic-secret"}]
    with pytest.raises(SyncSnapshotError, match="^invalid_snapshot_value$"):
        export_run_snapshot(snapshot)
    snapshot = synthetic_snapshot()
    snapshot["teaching"]["result"]["after"]["step"]["text"] = {"cookie": "synthetic-secret"}
    with pytest.raises(SyncSnapshotError, match="^invalid_snapshot_value$"):
        export_run_snapshot(snapshot)
    snapshot = synthetic_snapshot()
    snapshot["teaching"]["result"]["after"]["step"]["unknown"] = {"token": "synthetic-secret"}
    with pytest.raises(SyncSnapshotError, match="^unknown_snapshot_field$"):
        export_run_snapshot(snapshot)


def test_source_urls_cannot_smuggle_local_paths_or_embedded_credentials():
    snapshot = synthetic_snapshot()
    snapshot["source_scope"]["materials"][0]["url"] = "https://example.test/synthetic-reference"
    assert export_run_snapshot(snapshot)["source_scope"]["materials"][0]["url"] == "https://example.test/synthetic-reference"
    for url in ("/home/synthetic/vault", "file:///home/synthetic/vault", "content://synthetic/tree/vault",
                "https://user:synthetic-secret@example.test/reference", "http://[synthetic-secret]"):
        snapshot["source_scope"]["materials"][0]["url"] = url
        with pytest.raises(SyncSnapshotError, match="^invalid_snapshot_value$") as error:
            export_run_snapshot(snapshot)
        assert url not in str(error.value)
        assert error.value.__suppress_context__


@pytest.mark.parametrize("section", ["branch_origin", "branch_merge", "coach", "model_turn"])
def test_unknown_history_is_rejected_instead_of_silently_lost(section):
    snapshot = synthetic_snapshot()
    snapshot[section] = {"synthetic-history": "retained-locally"}
    with pytest.raises(SyncSnapshotError, match="^(unsupported_snapshot_section|invalid_snapshot_value)$"):
        export_run_snapshot(snapshot)


def test_tool_trace_is_explicitly_unsupported_and_future_schema_is_rejected():
    with pytest.raises(SyncSnapshotError, match="^(unsupported_snapshot_section|invalid_snapshot_value)$"):
        export_run_snapshot({"generation_trace": {"parts": [{"type": "tool", "name": "python"}]}})
    with pytest.raises(SyncSnapshotError, match="^unsupported_snapshot_schema$"):
        export_run_snapshot({"schema_version": 99})
    for value in (float("nan"), float("inf"), True):
        with pytest.raises(SyncSnapshotError, match="^invalid_snapshot_value$"):
            export_run_snapshot({"effective": {"idle_timeout_seconds": value}})


def test_material_file_provenance_uses_real_parser_pages_and_ocr_history():
    parsed = prepare_material_file("合成资料.md", "合成正文".encode())
    provenance = {"kind": "file", "input_kind": parsed["input_kind"], "input_mode": "text", "pages": parsed["pages"]}
    assert export_material_provenance(provenance) == provenance
    ocr = {"kind": "ocr_text", "source_version_id": "original", "ocr_job_id": "historical-job",
           "input_kind": "pdf", "input_mode": "text", "pages": [
               {"number": 1, "text": "人工核对的合成正文", "status": "succeeded", "error_code": None, "reviewed": True}],
           "model": {"provider_profile_id": "historical-provider", "provider_model_id": "historical-model",
                     "model": "historical-ocr", "protocol": "openai_compatible",
                     "provider_config_version": 1, "capability_source": "manual_override"},
           "reviewed_at": "2026-10-25T00:00:00Z", "incomplete_acknowledged": False}
    assert export_material_provenance(ocr) == ocr
    ocr["pages"][0]["secret"] = {"api_key": "synthetic-key"}
    with pytest.raises(SyncSnapshotError, match="^unknown_snapshot_field$"):
        export_material_provenance(ocr)


def obsidian_provenance(relative_path):
    return {"kind": "obsidian_local", "schema_version": 1, "connection_id": "historical-connection",
            "vault_name": "合成知识库", "relative_path": relative_path, "sha256": "a" * 64,
            "captured_at": "2026-10-25T00:00:00Z", "locator": {"kind": "whole_document", "start_line": 1, "end_line": 3}}


def test_vault_relative_locator_retained_without_granting_directory_access():
    provenance = obsidian_provenance("子目录/笔记.md")
    assert export_material_provenance(provenance) == provenance
    provenance["saf_uri"] = "content://synthetic/tree/vault"
    with pytest.raises(SyncSnapshotError, match="^unknown_snapshot_field$"):
        export_material_provenance(provenance)


@pytest.mark.parametrize("path", ["/home/synthetic/vault/note.md", "C:\\Users\\Synthetic\\note.md",
                                  "C:/Users/Synthetic/note.md", "\\\\server\\vault\\note.md",
                                  "../note.md", "notes/../note.md", "file:///home/synthetic/note.md"])
def test_absolute_or_escaping_local_paths_cannot_enter_export(path):
    with pytest.raises(SyncSnapshotError, match="^invalid_snapshot_path$") as error:
        export_material_provenance(obsidian_provenance(path))
    assert path not in str(error.value)


def test_other_provenance_kinds_and_unknown_nested_fields_fail_closed():
    assert export_material_provenance({}) == {}
    assert export_material_provenance({"kind": "user_text"}) == {"kind": "user_text"}
    web = {"kind": "web", "run_id": "historical-run", "item_index": 0,
           "retrieved_at": None, "content_truncated": False}
    assert export_material_provenance(web) == web
    for provenance in ({"kind": "new-source", "body": "synthetic-secret"},
                       {"kind": "web", "run_id": {"cookie": "synthetic-secret"}},
                       {"kind": "user_text", "api_key": "synthetic-secret"}):
        with pytest.raises(SyncSnapshotError):
            export_material_provenance(provenance)


def test_search_interface_locale_is_preserved_without_mutating_history():
    snapshot = synthetic_snapshot()
    snapshot["search_request"] = {"mode": "external", "service_id": "local-bing", "ui_locale": "zh-CN"}
    exported = export_run_snapshot(snapshot)
    assert exported["search_request"]["ui_locale"] == "zh-CN"
    assert snapshot["search_request"]["service_id"] == "local-bing"
