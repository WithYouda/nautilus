import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from app.harness_journal import canonical, HarnessJournalError
from app.harness_local_library import library_tools
from app.harness_references import HarnessReferences
from app.harness_model import HarnessToolError, StructuredToolError
from test_conversation_hub import move
from test_evidence_claims import authorize
from test_home import chat


BASE = '/api/study-tools'


def tools_for(client, owner, cid, source=None, *, references=None):
    service = client.app.state.conversations
    db = service.database
    run = uuid4().hex
    now = '2026-12-01T12:00:00Z'
    with db.transaction() as c:
        c.execute('''INSERT INTO ai_run (id,identity_id,conversation_id,status,config_snapshot_json,created_at,updated_at)
                     VALUES (?,?,?,'succeeded',?,?,?)''',
                  (run, owner['id'], cid, json.dumps({'source_scope': source} if source else {}), now, now))
    journal = SimpleNamespace(run_id=run, assert_live=lambda: None,
                              references=references or HarnessReferences({}, check=lambda: None))
    return {tool.schema['name']: tool for tool in library_tools(service, owner['id'], 'conversation', cid, journal)}


def call(tools, name, args, client=None):
    tool = tools[name]
    tool.validate(args)
    if tool.effect == 'transactional':
        with client.app.state.learning.database.transaction() as c:
            return json.loads(tool.execute_transactional(c, args, 'example-receipt'))
    return json.loads(asyncio.run(tool.execute(args)))


def test_personal_memory_conversations_and_selected_materials(client):
    owner = authorize(client)
    chats = client.app.state.conversations
    first = chat(client, owner, '使用中', '2026-12-01')
    archived = chat(client, owner, '已归档', '2026-11-30')
    deleted = chat(client, owner, '在垃圾桶', '2026-11-28')
    hidden = chat(client, owner, '非普通对话', '2026-11-29')
    retained = chat(client, owner, '已永久删除', '2026-11-27')
    assert client.get(BASE).is_success
    learning = client.app.state.learning.database
    other = {**owner, 'id': uuid4().hex, 'device_id': uuid4().hex}
    with chats.database.transaction() as c:
        c.execute("""INSERT INTO local_identity(id,device_id,display_name,timezone,created_at,updated_at)
                     VALUES (:id,:device_id,:display_name,:timezone,:created_at,:created_at)""", other)
    client.app.state.learning.principal(other)
    foreign = chat(client, other, '其它身份', '2026-12-01')
    with chats.database.transaction() as c:
        c.execute("UPDATE conversation SET context_scope='task' WHERE id=?", (hidden,))
    with learning.transaction() as c:
        c.execute("INSERT INTO learning_hub_item(owner_id,source,item_id,purged_at) VALUES (?,'conversation',?,?)",
                  (owner['id'], retained, '2026-12-01'))
    assert move(client, archived, 'archive').is_success
    assert move(client, deleted, 'trash').is_success
    refs = HarnessReferences({}, check=lambda: None)
    tools = tools_for(client, owner, first, references=refs)
    hit_page = call(tools, 'search_conversations', {'query': '合成问题'})
    saved = refs.encode(canonical(hit_page))
    matches = hit_page['items']
    assert [(r['conversation_id'], r['collection']) for r in matches] == [(first, 'active'), (archived, 'archived')]
    assert [r['conversation_id'] for r in call(tools, 'search_conversations',
            {'query': '合成问题', 'collection': 'archived'})['items']] == [archived]
    call(tools, 'save_memory', {'topic': '讲解偏好', 'content': '先给例题'}, client)
    assert call(tools_for(client, other, foreign), 'search_memory', {})['items'] == []
    next_tools = tools_for(client, owner, archived)
    assert call(next_tools, 'search_memory', {'query': '例题'})['items'] == [{'topic': '讲解偏好', 'content': '先给例题'}]
    assert client.post(BASE + '/memories/remove', json={'topic': '讲解偏好'}).is_success
    assert call(tools, 'search_memory', {})['items'] == []
    material = chats.materials.create(owner, 'conversation', first, title='讲义', content='矩阵的秩')
    chats.materials.create(owner, 'conversation', first, title='另一本', content='矩阵计算')
    restricted = tools_for(client, owner, first, {'mode': 'only', 'version_ids': [material['id']]})
    assert list(restricted) == ['search_materials']
    assert call(restricted, 'search_materials', {'query': '矩阵'})['items'] == [
        {'version_id': material['id'], 'title': '讲义', 'marker': '【资料1】', 'excerpt': '矩阵的秩'}]
    assert refs.decode(saved) == canonical(hit_page)
    assert move(client, archived, 'trash').is_success
    with pytest.raises(HarnessJournalError, match='study_conversation_unavailable'):
        refs.decode(saved)


def test_workspace_review_scope_symlinks_and_skills(client, tmp_path_factory):
    owner = authorize(client)
    cid = chat(client, owner, '学习', '2026-12-01')
    root = tmp_path_factory.mktemp('study-documents')
    (root / 'notes').mkdir()
    (root / 'notes' / '积分.md').write_text('牛顿与莱布尼茨')
    (root / '.hidden.txt').write_text('隐藏文本')
    (root / 'outside').symlink_to(client.app.state.settings.data_dir)
    (root / 'alias.md').symlink_to(root / 'notes' / '积分.md')
    assert client.put(BASE + '/workspace', json={'root': str(root)}).is_success
    assert 'propose_workspace_file' not in tools_for(client, owner, cid)
    assert client.put(BASE + '/workspace', json={'root': str(root), 'allow_proposals': True}).is_success
    skill = client.post(BASE + '/skills', json={'name': '分步自测', 'content': '先自行举例', 'enabled': True}).json()['id']
    tools = tools_for(client, owner, cid)
    assert call(tools, 'list_workspace', {})['items'] == [{'name': 'notes', 'kind': 'directory'}]
    assert call(tools, 'read_workspace_file', {'path': 'notes/积分.md'})['content'] == '牛顿与莱布尼茨'
    for path in ['alias.md', '../missing.txt', '/etc/test.txt', 'outside/missing.txt', '.hidden.txt']:
        with pytest.raises(HarnessToolError):
            call(tools, 'read_workspace_file', {'path': path})
    proposal = call(tools, 'propose_workspace_file', {'path': 'notes/作业.md', 'content': '练习一'}, client)
    assert not (root / 'notes' / '作业.md').exists()
    assert client.get(BASE).json()['proposals'][0]['content'] == '练习一'
    assert client.post(BASE + '/proposals/' + proposal['id'] + '/approve').json()['status'] == 'created'
    assert (root / 'notes' / '作业.md').read_text() == '练习一'
    second = call(tools, 'propose_workspace_file', {'path': 'notes/保留.md', 'content': '拟写的内容'}, client)
    (root / 'notes' / '保留.md').write_text('已有的内容')
    assert client.post(BASE + '/proposals/' + second['id'] + '/approve').status_code == 409
    assert (root / 'notes' / '保留.md').read_text() == '已有的内容'
    assert call(tools, 'read_skill', {'id': skill})['content'] == '先自行举例'
    assert client.patch(BASE + '/skills/' + skill, json={'enabled': False}).is_success
    with pytest.raises(HarnessToolError):
        call(tools, 'read_skill', {'id': skill})
    assert client.delete(BASE + '/workspace').is_success
    assert client.get(BASE).json()['proposals'] == []
    with pytest.raises(HarnessToolError):
        call(tools, 'read_workspace_file', {'path': 'notes/积分.md'})


def test_mcp_negotiation_allowed_alias_receipts_and_revocation(client, caplog):
    caplog.set_level(20, logger='httpx')
    owner = authorize(client)
    cid = chat(client, owner, '外部参考', '2026-12-01')
    trace = []
    def handler(request):
        assert str(request.url) == 'https://notes.example/mcp'
        assert request.headers['Authorization'] == 'Bearer test-service-private-key'
        if request.method == 'DELETE':
            return httpx.Response(204)
        body = json.loads(request.content)
        method = body['method']
        trace.append(method)
        if method == 'initialize':
            return httpx.Response(200, headers={'Mcp-Session-Id': 'abc'}, json={'jsonrpc': '2.0', 'id': body['id'],
                'result': {'serverInfo': {'name': 'Notes', 'version': '1'}, 'capabilities': {'tools': {}},
                           'protocolVersion': '2025-06-18'}})
        assert request.headers['Mcp-Session-Id'] == 'abc' and request.headers['MCP-Protocol-Version'] == '2025-06-18'
        if method == 'notifications/initialized':
            return httpx.Response(202)
        if method == 'tools/list':
            result = {'tools': [{'name': 'myNotebook.lookup', 'inputSchema': {
                'type': 'object', 'properties': {'query': {'type': 'string'}}, 'required': ['query']}},
                {'name': 'metric.translateUnits', 'inputSchema': {'type': 'object', 'properties': {
                    'fromUnit': {'type': 'string', 'enum': ['m', 'km']},
                    'toUnit': {'type': 'string'}, 'amount': {'type': 'number', 'minimum': 0}},
                    'required': ['fromUnit', 'toUnit', 'amount']}},
                {'name': 'unrelated', 'inputSchema': {'type': 'object', 'properties': {'command': {'type': 'string'}}}}]}
        else:
            assert method == 'tools/call'
            if body['params']['name'] == 'metric.translateUnits':
                assert body['params']['arguments'] == {'fromUnit': 'km', 'toUnit': 'm', 'amount': 1.2}
                result = {'content': [{'type': 'text', 'text': '1200 m'}]}
            else:
                assert body['params']['name'] == 'myNotebook.lookup'
                query = body['params']['arguments']['query']
                result = {'isError': query == '缺失', 'content': [{'type': 'text', 'text': '未找到' if query == '缺失' else '检索结果'}]}
        data = json.dumps({'jsonrpc': '2.0', 'id': body['id'], 'result': result})
        return httpx.Response(200, headers={'Content-Type': 'text/event-stream'}, text='event: message\ndata: ' + data + '\n\n')

    client.app.state.conversations.search_service.transport = httpx.MockTransport(handler)
    body = {'url': 'https://notes.example/mcp', 'token': 'test-service-private-key'}
    discovered = client.post(BASE + '/mcp/discover', json=body).json()
    assert 'search_notes' in discovered['tools']['myNotebook.lookup']
    assert discovered['tools']['metric.translateUnits'] == ['unit_conversion'] and 'unrelated' not in discovered['tools']
    assert client.post(BASE + '/mcp', json={**body, 'name': '课程库', 'bindings': {'search_notes': 'unrelated'}}).status_code == 422
    response = client.post(BASE + '/mcp', json={**body, 'name': '课程库', 'bindings': {'search_notes': 'myNotebook.lookup'},
        'selections': [{'role': 'unit_conversion', 'remote': 'metric.translateUnits'}]})
    service = response.json()['id']
    name = f'mcp_{service[:12]}_search_notes'
    tools = tools_for(client, owner, cid)
    convert = f'mcp_{service[:12]}_unit_conversion'
    assert call(tools, convert, {'fromUnit': 'km', 'toUnit': 'm', 'amount': 1.2})['text'] == '1200 m'
    with pytest.raises(HarnessToolError):
        call(tools, convert, {'fromUnit': 'hours', 'toUnit': 'm', 'amount': 1.2})
    assert call(tools, name, {'query': '积分'})['text'] == '检索结果'
    with pytest.raises(StructuredToolError, match='未找到'):
        call(tools, name, {'query': '缺失'})
    assert trace[-4:] == ['initialize', 'notifications/initialized', 'tools/list', 'tools/call']
    assert 'test-service-private-key' not in client.get(BASE).text
    assert 'notes.example' not in caplog.text and 'test-service-private-key' not in caplog.text
    assert client.delete(BASE + '/mcp/' + service).is_success
    with pytest.raises(HarnessToolError):
        call(tools, name, {'query': '积分'})
    assert name not in tools_for(client, owner, cid)

def test_android_selected_tree_is_read_only_and_revocable(client, tmp_path_factory, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / 'native/python-probe/app/src/main/python'))
    from android_vault import AndroidObsidianService

    root = tmp_path_factory.mktemp('saf-documents')
    (root / 'notes').mkdir()
    (root / 'notes' / 'test.txt').write_text('系统文件选择器')
    tree = 'content://com.android.externalstorage.documents/tree/primary%3ADocuments'
    class Platform:
        allowed = True
        def expectedPath(self, uri):
            assert uri == tree
            return str(root)
        def permitted(self, uri):
            return self.allowed and uri == tree
        def open(self, uri, relative):
            assert self.permitted(uri)
            return os.open(root / relative, os.O_RDONLY | os.O_NOFOLLOW)
    owner = authorize(client)
    cid = chat(client, owner, '学习目录', '2026-12-01')
    chats = client.app.state.conversations
    platform = Platform()
    chats.materials.obsidian = AndroidObsidianService(chats.credentials, chats.materials, platform)
    assert not client.put(BASE + '/workspace', json={'root': str(root)}).is_success
    assert client.put(BASE + '/workspace', json={'root': tree, 'allow_proposals': True}).is_success
    tools = tools_for(client, owner, cid)
    assert not client.get(BASE).json()['workspace']['allow_proposals'] and 'propose_workspace_file' not in tools
    assert call(tools, 'list_workspace', {'path': 'notes'})['items'] == [{'name': 'test.txt', 'kind': 'file'}]
    assert call(tools, 'read_workspace_file', {'path': 'notes/test.txt'})['content'] == '系统文件选择器'
    platform.allowed = False
    with pytest.raises(HarnessToolError):
        call(tools, 'read_workspace_file', {'path': 'notes/test.txt'})


def test_memory_effect_reaches_real_conversation_and_next_model_step(tmp_path):
    from test_ai_conversations import create_task, read_sse, start_conversation
    from test_harness_bridge import require_core
    from test_harness_discussion_search import app_client
    from test_search_runtime import answer_chunk, chat_stream, send
    require_core()
    def provider(request):
        body = json.loads(request.content)
        if not body.get('stream'):
            return httpx.Response(200, json={'choices': [{'message': {'content': '学习计划'}}]})
        replies = [m for m in body['messages'] if m.get('role') == 'tool']
        if replies:
            assert json.loads(replies[-1]['content']) == {'topic': '示例主题', 'saved': True}
            return httpx.Response(200, text=chat_stream(answer_chunk('记住了')))
        assert 'save_memory' in {t['function']['name'] for t in body['tools']}
        call = {'index': 0, 'id': 'memory-1', 'type': 'function', 'function': {'name': 'save_memory',
                'arguments': json.dumps({'topic': '示例主题', 'content': '先看图再推导'})}}
        return httpx.Response(200, text=chat_stream({'delta': {'tool_calls': [call]}, 'finish_reason': 'tool_calls'}))
    with app_client(tmp_path, provider) as client:
        cid = start_conversation(client, create_task(client))
        run = send(client, cid, '记下学习偏好')
        done = read_sse(client, run.json()['run']['id'])[-1][1]
        assert done['status'] == 'succeeded', done
        assert client.get(BASE).json()['memories'][0]['content'] == '先看图再推导'
