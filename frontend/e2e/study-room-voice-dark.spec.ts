import { expect, test, type Locator, type Page } from '@playwright/test';
import { authorize } from './fact-helpers';

test.use({ viewport: { width: 393, height: 873 }, hasTouch: true });
const output = '../tmp/verify-20261202-room/';
const bounds = (element: Locator) => element.evaluate(el => el.getBoundingClientRect().toJSON() as DOMRect);

async function voiceEvent(page: Page, type: string, detail: { text?: string; level?: number } = {}) {
  await page.evaluate(payload => window.dispatchEvent(new CustomEvent('nautilus-voice', { detail: payload })), { type, ...detail });
}

test('黑夜思考、输入浮层与可撤销的语音发送', async ({ page }) => {
  test.setTimeout(75000);
  await page.addInitScript(() => {
    localStorage.setItem('nautilus.ui.theme', 'night');
    window.NautilusVoice = {
      available: true,
      start() { document.documentElement.dataset.recording = 'true'; },
      stop() { document.documentElement.dataset.recording = 'stopping'; },
      cancel() { delete document.documentElement.dataset.recording; },
      openSettings() {},
    };
  });
  await authorize(page);
  const provider = await page.request.put('/api/ai/provider', { data: {
    display_name: '物理课堂', base_url: process.env.NAUTILUS_E2E_MOCK_PROVIDER_URL, model: 'mock-success',
    api_key: 'fixture', enabled: true, api_protocol: 'openai_compatible',
  } });
  expect(provider.ok()).toBeTruthy();
  const title = '单摆周期公式推导';
  const { conversation } = await (await page.request.post('/api/ai/conversations', { data: { title, context_scope: 'independent' } })).json();
  const url = '/api/ai/conversations/' + conversation.id;
  const seed = await page.request.post(url + '/messages', { data: { content: '帮我查一下单摆的小角度近似。', client_message_id: 'pendulum-test' } });
  expect(seed.ok()).toBeTruthy();
  const { run } = await seed.json();
  await expect.poll(async () => (await (await page.request.get(url)).json()).active_run).toBeNull();
  const sourceUrl = 'https://physics.example.test/period';
  const search = { mode: 'native', status: 'succeeded', query: '单摆周期 小角度近似',
    items: [{ title: '单摆周期与小角度近似', url: sourceUrl }] };
  await page.route('**/api/search/page-preview?*', route => route.fulfill({ json: { url: sourceUrl, site_name: '物理课堂' } }));
  await page.route('**' + url, async route => {
    if (route.request().method() !== 'GET') { await route.continue(); return; }
    try {
      const data = await (await route.fetch()).json();
      const answer = data.messages.find((m: { id: string }) => m.id === run.response_message_id);
      if (answer) {
        answer.content = '摆角足够小时，单摆可以近似看作简谐振动。';
        answer.search_trace = search;
        answer.generation_trace = { version: 1, status: 'succeeded', elapsed_ms: 1500, parts: [
          { type: 'tool', id: 'search', name: 'native_search', status: 'succeeded', duration_ms: 1250, result: search },
          { type: 'text', id: 'text', status: 'succeeded', duration_ms: 250, text: answer.content },
        ] };
      }
      await route.fulfill({ json: data });
    } catch { /* ignore in-flight teardown fetches */ }
  });
  await page.reload();
  let releaseHub!: () => void;
  const held = new Promise<void>(resolve => { releaseHub = resolve; });
  await page.route('**/assets/ConversationHub-*.js', async route => { await held; await route.continue(); });
  try {
    await page.getByRole('navigation', { name: '主导航' }).getByRole('button', { name: '学习室', exact: true }).click();
    await expect(page.locator('.workspace-route-loading')).toBeVisible();
    await expect(page.locator('.workspace-route-loading')).toHaveCSS('border-top-color', 'rgb(143, 198, 235)');
    await expect(page.locator('.formal-workspace')).toHaveCSS('background-color', 'rgb(15, 23, 34)');
  } finally { releaseHub(); }
  await page.locator('[data-open-chat]').filter({ hasText: title }).click();
  await expect(page.locator('html')).toHaveAttribute('data-nautilus-theme', 'night');
  await page.locator('.study-process-head').click();
  const expected = [
    ['.study-process', 'rgb(23, 35, 51)'], ['.study-process-head', 'rgb(23, 35, 51)'],
    ['.study-source-card', 'rgb(28, 42, 60)'],
  ];
  for (const [selector, color] of expected) {
    await expect(page.locator(selector)).toBeVisible();
    await expect(page.locator(selector)).toHaveCSS('background-color', color);
  }
  await page.getByRole('button', { name: '更多回答操作' }).click();
  await expect(page.locator('.answer-sources-menu')).toHaveCSS('background-color', 'rgb(26, 40, 58)');
  await page.screenshot({ path: output + 'dark-process.png' });
  await page.keyboard.press('Escape');

  const shell = page.locator('.composer-shell');
  const plus = shell.getByRole('button', { name: '更多输入功能' });
  const mic = shell.locator('.voice-mic-btn');
  const send = shell.locator('.scene-send');
  expect((await bounds(plus)).width).toBe(34);
  expect((await bounds(plus)).right).toBeLessThanOrEqual((await bounds(shell.locator('.conversation-model-trigger'))).left);
  expect((await bounds(mic)).right).toBeLessThanOrEqual((await bounds(send)).left);
  const popover = shell.locator('.composer-plus-popover');
  await plus.click();
  await expect(popover).toBeVisible();
  for (const name of ['拍照','图片','文件','本次对话资料','已上传']) {
    await expect(popover.getByRole('button', { name, exact: true })).toBeVisible();
  }
  await expect(popover.getByRole('button', { name: /^联网搜索/ })).toBeVisible();
  await expect(popover).toHaveCSS('background-color','rgb(24, 37, 54)');
  await expect.poll(async () => Math.abs((await bounds(popover)).width - 244)).toBeLessThan(1);
  expect(Math.abs((await bounds(popover)).bottom - (await bounds(shell)).bottom)).toBeLessThanOrEqual(2);
  await page.screenshot({ path: output + 'dark-plus-popover.png' });
  await popover.getByRole('button', { name: /^联网搜索/ }).click();
  await expect(page.getByRole('dialog', { name: '联网搜索选择' })).toBeVisible();
  await expect(popover).toBeHidden();
  await page.getByRole('button', { name: '返回更多功能' }).click();
  await popover.getByRole('button', { name: '本次对话资料' }).click();
  await expect(page.getByRole('dialog', { name: '本对话资料' })).toBeVisible();
  await page.getByRole('button', { name: '收起本对话资料' }).click();

  await expect(page.locator('.composer-drawer-layer')).toHaveCount(0);
  await page.evaluate(() => { document.documentElement.dataset.nautilusTheme = 'day'; });
  await expect(popover).toHaveCSS('background-color','rgb(255, 255, 255)');
  await expect.poll(async () => Math.abs((await bounds(popover)).width - 244)).toBeLessThan(1);
  await page.screenshot({ path: output + 'day-plus-popover.png' });
  await page.mouse.click(375, 130);
  await expect(popover).toBeHidden();
  await plus.click();
  await page.keyboard.press('Escape');
  await expect(popover).toBeHidden();

  const input = page.getByLabel('输入学习问题', { exact: true });
  await plus.click();
  const picker = page.waitForEvent('filechooser');
  await popover.getByRole('button', { name: '文件', exact: true }).click();
  await (await picker).setFiles({ name: '周期.txt', mimeType: 'text/plain', buffer: Buffer.from('单摆周期') });
  const cards = shell.getByLabel('待发送附件');
  await expect(cards).toContainText('周期.txt');
  expect((await bounds(cards)).bottom).toBeLessThanOrEqual((await bounds(input)).top);
  await cards.getByRole('button', { name: '移除附件：周期.txt' }).click();
  await expect(cards).toHaveCount(0);

  const posts: string[] = [];
  page.on('request', r => { if (r.url().endsWith(url + '/messages') && r.method() === 'POST') posts.push(r.postDataJSON().content); });
  await input.fill('继续');
  await mic.click();
  await expect(page.locator('html')).toHaveAttribute('data-recording', 'true');
  await voiceEvent(page, 'ready');
  await voiceEvent(page, 'level', { level: .95 });
  await voiceEvent(page, 'partial', { text: '推导' });
  await expect(input).toHaveValue('继续推导');
  await expect(shell.locator('.voice-strip')).toContainText('正在听…');
  await page.screenshot({ path: output + 'voice-listening.png' });
  await voiceEvent(page, 'final', { text: '推导周期' });
  const strip = shell.locator('.voice-strip');
  await expect(strip).toContainText('即将发送');
  await page.screenshot({ path: output + 'voice-countdown.png' });
  await strip.click();
  await expect(input).toHaveValue('继续推导周期');
  await expect(strip).toHaveCount(0);
  await page.waitForTimeout(1550);
  expect(posts).toEqual([]);

  await mic.click();
  await voiceEvent(page, 'final', { text: '公式' });
  await input.fill('derive');
  await expect(strip).toHaveCount(0);
  await mic.click();
  const started = Date.now();
  await voiceEvent(page, 'final', { text: 'period' });
  await expect(input).toHaveValue('derive period');
  await expect.poll(() => posts).toEqual(['derive period']);
  expect(Date.now() - started).toBeGreaterThanOrEqual(1450);
  await expect(page.locator('.ai-user-bubble').last()).toContainText('derive period');
});
