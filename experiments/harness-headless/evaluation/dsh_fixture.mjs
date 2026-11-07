// Native Cordis tools and stdio MCP clients use the same host-owned fixture.
import { readFileSync } from 'node:fs';
import { createConnection } from 'node:net';
export const name = 'nautilus-eval-fixture';
export const inject = ['tools'];

async function boardCall(socketPath, name, args) {
  const socket = createConnection(socketPath);
  try {
    socket.setTimeout(name === 'terminal' ? 70000 : 50000, () => socket.destroy(new Error('Board host timeout')));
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
  if (process.env.NAUTILUS_EVAL_SCHEMAS) {
    for (const schema of JSON.parse(process.env.NAUTILUS_EVAL_SCHEMAS)) {
      ctx.tools.register({ ...schema, output: {schema:{type:'string'},render:(_,value)=>[{type:'text',text:value}]},
        execute:args=>boardCall(socketPath,schema.name,args) });
    }
    return;
  }
  if (process.env.NAUTILUS_EVAL_CASE === 'N05') {
    const schema = JSON.parse(process.env.NAUTILUS_EVAL_CREATE_SCHEMA);
    ctx.tools.register({ ...schema, output: { schema: {type:'string'}, render:(_,value)=>[{type:'text',text:value}] },
      execute:args=>boardCall(socketPath,'artifact_create',args) });
    return;
  }
  const repair = ['N07','N08'].includes(process.env.NAUTILUS_EVAL_CASE);
  const tools = [
    ['artifact_read', repair ? '读取当前作品、版本及可用的状态。' : '读取当前作品、版本及可用的棋子状态。', []],
    repair ? ['artifact_verify', '提交完整候选 JSON，运行给定 JSON 检查数组。通过的候选可选定。', ['parent','code','checks']]
      : ['artifact_verify', '以本次的父版本和完整候选定义JSON字符串实际运行检查。可据失败动作修正。', ['parent', 'code']],
    ['artifact_select', '选择已由检查器通过的候选作为本轮评测输出。', ['parent', 'candidate_digest']],
  ];
  if (repair) tools.push(['artifact_inspect','在原版运行给定的 JSON 检查数组，返回真实动作结果。',['parent','checks']]);
  for (const [name, description, fields] of tools) register(name, description, fields, args => boardCall(socketPath, name, args));
}
