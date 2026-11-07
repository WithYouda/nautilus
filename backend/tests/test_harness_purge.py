"""Existing erasure entrances also remove exact device-local harness copies."""
from contextlib import closing, contextmanager
import sqlite3

import pytest

from app.completion import CompletionService
from app.config import Settings
from app.db import Database
from app.discussion_branches import create_branch as discussion_branch
from app.harness_journal import HarnessJournal, HarnessJournalError
from app.learning_production import create_learning_backup
from app.managed_purge import ManagedPurge
from app.materials import MaterialService
from app.question_discussion import QuestionDiscussionService
from app.sync_access import register_workspace, unregister_workspace
from app.sync_work_unit import WorkspaceGate
from test_ai_conversations import authorize, identity_id, make_client, streaming_handler
from test_completion import request as completion_request
from test_conversation_branches import branch, new_chat, send
from test_learning_domain_schema import learning_database  # noqa: F401
from test_learning_verifications import IDENTITY, create_context, response_transport, verification_service
from test_material_runtime import body_response
from test_verification_review import attempt


@contextmanager
def journals(database, tmp_path, *, gate=None):
    """Use the actual writer/receipt API, with an isolated workspace gate."""
    owns_gate = gate is None
    if owns_gate:
        gate = WorkspaceGate(tmp_path / 'harness-purge-writer.lock')
    previous_lock = database._lock
    database._lock = gate.lock
    gate.ready = True
    if owns_gate:
        register_workspace(gate, [database.database_path])
    opened = []

    def seed(owner, identifier, kind, scope_id, secret, sources=()):
        with database.transaction() as connection:
            connection.execute('''INSERT OR IGNORE INTO local_identity
                (id,device_id,display_name,timezone,created_at,updated_at)
                VALUES (?,?,'Synthetic','UTC','now','now')''', (owner, owner))
        journal = HarnessJournal(database, gate, owner=owner, run_id=identifier,
                                 check=lambda: None, bodies_authorized=True)
        opened.append(journal)
        journal.begin(scope_kind=kind, scope_id=scope_id, configuration={'model': 'synthetic'},
                      sources=[{'kind': kind, 'id': identifier} for kind, identifier in sources],
                      host_state={'private_context': secret})
        token = journal.create({'id': identifier, 'version': 4, 'createdAt': 0, 'isSeeded': False})['token']
        journal.append(token, [{'type': 'plugin:synthetic-purge', 'seq': 0, 'time': 0,
                                'ignorable': True, 'data': {'private': secret}}])
        journal.append_partial([{'type': 'text-delta', 'text': secret}])
        journal.prepare_effect('operation', 'synthetic_write', {'private': secret})
        journal.record_effect('operation', {'private_result': secret})
        return journal, token

    try:
        yield seed
    finally:
        try:
            for journal in opened:
                journal.close()
        finally:
            database._lock = previous_lock
            if owns_gate:
                unregister_workspace(gate)
                gate.close()


def assert_erased(connection, owner, *identifiers):
    for identifier in identifiers:
        row = connection.execute('''SELECT state,header_json,host_state_json,source_refs_json,
            configuration_hash,core_event_count,model_event_count,writer_host,writer_token,epoch
            FROM learning_harness_run WHERE owner_id=? AND id=?''', (owner, identifier)).fetchone()
        assert tuple(row[:9]) == ('purged', None, '{}', '[]', '', 0, 0, None, None)
        assert row[9] > 1
        for table in ('learning_harness_event', 'learning_harness_effect'):
            assert connection.execute(f'SELECT count(*) FROM {table} WHERE owner_id=? AND run_id=?',
                                      (owner, identifier)).fetchone()[0] == 0


def assert_preserved(connection, owner, identifier):
    assert connection.execute('SELECT state FROM learning_harness_run WHERE owner_id=? AND id=?',
                              (owner, identifier)).fetchone()[0] == 'running'
    assert connection.execute('SELECT count(*) FROM learning_harness_effect WHERE owner_id=? AND run_id=?',
                              (owner, identifier)).fetchone()[0] == 1


def assert_absent_bytes(path, *secrets):
    for suffix in ('', '-wal', '-journal'):
        candidate = path.with_name(path.name + suffix)
        if candidate.exists():
            data = candidate.read_bytes()
            for secret in secrets:
                assert secret.encode() not in data


def test_conversation_delete_erases_exact_scope_and_references_only(tmp_path):
    with make_client(tmp_path, streaming_handler) as client:
        authorize(client)
        target, other = new_chat(client), new_chat(client)
        owner = identity_id(client)
        database = client.app.state.learning.database
        with journals(database, tmp_path, gate=client.app.state.materials.workspace_gate) as seed:
            seed(owner, 'direct', 'conversation', target, 'DELETE-DIRECT-HARNESS')
            seed(owner, 'reference', 'conversation', other, 'DELETE-REFERENCED-HARNESS',
                 [('conversation', target)])
            seed(owner, 'unrelated', 'conversation', other, 'KEEP-UNRELATED-HARNESS')
            seed('foreign-owner', 'foreign', 'conversation', target, 'KEEP-OTHER-OWNER-HARNESS')
            response = client.delete(f'/api/ai/conversations/{target}')
            assert response.status_code == 204, response.text
            assert_erased(database.connection, owner, 'direct', 'reference')
            assert_preserved(database.connection, owner, 'unrelated')
            assert_preserved(database.connection, 'foreign-owner', 'foreign')


def test_managed_completion_early_return_erases_backups_and_invalidates_receipts(learning_database, tmp_path):
    database = learning_database
    context = create_context(database)
    service = CompletionService(verification_service(database, []))
    saved = service.create(IDENTITY, context['delegation_id'], completion_request())
    secret = 'COMPLETION-HARNESS-PRIVATE-COPY'
    with journals(database, tmp_path) as seed:
        old, token = seed(IDENTITY['id'], 'completion', 'completion', saved['id'], secret)
        seed(IDENTITY['id'], 'unrelated', 'completion', 'other-completion', 'KEEP-COMPLETION')
        backup, _, _ = create_learning_backup(database.database_path, tmp_path / 'backups', label='harness')
        result = ManagedPurge(service.learning).run(IDENTITY, 'completion', saved['id'],
                                                   lambda: service.purge(IDENTITY, saved['id']))
        assert result['purge']['status'] == 'complete', result['purge']
        assert_erased(database.connection, IDENTITY['id'], 'completion')
        assert_preserved(database.connection, IDENTITY['id'], 'unrelated')
        with closing(sqlite3.connect(backup)) as connection:
            assert_erased(connection, IDENTITY['id'], 'completion')
            assert_preserved(connection, IDENTITY['id'], 'unrelated')
        for path in (database.database_path, backup):
            assert_absent_bytes(path, secret)
        executed = []
        with pytest.raises(HarnessJournalError, match='content_purged'):
            old.apply_transactional('operation', 'synthetic_write', {'private': secret},
                                    lambda *_: executed.append('must not execute'))
        with pytest.raises(HarnessJournalError, match='content_purged'):
            old.append(token, [{'seq': 0, 'private': secret}])
        assert executed == []
        assert_erased(database.connection, IDENTITY['id'], 'completion')


@pytest.mark.asyncio
async def test_managed_verification_follows_artifacts_and_discussion_branch_closure(learning_database, tmp_path):
    database = learning_database
    verification, original = await attempt(database)
    discussions = QuestionDiscussionService(verification)
    source = discussions.create(IDENTITY, original['id'], original['latest_submission_id'], 'q1', 'source')
    verification.transport = response_transport(['{"history_query":null}', 'Synthetic branch answer'])
    first = (await discussions.send(IDENTITY, source['id'], 'Synthetic question', 'first'))['turns'][0]
    fork = discussion_branch(discussions, IDENTITY, source['id'], first['id'], 'fork')
    nested = discussion_branch(discussions, IDENTITY, fork['id'], fork['turns'][0]['id'], 'nested')
    artifact = database.fetchone('SELECT artifact_id FROM learning_verification_submission WHERE id=?',
                                 (original['latest_submission_id'],))[0]
    with journals(database, tmp_path) as seed:
        seed(IDENTITY['id'], 'artifact', 'artifact', artifact, 'VERIFICATION-ARTIFACT-HARNESS')
        for name, discussion in (('source', source), ('fork', fork), ('nested', nested)):
            seed(IDENTITY['id'], name, 'discussion', discussion['id'], 'DISCUSSION-HARNESS-' + name)
        seed(IDENTITY['id'], 'unrelated', 'discussion', 'unrelated-discussion', 'KEEP-DISCUSSION')
        backup, _, _ = create_learning_backup(database.database_path, tmp_path / 'backups', label='harness')
        result = ManagedPurge(verification.learning).run(IDENTITY, 'verification', original['id'],
                                                       lambda: verification.purge(IDENTITY, original['id']))
        assert result['purge']['status'] == 'complete', result['purge']
        assert_erased(database.connection, IDENTITY['id'], 'artifact', 'source', 'fork', 'nested')
        assert_preserved(database.connection, IDENTITY['id'], 'unrelated')
        with closing(sqlite3.connect(backup)) as connection:
            assert_erased(connection, IDENTITY['id'], 'artifact', 'source', 'fork', 'nested')
            assert_preserved(connection, IDENTITY['id'], 'unrelated')
        for path in (database.database_path, backup):
            assert_absent_bytes(path, 'VERIFICATION-ARTIFACT-HARNESS',
                                'DISCUSSION-HARNESS-source', 'DISCUSSION-HARNESS-fork', 'DISCUSSION-HARNESS-nested')


def test_material_purge_follows_ordinary_branch_closure_in_learning_backups(tmp_path):
    with make_client(tmp_path, lambda _: body_response('Synthetic material answer')) as client:
        authorize(client)
        from test_ai_conversations import configure_provider
        configure_provider(client)
        target = new_chat(client)
        base = f'/api/materials/conversation/{target}'
        material = client.post(base, json={'title': 'Synthetic', 'content': 'Synthetic material'}).json()
        answer = send(client, target, 'Synthetic question',
                      source_scope={'mode': 'only', 'version_ids': [material['id']]})
        fork = branch(client, target, answer).json()
        nested = branch(client, fork['conversation']['id'], fork['messages'][-1]['id'], 'nested').json()
        database = client.app.state.learning.database
        owner = identity_id(client)
        with journals(database, tmp_path, gate=client.app.state.materials.workspace_gate) as seed:
            seed(owner, 'material', 'conversation', 'elsewhere', 'MATERIAL-REFERENCED-HARNESS',
                 [('material', material['material_id'])])
            for name, identifier in (('source', target), ('fork', fork['conversation']['id']),
                                     ('nested', nested['conversation']['id'])):
                seed(owner, name, 'conversation', identifier, 'MATERIAL-CONVERSATION-HARNESS-' + name)
            seed(owner, 'unrelated', 'conversation', 'unrelated', 'KEEP-MATERIAL-HARNESS')
            backup, _, _ = create_learning_backup(database.database_path, tmp_path / 'backups', label='harness')
            result = client.post(base + '/' + material['material_id'] + '/purge')
            assert result.status_code == 200, result.text
            assert result.json()['purge']['status'] == 'complete', result.json()
            assert_erased(database.connection, owner, 'material', 'source', 'fork', 'nested')
            assert_preserved(database.connection, owner, 'unrelated')
            with closing(sqlite3.connect(backup)) as connection:
                assert_erased(connection, owner, 'material', 'source', 'fork', 'nested')
                assert_preserved(connection, owner, 'unrelated')
            for path in (database.database_path, backup):
                assert_absent_bytes(path, 'MATERIAL-REFERENCED-HARNESS',
                                    'MATERIAL-CONVERSATION-HARNESS-source',
                                    'MATERIAL-CONVERSATION-HARNESS-fork', 'MATERIAL-CONVERSATION-HARNESS-nested')


@pytest.mark.asyncio
async def test_material_purge_follows_discussion_branches_and_keeps_other_runs(learning_database, tmp_path):
    database = learning_database
    verification, original = await attempt(database)
    discussions = QuestionDiscussionService(verification)
    ordinary = Database(tmp_path / 'ordinary.sqlite3', Settings.from_env().migrations_dir)
    verification.conversations.database = ordinary
    try:
        materials = MaterialService(verification.learning, verification.conversations)
        verification.conversations.materials = materials
        source = discussions.create(IDENTITY, original['id'], original['latest_submission_id'], 'q1', 'source')
        material = materials.create(IDENTITY, 'discussion', source['id'], title='Synthetic', content='Synthetic material')
        verification.transport = response_transport(['Synthetic source answer'])
        first = (await discussions.send(IDENTITY, source['id'], 'Synthetic question', 'first',
                    source_scope={'mode': 'reference', 'version_ids': [material['id']]}))['turns'][0]
        fork = discussion_branch(discussions, IDENTITY, source['id'], first['id'], 'fork')
        nested = discussion_branch(discussions, IDENTITY, fork['id'], fork['turns'][0]['id'], 'nested')
        with journals(database, tmp_path) as seed:
            for name, discussion in (('source', source), ('fork', fork), ('nested', nested)):
                seed(IDENTITY['id'], name, 'discussion', discussion['id'], 'MATERIAL-DISCUSSION-HARNESS-' + name)
            seed(IDENTITY['id'], 'unrelated', 'discussion', 'unrelated', 'KEEP-MATERIAL-DISCUSSION')
            backup, _, _ = create_learning_backup(database.database_path, tmp_path / 'backups', label='harness')
            result = materials.purge(IDENTITY, material['material_id'])
            assert result['purge']['status'] == 'complete', result
            assert_erased(database.connection, IDENTITY['id'], 'source', 'fork', 'nested')
            assert_preserved(database.connection, IDENTITY['id'], 'unrelated')
            with closing(sqlite3.connect(backup)) as connection:
                assert_erased(connection, IDENTITY['id'], 'source', 'fork', 'nested')
                assert_preserved(connection, IDENTITY['id'], 'unrelated')
            for path in (database.database_path, backup):
                assert_absent_bytes(path, 'MATERIAL-DISCUSSION-HARNESS-source',
                                    'MATERIAL-DISCUSSION-HARNESS-fork', 'MATERIAL-DISCUSSION-HARNESS-nested')
    finally:
        ordinary.close()
