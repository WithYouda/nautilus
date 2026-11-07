"""Kill real Python/Node hosts at durable boundaries, then explicitly continue."""
import asyncio
import json
import os
from pathlib import Path
import signal
import sys
import time

import httpx
import pytest

from app.harness_journal import HarnessJournal, HarnessJournalError
from app.harness_model import HarnessModelSession, HarnessTool
from app.harness_process import run_harness
from app.learning_storage import open_learning_database
from app.providers import ProviderConfig, build_provider
from app.purge_storage import directory
from app.sync_work_unit import WorkspaceGate
from app.sync_storage import SyncStorageError
from test_harness_bridge import CONTEXT, NODE, SCRIPT, SCHEMA, require_core, response, validate


def open_world(path):
    gate = WorkspaceGate(directory(path) / 'sync-v3-writer.lock')
    database = open_learning_database(path)
    database._lock = gate.lock
    gate.ready = True
    return database, gate


def make_model(database, gate, *, boundary, kind, crash=False):
    storage = HarnessJournal(database, gate, owner='owner', run_id='kill-run',
                             check=lambda: None, bodies_authorized=True)
    requests = []
    def handler(request):
        requests.append(json.loads(request.content))
        if crash and boundary == 'model_partial':
            class PartialStream(httpx.AsyncByteStream):
                async def __aiter__(self):
                    yield b'data: {"choices":[{"delta":{"content":"Partial answer"}}]}\n\n'
                    await asyncio.Event().wait()
            return httpx.Response(200, stream=PartialStream())
        return response(kind, call=len(requests) == 1)
    provider = build_provider(ProviderConfig('https://fixture.example/v1', 'fixture-model', 'fixture-secret',
                              provider_kind=kind, max_output_tokens=64000 if kind == 'anthropic' else None),
                              transport=httpx.MockTransport(handler))

    def stop():
        print('KILL_BOUNDARY', flush=True)
        while True:
            time.sleep(1)

    def apply(connection, args, key):
        connection.execute('INSERT INTO fixture_effect VALUES (?)', (key,))
        if crash and boundary == 'inside_transaction':
            stop()
        return '7'

    async def execute(args):
        if boundary == 'external':
            with (Path(database.database_path).parent / 'external-effect.txt').open('a') as file:
                file.write('effect\n')
                file.flush()
                os.fsync(file.fileno())
            if crash:
                stop()
        return '7'

    if crash and boundary in {'before_write', 'after_commit'}:
        original = storage.apply_transactional
        def controlled(*args):
            if boundary == 'before_write':
                stop()
            value = original(*args)
            stop()
            return value
        storage.apply_transactional = controlled
    tool = HarnessTool(SCHEMA, validate, execute,
                       effect='external' if boundary == 'external' else 'transactional',
                       operation_key=lambda args: args['board'], execute_transactional=apply)
    model = HarnessModelSession(provider, CONTEXT, [tool], check=lambda: None,
                                max_model_steps=5, journal=storage, binding={'scope_version': 1})
    if crash and boundary == 'model_complete':
        original_checkpoint = model.save_checkpoint
        def checkpoint(phase, **kwargs):
            original_checkpoint(phase, **kwargs)
            if phase == 'complete':
                stop()
        model.save_checkpoint = checkpoint
    return storage, model, requests


async def crash_worker(path, boundary, kind):
    database, gate = open_world(path)
    with database.transaction() as connection:
        connection.execute('INSERT INTO local_identity VALUES (?,?,?,?,?,?)',
                           ('owner', 'device', 'Fixture', 'UTC', '2026-11-07', '2026-11-07'))
        connection.execute('CREATE TABLE fixture_effect (operation_key TEXT PRIMARY KEY)')
    storage, model, _ = make_model(database, gate, boundary=boundary, kind=kind, crash=True)
    model.begin_journal(scope_kind='conversation', scope_id='scope-1')
    def on_chunk(event):
        if boundary == 'model_partial' and event.get('type') == 'text-delta':
            print('KILL_BOUNDARY', flush=True)
    result = await run_harness(model, executable=NODE, script=SCRIPT, timeout=20, on_chunk=on_chunk)
    raise AssertionError(f'Worker missed kill boundary: {result}')


@pytest.mark.asyncio
@pytest.mark.parametrize(('boundary', 'kind'), [
    ('before_write', 'openai_compatible'), ('inside_transaction', 'openai_compatible'),
    ('after_commit', 'openai_compatible'), ('after_commit', 'openai_responses'),
    ('after_commit', 'anthropic'), ('after_commit', 'google'),
    ('external', 'openai_compatible'), ('model_complete', 'openai_compatible'),
    ('model_partial', 'openai_compatible'),
])
async def test_killed_host_recovers_only_after_explicit_continue(tmp_path, boundary, kind):
    require_core()
    path = tmp_path / 'learning.sqlite3'
    process = await asyncio.create_subprocess_exec(
        sys.executable, str(Path(__file__).resolve()), str(path), boundary, kind,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, start_new_session=True)
    try:
        marker = await asyncio.wait_for(process.stdout.readline(), 15)
        if marker != b'KILL_BOUNDARY\n':
            raise AssertionError((marker, (await process.stderr.read()).decode()))
        if boundary == 'before_write':
            with pytest.raises(SyncStorageError, match='sync_workspace_already_open'):
                WorkspaceGate(directory(path) / 'sync-v3-writer.lock')
    finally:
        if process.returncode is None:
            os.killpg(process.pid, signal.SIGKILL)
        await process.wait()
    assert process.returncode == -signal.SIGKILL
    database, gate = open_world(path)
    try:
        storage, model, requests = make_model(database, gate, boundary=boundary, kind=kind)
        saved = storage.inspect(configuration=model.configuration())
        assert saved['state'] == 'interrupted'
        original_steps = saved['host_state']['steps']
        if boundary == 'model_partial':
            partial = database.fetchone("SELECT payload_json FROM learning_harness_event WHERE stream='model'")
            assert json.loads(partial[0])['text'] == 'Partial answer'
        count = database.fetchone('SELECT COUNT(*) FROM fixture_effect')[0]
        assert count == int(boundary in {'after_commit', 'model_complete'})
        with pytest.raises(HarnessJournalError, match='explicit_continue_required'):
            model.resume_journal()
        assert requests == [] and database.fetchone('SELECT COUNT(*) FROM fixture_effect')[0] == count
        model.resume_journal(continue_authorized=True)
        assert requests == [], 'Restoring state itself must never call a paid model'
        result = await run_harness(model, executable=NODE, script=SCRIPT, timeout=10)
        assert result['status'] == 'succeeded', result
        assert result['text'] == 'There are 7 pieces.'
        assert result['model_steps'] == original_steps + (0 if boundary == 'model_complete' else 2)
        assert result['tool_executions'] == (2 if boundary in {'before_write', 'inside_transaction'} else 1)
        assert database.fetchone('SELECT COUNT(*) FROM fixture_effect')[0] == int(boundary != 'external')
        if boundary == 'external':
            assert (tmp_path / 'external-effect.txt').read_text() == 'effect\n'
            assert storage.effects()[0]['state'] == 'started'
            assert '尚未确认' in json.dumps(requests[-1], ensure_ascii=False)
        elif boundary != 'model_complete':
            native = json.dumps(requests[0])
            if boundary == 'after_commit':
                assert '"7"' in native, 'Known receipt must repair native history before next model call'
            if kind != 'openai_compatible':
                assert 'opaque-signed-value' in native, 'Native signatures/continuation survive process death'
        assert storage.inspect()['state'] == 'succeeded'
        if boundary == 'model_partial':
            assert result['usage'][0] is None, 'Unknown usage is retained for the killed model attempt'
        assert database.fetchone('PRAGMA integrity_check')[0] == 'ok'
    finally:
        database.close()
        gate.close()


if __name__ == '__main__':
    asyncio.run(crash_worker(Path(sys.argv[1]), sys.argv[2], sys.argv[3]))
