import json
from dataclasses import replace
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from app.harness_artifact import ArtifactRead, select_artifact
from app.harness_journal import HarnessJournalError
from app.main import create_app
from conftest import build_settings
from test_ai_conversations import authorize, configure_provider
from test_generative_ui import answer_body, board
from test_harness_bridge import NODE, require_core
from test_search_runtime import answer_chunk, chat_stream
from test_teaching_output_runtime import new_chat, send


def test_scoped_work_is_read_through_the_app_loop(tmp_path):
    require_core()
    results = []
    read_versions = []
    def model(request):
        body = json.loads(request.content)
        if not body.get('stream'):
            return httpx.Response(200, json={'choices': [{'message': {'content': 'Board'}}]})
        tools = body.get('tools') or []
        result = next((msg for msg in body['messages'] if msg.get('role') == 'tool'), None)
        if result:
            checkpoint = app.state.learning.database.fetchone(
                "SELECT host_state_json FROM learning_harness_run WHERE state='running' ORDER BY rowid DESC LIMIT 1")[0]
            assert 'artifact_answer' in checkpoint and 'function initBoard()' not in checkpoint
            results.append(json.loads(result['content']))
            event = answer_chunk('已读取本轮作品。')
        elif tools:
            assert [item['function']['name'] for item in tools] == ['artifact_read']
            event = {'delta': {'tool_calls': [{'index': 0, 'id': str(uuid4()), 'type': 'function',
                'function': {'name': 'artifact_read', 'arguments': '{}'}}]}, 'finish_reason': 'tool_calls'}
        else:
            event = answer_chunk(answer_body() if not read_versions else '新的文字。')
        return httpx.Response(200, text=chat_stream(event))
    app = create_app(replace(build_settings(tmp_path), harness_node=NODE), provider_transport=httpx.MockTransport(model))
    with TestClient(app) as client:
        authorize(client)
        configure_provider(client)
        cid = new_chat(client)
        parent, _, _ = send(client, cid, '画棋盘')
        source = parent['interactive'][0]
        read_versions.append(source['digest'])
        state = {'state': {'moves': [{'cell': 13, 'color': 'black'}]}, 'controls': []}
        attempt = {'version': 2, 'id': str(uuid4()), 'answer_id': parent['id'],
                   'digest': source['digest'], 'text': '解释这步', 'state': state}
        answer, _, _ = send(client, cid, '解释这步', interactive_attempt=attempt, parent_message_id=parent['id'])
        assert answer['content'] == '已读取本轮作品。'
        expected = {'answer_id': parent['id'], 'digest': source['digest'], 'spec': board(), 'submitted_state': state}
        assert results == [expected]
        # An ordinary follow-up on the same board cannot recover a local draft
        # or reuse the state the user submitted on a different branch.
        other, _, _ = send(client, cid, '说明这份作品', parent_message_id=parent['id'])
        assert other['content'] == '已读取本轮作品。'
        assert results[-1] == {**expected, 'submitted_state': None}
        text, _, _ = send(client, cid, '换个话题', parent_message_id=answer['id'])
        assert text['content'] == '新的文字。'
        assert len(results) == 2
        run = app.state.database.fetchone('SELECT * FROM ai_run WHERE response_message_id=?', (answer['id'],))
        snapshot = json.loads(run['config_snapshot_json'])
        assert 'model_turn' not in snapshot
        ref = snapshot['executor']['artifact_source']
        resolver = ArtifactRead(app.state.conversations, run['identity_id'], run['id'], ref, lambda: None)
        assert json.loads(resolver.resolve(ref)) == expected
        with pytest.raises(HarnessJournalError):
            resolver.resolve({**ref, 'answer_id': other['id']})
        with app.state.database.transaction() as conn:
            conn.execute("UPDATE message SET content='' WHERE id=?", (parent['id'],))
        with pytest.raises(HarnessJournalError):
            resolver.resolve(ref)


def test_other_paths_and_mismatched_submissions_cannot_select_an_artifact():
    item = {'id': 'a', 'interactive': [{'digest': 'expected', 'spec': board()}]}
    snap = {'prompt_history_message_ids': ['a'], 'reply': {'parent_answer_id': 'a'}}
    assert select_artifact(snap, {'a': item})['digest'] == 'expected'
    assert select_artifact({**snap, 'prompt_history_message_ids': ['b']}, {'a': item}) is None
    assert select_artifact({**snap, 'interactive_attempt': {
        'version': 2, 'answer_id': 'a', 'digest': 'different'}}, {'a': item}) is None
