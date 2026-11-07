"""Explicitly recover and independently exercise a previously interrupted synthetic artifact."""
import asyncio
import json
from pathlib import Path
import time
from types import SimpleNamespace

import local_runtime
from app.conversation_prompt import reload as reload_prompt
from app.interactive_learning import definitions
from app.providers import build_provider


async def recover(app):
    chats = app.state.conversations
    path = Path(chats.database.database_path).parent/'runtime'
    boundary = json.loads((path/'n11-cut.json').read_text())
    run = chats.database.fetchone('SELECT r.*,m.client_message_id FROM ai_run r JOIN message m ON m.id=r.request_message_id WHERE r.id=?',(boundary['run'],))
    assert run['status']=='failed' and run['error_kind']=='interrupted' and run['client_message_id'].startswith('n11-cut-')
    owner,cid,run_id=run['identity_id'],run['conversation_id'],run['id']
    restored=reload_prompt(chats,owner,run_id)
    snapshot=restored['snapshot']
    _,config,current=chats.runtime_for_conversation(owner,cid,snapshot.get('model_override'))
    assert all(snapshot[k]==current[k] for k in ('credential','provider','model'))
    assert config.base_url.rstrip('/')=='http://127.0.0.1:18426/v1'
    runtime=app.state.ai_runs.harness
    state=SimpleNamespace(identity_id=owner,conversation_id=cid,run_id=run_id,artifact_revision=None)
    def check(): chats.owned_conversation(owner,cid)
    async def read_result():
        return await runtime.checked_continuation(build_provider(config),restored['messages'],conversation=(chats,state),
                                                  check=check,continue_authorized=True)
    content,meta=await read_result()
    item=definitions(content)[0]
    assert item['digest']==meta['candidate_digest']
    checkpoint=state.harness_journal.inspect()['host_state']
    second,meta2=await read_result()
    assert content==second and meta2==meta
    repeated=state.harness_journal.inspect()['host_state']
    assert checkpoint['steps']==repeated['steps'] and checkpoint['tool_executions']==repeated['tool_executions']
    parent=state.artifact_revision.source.bound(state.artifact_revision.source.reference)[0]
    def cell(i):return f'#board button:nth-child({i})'
    plan=[{'op':'click','selector':cell(11)},{'op':'click','selector':cell(29)},
          {'op':'click','selector':cell(54)},{'op':'click','selector':cell(4)},
          {'op':'fill','selector':'#board-note','value':'独立检查'},
          {'op':'click','selector':'#undo'},{'op':'text','selector':cell(11),'value':'●'},
          {'op':'text','selector':cell(29),'value':'○'},{'op':'text','selector':cell(54),'value':''},
          {'op':'text','selector':cell(4),'value':''},{'op':'reload'},{'op':'value','selector':'#board-note','value':'独立检查'},
          {'op':'click','selector':'#undo'},{'op':'text','selector':cell(11),'value':''},
          {'op':'click','selector':cell(4)},{'op':'text','selector':cell(4),'value':'●'}]
    grade=await runtime.checker.check({'contract':'interaction/1','parent_digest':parent['digest'],'parent_spec':parent['spec'],
        'candidate':item['code'],'checks':plan,'initial':None},parent['digest'],item['digest'])
    effects=state.harness_journal.effects()
    assert any(row['operation_key']==boundary['receipt'] and row['state']=='applied' for row in effects)
    history = state.harness_journal.db.fetchall('''SELECT operation_key,arguments_hash FROM learning_harness_effect
        WHERE owner_id=? AND run_id=? AND tool_name='artifact_verdict' AND state='applied' ORDER BY rowid''',(owner,run_id))
    cut = [r['operation_key'] for r in history].index(boundary['receipt'])
    known = {r['arguments_hash'] for r in history[:cut+1]}
    (path/'n11-candidate.json').write_text(item['code'])
    return {'candidate_digest':item['digest'],'browser_passed':grade['passed'],'browser_steps':grade.get('steps',[]),
            'browser_failed_step':grade.get('failed_step'),'model_steps':checkpoint['steps'],
            'tool_executions':checkpoint['tool_executions'],'usage':checkpoint['usage'],
            'verified_at_cut':boundary['digest'],'additional_browser_checks':len(history)-cut-1,
            'identical_browser_checks_repeated':sum(r['arguments_hash'] in known for r in history[cut+1:]),
            'selection_writes':sum(r['tool_name']=='artifact_commit' and r['state']=='applied' for r in effects),
            'candidate_checks':sum(r['tool_name']=='artifact_verdict' and r['state']=='applied' for r in effects),
            'read_again_executed':False}


for _ in range(300):
    host=local_runtime._state or {}
    if host.get('application') and host.get('origin'):break
    time.sleep(.1)
else:raise RuntimeError('N11 App did not start')
report=json.dumps(asyncio.run_coroutine_threadsafe(recover(host['application']),host['loop']).result(180))
