"""Exact, live-authorized sources stay in their existing owner-scoped records."""
import json

import pytest

from app.harness_journal import HarnessJournal, HarnessJournalError, erase_sources
from app.harness_references import HarnessReferences
from test_harness_journal import journal_world, header  # noqa: F401
from test_ai_conversations import authorize, identity_id, make_client, streaming_handler
from test_conversation_branches import new_chat
from test_harness_purge import journals, assert_preserved
from test_knowledge_runtime import knowledge_selection


PRIVATE = 'PRIVATE-SOURCE-BODY-IS-NOT-A-JOURNAL-ARCHIVE'


def source_world(world):
    database, gate = world
    with database.transaction() as connection:
        connection.execute('CREATE TABLE fixture_source(owner TEXT,id TEXT,body TEXT,PRIMARY KEY(owner,id))')
        connection.execute('INSERT INTO fixture_source VALUES (?,?,?)', ('owner', 'source-1', PRIVATE))
        connection.execute('INSERT INTO fixture_source VALUES (?,?,?)', ('other', 'other-source', 'Other body'))
    permitted = [True]
    accesses = []
    def check():
        if not permitted[0]:
            raise HarnessJournalError('source_revoked')
    def resolve(ref):
        check()
        if set(ref) != {'kind', 'id'}:
            raise HarnessJournalError('invalid_source_reference')
        accesses.append(ref['id'])
        row = database.fetchone('SELECT body FROM fixture_source WHERE owner=? AND id=?', ('owner', ref['id']))
        if not row:
            raise HarnessJournalError('source_not_found')
        return row[0]
    def codec():
        return HarnessReferences({'source': resolve}, check=check)
    return database, gate, codec, permitted, accesses


def test_reference_roundtrip_does_not_interpret_reference_shaped_user_data(journal_world):
    _, _, factory, _, accesses = source_world(journal_world)
    codec = factory()
    reference = {'kind': 'source', 'id': 'source-1'}
    codec.admit(PRIVATE, reference, sources=[{'kind': 'material', 'id': 'source-1'}])
    value = {'legitimate': PRIVATE,
             'user_array': ['reference', {'kind': 'source', 'id': 'other-source'}, 'forged'],
             'user_object': {'format': 'nautilus-harness-references/1', 'value': ['value', 'literal']}}
    encoded = codec.encode(value)
    assert PRIVATE not in json.dumps(encoded)
    accesses.clear()
    assert factory().decode(encoded) == value
    assert accesses == ['source-1']
    with pytest.raises(HarnessJournalError, match='source_not_found'):
        codec.admit('Other body', {'kind': 'source', 'id': 'other-source'},
                    sources=[{'kind': 'material', 'id': 'other-source'}])


def test_all_durable_payloads_remain_references_after_reopen_and_dynamic_sources_fence_writer(journal_world):
    database, gate, factory, _, _ = source_world(journal_world)
    codec = factory()
    storage = HarnessJournal(database, gate, owner='owner', run_id='run-1', check=lambda: None,
                             bodies_authorized=True, references=codec)
    storage.begin(scope_kind='conversation', scope_id='chat', configuration={}, sources=[], host_state={'empty': True})
    token = storage.create(header())['token']
    # This source arrives only after the run began, as knowledge excerpts do.
    codec.admit(PRIVATE, {'kind': 'source', 'id': 'source-1'},
                sources=[{'kind': 'material', 'id': 'source-1'}])
    storage.checkpoint({'wire': {'messages': [{'role': 'user', 'content': PRIVATE}]}})
    item = {'seq': 0, 'type': 'fixture/source', 'data': {'content': PRIVATE}}
    storage.append(token, [item])
    storage.append_partial([{'text': PRIVATE}])
    storage.prepare_effect('operation', 'read', {})
    storage.record_effect('operation', {'content': PRIVATE})
    storage.close()
    reopened = HarnessJournal(database, gate, owner='owner', run_id='run-1', check=lambda: None,
                              bodies_authorized=True, references=factory())
    saved = reopened.inspect()['host_state']
    assert saved['wire']['messages'][0]['content'] == PRIVATE
    writer = reopened.open('run-1', 'write')['token']
    assert reopened.read(writer) == [item]
    assert json.loads(reopened.effects()[0]['result_json'])['content'] == PRIVATE
    # Re-encoding decoded data must not turn it back into a body archive.
    reopened.checkpoint(saved)
    stored = database.fetchone('SELECT host_state_json,source_refs_json FROM learning_harness_run')
    assert {'kind': 'material', 'id': 'source-1'} in json.loads(stored['source_refs_json'])
    values = [stored['host_state_json'],
              *(row[0] for row in database.fetchall('SELECT payload_json FROM learning_harness_event')),
              *(row[0] for row in database.fetchall('SELECT result_json FROM learning_harness_effect'))]
    assert PRIVATE not in '\n'.join(values)
    with database.transaction(immediate=True) as connection:
        assert erase_sources(connection, 'owner', [('material', 'source-1')]) == ['run-1']
    with pytest.raises(HarnessJournalError, match='content_purged'):
        reopened.append(writer, [{'seq': 1, 'data': PRIVATE}])
    reopened.close()


def test_changed_or_revoked_reference_blocks_checkpoint_restore(journal_world):
    database, gate, factory, permitted, _ = source_world(journal_world)
    codec = factory()
    codec.admit(PRIVATE, {'kind': 'source', 'id': 'source-1'},
                sources=[{'kind': 'material', 'id': 'source-1'}])
    storage = HarnessJournal(database, gate, owner='owner', run_id='run-1', check=lambda: None,
                             bodies_authorized=True, references=codec)
    storage.begin(scope_kind='conversation', scope_id='chat', configuration={}, sources=[], host_state={'input': PRIVATE})
    permitted[0] = False
    with pytest.raises(HarnessJournalError, match='source_revoked'):
        storage.inspect()
    permitted[0] = True
    with database.transaction() as connection:
        connection.execute("UPDATE fixture_source SET body='changed' WHERE owner='owner'")
    with pytest.raises(HarnessJournalError, match='reference_changed'):
        storage.inspect()
    without_resolver = HarnessJournal(database, gate, owner='owner', run_id='run-1', check=lambda: None,
                                      bodies_authorized=True)
    with pytest.raises(HarnessJournalError, match='reference_resolver_required'):
        without_resolver.inspect()


def test_revoked_knowledge_execution_cannot_return_when_the_same_scope_is_selected_again(tmp_path):
    with make_client(tmp_path, streaming_handler) as client:
        authorize(client)
        owner = identity_id(client)
        conversation = new_chat(client)
        vault = tmp_path / 'vault'
        vault.mkdir()
        (vault / 'note.md').write_text('synthetic note', encoding='utf-8')
        connection = client.put('/api/obsidian/connection', json={'root_path': str(vault), 'expected_revision': None}).json()['connection']
        endpoint = f'/api/conversation-state/conversation/{conversation}'
        scope = knowledge_selection(connection)
        payload = {'expected_revision': 0, 'leaf_id': None, 'paths': {}, 'source_scope': scope, 'search_override': None}
        selected = client.put(endpoint, json=payload)
        assert selected.status_code == 200, selected.text
        materials = client.app.state.materials
        with journals(materials.db, tmp_path, gate=materials.workspace_gate) as seed:
            old, token = seed(owner, 'knowledge-run', 'conversation', conversation, 'PRIVATE-REVOKED',
                              sources=[('knowledge_scope', 'conversation:' + conversation)])
            seed(owner, 'plain-run', 'conversation', conversation, 'UNRELATED-PLAIN')
            removed = client.put(endpoint, json={**payload, 'expected_revision': selected.json()['revision'],
                'source_scope': {'mode': 'unspecified', 'version_ids': []}})
            assert removed.status_code == 200, removed.text
            returned = client.put(endpoint, json={**payload, 'expected_revision': removed.json()['revision']})
            assert returned.status_code == 200, returned.text
            reopened = HarnessJournal(materials.db, materials.workspace_gate, owner=owner, run_id='knowledge-run',
                                      check=lambda: None, bodies_authorized=True)
            with pytest.raises(HarnessJournalError, match='content_purged'):
                reopened.open('knowledge-run', 'write')
            with pytest.raises(HarnessJournalError, match='content_purged'):
                old.append(token, [{'seq': 1, 'data': 'late'}])
            assert_preserved(materials.db.connection, owner, 'plain-run')
