"""A real app-created journal survives host death without archiving note bodies."""
import asyncio
from dataclasses import replace
import json
import os
from pathlib import Path
import signal
import sys
import threading

import httpx
import pytest
from fastapi.testclient import TestClient

from app.conversation_prompt import reload as reload_prompt
from app.harness_journal import HarnessJournal
from app.harness_references import HarnessReferences, PromptReference
from app.harness_stream import harness_stream
from app.knowledge import KnowledgeRun
from app.main import create_app
from app.providers import build_provider
from app.search_runtime import SearchToolset
from conftest import build_settings
from test_ai_conversations import authorize, configure_provider
from test_conversation_branches import new_chat
from test_harness_bridge import NODE, SCRIPT, require_core
from test_knowledge_runtime import knowledge_selection, local_call
from test_search_runtime import answer_chunk, chat_stream


PRIVATE = 'PRIVATE-NOTE-IN-ITS-OWN-IMMUTABLE-RECORD'


def crash_worker(root, window):
    def handler(request):
        body = json.loads(request.content)
        if body.get('stream'):
            return httpx.Response(200, text=chat_stream(local_call()))
        return httpx.Response(200, json={'choices': [{'message': {'content': 'Title'}}]})
    original = HarnessJournal.checkpoint
    def stop_after_durable_model_boundary(self, state, **kwargs):
        original(self, state, **kwargs)
        model_pending = state.get('phase') == 'model_pending' and state.get('steps') == 2
        unreturned_read = (state.get('phase') == 'awaiting_tools' and state.get('steps') == 1
                          and (state.get('runtime') or {}).get('knowledge', {}).get('used') and not state.get('outcomes'))
        if model_pending and window == 'model_pending' or unreturned_read and window == 'read_unreturned':
            print('KILL_BOUNDARY', flush=True)
            threading.Event().wait()
    HarnessJournal.checkpoint = stop_after_durable_model_boundary
    app = create_app(replace(build_settings(root), harness_node=NODE), provider_transport=httpx.MockTransport(handler))
    with TestClient(app) as client:
        authorize(client)
        configure_provider(client)
        conversation = new_chat(client)
        vault = root / 'vault'
        vault.mkdir()
        (vault / 'note.md').write_text('matrix\n' + PRIVATE + '\n', encoding='utf-8')
        connection = client.put('/api/obsidian/connection', json={'root_path': str(vault), 'expected_revision': None}).json()['connection']
        response = client.post(f'/api/ai/conversations/{conversation}/messages', json={
            'content': 'Explain matrix', 'client_message_id': 'crash',
            'source_scope': knowledge_selection(connection), 'search': {'mode': 'off'}})
        assert response.status_code == 202, response.text
        threading.Event().wait()


@pytest.mark.asyncio
@pytest.mark.parametrize('window', ['model_pending', 'read_unreturned'])
async def test_actual_app_checkpoint_reopens_sources_and_spent_budget_after_sigkill(tmp_path, window):
    require_core()
    process = await asyncio.create_subprocess_exec(sys.executable, str(Path(__file__).resolve()), str(tmp_path), window,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, start_new_session=True)
    try:
        marker = await asyncio.wait_for(process.stdout.readline(), 15)
        if marker != b'KILL_BOUNDARY\n':
            raise AssertionError((marker, (await process.stderr.read()).decode()))
    finally:
        if process.returncode is None:
            os.killpg(process.pid, signal.SIGKILL)
        await process.wait()
    assert process.returncode == -signal.SIGKILL
    if window == 'model_pending':
        (tmp_path / 'vault' / 'note.md').write_text('matrix\nNEW-VALUE-MUST-NOT-REPLACE-EVIDENCE\n', encoding='utf-8')
    requests = []
    def handler(request):
        body = json.loads(request.content)
        requests.append(body)
        if window == 'read_unreturned' and len(requests) == 1:
            assert PRIVATE not in json.dumps(body)
            return httpx.Response(200, text=chat_stream(local_call()))
        assert PRIVATE in json.dumps(body)
        assert 'NEW-VALUE-MUST-NOT-REPLACE-EVIDENCE' not in json.dumps(body)
        return httpx.Response(200, text=chat_stream(answer_chunk('Recovered from the same evidence')))
    app = create_app(replace(build_settings(tmp_path), harness_node=NODE), provider_transport=httpx.MockTransport(handler))
    with TestClient(app):
        chats, materials = app.state.conversations, app.state.materials
        run = dict(app.state.database.fetchone("SELECT * FROM ai_run WHERE status='running'"))
        owner, conversation = run['identity_id'], run['conversation_id']
        restored = reload_prompt(chats, owner, run['id'])
        snapshot = restored['snapshot']
        _, config, _ = chats.runtime_for_conversation(owner, conversation, snapshot.get('model_override'))
        provider = build_provider(config, transport=httpx.MockTransport(handler))
        def check():
            chats.owned_conversation(owner, conversation)
        knowledge = KnowledgeRun(materials, {'id': owner}, 'conversation', conversation, restored['frozen_scope'],
            active=lambda: True, register=lambda version, ref: chats.register_knowledge_reference(run['id'], version, ref))
        toolset = SearchToolset(None, None, restored['messages'], lambda trace: None, knowledge=knowledge,
                               strict_only=True, policy_time=snapshot['executor']['policy_time'])
        initial = toolset.messages
        prompt = PromptReference(run['id'], provider, lambda: initial, check=check, sources=restored['sources'])
        references = HarnessReferences({'run_prompt': prompt.resolve,
            'knowledge_result': knowledge.resolve_result_reference}, check=check)
        journal = HarnessJournal(materials.db, materials.workspace_gate, owner=owner, run_id=run['id'],
                                 check=check, bodies_authorized=True, references=references)
        serialized = '\n'.join(row[0] for row in materials.db.fetchall('SELECT payload_json FROM learning_harness_event'))
        serialized += materials.db.fetchone('SELECT host_state_json FROM learning_harness_run WHERE id=?', (run['id'],))[0]
        assert PRIVATE not in serialized and 'Explain matrix' not in serialized
        assert journal.inspect()['state'] == 'interrupted' and requests == []
        trace = {**snapshot['search_trace'], 'requests': snapshot['search_trace'].get('requests', [])}
        chunks = [chunk async for chunk in harness_stream(provider, restored['messages'], executable=NODE, script=SCRIPT,
            check=check, max_model_steps=toolset.budget + 1, toolset=toolset, journal=journal,
            prompt_reference=prompt, restore_trace=lambda: trace, continue_authorized=True,
            binding={'application_run_id': run['id'], 'provider': snapshot['provider'], 'credential': snapshot['credential']})]
        attempts = 1 if window == 'model_pending' else 2
        assert len(requests) == attempts
        assert ''.join(chunk.text for chunk in chunks if chunk.kind == 'content') == 'Recovered from the same evidence'
        assert toolset.checkpoint()['local_attempts'] == attempts and knowledge.used
        assert not any(chunk.kind == 'model_turn' for chunk in chunks)
        saved = journal.inspect()['host_state']
        assert saved['steps'] == 3 and saved['tool_executions'] == attempts
        if window == 'model_pending':
            assert saved['usage'][1] is None
        assert saved['runtime']['toolset']['local_attempts'] == attempts
        assert materials.db.fetchone('SELECT count(*) FROM learning_task_material WHERE owner_id=?', (owner,))[0] == 1
        assert PRIVATE not in materials.db.fetchone('SELECT host_state_json FROM learning_harness_run WHERE id=?', (run['id'],))[0]


if __name__ == '__main__':
    crash_worker(Path(sys.argv[1]), sys.argv[2])
