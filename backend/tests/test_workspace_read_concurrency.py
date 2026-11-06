"""Concurrent model/provider reads must not wedge the shared workspace."""
import os
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.parametrize("capture", [False, True], ids=["local", "sync-capture"])
def test_workspace_snapshot_and_provider_read_can_finish(tmp_path, capture):
    # Isolate threads so a lock regression cannot hang the pytest process itself.
    script = r'''
from contextlib import ExitStack
from pathlib import Path
import sys
import threading
from test_ai_conversations import authorize, configure_provider, identity_id, make_client, streaming_handler
from test_sync_capture import captured_app

with ExitStack() as stack:
    if sys.argv[2] == 'True':
        client, _, identity = stack.enter_context(captured_app(Path(sys.argv[1])))
        owner = identity['id']
    else:
        client = stack.enter_context(make_client(Path(sys.argv[1]), streaming_handler))
        authorize(client)
        configure_provider(client)
        owner = identity_id(client)
    chats, materials = client.app.state.conversations, client.app.state.materials
    conversation = chats.create_conversation(owner, title='Concurrency check')['conversation']['id']
    workspace_held, provider_started, provider_entered = (threading.Event() for _ in range(3))
    original_provider_row = chats._provider_row
    results, errors = {}, []

    def provider_row(identity):
        if threading.current_thread().name == 'provider-reader':
            provider_entered.set()
        return original_provider_row(identity)

    chats._provider_row = provider_row

    def snapshot():
        # Mirrors discussion restore: material guard + read transaction + model settings.
        with materials.lock, materials.db.transaction():
            workspace_held.set()
            assert provider_started.wait(2)
            # A shared gate stops the provider before its row lookup; an independent
            # provider lock reaches the hook, then waits on our database transaction.
            provider_entered.wait(.2)
            results['model'] = chats.model_control.get(owner, 'conversation', conversation)

    def provider():
        assert workspace_held.wait(2)
        provider_started.set()
        results['provider'] = chats.provider_public(owner)

    def checked(action):
        try:
            action()
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=checked, args=(snapshot,), daemon=True),
               threading.Thread(target=checked, args=(provider,), name='provider-reader', daemon=True)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(2)
    if any(thread.is_alive() for thread in threads):
        # TestClient shutdown also uses the workspace; avoid hanging there on failure.
        import os
        print('Workspace snapshot and provider read deadlocked', flush=True)
        os._exit(1)
    assert not errors, errors
    assert results['model']['effective']['model_id'] == 'gpt-4o'
    assert results['provider']['id'] == results['model']['effective']['provider_profile_id']
'''
    backend = Path(__file__).resolve().parents[1]
    env = {**os.environ, "PYTHONPATH": os.pathsep.join((str(backend), str(backend / "tests")))}
    result = subprocess.run(
        [sys.executable, "-c", script, str(tmp_path), str(capture)],
        capture_output=True, text=True, env=env, timeout=15,
    )
    assert result.returncode == 0, result.stdout + result.stderr
