// Host wiring follows DeepSeek's public API and MIT-licensed service-mount fixture.
// The loop, session projection, argument validation and executor are unmodified npm packages.
// See REUSE.md for the pinned upstream sources and the limits of this experiment.
import assert from 'node:assert/strict';
import { writeFile } from 'node:fs/promises';
import { performance } from 'node:perf_hooks';
import { Context } from '@deepseek-ai/cordis';
import AgentRegistry from '@deepseek-ai/dsh-agent';
import AgentLoop from '@deepseek-ai/dsh-agent-loop';
import LlmRuntime, { LlmAdapter, createUserMessage } from '@deepseek-ai/dsh-llm';
import SessionStore from '@deepseek-ai/dsh-session';
import SessionProjectionRegistry from '@deepseek-ai/dsh-session-projection';
import SystemPrompt from '@deepseek-ai/dsh-system-prompt';
import * as NativeToolExecutor from '@deepseek-ai/dsh-tool-executor-native';
import ToolRuntime, { defineTool } from '@deepseek-ai/dsh-tools';

const sourceCommit = 'fcc0ad462172522aaf5c93a7b2e01f6b9f0b0159';
const packageVersion = '0.2.2-rc.1';

function textResponse(text) {
  return [
    { type: 'block-start', index: 0, blockType: 'text' },
    { type: 'text-delta', index: 0, text },
    { type: 'block-end', index: 0, block: { type: 'text', text } },
    { type: 'finish', reason: { kind: 'stop' } },
  ];
}

function toolResponse(id, name, args) {
  return [
    { type: 'block-start', index: 0, blockType: 'tool-call' },
    { type: 'block-end', index: 0,
      block: { type: 'tool-call', id, name, arguments: JSON.stringify(args) } },
    { type: 'finish', reason: { kind: 'tool-calls' } },
  ];
}

class ScriptedModel extends LlmAdapter {
  calls = 0;
  failures = [];
  constructor(steps) { super(); this.steps = steps; }
  async *stream(request) {
    const step = this.steps[this.calls++];
    try {
      assert.ok(step, 'Loop made an unexpected extra model request');
      for (const chunk of await step(request)) yield chunk;
    } catch (error) {
      this.failures.push(error);
      throw error;
    }
  }
}

function lastTool(request) {
  const message = request.messages.filter(m => m.role === 'tool').at(-1);
  assert.ok(message, 'Next model step must receive the actual tool result');
  return message;
}

function countTool(onExecute) {
  return defineTool({
    name: 'read_piece_count', description: 'Read a synthetic board piece count.',
    parameters: { board: { type: 'string', required: true } },
    output: { schema: { type: 'number' }, render: (_, value) => [{ type: 'text', text: String(value) }] },
    async execute({ board }) {
      assert.equal(board, 'fixture-board');
      onExecute();
      return 7;
    },
  });
}

async function bounded(promise, label) {
  let timer;
  try {
    return await Promise.race([promise, new Promise((_, reject) => {
      timer = setTimeout(() => reject(new Error(`${label} exceeded 10 seconds`)), 10000);
    })]);
  } finally { clearTimeout(timer); }
}

async function scenario(name, steps, setup, drive) {
  const started = performance.now();
  const ctx = new Context();
  const adapter = new ScriptedModel(steps);
  const errors = [];
  let handle;
  try {
    // Public services only: no CLI, filesystem, shell, credentials, or JSONL backend.
    await ctx.plugin(LlmRuntime);
    await ctx.plugin(SessionStore);
    await ctx.plugin(SessionProjectionRegistry);
    await ctx.plugin(SystemPrompt, { personaPrefix: '' });
    await ctx.plugin(ToolRuntime);
    await ctx.plugin(NativeToolExecutor);
    await ctx.plugin(AgentRegistry);
    await ctx.plugin(AgentLoop, { agents: [], maxParallelToolCalls: 1 });
    ctx.llm.registerAdapter(['nautilus-fixture'], adapter);
    ctx.on('agent/error', ({ error }) => errors.push(String(error)));
    await setup(ctx);
    handle = await ctx.agents.create({
      sessionId: `nautilus-${name}`,
      agentOptions: { provider: 'nautilus-fixture', model: 'scripted-model' },
    });
    const agent = handle.agent;
    agent.followup(createUserMessage({
      content: [{ type: 'text', text: 'Read the fixture board and report its piece count.' }],
      source: { kind: 'user' },
    }));
    await bounded(drive(agent), name);
    assert.deepEqual(adapter.failures, [], 'Scripted provider assertions failed');
    assert.deepEqual(errors, [], 'Agent emitted an unexpected error');
    assert.equal(adapter.calls, steps.length);
    const events = agent.session.snapshotEvents();
    return {
      case_id: name, status: 'passed', model_calls: adapter.calls,
      event_types: events.map(e => e.type),
      turn_endings: events.filter(e => e.type === 'turn/end').map(e => e.data.reason),
      elapsed_ms: Number((performance.now() - started).toFixed(3)),
    };
  } finally {
    if (handle) await bounded(handle.dispose(), `${name} agent disposal`);
    await bounded(ctx.fiber.dispose(), `${name} context disposal`);
  }
}

async function main() {
  const results = [];
  let executed = 0;
  results.push(await scenario('tool-roundtrip', [
    request => {
      assert.deepEqual(request.tools.map(t => t.name), ['read_piece_count']);
      return toolResponse('count-1', 'read_piece_count', { board: 'fixture-board' });
    },
    request => {
      const result = lastTool(request);
      assert.equal(result.toolCallId, 'count-1');
      assert.notEqual(result.isError, true);
      assert.equal(result.content[0].text, '7');
      return textResponse('当前有7枚棋子。');
    },
  ], ctx => ctx.tools.register(countTool(() => executed++)), async agent => {
    await agent.whenIdle();
    assert.equal(executed, 1);
    assert.deepEqual(agent.session.snapshotEvents().filter(e => e.type === 'turn/end').map(e => e.data.reason),
      [{ kind: 'completed' }]);
  }));

  executed = 0;
  results.push(await scenario('invalid-arguments-repaired', [
    () => toolResponse('bad-count', 'read_piece_count', { board: 42 }),
    request => {
      assert.equal(lastTool(request).isError, true);
      assert.equal(executed, 0, 'Invalid input must not execute the tool');
      return toolResponse('fixed-count', 'read_piece_count', { board: 'fixture-board' });
    },
    request => {
      assert.equal(lastTool(request).toolCallId, 'fixed-count');
      assert.equal(lastTool(request).content[0].text, '7');
      return textResponse('参数修正后确认有7枚棋子。');
    },
  ], ctx => ctx.tools.register(countTool(() => executed++)), async agent => {
    await agent.whenIdle();
    assert.equal(executed, 1);
    assert.deepEqual(agent.session.snapshotEvents().filter(e => e.type === 'turn/end').map(e => e.data.reason),
      [{ kind: 'completed' }]);
  }));

  let markStarted;
  const toolStarted = new Promise(resolve => { markStarted = resolve; });
  let stopped = false;
  results.push(await scenario('cancel-active-tool', [
    () => toolResponse('waiting-count', 'wait_for_count', {}),
  ], ctx => ctx.tools.register(defineTool({
    name: 'wait_for_count', description: 'Wait for a synthetic count until canceled.', parameters: {},
    output: { schema: { type: 'number' }, render: (_, value) => [{ type: 'text', text: String(value) }] },
    async execute(_, exec) {
      markStarted();
      try {
        await new Promise((_, reject) => {
          const stop = () => reject(new Error('Synthetic tool canceled'));
          if (exec.signal.aborted) stop();
          else exec.signal.addEventListener('abort', stop, { once: true });
        });
      } finally { stopped = true; }
      return 7;
    },
  })), async agent => {
    await toolStarted;
    agent.cancel({ kind: 'user' });
    await agent.whenIdle();
    assert.equal(stopped, true, 'Cancellation must wait for the active tool to stop');
    assert.deepEqual(agent.session.snapshotEvents().filter(e => e.type === 'turn/end').map(e => e.data.reason),
      [{ kind: 'aborted', reason: { kind: 'user' } }]);
  }));

  const report = {
    schema_version: 1, experiment: 'DeepSeek public headless core',
    created_at: new Date().toISOString(), source_review_commit: sourceCommit,
    npm_package_version: packageVersion, node: process.version, platform: process.platform, arch: process.arch,
    pid: process.pid, parent_pid: process.ppid,
    process_memory: { rss_bytes: process.memoryUsage().rss, peak_rss_kib: process.resourceUsage().maxRSS },
    model: 'scripted-model', paid_model_requests: 0, persistence: 'memory-only',
    production_integration: false, android_product_verified: false, results,
  };
  const outIndex = process.argv.indexOf('--output');
  if (outIndex >= 0) {
    assert.ok(process.argv[outIndex + 1], '--output requires a file path');
    await writeFile(process.argv[outIndex + 1], `${JSON.stringify(report, null, 2)}\n`);
  }
  console.log(JSON.stringify(report, null, 2));
}

await main();
