import { test, expect, type Page } from '@playwright/test';
import { mkdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { authorize } from './fact-helpers';
test.use({ actionTimeout: 10000 });
const output = resolve('../tmp/chat-controls-check');
async function setup(page: Page) {
  await authorize(page);
  const result = await page.request.put('/api/ai/provider', { data: { display_name: '合成供应商', base_url: process.env.NAUTILUS_E2E_MOCK_PROVIDER_URL, model: 'mock-success', api_key: 'synthetic-controls-key', enabled: true, request_timeout_seconds: 20 } });
  expect(result.ok()).toBeTruthy(); const { provider } = await result.json();
  const added = await page.request.post(`/api/ai/providers/${provider.id}/models/manual`, { data: { model_id: 'mock-python', display_name: 'Python 示例模型' } }); expect(added.ok()).toBeTruthy();
  const prefs = await (await page.request.get('/api/preferences')).json(); expect((await page.request.put('/api/preferences', { data: { ...prefs, show_answer_metrics: false } })).ok()).toBeTruthy();
  await page.reload(); await page.getByRole('navigation', { name: '主导航' }).getByRole('button', { name: '学习室', exact: true }).click(); await page.getByRole('button', { name: '新的学习', exact: false }).click();
  await expect(page.getByLabel('输入学习问题', { exact: true })).toBeEnabled(); return { provider, alternate: (await added.json()).model };
}
async function shot(page: Page, name: string) { mkdirSync(output, { recursive: true }); await page.evaluate(() => document.fonts.ready); await page.screenshot({ path: resolve(output, name+'.png') }); }
async function send(page: Page, text: string) {
  await page.getByLabel('输入学习问题', { exact: true }).fill(text); const accepted = page.waitForResponse(r => /\/conversations\/[^/]+\/messages$/.test(r.url()) && r.request().method() === 'POST');
  await page.getByRole('button', { name: '发送问题', exact: true }).click(); const response = await accepted; expect(response.ok()).toBeTruthy(); const { run } = await response.json();
  await expect.poll(async () => (await (await page.request.get(`/api/ai/conversations/${run.conversation_id}`)).json()).active_run).toBeNull(); await expect(page.getByLabel('输入学习问题', { exact: true })).toBeEnabled(); return run.conversation_id;
}
test('answer info floats; model switch preserves old answers and global settings; footer persists', async ({ page }) => {
  test.setTimeout(60000); await page.setViewportSize({ width: 1280, height: 900 }); const errors: string[] = []; page.on('pageerror', e => errors.push(e.message));
  const { provider, alternate } = await setup(page); const id = await send(page, '请解释 Python 列表负索引'); const answer = page.locator('.ai-message--assistant').last();
  await expect(answer.locator('.model-config-history')).toHaveCount(0); await expect(answer.getByLabel('回答生成信息')).toHaveCount(0);
  const bounds = await page.locator('.scene-composer').boundingBox(); await answer.getByRole('button', { name: '模型配置信息', exact: true }).click();
  const info = page.getByRole('dialog', { name: '模型配置信息', exact: true }); await expect(info).toBeVisible(); await expect(info).toContainText('128 token'); await expect(info).toContainText('cached 64'); await expect(info).toContainText('32 token'); await expect(info).not.toContainText('总等待'); await expect(info).toContainText('来自全局默认');
  expect(await page.locator('.scene-composer').boundingBox()).toEqual(bounds); await shot(page, 'answer-info-desktop'); await page.locator('.room-conversation-title').click(); await expect(info).toHaveCount(0);
  const globalBefore = await (await page.request.get('/api/model-config/global/default')).json(); await page.getByRole('button', { name: '选择对话模型' }).click();
  const picker = page.getByRole('dialog', { name: '选择对话模型' }); await expect(picker).toContainText('合成供应商'); await picker.getByLabel('搜索模型或供应商').fill('Python');
  await expect(picker.getByRole('button', { name: 'Python 示例模型', exact: false })).toBeEnabled(); await shot(page, 'model-picker-desktop'); await picker.getByRole('button', { name: 'Python 示例模型', exact: false }).click(); await expect(picker).toHaveCount(0);
  const changed = await (await page.request.get(`/api/model-config/conversation/${id}`)).json(); expect(changed.override.model).toEqual({ provider_profile_id: provider.id, provider_model_id: alternate.id }); expect((await (await page.request.get('/api/model-config/global/default')).json()).revision).toBe(globalBefore.revision);
  const historical = await (await page.request.get(`/api/ai/conversations/${id}`)).json(); expect(historical.messages.at(-1).model_config.model_id).toBe('mock-success');
  await page.getByRole('navigation', { name: '主导航' }).getByRole('button', { name: '我的', exact: true }).click(); await page.getByRole('button',{name:'设置',exact:true}).click();await page.getByRole('button',{name:'回答显示',exact:true}).click(); await page.getByRole('checkbox', { name: '在每条回答底部显示生成信息' }).check(); await page.getByRole('button', { name: '保存修改', exact: true }).click(); await expect(page.locator('.settings-save')).toHaveCount(0); await page.getByRole('button',{name:'返回上一级设置'}).click();await page.getByRole('button',{name:'返回我的'}).click();
  await page.evaluate(({ id }) => { sessionStorage.setItem('nautilus.ai.learning-room', JSON.stringify({ open: true, contextScope: 'independent', targetId: null, conversationId: id })); }, { id }); await page.reload(); await expect(page.getByLabel('回答生成信息')).toContainText('输入 128 token'); await expect(page.getByRole('button', { name: '选择对话模型' })).toHaveAttribute('title', /Python 示例模型/); expect(errors).toEqual([]);
});
test('touch composer has independent selected tools and white dismissible popovers', async ({ browser }) => {
  test.setTimeout(45000);
  const context = await browser.newContext({ baseURL: 'http://127.0.0.1:5186', viewport: { width: 393, height: 825 }, isMobile: true, hasTouch: true }); const page = await context.newPage(); await setup(page);
  await page.getByRole('button', { name: '选择对话模型' }).click(); const picker = page.getByRole('dialog', { name: '选择对话模型' }); await expect(picker).toBeVisible(); await expect(picker.getByRole('button', { name: 'Python 示例模型', exact: false })).toBeEnabled(); await shot(page, 'model-picker-mobile'); await page.mouse.click(5, 20); await expect(picker).toHaveCount(0);
  await page.getByRole('button', { name: '思考设置', exact: true }).click(); const reasoning = page.getByRole('dialog', { name: '思考设置', exact: true }); await expect(reasoning).toBeVisible(); expect(await reasoning.evaluate(el => getComputedStyle(el).backgroundColor)).toBe('rgb(255, 255, 255)'); await expect(page.getByRole('button', { name: '关闭思考设置' })).toBeHidden(); await page.mouse.click(5, 20); await expect(reasoning).toHaveCount(0);
  const search = page.locator('.scene-composer .search-picker-trigger'); await expect(search).toBeVisible(); await search.click(); const searchPanel = page.getByRole('dialog', { name: '联网搜索选择' }); await expect(searchPanel).toBeVisible(); expect(await searchPanel.evaluate(el => getComputedStyle(el).backgroundColor)).toBe('rgb(255, 255, 255)'); await expect(page.getByRole('button', { name: '关闭搜索选择' })).toBeHidden(); await shot(page, 'search-mobile'); await searchPanel.getByRole('button', { name: /外部服务/ }).click(); await page.mouse.click(5, 20); await expect(searchPanel).toHaveCount(0); await expect(search).toHaveClass(/is-active/);
  const materials = page.getByRole('button', { name: '本次对话资料', exact: true }); await expect(materials).toBeVisible(); await materials.click(); await expect(materials).toHaveAttribute('aria-expanded', 'true'); await page.mouse.click(5, 20); await expect(materials).toHaveAttribute('aria-expanded', 'false');
  await page.getByRole('button', { name: '添加图片或文件' }).click(); await page.getByLabel('选择上传文件').setInputFiles({ name: 'reference.txt', mimeType: 'text/plain', buffer: Buffer.from('Synthetic reference') }); await expect(materials).toHaveAttribute('aria-pressed', 'true'); await shot(page, 'composer-mobile'); expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
  const composer = await page.locator('.scene-composer').boundingBox(), nav = await page.getByRole('navigation', { name: '主导航' }).boundingBox(); expect(composer!.y + composer!.height).toBeLessThan(nav!.y); await context.close();
});
