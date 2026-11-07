"""Recovery reads the same captured evidence, not the vault's newer contents."""
import asyncio
import copy
import json

import pytest

from app.harness_references import HarnessReferences
from app.knowledge import KnowledgeRun
from app.learning_domain import DomainError
from test_ai_conversations import authorize, configure_provider, identity_id, make_client, streaming_handler
from test_conversation_branches import new_chat
from test_knowledge_runtime import knowledge_selection


PRIVATE = 'PRIVATE-KNOWLEDGE-REPLAY-BODY'


@pytest.mark.asyncio
async def test_knowledge_checkpoints_rebuild_exact_results_and_cursor_without_storing_bodies(tmp_path):
    with make_client(tmp_path, streaming_handler) as client:
        authorize(client)
        configure_provider(client)
        owner = identity_id(client)
        identity = {'id': owner}
        conversation = new_chat(client)
        vault = tmp_path / 'private-vault'
        vault.mkdir()
        for number in range(6):
            (vault / f'private-name-{number}.md').write_text(f'matrix\n{PRIVATE}-{number}\n', encoding='utf-8')
        connection = client.put('/api/obsidian/connection', json={
            'root_path': str(vault), 'expected_revision': None}).json()['connection']
        chats = client.app.state.conversations
        prepared = chats.prepare_run(owner, conversation, content='Explain matrix', client_message_id='checkpoint',
                                     source_scope=knowledge_selection(connection), search={'mode': 'off'})
        run_id = prepared['run']['id']
        assert chats.mark_run_running(run_id)
        materials = chats.materials
        register = lambda version, ref: chats.register_knowledge_reference(run_id, version, ref)
        knowledge = KnowledgeRun(materials, identity, 'conversation', conversation, prepared['frozen_scope'],
                                 active=lambda: True, register=register)
        first = await knowledge.invoke('search_knowledge_base', {'query': 'matrix'})
        page = json.loads(first['content'])
        assert page['has_more'] and len(page['items']) == 5
        checkpoint = knowledge.checkpoint()
        saved_scope = json.loads(chats.owned_run(owner, run_id)['config_snapshot_json'])['source_scope']
        frozen = {**prepared['frozen_scope'], 'knowledge_references': saved_scope['knowledge_references']}
        restored = KnowledgeRun(materials, identity, 'conversation', conversation, frozen,
                                active=lambda: True, register=register)
        (vault / 'private-name-0.md').write_text('matrix\nNEW FILE CONTENT\n', encoding='utf-8')
        restored.restore_checkpoint(checkpoint)
        with materials.db.transaction():
            assert restored.resolve_result_reference(first['replay_reference']) == first['content']
        assert PRIVATE not in json.dumps(checkpoint) and 'private-name' not in json.dumps(checkpoint)
        assert 'matrix' not in json.dumps(checkpoint)
        reference = first['replay_reference']
        assert PRIVATE not in json.dumps(reference) and 'private-name' not in json.dumps(reference)
        codec = HarnessReferences({'knowledge_result': restored.resolve_result_reference}, check=restored.check)
        codec.admit(first['content'], reference, sources=[
            {'kind': 'material', 'id': item['material_id']} for item in page['items']])
        encoded = codec.encode({'result': first['content']})
        assert PRIVATE not in json.dumps(encoded)
        assert codec.decode(encoded) == {'result': first['content']}
        read = await restored.invoke('read_knowledge_note', {
            'version_id': page['items'][0]['version_id'], 'start_line': 1, 'end_line': 1})
        assert restored.resolve_result_reference(read['replay_reference']) == read['content']
        next_page = await restored.invoke('search_knowledge_base', {'query': 'matrix', 'after': page['next_after']})
        assert len(json.loads(next_page['content'])['items']) == 1
        assert not json.loads(next_page['content'])['has_more']
        before = restored.checkpoint()
        broken = copy.deepcopy(checkpoint)
        broken['cursors'][0]['version_id'] = 'unseen-version'
        with pytest.raises(DomainError, match='knowledge_checkpoint_invalid'):
            restored.restore_checkpoint(broken)
        assert restored.checkpoint() == before
        purged = client.post(f"/api/materials/conversation/{conversation}/{page['items'][0]['material_id']}/purge")
        assert purged.status_code == 200, purged.text
        with pytest.raises((DomainError, asyncio.CancelledError)):
            restored.resolve_result_reference(reference)
