"""Recover a synthetic interrupted app run on-device without selecting its UI presentation."""
import asyncio
import json
import time

import local_runtime
from app.conversation_prompt import reload as reload_prompt
from app.harness_artifact import ArtifactRead
from app.harness_journal import HarnessJournal
from app.harness_references import HarnessReferences, PromptReference
from app.harness_stream import harness_stream
from app.providers import build_provider


async def recover(application):
    chats, materials = application.state.conversations, application.state.materials
    run = chats.database.fetchone("""SELECT r.* FROM ai_run r JOIN message m ON m.id=r.request_message_id
        WHERE r.status='failed' AND r.error_kind='interrupted' AND m.content='crash-after-read'
        ORDER BY r.rowid DESC LIMIT 1""")
    assert run, 'expected the isolated interrupted synthetic run'
    owner, run_id = run['identity_id'], run['id']
    restored = reload_prompt(chats, owner, run_id)
    snapshot = restored['snapshot']
    source = snapshot['executor']['artifact_source']
    assert source == restored['artifact'] and 'artifact_contract' not in snapshot['executor']
    _, config, _ = chats.runtime_for_conversation(owner, run['conversation_id'], snapshot.get('model_override'))
    assert config.base_url.rstrip('/') == 'http://127.0.0.1:18425/v1' and config.model == 'mobile-fixture'
    provider = build_provider(config)

    def check():
        chats.owned_conversation(owner, run['conversation_id'])
        current = chats.owned_run(owner, run_id)
        assert current['status'] == 'failed' and current['error_kind'] == 'interrupted'

    initial = restored['messages']
    prompt = PromptReference(run_id, provider, lambda: initial, check=check, sources=restored['sources'])
    artifact = ArtifactRead(chats, owner, run_id, source, check)
    refs = HarnessReferences({'run_prompt': prompt.resolve, 'artifact_answer': artifact.resolve}, check=check)
    journal = HarnessJournal(materials.db, materials.workspace_gate, owner=owner, run_id=run_id,
                             check=check, bodies_authorized=True, references=refs)
    saved = journal.inspect()
    assert saved['state'] == 'interrupted' and saved['host_state']['tool_executions'] == 1
    runtime = application.state.ai_runs.harness
    chunks = [chunk async for chunk in harness_stream(provider, initial, executable=runtime.executable,
        script=runtime.script, check=check, max_model_steps=2, tools=[artifact.tool(refs, restored['sources'])],
        journal=journal, prompt_reference=prompt, continue_authorized=True,
        binding={'application_run_id': run_id, 'provider': snapshot['provider'],
                 'credential': snapshot['credential'], 'artifact_source': source})]
    assert ''.join(chunk.text for chunk in chunks if chunk.kind == 'content') == 'Read the current board on Android.'
    final = journal.inspect()
    assert final['state'] == 'succeeded' and final['host_state']['tool_executions'] == 1
    assert final['host_state']['steps'] == saved['host_state']['steps'] + 1
    return {'restored': True, 'before_epoch': saved['epoch'], 'after_epoch': final['epoch'],
            'additional_model_requests': 1, 'repeated_tool_calls': 0, 'answer_saved_by_probe': False}


for _ in range(300):
    host = local_runtime._state or {}
    if host.get('origin') and host.get('application'):
        break
    time.sleep(.1)
else:
    raise RuntimeError('The isolated App did not start')
report = json.dumps(asyncio.run_coroutine_threadsafe(recover(host['application']), host['loop']).result(60))
