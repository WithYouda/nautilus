// Native Cordis tools and stdio MCP clients use the same host-owned fixture.
import { readFileSync } from 'node:fs';
import { createConnection } from 'node:net';
export const name = 'nautilus-eval-fixture';
export const inject = ['tools'];

async function boardCall(socketPath, name, args) {
  const socket = createConnection(socketPath);
  try {
    socket.setTimeout(50000, () => socket.destroy(new Error('Board host timeout')));
    socket.write(JSON.stringify({ name, args }) + '\n');
    const chunks = [];
    for await (const chunk of socket) chunks.push(chunk);
    const receipt = JSON.parse(Buffer.concat(chunks).toString());
    if (receipt.error) throw Error(receipt.error);
    return receipt.result;
  } finally {
    socket.destroy();
  }
}

export function apply(ctx) {
  function register(name, description, fields, execute) {
    const properties = Object.fromEntries(fields.map(key => [key, { type: 'string' }]));
    ctx.tools.register({ name, description,
      parameters: { type: 'object', properties, required: fields, additionalProperties: false },
      output: { schema: { type: 'string' }, render: (_, value) => [{ type: 'text', text: value }] }, execute });
  }
  const socketPath = process.env.NAUTILUS_EVAL_BOARD_SOCKET;
  if (!socketPath) {
    register('read_motion_fixture', 'Read the synthetic motion data if the task requires it.', [],
      async () => readFileSync(new URL('n01-data.json', import.meta.url), 'utf8').trim());
    return;
  }
  for (const [name, description, fields] of [
    ['artifact_read', '读取当前作品、版本及可用的棋子状态。', []],
    ['artifact_verify', '以本次的父版本和完整候选定义JSON字符串实际运行检查。可据失败动作修正。', ['parent', 'code']],
    ['artifact_select', '选择已由检查器通过的候选作为本轮评测输出。', ['parent', 'candidate_digest']],
  ]) register(name, description, fields, args => boardCall(socketPath, name, args));
}
