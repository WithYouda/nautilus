// Original DeepSeek core with a private parent-process model/tool adapter.
// Provider credentials, wire-native continuation and tool authority stay in Python.
import { once } from 'node:events';
import { Context } from '@deepseek-ai/cordis';
import AgentRegistry from '@deepseek-ai/dsh-agent';
import AgentLoop from '@deepseek-ai/dsh-agent-loop';
import LlmRuntime, { LlmAdapter, createUserMessage } from '@deepseek-ai/dsh-llm';
import SessionStore from '@deepseek-ai/dsh-session';
import {toolPairingBalancedAfter, toolPairingBalancedBefore} from '@deepseek-ai/dsh-compaction';
import SessionProjectionRegistry from '@deepseek-ai/dsh-session-projection';
import SystemPrompt from '@deepseek-ai/dsh-system-prompt';
import * as NativeToolExecutor from '@deepseek-ai/dsh-tool-executor-native';
import ToolRuntime from '@deepseek-ai/dsh-tools';
import * as CheckpointPolicy from '@deepseek-ai/dsh-session-checkpoint-policy';
import HostSessionPersistence from './persistence.mjs';

function capacity(size) {
  if (!Number.isSafeInteger(size) || size <= 0 || size > 0xffffffff
      || size * 8 > process.availableMemory()) throw new Error('IPC capacity exceeded');
}

let sending = Promise.resolve();
function send(value) {
  sending = sending.then(async () => {
    const data = Buffer.from(JSON.stringify(value));
    capacity(data.length);
    const header = Buffer.alloc(4);
    header.writeUInt32BE(data.length);
    if (!process.stdout.write(header)) await once(process.stdout, 'drain');
    if (!process.stdout.write(data)) await once(process.stdout, 'drain');
  });
  return sending;
}

class Mailbox {
  values = [];
  waiter;
  push(value) {
    if (this.waiter) { const resolve = this.waiter; this.waiter = undefined; resolve(value); }
    else this.values.push(value);
  }
  take() {
    return this.values.length ? Promise.resolve(this.values.shift()) : new Promise(resolve => { this.waiter = resolve; });
  }
}

const pending = new Map();
let sequence = 0;
async function* rpc(operation, params, signal) {
  const id = String(++sequence);
  const mailbox = new Mailbox();
  pending.set(id, mailbox);
  const abort = () => { void send({ op: 'cancel_request', id }); };
  try {
    await send({ op: operation, id, params });
    if (signal?.aborted) abort();
    else signal?.addEventListener('abort', abort, { once: true });
    while (true) {
      const response = await mailbox.take();
      if (response.done) {
        if (response.error) {
          const error = new Error(response.error.message);
          error.code = response.error.code;
          throw error;
        }
        return;
      }
      yield response.event;
    }
  } finally {
    signal?.removeEventListener('abort', abort);
    pending.delete(id);
  }
}

// Python validates IDs, native model continuation and actual outcomes independently.
function latestToolGroup(session) {
  const nodes = session.surface.nodes;
  const tail = nodes.at(-1);
  if (tail === undefined || session.eventAt(tail).type !== 'tool/result' ||
      !toolPairingBalancedAfter(session, tail)) return null;
  const resultIds = [];
  let i = nodes.length - 1;
  while (i >= 0 && session.eventAt(nodes[i]).type === 'tool/result') {
    resultIds.push(session.eventAt(nodes[i--]).data.message.toolCallId);
  }
  if (i < 0 || !toolPairingBalancedBefore(session, nodes[i])) return null;
  const event = session.eventAt(nodes[i]);
  if (event.type !== 'assistant/message') return null;
  const message = event.data.message;
  return {step:message.source?.replayState?.response?.step_ref,
    calls:message.content.filter(block => block.type === 'tool-call').map(block => block.id),
    results:resultIds.reverse()};
}

class HostModel extends LlmAdapter {
  constructor(withWindow) { super(); this.withWindow = withWindow; }
  async *stream(request) {
    if (request.reasoningEffort !== undefined || request.maxTokens !== undefined) {
      throw new Error('Model controls belong to the frozen Python provider');
    }
    yield* rpc('model', {
      provider: request.provider, model: request.model,
      messages: request.messages, tools: request.tools ?? [],
      ...(this.withWindow ? { closed_group:latestToolGroup(handle.agent.session) } : {}),
    }, request.signal);
  }
}

async function storageRequest(operation, params) {
  let value;
  for await (const event of rpc('storage', { operation, ...params })) value = event;
  return value;
}

let handle;
let running;
let cancelRequested = false;
async function run(seed) {
  const ctx = new Context();
  const errors = [];
  let result;
  try {
    await ctx.plugin(LlmRuntime);
    await ctx.plugin(SessionStore);
    await ctx.plugin(SessionProjectionRegistry);
    await ctx.plugin(SystemPrompt, { includeHarnessIdentity: false, includeRuntimeContext: false,
      personaPrefix: '', toolOrder: [...seed.tools.map(tool => tool.name), '<unlisted-tools>'] });
    await ctx.plugin(ToolRuntime);
    await ctx.plugin(NativeToolExecutor);
    await ctx.plugin(AgentRegistry);
    if (seed.persistent) {
      await ctx.plugin(HostSessionPersistence, { request: storageRequest });
      await ctx.plugin(CheckpointPolicy);
    }
    await ctx.plugin(AgentLoop, { agents: [], maxParallelToolCalls: seed.max_parallel_tools });
    ctx.llm.registerAdapter(['nautilus'], new HostModel(seed.result_window));
    ctx.on('agent/error', ({ error }) => errors.push({ name: error.name, code: error.code }));
    // Presentation observes real lifecycle events. No arguments, tool bodies,
    // or provider-native history cross this optional activity channel.
    ctx.on('session/event', (_, event) => {
      let activity;
      if (event.type === 'step/start') activity = { kind: 'model_start' };
      if (event.type === 'tool/call') activity = {
        kind: 'tool_start', call_id: event.data.callId, name: event.data.name };
      if (event.type === 'tool/result') activity = {
        kind: 'tool_end', call_id: event.data.message.toolCallId,
        status: event.data.message.isError ? 'failed' : 'succeeded' };
      if (activity) void send({ op: 'activity', activity });
    });
    for (const tool of seed.tools) ctx.tools.register({
      ...tool,
      isConcurrencySafe: () => seed.parallel_tools.includes(tool.name),
      output: { schema: { type: 'string' }, render: (_, value) => [{ type: 'text', text: value }] },
      async execute(args, exec) {
        let result;
        for await (const event of rpc('tool', { call_id: exec.callId, name: tool.name, arguments: args }, exec.signal)) result = event;
        if (!result) throw new Error('Missing host tool outcome');
        if (result.error) throw new Error(result.error);
        return result.content;
      },
    });
    const agentOptions = { provider: 'nautilus', model: seed.model };
    handle = seed.resume
      ? await ctx.agents.resume({ resumeSessionId: seed.session_id, agentOptions })
      : await ctx.agents.create({ sessionId: seed.session_id ?? 'nautilus-host-run', agentOptions });
    if (cancelRequested) {
      result = { op: 'finished', status: 'canceled', ending: { kind: 'aborted', reason: { kind: 'user' } }, errors };
      return;
    }
    if (!seed.recovered_complete) handle.agent.followup(createUserMessage({
      content: [{ type: 'text', text: seed.input }], source: { kind: 'user' } }));
    await handle.agent.whenIdle();
    if (seed.persistent) await ctx.sessions.flush(handle.agent.session);
    const events = handle.agent.session.snapshotEvents();
    const ending = events.filter(event => event.type === 'turn/end').at(-1)?.data.reason;
    const status = (ending?.kind === 'completed' || seed.recovered_complete) && !errors.length ? 'succeeded'
      : ending?.kind === 'aborted' ? 'canceled' : 'failed';
    result = { op: 'finished', status, ending, errors,
      text: events.filter(event => event.type === 'assistant/message')
        .flatMap(event => event.data.message.content).filter(block => block.type === 'text').map(block => block.text).join(''),
      event_types: events.map(event => event.type) };
  } catch (error) {
    result = { op: 'finished', status: 'failed', errors: [{ name: error.name, code: error.code, message: error.message }] };
  } finally {
    try {
      if (handle) await handle.dispose();
      handle = undefined;
      await ctx.fiber.dispose();
    } catch (error) {
      result = { op: 'finished', status: 'failed', errors: [{ name: error.name, code: error.code, message: error.message }] };
    }
    await send(result);
  }
}

async function receive() {
  let buffered = Buffer.alloc(0);
  let expected;
  for await (const bytes of process.stdin) {
    capacity(buffered.length + bytes.length);
    buffered = Buffer.concat([buffered, bytes]);
    while (true) {
      if (expected === undefined) {
        if (buffered.length < 4) break;
        expected = buffered.readUInt32BE();
        capacity(expected);
        buffered = buffered.subarray(4);
      }
      if (buffered.length < expected) break;
      const frame = JSON.parse(buffered.subarray(0, expected).toString('utf8'));
      buffered = buffered.subarray(expected);
      expected = undefined;
      if (frame.op === 'start') {
        if (running) throw new Error('This child owns one run');
        running = run(frame.seed);
      } else if (frame.op === 'cancel') {
        cancelRequested = true;
        handle?.agent.cancel({ kind: 'user' });
      } else {
        const mailbox = pending.get(frame.id);
        if (mailbox) mailbox.push(frame);
      }
    }
  }
  // Parent disappearance must release an active request, rather than park forever.
  for (const mailbox of pending.values()) mailbox.push({ done: true, error: { code: 'host_closed', message: 'Host disconnected' } });
  handle?.agent.cancel({ kind: 'parent' });
  if (running) await running;
}

await send({ op: 'ready', protocol: 1 });
await receive();
