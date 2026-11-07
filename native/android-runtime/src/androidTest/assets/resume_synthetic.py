"""Recover a synthetic interrupted app run on-device without selecting its UI presentation."""
import asyncio
import json
import time

import local_runtime
from app.conversation_prompt import reload as reload_prompt
from types import SimpleNamespace
from app.providers import build_provider


async def recover(application):
    chats, materials = application.state.conversations, application.state.materials
    run = chats.database.fetchone("""SELECT r.*,m.content AS fixture_task FROM ai_run r JOIN message m ON m.id=r.request_message_id
        WHERE r.status='failed' AND r.error_kind='interrupted' AND m.content IN ('crash-after-read','crash-after-window')
        ORDER BY r.rowid DESC LIMIT 1""")
    assert run, 'expected the isolated interrupted synthetic run'
    owner, run_id = run['identity_id'], run['id']
    restored = reload_prompt(chats, owner, run_id)
    snapshot = restored['snapshot']
    source = snapshot['executor']['artifact_source']
    assert source == restored['artifact']
    _, config, _ = chats.runtime_for_conversation(owner, run['conversation_id'], snapshot.get('model_override'))
    assert config.base_url.rstrip('/') == 'http://127.0.0.1:18425/v1' and config.model == 'mobile-fixture'
    provider = build_provider(config)

    def check():
        chats.owned_conversation(owner, run['conversation_id'])
        current = chats.owned_run(owner, run_id)
        assert current['status'] == 'failed' and current['error_kind'] == 'interrupted'

    initial = restored['messages']
    saved = materials.db.fetchone('SELECT state,epoch,host_state_json FROM learning_harness_run WHERE owner_id=? AND id=?',
                                  (owner,run_id))
    assert saved['state'] == 'interrupted'
    before = json.loads(saved['host_state_json'])['summary']
    window_run = run['fixture_task'] == 'crash-after-window'
    assert before['tool_executions'] == (2 if window_run else 1)
    if window_run: assert before['result_window']['projected_requests'] >= 1
    runtime = application.state.ai_runs.harness
    state = SimpleNamespace(identity_id=owner,conversation_id=run['conversation_id'],run_id=run_id,artifact_revision=None)
    chunks = [chunk async for chunk in runtime.stream(provider, initial, check=check,
        conversation=(chats,state), continue_authorized=True)]
    journal = state.harness_journal
    assert ''.join(chunk.text for chunk in chunks if chunk.kind == 'content') == 'Read the current board on Android.'
    final = journal.inspect()
    assert final['state'] == 'succeeded' and final['host_state']['tool_executions'] == before['tool_executions'] + int(window_run)
    assert final['host_state']['steps'] == before['steps'] + (2 if window_run else 1)
    return {'restored': True, 'before_epoch': saved['epoch'], 'after_epoch': final['epoch'],
            'additional_model_requests': 2 if window_run else 1, 'repeated_tool_calls': 0, 'answer_saved_by_probe': False}


for _ in range(300):
    host = local_runtime._state or {}
    if host.get('origin') and host.get('application'):
        break
    time.sleep(.1)
else:
    raise RuntimeError('The isolated App did not start')
report = json.dumps(asyncio.run_coroutine_threadsafe(recover(host['application']), host['loop']).result(60))
