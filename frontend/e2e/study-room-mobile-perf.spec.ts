import { expect, test, type Locator, type Page } from '@playwright/test';
import { authorize } from './fact-helpers';

test.use({ viewport: { width: 393, height: 873 }, hasTouch: true });
const output = '../tmp/verify-20261202-perf/';
const title = '月相MoonPhase'.repeat(30) + '.png';

async function seedRoom(page: Page) {
  await authorize(page);
  const provider = await page.request.put('/api/ai/provider', { data: {
    display_name: '天文课堂', base_url: process.env.NAUTILUS_E2E_MOCK_PROVIDER_URL,
    model: 'mock-success', api_key: 'fixture', api_protocol: 'openai_compatible', enabled: true,
  } });
  expect(provider.ok()).toBeTruthy();
  const { conversation } = await (await page.request.post('/api/ai/conversations', {
    data: { context_scope: 'independent', title: '月相观察笔记' },
  })).json();
  const url = '/api/ai/conversations/' + conversation.id;
  let parent: string | undefined;
  for (let i = 0; i < 5; i++) {
    const result = await page.request.post(url + '/messages', { data: {
      content: '记录第' + (i + 1) + '晚的月相', client_message_id: 'moon-' + i, parent_message_id: parent,
    } });
    expect(result.ok()).toBeTruthy();
    parent = (await result.json()).run.response_message_id;
    await expect.poll(async () => (await (await page.request.get(url)).json()).active_run).toBeNull();
  }
  await page.route('**' + url, async route => {
    const data = await (await route.fetch()).json();
    const answer = data.messages.find((message: { id: string }) => message.id === parent);
    Object.assign(answer, { content: '![' + title + '](https://picture.example.test/moon.png)', generation_trace: null });
    await route.fulfill({ json: data });
  });
  const png = await page.evaluate(() => {
    const canvas = document.createElement('canvas');
    canvas.width = 800; canvas.height = 540;
    const ctx = canvas.getContext('2d')!;
    ctx.fillStyle = '#182e44'; ctx.fillRect(0, 0, 800, 540);
    for (let i = 0; i < 3; i++) {
      const x = 140 + i * 260;
      ctx.fillStyle = '#fff1b4'; ctx.beginPath(); ctx.arc(x, 260, 97, 0, Math.PI * 2); ctx.fill();
      if (i < 2) {
        ctx.fillStyle = '#182e44'; ctx.beginPath(); ctx.arc(x - 32 - i * 60, 250, 96, 0, Math.PI * 2); ctx.fill();
      }
    }
    return canvas.toDataURL().split(',')[1];
  });
  await page.route('https://picture.example.test/moon.png', route => route.fulfill({
    contentType: 'image/png', headers: { 'access-control-allow-origin': '*' }, body: Buffer.from(png, 'base64'),
  }));
  await page.reload();
  await page.getByRole('navigation', { name: '主导航' }).getByRole('button', { name: '学习室', exact: true }).click();
  await page.locator('[data-open-chat]').filter({ hasText: conversation.title }).click();
  await expect(page.locator('.ai-message')).toHaveCount(10);
}

const rect = (locator: Locator) => locator.evaluate(el => el.getBoundingClientRect().toJSON() as DOMRect);
async function pan(page: Page, from: number, to: number, y: number) {
  await page.mouse.move(from, y);
  await page.mouse.down();
  await page.mouse.move(to, y, { steps: 4 });
  await page.mouse.up();
}

test('mobile picture geometry, history updates and native keyboard contract', async ({ page }) => {
  test.setTimeout(90000);
  const errors: string[] = [];
  page.on('pageerror', e => errors.push(e.message));
  await page.addInitScript(() => {
    localStorage.setItem('nautilus.ui.theme', 'night');
    Object.assign(window, { NautilusTheme: { setTheme(theme: string) { document.documentElement.dataset.nativeTheme = theme; } } });
    window.NautilusIme = { setOverlay(enabled) { document.documentElement.dataset.testOverlay = String(enabled); } };
  });
  await seedRoom(page);
  const root = page.locator('html');
  await expect(root).toHaveAttribute('data-native-theme', 'night');
  await expect(root).toHaveAttribute('data-test-overlay', 'true');
  const input = page.getByLabel('输入学习问题', { exact: true });
  await expect(input).toBeEnabled();
  await page.getByRole('button', { name: '查看图片：' + title, exact: true }).click();
  const viewer = page.getByRole('dialog', { name: '查看图片' });
  const board = viewer.locator('.study-picture-board');
  const stage = viewer.locator('.study-picture-stage');
  await expect(board).toBeVisible();
  for (const name of ['下载图片', '编辑图片']) {
    const button = await rect(viewer.getByRole('button', { name }));
    expect(button.right).toBeLessThanOrEqual(393);
    expect(button.width).toBeGreaterThanOrEqual(39);
  }
  await expect(viewer.locator('.picture-fit-btn')).toBeHidden();
  const actions = await rect(viewer.locator('.picture-actions'));
  expect(Math.abs((actions.left + actions.right) / 2 - 196.5)).toBeLessThan(2);
  const fit = await rect(board), plane = await rect(stage);
  expect(fit.left).toBeGreaterThanOrEqual(0);
  expect(fit.right).toBeLessThanOrEqual(393);
  expect(fit.top).toBeGreaterThanOrEqual(plane.top);
  expect(fit.bottom).toBeLessThanOrEqual(plane.bottom);
  await page.screenshot({ path: output + 'viewer-long-title.png' });
  const width = await board.evaluate(el => el.style.width);
  const stableSize = await board.evaluateHandle(el => {
    const size = [el.style.width, el.style.height].join('/');
    const changed: string[] = [];
    const observer = new MutationObserver(() => {
      const now = [el.style.width, el.style.height].join('/');
      if (now !== size) changed.push(now);
    });
    observer.observe(el, { attributes: true, attributeFilter: ['style'] });
    return { changed, observer };
  });
  const cy = (plane.top + plane.bottom) / 2;
  const doubleTap = () => page.mouse.dblclick(196, cy);
  await doubleTap();
  await expect(viewer.locator('output')).toHaveText('250%');
  await expect.poll(async () => Math.abs((await rect(board)).width - fit.width * 2.5)).toBeLessThan(.1);
  await pan(page, 12, 381, cy);
  await expect.poll(async () => Math.abs((await rect(board)).left)).toBeLessThan(1);
  await pan(page, 381, 12, cy);
  await pan(page, 381, 12, cy);
  await expect.poll(async () => Math.abs((await rect(board)).right - 393)).toBeLessThan(1);
  await page.screenshot({ path: output + 'viewer-zoomed.png' });
  await doubleTap();
  await expect(viewer.locator('output')).toHaveText('100%');
  await viewer.getByRole('button', { name: '缩小' }).click();
  await expect(viewer.locator('output')).toHaveText('67%');
  await pan(page, 12, 381, cy);
  await expect.poll(async () => Math.abs((await rect(board)).right - 393)).toBeLessThan(1);
  await pan(page, 381, 12, cy);
  await expect.poll(async () => Math.abs((await rect(board)).left)).toBeLessThan(1);
  expect(await board.evaluate(el => el.style.width)).toBe(width);
  expect(await stableSize.evaluate(({ changed, observer }) => { observer.disconnect(); return changed; })).toEqual([]);
  await viewer.getByRole('button', { name: '编辑图片' }).click();
  await expect(viewer.getByRole('button', { name: '铅笔' })).toBeVisible();
  const drawing = await rect(board);
  await page.mouse.click(drawing.left + drawing.width / 4, drawing.top + drawing.height / 2);
  const ink = viewer.locator('canvas');
  await expect.poll(() => ink.evaluate(canvas =>
    canvas.getContext('2d')!.getImageData(200, 270, 1, 1).data[3])).toBeGreaterThan(0);
  await viewer.getByRole('button', { name: '返回对话' }).click();

  for (const [theme, color] of [['night', 'rgb(15, 23, 34)'], ['day', 'rgb(255, 255, 255)']]) {
    await root.evaluate((el, theme) => { el.dataset.nautilusTheme = theme; }, theme);
    for (const surface of ['html', 'body', '#root']) {
      await expect(page.locator(surface)).toHaveCSS('background-color', color);
      await expect(page.locator(surface)).toHaveCSS('background-image', 'none');
    }
  }
  await input.focus();
  // React DOM replaces its committed host props when LearningMessage renders,
  // even if the content and the article DOM node remain the same.
  const committed = await page.evaluateHandle(() => Array.from(document.querySelectorAll('.ai-message-list .ai-message'), node => {
    const key = Object.keys(node).find(k => k.startsWith('__reactProps$'));
    if (!key) throw Error('React DOM prop probe unavailable');
    return { node, key, props: Reflect.get(node, key) };
  }));
  for (const char of 'abcdefghij') {
    await input.press(char);
    expect(await committed.evaluate(rows => rows.filter(({ node, key, props }) =>
      !node.isConnected || Reflect.get(node, key) !== props).length)).toBe(0);
  }
  await expect(input).toHaveValue('abcdefghij');
  const room = page.locator('.formal-workspace.has-room');
  const height = (await rect(room)).height;
  expect(height).toBe(873);
  const list = page.locator('.ai-message-list');
  await list.evaluate(node => { node.scrollTop = node.scrollHeight; });
  await expect.poll(() => list.evaluate(node => node.scrollHeight - node.clientHeight - node.scrollTop)).toBeLessThan(2);
  const bottom = (await rect(input)).bottom;
  for (const inset of [300, 0]) {
    await page.evaluate(value => {
      const style = document.documentElement.style;
      style.setProperty('--nautilus-ime-inset', value + 'px');
      style.setProperty('--nautilus-ime-settled', value + 'px');
      window.dispatchEvent(new CustomEvent('nautilus-ime-settled', { detail: { inset: value } }));
    }, inset);
    expect(Math.abs((await rect(input)).bottom - (bottom - inset))).toBeLessThan(.1);
    expect((await rect(room)).height).toBe(height);
    if (inset) await expect.poll(() => list.evaluate(node => node.scrollHeight - node.clientHeight - node.scrollTop)).toBeLessThan(2);
    await page.screenshot({ path: output + (inset ? 'room-ime-open.png' : 'room-ime-closed.png') });
  }
  await input.fill('月相觀測\n'.repeat(8));
  await page.getByRole('button', { name: '展开全屏输入' }).click();
  await expect(root).toHaveAttribute('data-test-overlay', 'false');
  expect((await rect(page.getByRole('form', { name: '全屏输入' }))).top).toBe(0);
  await page.getByRole('button', { name: '收起全屏输入' }).click();
  await expect(root).toHaveAttribute('data-test-overlay', 'true');
  await page.mouse.move(190, 230);
  await page.mouse.wheel(0, -3000);
  const back = page.getByRole('button', { name: '返回工作区' });
  await expect(back).toBeInViewport();
  await back.click();
  await expect(root).toHaveAttribute('data-test-overlay', 'false');
  expect(errors).toEqual([]);
});
