import { expect, test, type Page } from '@playwright/test';
import { createServer } from 'node:http';
import type { AddressInfo } from 'node:net';
import { authorize } from './fact-helpers';

function sampleSwap(page: Page) {
  return page.evaluate(() => new Promise<Array<[number, number]>>(resolve => {
    const start = performance.now(), frames: Array<[number, number]> = [];
    const offset = (node: Element) => new DOMMatrixReadOnly(getComputedStyle(node).transform === 'none' ? undefined : getComputedStyle(node).transform).m42;
    function sample() {
      const normal = document.querySelector('.study-question-normal')!, question = document.querySelector('.study-question-layer')!;
      if ([normal, question].some(node => node.getAnimations().some(animation => animation instanceof Animation))) {
        frames.push([offset(normal), offset(question)]);
      } else if (frames.length) { resolve(frames); return; }
      if (performance.now() - start > 6500) resolve(frames); else requestAnimationFrame(sample);
    }
    sample();
  }));
}

test('a real in-turn question preserves the draft and queued model while the next model changes', async ({ page }) => {
  test.setTimeout(75000); page.setDefaultTimeout(10000);
  const receipts: unknown[] = [];
  const provider = createServer(async (req, res) => {
    let wire = '';
    for await (const chunk of req) wire += chunk;
    const body = JSON.parse(wire || '{}');
    if (!body.stream) {
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ choices: [{ message: { role: 'assistant', content: '实验记录' }, finish_reason: 'stop' }] }));
      return;
    }
    const tool = body.messages.findLast((message: { role: string }) => message.role === 'tool');
    const ask = body.model === 'room-question' && !tool && body.tools?.some((t: { function: { name: string } }) => t.function.name === 'ask_user');
    if (tool && body.model === 'room-question') receipts.push(JSON.parse(tool.content));
    const args = { mode: 'multiple', question: '要比较哪些条件？\n摆长从半米改到一米，先选择要保留的记录，再比较周期。', options: ['摆长', '角度', '周期'] };
    const delta = ask ? { tool_calls: [{ index: 0, id: 'ask-1', type: 'function', function: { name: 'ask_user', arguments: JSON.stringify(args) } }] }
      : { content: '实验记录已核对。' };
    res.writeHead(200, { 'Content-Type': 'text/event-stream' });
    res.end('data: ' + JSON.stringify({ choices: [{ delta, finish_reason: ask ? 'tool_calls' : 'stop' }] }) + '\n\ndata: [DONE]\n\n');
  });
  await new Promise<void>(resolve => provider.listen(0, '127.0.0.1', resolve));
  let allowQuestions!: () => void;
  const gate = new Promise<void>(resolve => { allowQuestions = resolve; });
  try {
    await page.setViewportSize({ width: 393, height: 873 });
    await authorize(page);
    const created = await page.request.post('/api/ai/providers', { data: {
      display_name: '实验模型', is_default: true, model: 'room-question', model_ids: ['room-question', 'room-next'],
      base_url: 'http://127.0.0.1:' + (provider.address() as AddressInfo).port + '/v1', api_protocol: 'openai_compatible',
      api_key: 'synthetic-question-key', enabled: true, request_timeout_seconds: 40,
    } });
    expect(created.ok()).toBeTruthy();
    await page.reload();
    await page.getByRole('navigation', { name: '主导航' }).getByRole('button', { name: '学习室', exact: true }).click();
    await page.getByRole('button', { name: '新对话', exact: true }).click();
    await page.route('**/api/study-questions?*', async route => { await gate; await route.continue(); });
    const input = page.getByRole('textbox', { name: '输入学习问题', exact: true });
    await input.fill('请比较这两组记录。');
    const sending = page.waitForResponse(response => response.url().endsWith('/messages') && response.request().method() === 'POST');
    await input.press('Enter');
    const sent = await sending;
    const { run } = await sent.json();
    expect(sent.request().headers()['x-nautilus-study-questions']).toBe('1');
    expect(sent.request().headers()['x-nautilus-study-charts']).toBe('1');
    await expect(page.getByRole('button', { name: '停止生成' })).toBeVisible();
    await input.fill('另一条排队消息。');
    await page.getByRole('button', { name: '排队', exact: true }).click();
    await page.getByRole('button', { name: '选择对话模型', exact: true }).click();
    await page.getByRole('dialog', { name: '选择对话模型' }).getByRole('button', { name: /room-next/ }).first().click();
    await expect(page.locator('.queue-item')).toContainText('排队时的设置已变化');
    await input.fill('还在编辑的普通草稿');
    const arriving = sampleSwap(page);
    allowQuestions();
    const card = page.getByRole('region', { name: '待回答的问题' });
    await expect(card).toContainText('摆长从半米改到一米');
    await expect(input).toBeHidden();
    const entering = await arriving;
    expect(entering.some(([normal]) => normal > 10)).toBe(true);
    expect(entering.some(([, question]) => question < -2)).toBe(true);
    await card.getByRole('button', { name: '摆长' }).click();
    await card.getByRole('button', { name: '角度' }).click();
    await card.getByRole('button', { name: '角度' }).click();
    const answer = page.getByRole('textbox', { name: '自己输入回答' });
    await answer.fill('先看摆长\n角度随后比较。');
    await answer.dispatchEvent('keydown', { key: 'Enter', isComposing: true, keyCode: 229 });
    await expect(card).toBeVisible();
    let attempts = 0;
    await page.route('**/api/study-questions/*/answer', async route => {
      if (++attempts === 1) await route.fulfill({ status: 503, json: { detail: '连接暂时中断' } });
      else await route.continue();
    });
    await answer.press('Enter');
    await expect(card.getByRole('alert')).toHaveText('连接暂时中断');
    const leaving = sampleSwap(page);
    const post = page.waitForResponse(r => /\/study-questions\/[^/]+\/answer$/.test(r.url()) && r.ok());
    await answer.evaluate(n => { const form = (n as HTMLTextAreaElement).form!; form.requestSubmit(); form.requestSubmit(); });
    await post;
    await expect(input).toHaveValue('还在编辑的普通草稿');
    await expect(card).toBeHidden();
    const exiting = await leaving;
    expect(exiting.some(([, question]) => question < -12)).toBe(true);
    expect(exiting.some(([normal]) => normal < -1)).toBe(true);
    await expect.poll(() => receipts).toEqual([{ ok: true, selections: ['摆长'], text: '先看摆长\n角度随后比较。' }]);
    expect(attempts).toBe(2);
    const next = page.waitForResponse(response => response.url().endsWith('/messages') && response.request().method() === 'POST');
    await page.getByRole('button', { name: '用当前设置发送' }).click();
    expect((await next).ok()).toBeTruthy();
    await expect.poll(async () => {
      const detail = await (await page.request.get('/api/ai/conversations/' + run.conversation_id)).json();
      return detail.messages.filter((m: { role: string }) => m.role === 'assistant').map((m: { model_config?: { model_id: string } }) => m.model_config?.model_id);
    }).toEqual(['room-question', 'room-next']);
  } finally { allowQuestions(); provider.closeAllConnections(); provider.close(); }
});
