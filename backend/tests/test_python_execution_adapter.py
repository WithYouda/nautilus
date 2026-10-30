"""Executor transports share the existing authorization and history lifecycle."""
import asyncio
import base64
import copy
import json
import threading
from io import BytesIO

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.main import create_app
from conftest import build_settings
from test_model_control import RecordingProvider, authorize, configure_provider
from test_python_execution import BASE, enable, finish, origin_for, start


LIBRARIES = ['Python 3.14.2', 'NumPy 2.4.6', 'pandas 3.0.2', 'Matplotlib 3.10.8']


class Executor:
    def __init__(self):
        self.calls = []
        self.result = dict(exit_code=0, stdout='42\n', stderr='', figures=[])
        self.error = None
        self.block = False
        self.started = threading.Event()
        self.canceled = threading.Event()
        self.closed = threading.Event()

    async def info(self):
        return dict(available=True, libraries=LIBRARIES, image='pyodide:314.0.7', memory_limit=False)

    async def run(self, code, stdin):
        self.calls.append((code, stdin))
        self.started.set()
        try:
            if self.block:
                await asyncio.Event().wait()
            if self.error is not None:
                raise self.error
            return copy.deepcopy(self.result)
        except asyncio.CancelledError:
            self.canceled.set()
            raise
        finally:
            self.closed.set()


@pytest.fixture
def execution(tmp_path, monkeypatch):
    async def no_docker(*args, **kwargs):
        pytest.fail('An injected executor must not inspect, run, or clean up Docker')
    monkeypatch.setattr('app.python_execution.docker', no_docker)
    provider, executor = RecordingProvider(), Executor()
    app = create_app(build_settings(tmp_path), provider_transport=httpx.MockTransport(provider),
                     python_executor=executor)
    with TestClient(app) as client:
        authorize(client)
        configure_provider(client)
        yield client, provider, executor


def png():
    output = BytesIO()
    Image.new('RGB', (2, 2), 'white').save(output, 'PNG')
    return base64.b64encode(output.getvalue()).decode()


@pytest.mark.parametrize('kind', ['conversation', 'discussion'])
def test_manual_adapter_result_history_environment_and_duplicate(execution, kind):
    client, provider, executor = execution
    origin = origin_for(client, provider, kind)
    before = len(provider.calls)
    assert client.post(BASE+'/runs', json=dict(origin=origin, code='print(42)', request_key='disabled')).status_code == 409
    assert executor.calls == []
    info = enable(client)
    assert info['memory_limit'] is False and info['libraries'] == LIBRARIES
    executor.result['figures'] = [png()]
    run = start(client, origin, 'print(input())', stdin='synthetic input\n')
    result = finish(client, origin, run['id'])
    assert result['status'] == 'succeeded' and result['result'] == executor.result
    assert result['environment'] == dict(image='pyodide:314.0.7', libraries=LIBRARIES,
                                       timeout_seconds=30, memory_mb=None)
    assert executor.calls == [('print(input())', 'synthetic input\n')]
    assert start(client, origin, 'print(input())', stdin='synthetic input\n')['id'] == run['id']
    assert len(executor.calls) == 1 and len(provider.calls) == before
    assert client.post(BASE+'/runs', json=dict(origin=origin, code='print(7)', request_key='run')).status_code == 409
    assert client.get(BASE+'/runs', params={**origin, 'id': 'other-owner-scope'}).status_code == 404
    db = client.app.state.learning.database
    assert db.fetchone("SELECT COUNT(*) FROM learning_audit WHERE operation='PythonExecution' AND result='succeeded'")[0] == 1


@pytest.mark.parametrize('transport_error', [False, True])
def test_adapter_python_errors_and_transport_failures_have_distinct_terminal_records(execution, transport_error):
    client, provider, executor = execution
    origin = origin_for(client, provider)
    enable(client)
    if transport_error:
        executor.error = OSError('synthetic transport failure')
    else:
        executor.result.update(exit_code=1, stdout='before failure\n', stderr='ValueError: synthetic error\n')
    result = finish(client, origin, start(client, origin, 'raise ValueError()')['id'])
    assert result['status'] == 'failed'
    assert result['reason'] == ('execution_failed' if transport_error else 'python_error')
    assert result['result'] == (None if transport_error else executor.result)
    assert executor.closed.is_set()


@pytest.mark.parametrize('invalid', ['exit-code', 'figure', 'capacity'])
def test_adapter_results_keep_output_shape_png_and_capacity_checks(execution, monkeypatch, invalid):
    client, provider, executor = execution
    origin = origin_for(client, provider)
    enable(client)
    if invalid == 'exit-code':
        executor.result['exit_code'] = True
    elif invalid == 'figure':
        executor.result['figures'] = [base64.b64encode(b'not a PNG').decode()]
    else:
        executor.result['stdout'] = 'x' * 1024
        monkeypatch.setattr('app.content_resources.available_memory', lambda: 4096)
    result = finish(client, origin, start(client, origin, 'pass')['id'])
    assert result['status'] == 'failed' and result['reason'] == 'execution_failed'
    assert result['result'] is None and executor.closed.is_set()


async def wait_job(task):
    await asyncio.wait_for(asyncio.shield(task), 2)


@pytest.mark.parametrize('cause', ['timeout', 'cancel', 'disabled', 'source-revoked', 'shutdown'])
def test_adapter_cancellation_propagates_and_cannot_publish_late_output(execution, cause):
    client, provider, executor = execution
    origin = origin_for(client, provider)
    enable(client, timeout_seconds=1 if cause == 'timeout' else 30)
    executor.block = True
    executor.result['stdout'] = 'PRIVATE_LATE_OUTPUT'
    run = start(client, origin, 'while True: pass')
    assert executor.started.wait(2)
    runtime = client.app.state.python_execution
    task = runtime.jobs[run['id']]['task']
    if cause == 'cancel':
        response = client.post(BASE+'/runs/'+run['id']+'/cancel', json={'origin': origin})
        assert response.status_code == 200
    elif cause == 'disabled':
        enable(client, enabled=False)
    elif cause == 'shutdown':
        client.portal.call(runtime.shutdown)
    elif cause == 'source-revoked':
        db = client.app.state.conversations.database
        with db.transaction() as connection:
            connection.execute('UPDATE ai_run SET config_snapshot_json=? WHERE response_message_id=?',
                (json.dumps({'source_scope': {'purged': True}}), origin['answer_id']))
    client.portal.call(wait_job, task)
    assert executor.canceled.is_set() and executor.closed.is_set()
    assert not runtime.jobs
    if cause == 'source-revoked':
        assert client.get(BASE+'/runs', params=origin).status_code == 409
        raw = db.fetchone('SELECT config_snapshot_json FROM ai_run WHERE response_message_id=?', (origin['answer_id'],))[0]
        assert 'python_runs' not in raw and 'PRIVATE_LATE_OUTPUT' not in raw
    else:
        result = finish(client, origin, run['id'])
        assert result['status'] == ('timed_out' if cause == 'timeout' else 'canceled')
        assert result['reason'] == {'timeout': 'timeout', 'cancel': 'canceled', 'disabled': 'disabled', 'shutdown': 'service_stopped'}[cause]
        assert result['result'] is None


def test_adapter_recovery_marks_unfinished_history_without_docker_cleanup(execution):
    client, provider, executor = execution
    origin = origin_for(client, provider)
    enable(client)
    run = start(client, origin, 'print(42)')
    assert finish(client, origin, run['id'])['status'] == 'succeeded'
    runtime = client.app.state.python_execution
    owner = client.app.state.auth.ensure_local_identity()['id']
    runtime.write(owner, origin, lambda runs: [*runs, {**runs[0], 'id': 'stale-adapter-run',
        'status': 'running', 'result': None, 'finished_at': None, 'request_key': 'stale'}])
    client.portal.call(runtime.recover)
    rows = client.get(BASE+'/runs', params=origin).json()
    assert rows[0]['status'] == 'succeeded' and rows[0]['result'] == executor.result
    assert rows[1]['status'] == 'interrupted' and rows[1]['reason'] == 'restarted'
    assert rows[1]['result'] is None and len(executor.calls) == 1
