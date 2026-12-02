import { expect, test, type Page } from '@playwright/test';
import { createServer, type ServerResponse } from 'node:http';
import type { AddressInfo } from 'node:net';
import { authorize } from './fact-helpers';

test.use({ viewport: { width: 393, height: 873 }, hasTouch: true });
const output = '../tmp/verify-20261202-scroll/';
const question = '请展开说明，比较这四次月相观察。';
const delta = (text: string) => 'data: ' + JSON.stringify({ choices: [{ delta: { content: text } }] }) + '\n\n';

async function keyboardFrame(page: Page, inset: number, settled = false) {
  return page.evaluate(async ({ inset, settled }) => {
    await new Promise(requestAnimationFrame);
    const style = document.documentElement.style;
    style.setProperty('--nautilus-ime-inset', inset + 'px');
    if (settled) style.setProperty('--nautilus-ime-settled', inset + 'px');
    window.__nautilusImeFrame!(inset, settled);
    if (settled) window.dispatchEvent(new CustomEvent('nautilus-ime-settled', { detail: { inset } }));
    const last = [...document.querySelectorAll('.ai-message')].at(-1)!.getBoundingClientRect();
    const track = document.querySelector<HTMLElement>('.ai-message-track')!;
    const list = track.parentElement!;
    return { pad: getComputedStyle(list).paddingBottom, scroll: list.scrollTop, scrollHeight: list.scrollHeight,
      dock: document.querySelector('.scene-composer')!.getBoundingClientRect().height,
      top: last.top, gap: document.querySelector('.scene-composer')!.getBoundingClientRect().top - last.bottom,
      transform: track.style.transform, layer: track.style.willChange };
  }, { inset, settled });
}

const rising = [0, 60, 120, 180, 240, 300];
const falling = [240, 180, 120, 60, 0];
async function expectStill(page: Page) {
  const baseline = (await keyboardFrame(page, 0, true)).top;
  for (const steps of [rising, falling]) {
    for (const inset of steps) expect(Math.abs((await keyboardFrame(page, inset)).top - baseline)).toBeLessThan(1);
    expect(Math.abs((await keyboardFrame(page, steps.at(-1)!, true)).top - baseline)).toBeLessThan(1);
  }
}

test('键盘逐帧联动、短对话与回看、发送置顶和流式长回答', async ({ page }) => {
  test.setTimeout(90000);
  let stream: ServerResponse | undefined;
  const server = createServer(async (req, res) => {
    let raw = '';
    for await (const chunk of req) raw += chunk;
    const body = JSON.parse(raw);
    if (!body.stream) {
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ choices: [{ message: { role: 'assistant', content: '月相观察' } }] }));
      return;
    }
    res.writeHead(200, { 'Content-Type': 'text/event-stream' });
    const latestUser = body.messages.findLast((message: { role: string }) => message.role === 'user');
    const prompt = JSON.stringify(latestUser?.content);
    if (prompt.includes(question)) {
      stream = res;
      res.write(delta('我们先从观测时间说起。\n\n'));
    } else {
      const text = prompt.includes('简短提问') ? '可以。' : '每天在同一地点记录时间、月亮的方位，以及亮面的形状。'.repeat(8);
      res.end(delta(text) + 'data: [DONE]\n\n');
    }
  });
  await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve));
  try {
    await authorize(page);
    expect((await page.request.put('/api/ai/provider', { data: { display_name: '观测课堂', model: 'mock-success',
      base_url: 'http://127.0.0.1:' + (server.address() as AddressInfo).port + '/v1',
      enabled: true, api_key: 'fixture', api_protocol: 'openai_compatible' } })).ok()).toBeTruthy();
    async function seed(title: string, turns: number) {
      const { conversation } = await (await page.request.post('/api/ai/conversations', {
        data: { context_scope: 'independent', title },
      })).json();
      const url = '/api/ai/conversations/' + conversation.id;
      let parent: string | undefined;
      for (let i = 0; i < turns; i++) {
        const result = await page.request.post(url + '/messages', { data: {
          content: title + '，第' + (i + 1) + '次。', client_message_id: 'observe-' + i, parent_message_id: parent,
        } });
        expect(result.ok()).toBeTruthy();
        parent = (await result.json()).run.response_message_id;
        await expect.poll(async () => (await (await page.request.get(url)).json()).active_run).toBeNull();
      }
    }
    await seed('简短提问', 1);
    await seed('四晚的月相记录', 4);
    await page.reload();
    await page.getByRole('navigation', { name: '主导航' }).getByRole('button', { name: '学习室', exact: true }).click();
    await page.locator('[data-open-chat]').filter({ hasText: '简短提问' }).click();
    await expect(page.locator('.ai-message')).toHaveCount(2);
    await expectStill(page);
    await page.getByRole('button', { name: '返回工作区' }).click();
    await page.locator('[data-open-chat]').filter({ hasText: '四晚的月相记录' }).click();
    await expect(page.locator('.ai-message')).toHaveCount(8);
    await expect(page.getByLabel('输入学习问题', { exact: true })).toBeEnabled();
    await expect(page.locator('.ai-message-list')).not.toHaveAttribute('data-entering', '');
    const list = page.locator('.ai-message-list');
    const remaining = () => list.evaluate(el => el.scrollHeight - el.clientHeight - el.scrollTop);
    await expect.poll(remaining).toBeLessThan(2);
    expect(await list.evaluate(el => el.scrollTop)).toBeGreaterThan(500);
    const baseline = await keyboardFrame(page, 0, true);
    for (const steps of [rising, falling]) {
      let top = baseline.top;
      for (const inset of steps) {
        const frame = await keyboardFrame(page, inset);
        expect(Math.abs(frame.gap - baseline.gap), JSON.stringify({ inset, baseline, frame })).toBeLessThan(1.5);
        top = frame.top;
        if (steps === rising && inset === 180) await page.screenshot({ path: output + 'ime-mid-frame.png' });
      }
      const end = await keyboardFrame(page, steps.at(-1)!, true);
      expect(Math.abs(end.top - top)).toBeLessThan(.5);
      expect(end.transform).toBe('');
      expect(end.layer).toBe('');
    }
    const headerEnd = await page.locator('.room-scroll-header').evaluate(el => el.getBoundingClientRect().bottom);
    expect(await list.locator('.ai-message').evaluateAll((nodes, edge) => nodes.some(el => {
      const rect = el.getBoundingClientRect();
      return rect.top < edge + 36 && rect.bottom >= edge;
    }), headerEnd)).toBe(true);

    await list.hover();
    await page.mouse.wheel(0, -500);
    await expect.poll(remaining).toBeGreaterThan(400);
    await expectStill(page);

    const input = page.getByLabel('输入学习问题', { exact: true });
    await input.fill(question);
    await input.press('Enter');
    const user = list.locator('.ai-message--user').last();
    await expect(user).toContainText(question);
    const anchorTop = () => user.evaluate(el => el.getBoundingClientRect().top);
    await expect.poll(async () => Math.abs(await anchorTop() - 62)).toBeLessThan(1);
    await expect(page.locator('.room-scroll-header')).toBeInViewport();
    const pinned = await list.evaluate(el => el.scrollTop);
    await expect.poll(() => Boolean(stream)).toBe(true);
    const streaming = list.locator('.ai-message--assistant.ai-message--streaming');
    await expect(streaming).toContainText('我们先从观测时间说起');
    await expect(streaming.locator('.ai-reply-actions')).toHaveCount(0);
    await page.screenshot({ path: '../tmp/verify-20261202-v89/streaming-no-actions.png' });
    const paragraph = '把月亮在天空中的位置和亮面的大小分开记录，再对照太阳落下的方向，就能从连续几天的观察中看出变化。';
    const reply = list.locator('.ai-message--assistant').last();
    for (let batch = 0; batch < 3; batch++) {
      const marker = '观察组 ' + (batch + 1);
      stream!.write(delta('**' + marker + '**\n\n' + (paragraph + '\n\n').repeat(9)));
      await expect(reply).toContainText(marker);
      expect(Math.abs((await list.evaluate(el => el.scrollTop)) - pinned)).toBeLessThan(1);
    }
    stream!.end('data: [DONE]\n\n');
    await expect(reply).not.toHaveClass(/streaming/);
    await expect(reply.locator('.ai-reply-actions')).toHaveCount(1);
    expect(await reply.evaluate(el => el.getBoundingClientRect().height)).toBeGreaterThan(873 * 2.5);
    expect(Math.abs(await anchorTop() - 62)).toBeLessThan(1);
    expect(Math.abs((await list.evaluate(el => el.scrollTop)) - pinned)).toBeLessThan(1);
    const bottom = page.getByRole('button', { name: '回到底部' });
    await expect(bottom).toBeVisible();
    await page.screenshot({ path: output + 'gemini-long-reply-stayed.png' });
    await bottom.click();
    await expect.poll(remaining).toBeLessThan(2);
    await expect(bottom).toBeHidden();

    await input.fill('简短提问：下一晚怎么记？');
    await input.press('Enter');
    await expect(user).toContainText('下一晚');
    await expect(reply).toContainText('可以。');
    await expect.poll(async () => Math.abs(await anchorTop() - 62)).toBeLessThan(1);
    await expectStill(page);
    await page.getByRole('button', { name: '返回工作区' }).click();
    await page.getByRole('button', { name: '新对话', exact: true }).click();
    await input.fill('简短提问：从今天开始记录吗？');
    await input.press('Enter');
    await expect(reply).toContainText('可以。');
    await expect.poll(() => list.locator('.ai-turn-spacer').evaluate(el => el.offsetHeight)).toBeGreaterThan(300);
    await expect.poll(async () => Math.abs(await anchorTop() - 62)).toBeLessThan(1);
  } finally {
    stream?.destroy();
    server.closeAllConnections();
    await new Promise<void>(resolve => server.close(() => resolve()));
  }
});
