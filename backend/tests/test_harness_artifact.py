import asyncio
import json
import re
from dataclasses import replace
from uuid import UUID, uuid4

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
from test_harness_journal import journal_world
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
        elif 'artifact_read' in [item['function']['name'] for item in tools]:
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


@pytest.mark.parametrize('version', [12, 13, 15, 17, 18, 19, 20])
def test_chat_verifies_corrects_and_publishes_only_the_selected_work(tmp_path, version):
    from app.artifact_checker import DesktopArtifactChecker
    from app.config import PROJECT_ROOT
    from app.sync_snapshot import export_run_snapshot
    from test_generative_ui import EXAMPLES
    require_core()
    if not DesktopArtifactChecker.available(NODE, PROJECT_ROOT):
        pytest.skip('The actual desktop renderer needs Chromium and frontend dependencies')
    parent = (EXAMPLES / 'generated-input-check.json').read_text().strip()
    good = (EXAMPLES / 'generated-board.json').read_text().strip()
    bad = good.replace('moves=[];window.nautilusState.write', 'moves.pop();window.nautilusState.write')
    assert good != bad
    initial = {'state': {'moves': [{'cell': 9, 'color': 'black'}, {'cell': 28, 'color': 'white'}]}, 'controls': []}
    plan = [
        {'op': 'absent', 'selector': '#board-note'},
        {'op': 'text', 'selector': '#board button:nth-child(10)', 'value': '●'},
        {'op': 'text', 'selector': '#board button:nth-child(29)', 'value': '○'},
        {'op': 'click', 'selector': '#board button:nth-child(54)'},
        {'op': 'reload'}, {'op': 'text', 'selector': '#board button:nth-child(54)', 'value': '●'},
        {'op': 'click', 'selector': '#undo'}, {'op': 'state', 'value': json.dumps(initial['state'])},
        {'op': 'click', 'selector': '#reset'}, {'op': 'state', 'value': '{"moves":[]}'},
    ]
    verdicts = []
    def model(request):
        body = json.loads(request.content)
        if not body.get('stream'):
            return httpx.Response(200, json={'choices': [{'message': {'content': 'Board'}}]})
        results = [json.loads(m['content'].removeprefix('Error: ')) for m in body['messages'] if m.get('role') == 'tool']
        tools = {t['function']['name'] for t in body.get('tools', [])}
        if not results and 'artifact_read' not in tools:
            event = answer_chunk('初始棋盘\n```open-generative-ui\n' + parent + '\n```')
        else:
            index = len(results)
            if version >= 15:
                assert ('artifact_create' in tools) == (index < 2)
                assert ('artifact_verify' in tools) == (2 <= index <= 5)
                assert ('artifact_commit' in tools) == (index == 5)
                assert ('artifact_propose' in tools) == (index < 6)
                assert 'artifact_read' in tools
            if index == 0:
                name, args = 'artifact_read', {}
            elif index in (1, 3):
                if index == 3:
                    assert results[-1]['passed'] is False and results[-1]['failed_step'] == '10.state'
                    verdicts.append(False)
                if version == 19 and index == 3:
                    name, args = 'artifact_edit', {'base_digest': results[1]['candidate_digest'], 'edits': [
                        {'field': 'jsFunctions', 'old_string': "('reset').addEventListener('click',()=>{moves.pop();",
                         'new_string': "('reset').addEventListener('click',()=>{moves=[];"}]}
                else:
                    name, args = 'artifact_propose', {'parent_digest': results[0]['digest'], 'code': bad if index == 1 else good}
            elif index in (2, 4):
                schema = next(t['function'] for t in body['tools'] if t['function']['name'] == 'artifact_verify')
                assert ('独立页面' in schema['description']) == (version >= 19)
                if version >= 18:
                    actions = schema['parameters']['properties']['checks']['items']['anyOf']
                    visible = next(action for action in actions if action['properties']['op']['enum'] == ['visible'])
                    assert ('恰好匹配一个元素' in visible.get('description', '')) == (version >= 20)
                name, args = 'artifact_verify', {'candidate_digest': results[-1]['candidate_digest'], 'checks': plan}
            elif index == 5:
                assert results[-1]['passed'] and results[-1]['steps'][-1] == 'reload_state'
                verdicts.append(True)
                name = 'artifact_commit'
                args = {'choice': results[-1]['choice']} if version == 13 or version >= 18 else {
                    key: results[-1][key] for key in ('candidate_digest','receipt')}
            else:
                name, args = None, {}
            if name:
                event = {'delta': {'tool_calls': [{'index': 0, 'id': f'op-{index}', 'type': 'function',
                    'function': {'name': name, 'arguments': json.dumps(args, ensure_ascii=False)}}]}, 'finish_reason': 'tool_calls'}
            else:
                event = answer_chunk('已移除备注。')
        return httpx.Response(200, text=chat_stream(event))
    app = create_app(replace(build_settings(tmp_path), harness_node=NODE), provider_transport=httpx.MockTransport(model))
    with TestClient(app) as client:
        app.state.ai_runs.harness = replace(app.state.ai_runs.harness, adapter_version=version)
        authorize(client)
        configure_provider(client)
        cid = new_chat(client)
        old, _, _ = send(client, cid, '创建棋盘')
        attempt = {'version': 2, 'answer_id': old['id'], 'digest': old['interactive'][0]['digest'],
                   'text': '移除备注，保留棋盘和状态', 'state': initial, 'id': str(uuid4())}
        answer, events, payload = send(client, cid, attempt['text'], interactive_attempt=attempt, parent_message_id=old['id'])
        assert events[-1][1]['status'] == 'succeeded', events[-1]
        assert verdicts == [False, True]
        assert answer['interactive'][0]['initial_state'] == initial
        assert json.loads(answer['interactive'][0]['code']) == json.loads(good)
        assert events[-1][1]['content'] == answer['content']
        assert ''.join(p['text'] for p in answer['generation_trace']['parts'] if p['type'] == 'text') == answer['content']
        detail = client.get(f'/api/ai/conversations/{cid}').json()['messages']
        assert next(m['content'] for m in detail if m['id'] == old['id']) == old['content']
        run = app.state.database.fetchone('SELECT * FROM ai_run WHERE response_message_id=?', (answer['id'],))
        snapshot = json.loads(run['config_snapshot_json'])
        exported = export_run_snapshot(snapshot)
        assert exported['artifact_revision']['candidate_digest'] == answer['interactive'][0]['digest']
        if version == 19:
            parts = exported['generation_trace']['parts']
            verify_calls = [p['call_args'] for p in parts if p.get('name') == 'artifact_verify']
            assert [args['checks'] for args in verify_calls] == [plan, plan]
            assert verify_calls[-1]['candidate_digest'] == answer['interactive'][0]['digest']
            assert next(p for p in parts if p.get('name') == 'artifact_read')['call_args'] == {}
            assert next(p for p in parts if p.get('name') == 'artifact_commit')['call_args'] == {'choice': 2}
            edit = next(part for part in exported['generation_trace']['parts'] if part.get('name') == 'artifact_edit')
            assert edit['edit_file'].endswith('.html')
            assert edit['edit_args']['edits'][0]['field'] == 'jsFunctions'
            assert any(r['kind'] == 'add' and r['number'] > 0 and 'moves=[];' in r['text'] for r in edit['edit_rows'])
            assert any(r['kind'] == 'del' and 'number' not in r for r in edit['edit_rows'])
        assert 'executor' not in exported
        receipts = app.state.learning.database.fetchall('SELECT state,result_json FROM learning_harness_effect WHERE run_id=?', (run['id'],))
        assert len(receipts) == 5 and all(tuple(row) == ('applied', None) for row in receipts)
        assert client.post(f'/api/ai/conversations/{cid}/messages', json=payload).json()['created'] is False
        copied = client.post(f'/api/ai/conversations/{cid}/branches', json={'message_id': answer['id'], 'request_key': 'copy-revision'})
        assert copied.is_success, copied.text
        branch_id = copied.json()['conversation']['id']
        history = client.get(f'/api/ai/conversations/{branch_id}').json()['messages']
        assert history[-1]['interactive'][0]['initial_state'] == initial
        assert history[-1]['content'] == answer['content']



@pytest.mark.parametrize('repeat_stop', [False, True], ids=['reuse-candidate', 'stop-twice'])
def test_premature_revision_stop(tmp_path, repeat_stop):
    from app.artifact_checker import DesktopArtifactChecker
    from app.config import PROJECT_ROOT
    require_core()
    if not DesktopArtifactChecker.available(NODE, PROJECT_ROOT):
        pytest.skip('Desktop artifact tools unavailable')
    spec = {'version': 2, 'initialHeight': 100, 'css': '', 'jsFunctions': '', 'jsExpressions': [],
            'html': '<svg width="80" height="40"><rect id="lens" width="60" height="25" fill="blue"/></svg>'}
    calls = []
    correction_requests = []
    premature = '提前回答：修改完成。'
    def model(request):
        body = json.loads(request.content)
        if not body.get('stream'):
            return httpx.Response(200, json={'choices': [{'message': {'content': '作品'}}]})
        history = body['messages']
        names = {tool['function']['name'] for tool in body.get('tools', [])}
        results = [json.loads(m['content']) for m in history if m['role'] == 'tool']
        def call(name, args):
            assert name in names
            calls.append(name)
            return {'delta': {'tool_calls': [{'index': 0, 'id': str(uuid4()), 'type': 'function',
                    'function': {'name': name, 'arguments': json.dumps(args)}}]}, 'finish_reason': 'tool_calls'}
        if 'artifact_read' not in names:
            event = answer_chunk('原作品\n```open-generative-ui\n' + json.dumps(spec) + '\n```')
        elif not results:
            event = call('artifact_read', {})
        elif len(results) == 1:
            event = call('artifact_edit', {'base_digest': results[0]['digest'], 'edits': [
                {'field': 'html', 'old_string': 'fill="blue"', 'new_string': 'fill="black"'}]})
        elif len(results) == 2 and history[-1]['role'] == 'tool':
            assert 'artifact_verify' in results[1]['next']
            event = answer_chunk(premature)
        elif len(results) == 2:
            candidate = results[1]['candidate_digest']
            assert history[-1]['role'] == 'user' and candidate in history[-1]['content']
            assert premature not in json.dumps(history, ensure_ascii=False)
            correction_requests.append(candidate)
            event = answer_chunk(premature) if repeat_stop else call('artifact_verify', {
                'candidate_digest': candidate, 'checks': [{'op': 'visible', 'selector': '#lens[fill="black"]'}]})
        elif len(results) == 3:
            assert results[-1]['passed']
            event = call('artifact_commit', {'choice': results[-1]['choice']})
        else:
            event = answer_chunk('镜片已改为黑色。')
        return httpx.Response(200, text=chat_stream(event))

    app = create_app(replace(build_settings(tmp_path), harness_node=NODE), provider_transport=httpx.MockTransport(model))
    with TestClient(app) as client:
        authorize(client)
        configure_provider(client)
        cid = new_chat(client)
        old, _, _ = send(client, cid, '画一副风镜')
        answer, frames, _ = send(client, cid, '把镜片改为黑色', parent_message_id=old['id'])
        assert len(correction_requests) == 1
        assert premature not in json.dumps(frames, ensure_ascii=False)
        messages = client.get(f'/api/ai/conversations/{cid}').json()['messages']
        assert next(m for m in messages if m['id'] == old['id'])['content'] == old['content']
        if repeat_stop:
            assert calls == ['artifact_read', 'artifact_edit']
            assert frames[-1][1]['kind'] == 'artifact_check_missing'
            assert answer['status'] == 'failed' and not answer['interactive']
        else:
            assert calls == ['artifact_read', 'artifact_edit', 'artifact_verify', 'artifact_commit']
            assert frames[-1][1]['status'] == 'succeeded' and answer['status'] == 'complete'
            assert answer['interactive'][0]['digest'] == correction_requests[0]
            assert 'fill="black"' in json.loads(answer['interactive'][0]['code'])['html']


@pytest.mark.parametrize('delivery', ['artifact_propose', 'artifact_create', 'stop-twice'])
def test_completed_output_is_recovered_once_without_resending_its_source(tmp_path, delivery):
    require_core()
    marker = 'v24-output-source-must-not-return-to-the-model'
    spec = board()
    candidate = {**spec, 'html': spec['html'].replace('棋盘探索', '棋盘练习'),
                 'css': spec['css'] + '\n/* ' + marker + ' */'}
    raw = json.dumps(candidate, ensure_ascii=False)
    checks = [{'op': 'visible', 'selector': '#board'}]
    phase = 'original'
    corrections, calls, checked = [], [], []
    parent_digest = None

    class Checker:
        async def check(self, request, parent, digest, *, progress=None):
            if phase == 'original':
                assert json.loads(request['candidate']) == spec
            else:
                checked.append(request)
                assert json.loads(request['candidate']) == candidate
                assert request['checks'] == checks
            return {'contract': request['contract'], 'parent_digest': parent,
                    'candidate_digest': digest, 'passed': True, 'steps': ['render', '1.visible', 'reload_state']}

    def model(request):
        body = json.loads(request.content)
        if not body.get('stream'):
            return httpx.Response(200, json={'choices': [{'message': {'content': '棋盘'}}]})
        history = body['messages']
        names = {tool['function']['name'] for tool in body.get('tools', [])}
        results = [m['content'] for m in history if m['role'] == 'tool']
        assert marker not in request.content.decode()

        def call(name, args):
            assert name in names
            calls.append(name)
            return {'delta': {'tool_calls': [{'index': 0, 'id': str(uuid4()), 'type': 'function',
                    'function': {'name': name, 'arguments': json.dumps(args)}}]}, 'finish_reason': 'tool_calls'}

        if phase == 'original':
            event = answer_chunk(answer_body())
        elif phase == 'foreign':
            if not results:
                event = call('artifact_propose', {'parent_digest': parent_digest,
                             'code': corrections[0], 'checks': checks})
            else:
                assert len(results) == 1 and results[0].startswith('Error: ')
                assert '本轮没有' in results[0]
                event = answer_chunk('这份引用已不属于本轮。')
        elif not results and history[-1]['content'] == '调整这份棋盘':
            assert 'artifact_propose' in names
            event = answer_chunk('棋盘已调整。\n```open-generative-ui\n' + raw + '\n```')
        elif not results:
            notice = history[-1]
            assert notice['role'] == 'user' and parent_digest in notice['content']
            assert any(m['role'] == 'system' for m in history)
            assert any(m['role'] == 'user' and m['content'] == '调整这份棋盘' for m in history[:-1])
            assert '棋盘已调整。' not in json.dumps(history, ensure_ascii=False)
            refs = re.findall(r'output:([0-9a-f-]{36})', notice['content'])
            assert len(set(refs)) == 1
            reference = 'output:' + str(UUID(refs[0]))
            corrections.append(reference)
            assert len(corrections) == 1
            if delivery == 'stop-twice':
                event = answer_chunk('棋盘已调整。\n```open-generative-ui\n' + raw + '\n```')
            else:
                args = {'code': reference, 'checks': checks}
                if delivery == 'artifact_propose':
                    args['parent_digest'] = parent_digest
                event = call(delivery, args)
        elif delivery == 'artifact_propose' and len(results) == 1:
            verdict = json.loads(results[0])
            assert verdict['passed'] and verdict['parent_digest'] == parent_digest
            event = call('artifact_commit', {'choice': verdict['choice']})
        else:
            event = answer_chunk('新的棋盘已准备好。')
        return httpx.Response(200, text=chat_stream(event))

    app = create_app(replace(build_settings(tmp_path), harness_node=NODE), provider_transport=httpx.MockTransport(model))
    with TestClient(app) as client:
        app.state.ai_runs.harness = replace(app.state.ai_runs.harness, adapter_version=24, checker=Checker())
        authorize(client)
        configure_provider(client)
        cid = new_chat(client)
        old, _, _ = send(client, cid, '创建棋盘')
        parent_digest = old['interactive'][0]['digest']
        phase = 'recover'
        answer, frames, _ = send(client, cid, '调整这份棋盘', parent_message_id=old['id'])
        assert len(corrections) == 1
        if delivery == 'stop-twice':
            assert not calls and not checked
            assert answer['status'] == 'failed' and not answer['interactive']
            assert frames[-1][1]['kind'] == 'artifact_unverified'
        else:
            assert calls == [delivery, *(['artifact_commit'] if delivery == 'artifact_propose' else [])]
            assert frames[-1][1]['status'] == 'succeeded' and answer['status'] == 'complete'
            assert len(checked) == 1
            assert checked[0]['parent_digest'] == (parent_digest if delivery == 'artifact_propose' else None)
            assert json.loads(answer['interactive'][0]['code']) == candidate
            assert answer['interactive'][0]['digest'] != parent_digest
            if delivery == 'artifact_propose':
                phase = 'foreign'
                other, _, _ = send(client, cid, '复用上一轮输出引用', parent_message_id=old['id'])
                assert other['status'] == 'complete' and not other['interactive']
                assert len(checked) == 1
        messages = client.get(f'/api/ai/conversations/{cid}').json()['messages']
        assert next(m for m in messages if m['id'] == old['id'])['content'] == old['content']


def test_output_recovery_preserves_v23_prompts_and_normal_tool_payloads(tmp_path):
    require_core()
    requests = {23: [], 24: []}
    phase, version = 'original', 23

    class Checker:
        async def check(self, request, parent, digest, *, progress=None):
            return {'contract': request['contract'], 'parent_digest': parent,
                    'candidate_digest': digest, 'passed': True, 'steps': ['render', 'reload_state']}

    def model(request):
        body = json.loads(request.content)
        if not body.get('stream'):
            return httpx.Response(200, json={'choices': [{'message': {'content': '棋盘'}}]})
        if phase == 'original':
            event = answer_chunk(answer_body())
        else:
            requests[version].append(body)
            if phase == 'tool' and not any(m['role'] == 'tool' for m in body['messages']):
                event = {'delta': {'tool_calls': [{'index': 0, 'id': 'normal-read', 'type': 'function',
                         'function': {'name': 'artifact_read', 'arguments': '{}'}}]}, 'finish_reason': 'tool_calls'}
            else:
                event = answer_chunk('棋盘说明。')
        return httpx.Response(200, text=chat_stream(event))

    app = create_app(replace(build_settings(tmp_path), harness_node=NODE), provider_transport=httpx.MockTransport(model))
    with TestClient(app) as client:
        app.state.ai_runs.harness = replace(app.state.ai_runs.harness, checker=Checker())
        authorize(client)
        configure_provider(client)
        cid = new_chat(client)
        old, _, _ = send(client, cid, '创建棋盘')
        for phase in ('text', 'tool'):
            for version in (23, 24):
                app.state.ai_runs.harness = replace(app.state.ai_runs.harness, adapter_version=version)
                answer, frames, _ = send(client, cid, '说明棋盘', parent_message_id=old['id'])
                assert answer['content'] == '棋盘说明。' and frames[-1][1]['status'] == 'succeeded'
        assert len(requests[23]) == len(requests[24]) == 3
        assert requests[24] == requests[23]


@pytest.mark.parametrize('version', [12, 15])
def test_direct_fence_cannot_publish_a_revision_and_standalone_creation_stays_available(tmp_path, version):
    from test_generative_ui import EXAMPLES
    from app.config import PROJECT_ROOT
    from app.artifact_checker import DesktopArtifactChecker
    require_core()
    if not DesktopArtifactChecker.available(NODE, PROJECT_ROOT):
        pytest.skip('Desktop artifact tools unavailable')
    phase = 'original'
    standalone = (EXAMPLES / 'generated-plot.json').read_text().strip()
    def model(request):
        body = json.loads(request.content)
        if not body.get('stream'):
            return httpx.Response(200, json={'choices': [{'message': {'content': 'Board'}}]})
        if phase == 'standalone' and not any(m.get('role') == 'tool' for m in body['messages']):
            assert 'artifact_create' in body['messages'][0]['content']
            event = {'delta': {'tool_calls': [{'index': 0, 'id': 'new-plot', 'type': 'function',
                'function': {'name': 'artifact_create', 'arguments': json.dumps({'code': standalone})}}]}, 'finish_reason': 'tool_calls'}
        else:
            if version == 15 and phase == 'standalone':
                names = {tool['function']['name'] for tool in body.get('tools', [])}
                assert names & {'artifact_read', 'artifact_inspect'} == {'artifact_read', 'artifact_inspect'}
                assert not names & {'artifact_create', 'artifact_propose', 'artifact_edit', 'artifact_verify', 'artifact_commit'}
            event = answer_chunk('新曲线。' if phase == 'standalone' else answer_body())
        return httpx.Response(200, text=chat_stream(event))
    app = create_app(replace(build_settings(tmp_path), harness_node=NODE), provider_transport=httpx.MockTransport(model))
    with TestClient(app) as client:
        app.state.ai_runs.harness = replace(app.state.ai_runs.harness, adapter_version=version)
        authorize(client)
        configure_provider(client)
        cid = new_chat(client)
        old, _, _ = send(client, cid, '创建棋盘')
        phase = 'unchecked'
        failed, events, _ = send(client, cid, '修改棋盘', parent_message_id=old['id'])
        assert events[-1][1]['kind'] == 'artifact_unverified'
        assert failed['status'] == 'failed' and not failed['interactive']
        assert failed['failure'] == {'kind': 'artifact_unverified', 'message': events[-1][1]['message']}
        assert '没有提交候选版本' in failed['failure']['message']
        phase = 'standalone'
        new, _, _ = send(client, cid, '另画一条曲线', parent_message_id=old['id'])
        assert new['interactive'][0]['code'] == standalone
        assert 'initial_state' not in new['interactive'][0]


@pytest.mark.parametrize('fault', ['different_final_code', 'parent_changed_at_save'])
def test_editor_refuses_mismatched_final_answer_or_late_parent_change(tmp_path, fault, monkeypatch):
    from test_generative_ui import EXAMPLES
    require_core()
    good = (EXAMPLES / 'generated-board.json').read_text().strip()
    changed = (EXAMPLES / 'generated-input-check.json').read_text().strip()
    def model(request):
        body = json.loads(request.content)
        if not body.get('stream'):
            return httpx.Response(200, json={'choices': [{'message': {'content': 'Board'}}]})
        results = [json.loads(m['content']) for m in body['messages'] if m.get('role') == 'tool']
        if not results and 'artifact_read' not in [t['function']['name'] for t in body.get('tools',[])]:
            event = answer_chunk('原作品\n```open-generative-ui\n' + changed + '\n```')
        else:
            n = len(results)
            if n == 0: name, args = 'artifact_read', {}
            elif n == 1: name, args = 'artifact_propose', {'parent_digest': results[0]['digest'], 'code': good}
            elif n == 2: name, args = 'artifact_verify', {'candidate_digest': results[-1]['candidate_digest'],
                                                          'checks': [{'op': 'visible', 'selector': '#board'}]}
            elif n in (3, 4):
                # Deliberately replay a completed selection with a new call ID.
                name, args = 'artifact_commit', {'choice': results[2]['choice']}
            else: name, args = None, None
            event = {'delta': {'tool_calls': [{'index': 0, 'id': f'c{n}', 'type': 'function',
                'function': {'name': name, 'arguments': json.dumps(args, ensure_ascii=False)}}]}, 'finish_reason': 'tool_calls'} if name else answer_chunk(
                    '改好了。' + ('\n```open-generative-ui\n' + changed + '\n```' if fault == 'different_final_code' else ''))
        return httpx.Response(200, text=chat_stream(event))
    class Check:
        async def check(self, request, parent, candidate, *, progress=None):
            return {'contract': 'interaction/1', 'parent_digest': parent, 'candidate_digest': candidate,
                    'passed': True, 'steps': ['render', '1.visible', 'reload_state']}
    app = create_app(replace(build_settings(tmp_path), harness_node=NODE), provider_transport=httpx.MockTransport(model))
    with TestClient(app) as client:
        app.state.ai_runs.harness = replace(app.state.ai_runs.harness, checker=Check(), adapter_version=13)
        authorize(client)
        configure_provider(client)
        cid = new_chat(client)
        parent, _, _ = send(client, cid, '创建棋盘')
        if fault == 'parent_changed_at_save':
            chats = app.state.conversations
            original = chats.finalize_run
            def finalize(*args, **kwargs):
                if kwargs.get('artifact_revision'):
                    with chats.database.transaction() as conn:
                        conn.execute("UPDATE message SET content='' WHERE id=?", (parent['id'],))
                return original(*args, **kwargs)
            monkeypatch.setattr(chats, 'finalize_run', finalize)
        failed, events, _ = send(client, cid, '移除备注', parent_message_id=parent['id'])
        assert failed['status'] == 'failed' and not failed['interactive']
        assert events[-1][1]['kind'] == ('artifact_version_mismatch' if fault == 'different_final_code' else 'artifact_source_unavailable')
        row = app.state.database.fetchone('SELECT id,config_snapshot_json FROM ai_run WHERE response_message_id=?', (failed['id'],))
        assert 'artifact_revision' not in json.loads(row['config_snapshot_json'])
        assert app.state.learning.database.fetchone('SELECT state FROM learning_harness_run WHERE id=?', (row['id'],))[0] == 'failed'
        assert app.state.learning.database.fetchone(
            "SELECT count(*) FROM learning_harness_effect WHERE run_id=? AND tool_name='artifact_commit' AND state='applied'", (row['id'],))[0] == 1


def test_exported_revision_retains_parent_dependency_without_local_execution_authority():
    from app.sync_snapshot import export_run_snapshot, SyncSnapshotError
    from app.sync_snapshot_ext import history_dependencies
    parent = {'kind': 'artifact_answer', 'answer_id': 'board', 'digest': '1' * 64}
    revision = {'parent_answer_id': parent['answer_id'], 'parent_digest': parent['digest'],
                'candidate_digest': '2' * 64, 'state_digest': '3' * 64, 'contract': 'interaction/1'}
    snapshot = {'executor': {'artifact_source': parent, 'artifact_contract': 'interaction/1'},
                'prompt_schema_version': 1, 'prompt_replay_tools': True, 'prompt_history_message_ids': ['board'],
                'artifact_revision': revision}
    exported = export_run_snapshot(snapshot)
    assert exported == {'artifact_revision': revision}
    from app.sync_conversation import export_snapshot, _snapshot_dependencies
    attempt = {'version': 2, 'id': 'attempt', 'answer_id': parent['answer_id'], 'digest': parent['digest'],
               'text': '移除备注', 'state': {'state': {}, 'controls': []}}
    portable = export_snapshot({**snapshot, 'interactive_attempt': attempt})
    assert _snapshot_dependencies(portable) == {('message', 'board', 'content')}
    assert history_dependencies(exported)['message_ids'] == {'board'}
    with pytest.raises(SyncSnapshotError):
        export_run_snapshot({'artifact_revision': {**revision, 'candidate_digest': 'invalid'}})


@pytest.mark.asyncio
@pytest.mark.parametrize('restore_moves', [True, False])
async def test_local_inheritance_requires_the_candidate_to_restore_an_observable_move(restore_moves):
    import hashlib
    from app.artifact_checker import DesktopArtifactChecker
    from app.config import PROJECT_ROOT
    from test_generative_ui import EXAMPLES
    checker = DesktopArtifactChecker.available(NODE, PROJECT_ROOT)
    if not checker:
        pytest.skip('The desktop renderer needs Chromium and frontend dependencies')
    parent = (EXAMPLES / 'generated-input-check.json').read_text().strip()
    candidate = (EXAMPLES / 'generated-board.json').read_text().strip()
    if not restore_moves:
        candidate = candidate.replace('const restored=window.nautilusState.read();', 'const restored=null;')
    old = hashlib.sha256(parent.encode()).hexdigest()
    new = hashlib.sha256(candidate.encode()).hexdigest()
    progress = []
    verdict = await checker.check({'contract': 'interaction/1', 'parent_digest': old, 'parent_spec': json.loads(parent),
                                   'candidate': candidate, 'checks': [{'op': 'absent', 'selector': '#board-note'}],
                                   'initial': None}, old, new, progress=progress.append)
    assert verdict['passed'], verdict
    assert [(step['index'], step['status']) for step in progress] == [(1, 'running'), (1, 'succeeded')]
    assert bool(verdict.get('local_state_shape')) == restore_moves


def test_scoped_edits_and_original_diagnoses_use_distinct_receipts(journal_world):
    from types import SimpleNamespace
    from app.artifact_revision import ArtifactRevision, candidate_code, revision_prompt
    from app.harness_model import HarnessToolError
    from test_harness_journal import journal, start

    from app.harness_journal import canonical
    from test_generative_ui import EXAMPLES
    store = journal(journal_world)
    start(store)
    code = (EXAMPLES / 'generated-board.json').read_text().strip()
    _, parent = candidate_code(code)
    spec = json.loads(code)
    definition = {'spec': spec, 'code': code}
    source = SimpleNamespace(reference={'digest':parent}, bound=lambda ref:(definition,None), check=lambda:None)
    calls = []
    class Checker:
        async def check(self, request, parent_digest, candidate_digest, *, progress=None):
            calls.append(request)
            return {'contract':request['contract'],'parent_digest':parent_digest,
                    'candidate_digest':candidate_digest,'passed':True,'steps':['render']}

    revision = ArtifactRevision(source, store, Checker())
    legacy = ArtifactRevision(source, store, Checker(), local_edits=False)
    assert [t.schema['name'] for t in legacy.tools()] == ['artifact_create','artifact_propose','artifact_verify','artifact_commit']
    assert 'artifact_edit' not in revision_prompt([{'role':'system','content':'fixture'}], local_edits=False)[0]['content']
    plan = {'parent_digest':parent,'checks':[{'op':'visible','selector':'#board'}]}
    first = json.loads(asyncio.run(revision.inspect(plan,'source-call')))
    assert first['passed'] and calls[0]['inspect_original'] and calls[0]['candidate'] == code
    asyncio.run(revision.inspect(plan,'source-call'))
    assert len(calls) == 1
    with pytest.raises(HarnessToolError):
        revision.validate_commit({'candidate_digest':parent,'receipt':first['receipt']})
    with pytest.raises(HarnessToolError):
        asyncio.run(revision.inspect(dict(plan,parent_digest='x'), 'foreign'))
    change = {'field':'html','old_string':'棋盘探索','new_string':'棋盘练习'}
    with pytest.raises(HarnessToolError):
        asyncio.run(revision.edit({'base_digest': parent, 'edits':[change,dict(change,field='css',old_string='}')]}))
    assert not revision.records('artifact_candidate')
    for base, edits in [('unrelated',[change]),(parent,[dict(change,field='__proto__')]),
                        (parent,[dict(change,field='jsExpressions.500')])]:
        with pytest.raises(HarnessToolError):
            asyncio.run(revision.edit({'base_digest':base,'edits':edits}))
    result = json.loads(asyncio.run(revision.edit({'base_digest':parent,'edits':[change]})))
    assert json.loads(asyncio.run(revision.edit({'base_digest':parent,'edits':[change]}))) == result
    assert len(revision.records('artifact_candidate')) == 1
    stored = revision.result('artifact_candidate','candidate:'+result['candidate_digest'])
    assert json.loads(stored['code']) == {**spec, 'html':spec['html'].replace('棋盘探索','棋盘练习',1)}
    update = dict(change, old_string='棋盘练习',new_string='棋盘推演')
    second = json.loads(asyncio.run(revision.edit({'base_digest':result['candidate_digest'],'edits':[update]})))
    assert second['parent_digest'] == parent and len(revision.records('artifact_candidate')) == 2
    assert canonical(definition['spec']) == canonical(json.loads(code))


@pytest.mark.parametrize('wrong_selector', [False, True], ids=['edit-and-check', 'proposal-and-recheck'])
def test_inline_revision_from_chat(tmp_path, monkeypatch, wrong_selector):
    from app.generation_trace import GenerationRecorder
    from app.sync_snapshot import export_run_snapshot
    require_core()
    spec = {'version': 2, 'initialHeight': 100, 'css': '', 'jsFunctions': '', 'jsExpressions': [],
            'html': '<svg width="80" height="40"><rect id="lens" width="60" height="25" fill="blue"/></svg>'}
    checks = [{'op': 'visible', 'selector': '#lens[fill="black"]'}]
    modify = 'artifact_propose' if wrong_selector else 'artifact_edit'
    observed, calls = [], []
    original = GenerationRecorder.observe

    def observe(recorder, chunk):
        original(recorder, chunk)
        if chunk.kind in {'tool_start', 'tool_progress', 'tool_end'} and recorder.trace['parts']:
            part = recorder.trace['parts'][-1]
            if part.get('name') in (modify, 'artifact_verify') and part.get('check_steps'):
                observed.append((part['name'], part['status'], part['check_steps'][0]['status']))
    monkeypatch.setattr(GenerationRecorder, 'observe', observe)

    def model(request):
        body = json.loads(request.content)
        if not body.get('stream'):
            return httpx.Response(200, json={'choices': [{'message': {'content': '作品'}}]})
        schemas = {t['function']['name']: t['function'] for t in body.get('tools', [])}
        results = [json.loads(m['content'].removeprefix('Error: ')) for m in body['messages'] if m['role'] == 'tool']
        def call(name, args):
            assert name in schemas
            calls.append(name)
            return {'delta': {'tool_calls': [{'index': 0, 'id': str(uuid4()), 'type': 'function',
                    'function': {'name': name, 'arguments': json.dumps(args)}}]}, 'finish_reason': 'tool_calls'}
        if 'artifact_read' not in schemas:
            event = answer_chunk('原作品\n```open-generative-ui\n' + json.dumps(spec) + '\n```')
        elif not results:
            event = call('artifact_read', {})
        elif len(results) == 1:
            assert 'checks' in schemas[modify]['parameters']['properties']
            if wrong_selector:
                event = call(modify, {'parent_digest': results[0]['digest'],
                    'code': json.dumps({**spec, 'html': spec['html'].replace('blue', 'black')}),
                    'checks': [{'op': 'visible', 'selector': '#missing'}]})
            else:
                event = call(modify, {'base_digest': results[0]['digest'], 'edits': [
                    {'field': 'html', 'old_string': 'fill="blue"', 'new_string': 'fill="black"'}], 'checks': checks})
        elif results[-1].get('passed') is False:
            assert 'choice' not in results[-1] and 'artifact_commit' not in schemas
            event = call('artifact_verify', {'candidate_digest': results[-1]['candidate_digest'], 'checks': checks})
        elif results[-1].get('passed') is True:
            assert results[-1]['candidate_digest'] == results[1]['candidate_digest']
            event = call('artifact_commit', {'choice': results[-1]['choice']})
        else:
            event = answer_chunk('镜片已改为黑色。')
        return httpx.Response(200, text=chat_stream(event))
    app = create_app(replace(build_settings(tmp_path), harness_node=NODE), provider_transport=httpx.MockTransport(model))
    with TestClient(app) as client:
        authorize(client)
        configure_provider(client)
        cid = new_chat(client)
        old, _, _ = send(client, cid, '画一副风镜')
        answer, frames, _ = send(client, cid, '把镜片改为黑色', parent_message_id=old['id'])
        assert frames[-1][1]['status'] == 'succeeded', frames[-1]
        assert calls == ['artifact_read', modify, *(['artifact_verify'] if wrong_selector else []), 'artifact_commit']
        assert (modify, 'running', 'pending') in observed and (modify, 'running', 'running') in observed
        assert (modify, 'running', 'failed' if wrong_selector else 'succeeded') in observed
        assert 'fill="black"' in answer['interactive'][0]['spec']['html']
        run = app.state.database.fetchone('select config_snapshot_json from ai_run where response_message_id=?', (answer['id'],))
        parts = export_run_snapshot(json.loads(run[0]))['generation_trace']['parts']
        part = next(p for p in parts if p.get('name') == modify)
        args = part['call_args'] if wrong_selector else part['edit_args']
        assert args['checks'][0]['selector'] == ('#missing' if wrong_selector else checks[0]['selector'])
