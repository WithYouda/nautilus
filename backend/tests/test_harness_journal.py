"""Durability boundaries use the original core and isolated application databases."""
import asyncio
import json
from pathlib import Path

import httpx
import pytest

from app.harness_journal import HarnessJournal, HarnessJournalError, erase_sources
from app.harness_model import HarnessModelSession, HarnessTool
from app.harness_process import run_harness
from app.learning_storage import open_learning_database
from app.purge_storage import directory
from app.sync_work_unit import WorkspaceGate
from app.providers import ProviderConfig, build_provider

from test_harness_bridge import CONTEXT, NODE, SCRIPT, SCHEMA, response, validate, require_core
from app.providers import ProviderError


@pytest.fixture
def journal_world(tmp_path):
    database = open_learning_database(tmp_path / 'learning.sqlite3')
    gate = WorkspaceGate(directory(database.database_path) / 'sync-v3-writer.lock')
    gate.ready = True
    database._lock = gate.lock
    with database.transaction() as connection:
        connection.execute('INSERT INTO local_identity VALUES (?,?,?,?,?,?)',
                           ('owner', 'device', 'Fixture', 'UTC', '2026-11-07', '2026-11-07'))
    yield database, gate
    database.close()
    gate.close()


def journal(world, run_id='run-1', **kwargs):
    database, gate = world
    return HarnessJournal(database, gate, owner='owner', run_id=run_id,
                          check=lambda: None, bodies_authorized=True, **kwargs)


def header(run_id='run-1'):
    # Python stores opaque headers; actual SDK-format acceptance is covered by
    # the original-core integration, not these low-level SQLite fixtures.
    return {'id': run_id, 'version': 1, 'createdAt': 1}


def start(storage, *, scope='scope-1'):
    storage.begin(scope_kind='conversation', scope_id=scope, configuration={'model': 'fixture'},
                  sources=[{'kind': 'material', 'id': 'source-1'}], host_state={'version': 1})
    return storage.create(header(storage.run_id))['token']


def event(seq, text='fixture'):
    return {'seq': seq, 'time': 1, 'type': 'nautilus/test', 'ignorable': True, 'data': {'text': text}}


def stored_types(database, run_id='run-1'):
    return [row[0] for row in database.fetchall("""SELECT json_extract(payload_json,'$.type')
        FROM learning_harness_event WHERE owner_id='owner' AND run_id=? AND stream='core' ORDER BY seq""", (run_id,))]


@pytest.mark.asyncio
async def test_original_checkpoints_precede_model_and_tool_and_final_result(journal_world):
    require_core()
    database, _ = journal_world
    storage = journal(journal_world)
    requests = []
    def handler(request):
        assert 'request/header' in stored_types(database), 'The original model checkpoint must be durable before dispatch'
        requests.append(json.loads(request.content))
        return response('openai_compatible', call=len(requests) == 1)
    async def tool(args):
        assert 'tool/call' in stored_types(database), 'The original tool checkpoint must precede the tool body'
        return '7'
    provider = build_provider(ProviderConfig('https://fixture.example/v1', 'fixture-model', 'private-fixture-key'),
                              transport=httpx.MockTransport(handler))
    model = HarnessModelSession(provider, CONTEXT, [HarnessTool(SCHEMA, validate, tool)], check=lambda: None,
                                max_model_steps=4, journal=storage, binding={'provider_version': 1})
    model.begin_journal(scope_kind='conversation', scope_id='scope-1')
    result = await run_harness(model, executable=NODE, script=SCRIPT, timeout=10)
    assert result['status'] == 'succeeded', result
    assert len(requests) == 2 and result['tool_executions'] == 1
    assert stored_types(database)[-1] == 'turn/end'
    saved = storage.inspect(configuration=model.configuration())
    assert saved['state'] == 'succeeded' and saved['host_state']['completed']
    assert saved['host_state']['wire']['pending'] is None
    assert not database.fetchone('SELECT writer_token FROM learning_harness_run')[0]
    bodies = '\n'.join(row[0] for row in database.fetchall('SELECT payload_json FROM learning_harness_event'))
    assert 'private-fixture-key' not in bodies + database.fetchone('SELECT host_state_json FROM learning_harness_run')[0]
    assert database.connection.execute('PRAGMA synchronous').fetchone()[0] == 1, 'Unrelated application transactions keep their setting'


@pytest.mark.asyncio
@pytest.mark.parametrize('boundary', ['model', 'tool'])
async def test_checkpoint_failure_prevents_the_corresponding_side_effect(journal_world, boundary):
    require_core()
    database, _ = journal_world
    storage = journal(journal_world)
    original_flush = storage.flush
    def failing_flush(token):
        if boundary == 'model' or 'tool/call' in stored_types(database):
            raise HarnessJournalError('injected_storage_failure')
        original_flush(token)
    storage.flush = failing_flush
    requests, tools = [], []
    def handler(request):
        requests.append(request)
        return response('openai_compatible')
    async def tool(args):
        tools.append(args)
        return '7'
    provider = build_provider(ProviderConfig('https://fixture.example/v1', 'fixture-model', 'private-fixture-key'),
                              transport=httpx.MockTransport(handler))
    model = HarnessModelSession(provider, CONTEXT, [HarnessTool(SCHEMA, validate, tool)], check=lambda: None,
                                max_model_steps=4, journal=storage)
    model.begin_journal(scope_kind='conversation', scope_id='scope-1')
    result = await run_harness(model, executable=NODE, script=SCRIPT, timeout=10)
    assert result['status'] == 'failed'
    assert len(requests) == (0 if boundary == 'model' else 1)
    assert tools == []
    assert any(item['code'] == 'journal_injected_storage_failure' for item in result['host_errors'])


def test_writer_exclusion_append_only_and_no_blind_duplicate_append(journal_world):
    first = journal(journal_world)
    token = start(first)
    second = journal(journal_world)
    with pytest.raises(HarnessJournalError, match='already_owned'):
        second.open('run-1', 'write')
    reader = second.open('run-1', 'read')['token']
    first.append(token, [event(0)])
    assert second.read(reader) == [event(0)]
    with pytest.raises(HarnessJournalError, match='cursor_mismatch'):
        first.append(token, [event(0, 'changed')])
    assert first.read(token) == [event(0)]
    first.close_handle(token)
    replacement = second.open('run-1', 'write')['token']
    second.append(replacement, [event(1)])
    with pytest.raises(HarnessJournalError, match='handle_closed'):
        first.append(token, [event(2)])
    assert second.read(reader) == [event(0), event(1)]
    second.mark_result('canceled')
    with pytest.raises(HarnessJournalError, match='run_not_active'):
        second.append(replacement, [event(2, 'late result')])
    second.mark_result('succeeded')
    assert second.inspect()['state'] == 'canceled'
    second.close()


def test_unapproved_bodies_never_create_a_journal(journal_world):
    database, gate = journal_world
    with pytest.raises(HarnessJournalError, match='body_persistence_not_authorized'):
        HarnessJournal(database, gate, owner='owner', run_id='private', check=lambda: None, bodies_authorized=False)
    assert database.fetchone('SELECT COUNT(*) FROM learning_harness_run')[0] == 0


def test_operation_key_cannot_change_arguments_or_repeat_committed_effect(journal_world):
    storage = journal(journal_world)
    start(storage)
    writes = []
    def apply(connection, args, key):
        writes.append(args)
        return {'content': 'applied', 'is_error': False}
    result = storage.apply_transactional('stable-key', 'write', {'value': 1}, apply)
    assert storage.apply_transactional('stable-key', 'write', {'value': 1}, apply) == result
    with pytest.raises(HarnessJournalError, match='effect_conflict'):
        storage.apply_transactional('stable-key', 'write', {'value': 2}, apply)
    assert writes == [{'value': 1}]
    storage.close()


def test_erasure_fences_old_writer_and_preserves_unrelated_run(journal_world):
    database, _ = journal_world
    one, two = journal(journal_world), journal(journal_world, 'run-2')
    first, second = start(one), start(two, scope='scope-2')
    one.append(first, [event(0, 'private source')])
    two.append(second, [event(0, 'unrelated')])
    with database.transaction(immediate=True) as connection:
        assert erase_sources(connection, 'owner', [('conversation', 'scope-1')]) == ['run-1']
    with pytest.raises(HarnessJournalError, match='content_purged'):
        one.append(first, [event(1)])
    assert two.read(second) == [event(0, 'unrelated')]
    row = database.fetchone("SELECT state,header_json,host_state_json FROM learning_harness_run WHERE id='run-1'")
    assert tuple(row) == ('purged', None, '{}')
    one.close()
    two.close()


def test_resume_rechecks_live_authority_configuration_and_checkpoint(journal_world):
    database, _ = journal_world
    storage = journal(journal_world)
    requests = []
    def handler(request):
        requests.append(request)
        return response('openai_compatible', call=False)
    provider = build_provider(ProviderConfig('https://fixture.example/v1', 'fixture-model', 'fixture-key'),
                              transport=httpx.MockTransport(handler))
    def current_scope():
        if revoked[0]:
            raise ProviderError('Scope revoked', kind='forbidden')
    revoked = [False]
    model = HarnessModelSession(provider, CONTEXT, [], check=current_scope,
                                max_model_steps=4, journal=storage, binding={'scope_version': 1})
    model.begin_journal(scope_kind='conversation', scope_id='scope-1')
    storage.mark_result('failed')
    revoked[0] = True
    with pytest.raises(ProviderError, match='Scope revoked'):
        model.resume_journal(continue_authorized=True)
    revoked[0] = False
    model.binding = {'scope_version': 2}
    with pytest.raises(HarnessJournalError, match='configuration_changed'):
        model.resume_journal(continue_authorized=True)
    model.binding = {'scope_version': 1}
    payload = json.loads(database.fetchone('SELECT host_state_json FROM learning_harness_run')[0])
    payload['state']['input'] = 'Replaced after checkpoint'
    with database.transaction() as connection:
        connection.execute('UPDATE learning_harness_run SET host_state_json=?', (json.dumps(payload),))
    with pytest.raises(HarnessJournalError, match='host_checkpoint_corrupted'):
        model.resume_journal(continue_authorized=True)
    assert requests == []
    model.close()


@pytest.mark.asyncio
async def test_cancel_drains_late_tool_without_reopening_terminal_state(journal_world):
    require_core()
    storage = journal(journal_world)
    started, cancel = asyncio.Event(), asyncio.Event()
    requests = []
    def handler(request):
        requests.append(request)
        return response('openai_compatible')
    async def tool(args):
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            return '7'  # A late read result must not restart the loop.
    provider = build_provider(ProviderConfig('https://fixture.example/v1', 'fixture-model', 'fixture-key'),
                              transport=httpx.MockTransport(handler))
    model = HarnessModelSession(provider, CONTEXT, [HarnessTool(SCHEMA, validate, tool)],
                                check=lambda: None, max_model_steps=4, journal=storage)
    model.begin_journal(scope_kind='conversation', scope_id='scope-1')
    task = asyncio.create_task(run_harness(model, executable=NODE, script=SCRIPT, cancel=cancel, timeout=10))
    await asyncio.wait_for(started.wait(), 5)
    cancel.set()
    result = await task
    assert result['status'] == 'canceled' and len(requests) == 1
    assert storage.inspect()['state'] == 'canceled'
    storage.mark_result('succeeded')
    assert storage.inspect()['state'] == 'canceled'
    with pytest.raises(HarnessJournalError, match='not_resumable'):
        model.resume_journal(continue_authorized=True)


@pytest.mark.asyncio
async def test_host_launch_failure_seals_queued_journal_without_requesting_model(journal_world, tmp_path):
    storage = journal(journal_world)
    provider = build_provider(ProviderConfig('https://fixture.example/v1', 'fixture-model', 'fixture-key'),
        transport=httpx.MockTransport(lambda request: pytest.fail('No model request before host launch')))
    original_diagnostics = getattr(provider, 'diagnostics', None)
    model = HarnessModelSession(provider, CONTEXT, [], check=lambda: None, max_model_steps=1, journal=storage)
    model.begin_journal(scope_kind='conversation', scope_id='scope-1')
    with pytest.raises(FileNotFoundError):
        await run_harness(model, executable=tmp_path / 'missing-node', script=SCRIPT)
    assert storage.inspect()['state'] == 'failed'
    assert provider.diagnostics is original_diagnostics and model.closed
    assert not storage.handles


@pytest.mark.asyncio
async def test_explicit_continue_replaces_unfinished_plain_attempt_without_erasing_usage(journal_world):
    require_core()
    requests = []
    def provider(complete):
        def handler(request):
            requests.append(request)
            return response('openai_compatible', call=False, unknown=not complete)
        return build_provider(ProviderConfig('https://fixture.example/v1', 'fixture-model', 'fixture-key'),
                              transport=httpx.MockTransport(handler))
    first = HarnessModelSession(provider(False), CONTEXT, [], check=lambda: None, max_model_steps=1,
                                journal=journal(journal_world))
    first.begin_journal(scope_kind='conversation', scope_id='scope-1')
    failed = await run_harness(first, executable=NODE, script=SCRIPT, timeout=10)
    assert failed['status'] == 'failed' and len(requests) == 1
    resumed = HarnessModelSession(provider(True), CONTEXT, [], check=lambda: None, max_model_steps=1,
                                  journal=journal(journal_world))
    resumed.resume_journal(continue_authorized=True)
    assert len(requests) == 1, 'Opening the state itself must not retry'
    result = await run_harness(resumed, executable=NODE, script=SCRIPT, timeout=10)
    assert result['status'] == 'succeeded' and len(requests) == result['model_steps'] == 2
    assert len(result['usage']) == 2 and result['tool_executions'] == 0
    assert resumed.journal.inspect()['host_state']['retry_credits'] == 1
