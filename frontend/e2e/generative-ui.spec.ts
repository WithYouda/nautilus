import { expect, test, type Page } from '@playwright/test';
import { mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { authorize } from './fact-helpers';

const out = fileURLToPath(new URL('../../tmp/openintelligentui-integration/browser', import.meta.url));
async function setup(page: Page) {
  await page.setViewportSize({ width: 390, height: 844 });
  await authorize(page);
  const config = await (await page.request.get('/api/generative-ui')).json();
  if (config.mode !== 'model' || config.key_configured) expect((await page.request.put('/api/generative-ui', { data: { mode: 'model', revision: config.revision, clear_api_key: true } })).ok()).toBeTruthy();
  expect((await page.request.put('/api/ai/provider', { data: { display_name: '生成交互合成检查',
    base_url: process.env.NAUTILUS_E2E_MOCK_PROVIDER_URL, model: 'mock-generative', api_key: 'synthetic-generative-key',
    api_protocol: 'openai_compatible', enabled: true, request_timeout_seconds: 25 } })).ok()).toBeTruthy();
  const { conversation } = await (await page.request.post('/api/ai/conversations', { data: { title: `动态交互检查 ${Date.now()}`, context_scope: 'independent' } })).json();
  await page.reload();
  await page.getByRole('navigation', { name: '主导航' }).getByRole('button', { name: '学习室', exact: true }).click();
  await page.locator('.hub-list button').filter({ hasText: conversation.title }).click();
  await expect(page.getByLabel('输入学习问题', { exact: true })).toBeEnabled();
  mkdirSync(out, { recursive: true });
  return conversation.id as string;
}
async function send(page: Page, content: string) {
  await page.getByLabel('输入学习问题', { exact: true }).fill(content);
  await page.getByRole('button', { name: '发送问题', exact: true }).click();
  await expect(page.getByRole('button', { name: '取消生成', exact: true })).toHaveCount(0, { timeout: 30000 });
  await expect(page.getByLabel('输入学习问题', { exact: true })).toBeEnabled();
}

test('generated board operates immediately, preserves drafts, coordinates input and sends a bound followup', async ({ page }) => {
  test.setTimeout(120000);
  const errors: string[] = []; page.on('pageerror', error => errors.push(error.message));
  const id = await setup(page);
  await send(page, '三角形内角和是多少？');
  await expect(page.locator('.ai-message--assistant').last()).toContainText('180°');
  await expect(page.getByRole('button', { name: '做个交互演示', exact: true })).toHaveCount(0);
  await send(page, '[generated:input-check] 做一个带备注输入的棋盘，用于验证输入联动。');
  const widget = page.frameLocator('.generative-widget iframe').last();
  await expect(widget.getByRole('gridcell')).toHaveCount(64);
  await expect(page.getByRole('textbox', { name: '我的预测' })).toHaveCount(0);
  await widget.getByRole('gridcell', { name: '第 1 行，第 1 列', exact: true }).click();
  await expect(widget.locator('#board-status')).toHaveText('已放置 1 枚棋子');
  await widget.getByRole('gridcell', { name: '第 2 行，第 2 列', exact: true }).click();
  await expect(widget.locator('#board-status')).toHaveText('已放置 2 枚棋子');
  await widget.getByRole('button', { name: '撤销', exact: true }).click();
  await expect(widget.locator('#board-status')).toHaveText('已放置 1 枚棋子');
  await widget.getByRole('gridcell', { name: '第 3 行，第 3 列', exact: true }).click();
  const composer = page.getByLabel('输入学习问题', { exact: true });
  await composer.fill('保留原学习室草稿。');
  const slot = page.locator('.embedded-composer-slot').last();
  const shown = await slot.evaluate(node => node.getBoundingClientRect().height);
  await widget.getByRole('textbox', { name: '备注', exact: true }).fill('棋盘备注保留。');
  await expect(slot).toHaveClass(/is-hidden/);
  await expect.poll(() => slot.evaluate(node => node.getBoundingClientRect().height)).toBeLessThan(1);
  expect(shown).toBeGreaterThan(70);
  await page.screenshot({ path: `${out}/board-edit-390.png` });
  await widget.getByRole('heading', { name: '棋盘探索' }).click();
  await expect(slot).not.toHaveClass(/is-hidden/);
  await expect.poll(() => slot.evaluate(node => node.getBoundingClientRect().height)).toBeGreaterThan(70);
  await expect(composer).toHaveValue('保留原学习室草稿。');
  await page.screenshot({ path: `${out}/board-390.png` });
  await page.reload();
  await expect(widget.locator('#board-status')).toHaveText('已放置 2 枚棋子');
  await expect(widget.getByRole('textbox', { name: '备注', exact: true })).toHaveValue('棋盘备注保留。');
  await expect(composer).toHaveValue('保留原学习室草稿。');
  await widget.getByRole('button', { name: '讨论这次摆放', exact: true }).click();
  await expect(page.locator('.ai-message--assistant').last()).toContainText('共 2 枚棋子');
  await expect(composer).toHaveValue('保留原学习室草稿。');
  const data = await (await page.request.get('/api/ai/conversations/' + id)).json();
  const records = data.messages.filter((m: { interactive_attempt?: { version: number } }) => m.interactive_attempt?.version === 2);
  expect(records).toHaveLength(1);
  expect(records[0].interactive_attempt.state.state.moves).toEqual([{ cell: 0, color: 'black' }, { cell: 18, color: 'white' }]);
  await page.setViewportSize({ width: 1280, height: 900 });
  await expect(widget.getByRole('gridcell')).toHaveCount(64);
  await page.locator('.generative-widget').scrollIntoViewIfNeeded();
  await page.screenshot({ path: `${out}/board-1280.png` });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  expect(errors).toEqual([]);
});

test('Jev settings survive reopening and bundled D3 works without external resource access', async ({ page }) => {
  const id = await setup(page);
  await page.getByRole('button', { name: '返回工作区', exact: true }).click();
  await page.getByRole('navigation', { name: '主导航' }).getByRole('button', { name: '我的', exact: true }).click();
  await page.getByRole('button').filter({ hasText: '学习偏好与人格' }).click();
  const settings = page.locator('#generative-ui-settings');
  await settings.scrollIntoViewIfNeeded();
  await settings.getByRole('radio', { name: /Jev 决策服务/ }).check();
  await settings.getByLabel('Jev API 密钥', { exact: true }).fill('synthetic-jevv23-key');
  await page.getByRole('button', { name: '保存默认设置', exact: true }).click();
  await expect(settings.getByText('Jev API 密钥 · 已保存', { exact: true })).toBeVisible();
  const saved = await (await page.request.get('/api/generative-ui')).json();
  expect(saved).toMatchObject({ mode: 'jev', key_configured: true });
  expect(JSON.stringify(saved)).not.toContain('synthetic-jevv23-key');
  await page.getByRole('button', { name: '关闭设置', exact: true }).click();
  await page.getByRole('button').filter({ hasText: '学习偏好与人格' }).click();
  await settings.scrollIntoViewIfNeeded();
  await expect(settings.getByRole('radio', { name: /Jev 决策服务/ })).toBeChecked();
  await expect(settings.locator('input[type=password]')).toBeEmpty();
  await settings.getByRole('radio', { name: /当前对话模型/ }).check();
  await page.getByRole('button', { name: '保存默认设置', exact: true }).click();
  await expect.poll(async () => (await (await page.request.get('/api/generative-ui')).json()).mode).toBe('model');
  await page.getByRole('button', { name: '关闭设置', exact: true }).click();
  const detail = await (await page.request.get('/api/ai/conversations/' + id)).json();
  await page.getByRole('navigation', { name: '主导航' }).getByRole('button', { name: '学习室', exact: true }).click();
  await page.locator('.hub-list button').filter({ hasText: detail.conversation.title }).click();
  await send(page, '[generated:plot] 用交互曲线演示平方函数。');
  const widget = page.frameLocator('.generative-widget iframe').last();
  await expect(widget.locator('#loaded')).toHaveText('已绘制 11 个采样点');
  await expect(widget.locator('svg path')).toHaveCount(1);
  expect(await widget.locator('svg path').getAttribute('d')).toMatch(/^M/);
});

test('opaque frame cannot access host data, send automatic prompts or mutate RPC prototypes', async ({ page }) => {
  const errors: string[] = []; page.on('pageerror', error => errors.push(error.message));
  const id = await setup(page);
  await send(page, '[generated:input-check] 做一个带备注输入的棋盘，用于验证隔离和保存边界。');
  const frame = page.frameLocator('.generative-widget iframe').last();
  await expect(frame.getByRole('gridcell')).toHaveCount(64);
  const result = await frame.locator('body').evaluate(async () => {
    const test = async (action: () => unknown) => { try { await action(); return false; } catch { return true; } };
    const target = window as unknown as { Websandbox: { connection: { remote: { sendPrompt: (args: { text: string }) => Promise<unknown> } } } };
    const violations: string[] = [];
    document.addEventListener('securitypolicyviolation', event => violations.push(event.effectiveDirective));
    const parentBlocked = await test(() => parent.document.body.innerHTML);
    const storageBlocked = await test(() => localStorage.getItem('nautilus.device-draft:test'));
    const networkBlocked = await test(() => fetch('https://example.com/should-not-leave-widget'));
    const automaticPromptBlocked = await test(() => target.Websandbox.connection.remote.sendPrompt({ text: 'unexpected automatic request' }));
    parent.postMessage({ type: 'set-interface', callId: 'bad', apiMethods: ['__proto__.oguiPolluted'] }, '*');
    parent.postMessage({ type: 'message', callId: 'bad2', methodName: 'sendPrompt.constructor', arguments: ['return window'] }, '*');
    parent.postMessage({ type: 'response', callId: '__proto__', success: true, result: {} }, '*');
    await new Promise(resolve => setTimeout(resolve, 0));
    return { parentBlocked, storageBlocked, networkBlocked, automaticPromptBlocked, networkPolicyApplied: violations.includes('connect-src') };
  });
  expect(result).toEqual({ parentBlocked: true, storageBlocked: true, networkBlocked: true, automaticPromptBlocked: true, networkPolicyApplied: true });
  expect(await page.evaluate(() => Object.hasOwn(Object.prototype, 'oguiPolluted'))).toBe(false);
  const data = await (await page.request.get('/api/ai/conversations/' + id)).json();
  expect(data.messages.filter((m: { role: string }) => m.role === 'user')).toHaveLength(1);
  await frame.getByRole('textbox', { name: '备注', exact: true }).fill('x'.repeat(40000));
  await expect(page.getByRole('alert')).toContainText('尚未保存');
  await frame.getByRole('textbox', { name: '备注', exact: true }).fill('恢复到可保存的长度。');
  await expect(page.getByRole('alert')).toHaveCount(0);
  let externalRequests = 0;
  await page.route('https://example.com/widget-navigation*', route => { externalRequests++; return route.fulfill({ body: 'unexpected' }); });
  await frame.locator('body').evaluate(() => { location.href = 'https://example.com/widget-navigation'; });
  await expect.poll(() => page.frames().some(f => f.url().startsWith('chrome-error://'))).toBe(true);
  expect(externalRequests).toBe(0);
  expect(errors).toEqual([]);
});
