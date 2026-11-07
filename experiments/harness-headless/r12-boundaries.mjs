// R12 preflight: exercise the published DeepSeek session and compaction APIs.
// The fixture constructs a known checkpoint, so this is not a summary-quality test.
import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import {resolve} from 'node:path';
import {pathToFileURL} from 'node:url';
import {Session,SessionId} from '@deepseek-ai/dsh-session';
import {ToolCallId,createMessage,createToolResultMessage,createUserMessage} from '@deepseek-ai/dsh-llm';

const modulePath = process.argv.slice(2).find(arg => arg !== '--reopen');
const api = await import(modulePath ? pathToFileURL(resolve(modulePath)).href : '@deepseek-ai/dsh-compaction');
const {toolPairingBalancedAfter:after,toolPairingBalancedBefore:before,CompactionId,
  compactCheckpointSource,isCompactCheckpointSource} = api;
const id=SessionId('synthetic-r12');
const append={surfaceOp:'append'};
function addCalls(session,ids) {
  session.append('assistant/message',{turn:1,step:1,stream:[],message:createMessage({
    role:'assistant',source:{kind:'model',provider:'fixture',model:'fixture'},
    content:ids.map(call=>({type:'tool-call',id:ToolCallId(call),name:'read',arguments:'{}'}))})},append);
}
function addResult(session,call) {
  session.append('tool/result',{turn:1,step:1,message:createToolResultMessage({
    callId:ToolCallId(call),content:[{type:'text',text:'synthetic observation'}],isError:false})},append);
}
function surface(session) {
  return session.surface.nodes.map(seq=>session.eventAt(seq));
}
if (process.argv.includes('--reopen')) {
  const chunks=[];
  for await(const chunk of process.stdin) chunks.push(chunk);
  const session=Session.create(id,JSON.parse(Buffer.concat(chunks).toString()));
  const events=surface(session);
  assert.equal(events.length,1);
  assert.ok(isCompactCheckpointSource(events[0].data.source));
  process.stdout.write(JSON.stringify(events[0].data.content));
} else {
  const session=Session.create(id);
  addCalls(session,['read-A','read-B']);
  addResult(session,'read-B');
  const [calls,first]=session.surface.nodes;
  assert.equal(before(session,calls),true);
  assert.equal(after(session,calls),false);
  assert.equal(after(session,first),false);
  addResult(session,'read-A');
  const tail=session.surface.nodes.at(-1);
  assert.equal(after(session,tail),true);
  const checkpoint={constraint:'keep original',artifact:'public-board@1',
    completed:['read-A','read-B'],unfinished:['verify change'],authority:'recheck on resume'};
  const summary=[{type:'text',text:JSON.stringify(checkpoint)}];
  const replacement=createUserMessage({content:summary,source:compactCheckpointSource(CompactionId('fixture'))});
  const surfaceOp={op:'replace',startSeq:calls,endSeq:tail};
  assert.throws(()=>session.append('user/message',replacement,{surfaceOp}), /sourceEventSeqs/);
  session.append('user/message',replacement,{surfaceOp,sourceEventSeqs:[...session.surface.nodes]});
  assert.throws(()=>after(session,tail));
  assert.equal(surface(session).length,1);
  const events=session.snapshotEvents();
  assert.ok(events.some(e=>e.seq===tail && e.type==='tool/result'));
  const child=spawnSync(process.execPath,[process.argv[1],...(modulePath?[modulePath]:[]),'--reopen'],
    {input:JSON.stringify(events),encoding:'utf8',timeout:10000});
  assert.equal(child.status,0,child.stderr);
  assert.deepEqual(JSON.parse(child.stdout),summary);

  // Equal counts alone cannot prove that the two underlying calls were answered.
  const mismatch=Session.create(SessionId('mismatched'));
  addCalls(mismatch,['read-A','read-B']);addResult(mismatch,'read-A');addResult(mismatch,'read-A');
  assert.equal(after(mismatch,mismatch.surface.nodes.at(-1)),true);
  console.log(JSON.stringify({case:'R12/boundary-preflight',library:'@deepseek-ai/dsh-compaction',
    incomplete_pair_cut:false,complete_pair_cut:true,stale_cut_rejected:true,missing_source_references_rejected:true,covered_events_retained:true,
    fresh_process_restored_checkpoint:true,restored_unfinished:checkpoint.unfinished,
    count_balanced_with_duplicate_id:true,production_compaction_enabled:false},null,2));
}
