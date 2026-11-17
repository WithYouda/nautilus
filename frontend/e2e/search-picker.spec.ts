import { expect, test, type Page } from '@playwright/test';
import { mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { authorize } from './fact-helpers';

const out = fileURLToPath(new URL('../../tmp/search-settings-v20', import.meta.url));
const pickerOf = (page: Page) => page.getByRole('dialog', { name: '联网搜索选择', exact: true });
const managerOf = (page: Page) => page.getByRole('dialog', { name: '联网搜索设置', exact: true });
async function setup(page: Page, withDeepSeek = false) {
  await page.setViewportSize({ width: 390, height: 844 });
  await authorize(page);
  expect((await page.request.put('/api/ai/provider', { data: {
    display_name: '合成搜索界面检查', base_url: process.env.NAUTILUS_E2E_MOCK_PROVIDER_URL,
    model: 'mock-success', api_key: 'synthetic-search-key', api_protocol: 'openai_responses', enabled: true, request_timeout_seconds: 15,
  } })).ok()).toBeTruthy();
  const before = await (await page.request.get('/api/search/settings')).json();
  expect((await page.request.put('/api/search/settings', { data: { ...before,
    services: [...(withDeepSeek ? [{id: 'deepseek-ui', kind: 'deepseek', name: 'DeepSeek', options: {}}] : []), { id: 'bing-ui-check', kind: 'bing', name: 'Bing', options: { language: 'ja-JP' } },
      { id: 'exa-ui-check', kind: 'exa', name: 'Exa', options: {}, secret_updates: { api_key: 'synthetic-exa-key' } }],
    selected_service_id: 'bing-ui-check',
  } })).ok()).toBeTruthy();
  const created = await page.request.post('/api/ai/conversations', { data: { title: `搜索界面检查 ${Date.now()}`, context_scope: 'independent' } });
  expect(created.ok()).toBeTruthy();
  const { conversation } = await created.json();
  await page.reload();
  await page.getByRole('navigation', { name: '主导航' }).getByRole('button', { name: '学习室', exact: true }).click();
  await page.locator('.hub-list button').filter({ hasText: conversation.title }).first().click();
  await expect(page.getByLabel('输入学习问题', { exact: true })).toBeEnabled();
  mkdirSync(out, { recursive: true });
  await page.getByRole('button', { name: '更多输入功能', exact: true }).click();
  await page.getByRole('button', { name: /^联网搜索：/ }).click();
  await expect(pickerOf(page)).toBeVisible();
  return conversation.id as string;
}
async function mode(page: Page, label: string) {
  const button = pickerOf(page).locator('.search-picker-options>button').filter({ hasText: label });
  await button.click(); await expect(button).toHaveClass('is-active'); await expect(button).toBeEnabled();
  await expect(pickerOf(page)).toBeVisible();
}
async function fit(page: Page, dialog: ReturnType<typeof pickerOf>) {
  expect(await dialog.evaluate(n => n.scrollWidth <= n.clientWidth + 1)).toBe(true);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
}

test('search choices remain open through persisted saves; nested exits and frozen locale retain the draft', async ({ page }) => {
  test.setTimeout(90000); const errors: string[] = []; page.on('pageerror', e => errors.push(e.message));
  const id = await setup(page), picker = pickerOf(page);
  // This is an existing conversation: the pending PUT temporarily disables its controls.
  const read = async () => (await page.request.get(`/api/conversation-state/conversation/${id}`)).json();
  await mode(page, '外部服务');
  await picker.getByRole('button', { name: 'Exa', exact: true }).click();
  await expect.poll(async () => (await read()).search_override?.service_id).toBe('exa-ui-check');
  await expect(picker).toBeVisible();
  await picker.getByRole('button', { name: /^高级参数/ }).click();
  const type = picker.getByRole('combobox', { name: '搜索类型' });
  await type.click(); await page.getByRole('option', { name: 'deep', exact: true }).click(); await expect(type).toBeEnabled();
  await expect.poll(async () => (await read()).search_override?.parameters?.type).toBe('deep');
  await expect(picker.getByText('指定检索词')).toHaveCount(0);
  await picker.locator('.search-disclosure').filter({ has: page.getByRole('button', { name: /^高级参数/ }) }).getByRole('button', { name: /^高级参数/ }).click();
  await picker.evaluate(n => { n.scrollTop = 0; });
  await picker.evaluate(n => Promise.all(n.getAnimations({ subtree: true }).map(a => a.finished.catch(() => {}))));
  await page.screenshot({ path: `${out}/picker-390.png` }); await fit(page, picker);
  await expect(picker.locator('.search-mode-hero h3')).toHaveText('外部服务');
  await expect(picker.locator('.search-mode-hero h3')).toHaveCSS('color', 'rgb(25, 25, 29)');
  await expect(picker.locator('.search-mode-art')).toBeVisible();
  await expect(picker.getByText('当前联网方式', { exact: true })).toHaveCount(0);
  await expect(picker.locator('.search-mode-hint')).toHaveCount(0);
  await mode(page, '关闭'); await mode(page, '模型内置');
  await expect(picker.locator('.search-model-monogram')).toBeVisible();
  await page.screenshot({ path: `${out}/native-mode-390.png`, animations: 'disabled' });
  await mode(page, '外部服务');
  await page.setViewportSize({ width: 360, height: 760 }); await fit(page, picker);
  await page.screenshot({ path: `${out}/picker-360.png`, animations: 'disabled' });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect.poll(async () => (await read()).search_override?.parameters?.type).toBe('deep');
  await picker.getByRole('button', { name: 'Bing', exact: true }).click();
  await expect.poll(async () => (await read()).search_override?.service_id).toBe('bing-ui-check');
  expect((await read()).search_override.parameters).toBeUndefined();
  await picker.getByRole('button', { name: '恢复默认联网方式', exact: true }).click();
  await expect.poll(async () => (await read()).search_override).toBeNull();
  await expect(picker).toBeVisible(); await mode(page, '外部服务');
  // Back goes one layer; rapid subsequent Escape must not be swallowed by the exit animation.
  await picker.getByRole('button', { name: '返回更多功能' }).click();
  const more = page.getByRole('dialog', { name: '更多输入功能', exact: true });
  await expect(more).not.toHaveAttribute('inert'); await page.keyboard.press('Escape');
  await expect(more).toHaveCount(0); await expect(picker).toHaveCount(0);
  await page.getByRole('button', { name: '更多输入功能', exact: true }).click();
  await more.getByRole('button', { name: /^联网搜索：/ }).click();
  await picker.evaluate(n => Promise.all(n.getAnimations({ subtree: true }).map(a => a.finished.catch(() => {}))));
  const box = (await picker.boundingBox())!; await page.mouse.click(10, box.y - 18);
  await expect(picker).toHaveCount(0); await expect(more).not.toHaveAttribute('inert'); await page.keyboard.press('Escape');
  const input = page.getByLabel('输入学习问题', { exact: true }); await input.fill('合成搜索请求检查');
  const requests: Array<{search: {ui_locale?: string}}> = [];
  await page.route('**/api/ai/conversations/*/messages', async route => { requests.push(route.request().postDataJSON()); await route.fulfill({ status: 503, json: { detail: 'synthetic send failure' } }); });
  await page.getByRole('button', { name: '发送问题', exact: true }).click();
  await expect.poll(() => requests.length).toBe(1); expect(requests[0].search.ui_locale).toBe('zh-CN');
  await expect(input).toBeEnabled(); await expect(input).toHaveValue('合成搜索请求检查');
  await page.evaluate(() => { document.documentElement.lang = 'en-US'; });
  await page.getByRole('button', { name: '发送问题', exact: true }).click();
  await expect.poll(() => requests.length).toBe(2); expect(requests[1].search).toEqual(requests[0].search);
  expect((await read()).search_override.ui_locale).toBeUndefined(); expect(errors).toEqual([]);
});

test('search settings deep link preserves all services, configuration, secrets, tests and nested return', async ({ page }) => {
  test.setTimeout(90000); const errors: string[] = []; page.on('pageerror', e => errors.push(e.message)); await setup(page);
  await pickerOf(page).getByRole('button', { name: '搜索设置' }).click();
  const manager = managerOf(page);
  await expect(manager.getByRole('heading', { name: '联网搜索', exact: true })).toBeVisible();
  await expect(page.getByRole('dialog', { name: '设置', exact: true })).toHaveCount(0);
  await expect(manager).toHaveCSS('background-color', 'rgb(255, 255, 255)');
  await expect(manager.locator('.search-service-card')).toHaveCount(2);
  await manager.evaluate(n => Promise.all(n.getAnimations({ subtree: true }).map(a => a.finished.catch(() => {}))));
  await page.screenshot({ path: `${out}/manager-390.png` });
  await manager.getByRole('button', { name: '添加搜索服务', exact: true }).click();
  const add = page.getByRole('dialog', { name: '添加搜索服务', exact: true });
  const catalog = await (await page.request.get('/api/search/catalog')).json();
  expect(catalog).toHaveLength(20); await expect(add.getByRole('radio')).toHaveCount(20);
  expect(await add.getByRole('radio').evaluateAll(nodes => nodes.map(n => n.querySelector('strong')?.textContent))).toEqual(catalog.map((item: {label: string}) => item.label));
  await add.getByRole('radio', { name: /^Custom JS/ }).click();
  await page.screenshot({ path: `${out}/add-390.png` });
  await add.getByRole('button', { name: '添加', exact: true }).click();
  await expect(add).toHaveCount(0);
  await manager.getByRole('textbox', { name: '显示名称', exact: true }).fill('本地合成搜索');
  await manager.getByRole('textbox', { name: '搜索脚本', exact: true }).fill('async function search(query,maxResults){return {items:[{title:query,url:"https://example.com",text:"合成来源"}]}}');
  await manager.getByRole('switch', { name: '默认外部服务' }).click();
  await manager.getByRole('button', { name: /^连接测试/ }).click();
  await manager.getByRole('textbox', { name: '搜索测试查询' }).fill('公开合成查询');
  const tested = page.waitForResponse(r => r.url().endsWith('/api/search/test') && r.request().method() === 'POST');
  await manager.getByRole('button', { name: '测试搜索', exact: true }).click();
  const result = await tested; expect(result.request().postDataJSON().ui_locale).toBe('zh-CN'); expect((await result.json()).ok).toBe(true);
  await manager.getByRole('button', { name: '保存设置', exact: true }).click();
  await expect(manager.getByRole('status')).toHaveText('设置已保存');
  await expect(manager).toBeVisible();
  await manager.getByRole('button', { name: '返回搜索服务列表' }).click();
  await expect(manager.locator('.search-service-card')).toHaveCount(3);
  await manager.getByRole('button', { name: '排序', exact: true }).click();
  await manager.getByRole('button', { name: '下移本地合成搜索' }).click();
  await manager.getByRole('button', { name: '完成排序' }).click();
  await manager.locator('.search-service-select').filter({ hasText: 'Exa' }).click();
  await expect(manager.getByLabel('API 密钥', { exact: true })).toHaveValue('');
  await expect(manager.getByLabel('API 密钥', { exact: true })).toHaveAttribute('placeholder', /已保存/);
  await manager.getByRole('textbox', { name: '显示名称', exact: true }).fill('Exa 保留密钥');
  await page.screenshot({ path: `${out}/config-390.png` });
  await manager.getByRole('button', { name: '保存设置', exact: true }).click();
  await expect(manager.getByRole('status')).toHaveText('设置已保存');
  const saved = await (await page.request.get('/api/search/settings')).json();
  expect(saved.services.map((row: {kind: string}) => row.kind)).toEqual(['bing', 'custom_js', 'exa']);
  expect(saved.services[2].has_secrets.api_key).toBe(true); expect(JSON.stringify(saved)).not.toContain('synthetic-exa-key');
  for (const width of [360, 1280]) { await page.setViewportSize({ width, height: width === 360 ? 620 : 900 }); await fit(page, manager); }
  await page.screenshot({ path: `${out}/config-wide.png` });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.keyboard.press('Escape'); await expect(manager.locator('.search-service-card')).toHaveCount(3);
  await manager.locator('.search-service-select').filter({ hasText: 'Bing' }).click();
  await expect(manager.getByText('跟随界面语言')).toBeVisible(); await expect(manager.getByText('中文（中国）', { exact: true })).toBeVisible();
  await expect(manager.getByRole('textbox', { name: '首选语言' })).toHaveCount(0);
  await page.keyboard.press('Escape'); await page.keyboard.press('Escape');
  await expect(manager).toHaveCount(0); await expect(pickerOf(page)).toBeVisible();
  await expect(pickerOf(page)).not.toHaveAttribute('inert'); await page.keyboard.press('Escape'); await page.keyboard.press('Escape');
  await expect(page.getByLabel('输入学习问题', { exact: true })).toBeEnabled(); expect(errors).toEqual([]);
});

test('search saves keep the background still and DeepSeek choices open in place', async ({ page }) => {
  const id = await setup(page, true), picker = pickerOf(page);
  const input = page.locator('#ai-learning-question');
  const original = await input.getAttribute('placeholder');
  const parent = page.locator('.composer-more-drawer').getByRole('button', { name: /^联网搜索：/ ,includeHidden: true});
  const originalLabel = await parent.getAttribute('aria-label');
  const initialDocument = await page.evaluate(() => performance.timeOrigin);
  let release!: () => void;
  const wait = new Promise<void>(resolve => { release = resolve; });
  await page.route('**/api/conversation-state/conversation/' + id, async route => {
    if (route.request().method() === 'PUT') await wait;
    await route.continue();
  });
  const writing = page.waitForRequest(r => r.method()==='PUT' && r.url().endsWith('/'+id));
  await picker.getByRole('button', { name: '外部服务',exact:true }).click();
  await writing;
  try {
    await expect(input).toBeEnabled();
    await expect(input).toHaveAttribute('placeholder', original!);
    await expect(parent).toHaveAttribute('aria-label', originalLabel!);
  } finally { release(); }
  await picker.getByRole('button',{name:'DeepSeek',exact:true}).click();
  await picker.getByRole('button',{name:/^高级参数/}).click();
  const choice = picker.getByRole('combobox',{name:'包含网页正文'});
  await choice.click();
  await expect(page.getByRole('listbox',{name:'包含网页正文'})).toBeVisible();
  await page.getByRole('option',{name:'是',exact:true}).click();
  await expect(choice).toHaveText('是');
  await expect(picker.getByText('指定检索词')).toHaveCount(0);
  await expect(page.locator('.scene-composer-toolbar .active-search-button')).toHaveCount(0);
  await expect.poll(async()=> (await (await page.request.get('/api/conversation-state/conversation/'+id)).json()).search_override?.parameters?.need_content).toBe(true);
  await choice.click();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('listbox')).toHaveCount(0);
  await expect(picker).toBeVisible();
  await picker.getByRole('button',{name:'搜索设置'}).click();
  const manager = managerOf(page);
  await manager.getByRole('button',{name:'添加搜索服务',exact:true}).click();
  await expect(page.getByRole('dialog',{name:'添加搜索服务'})).toBeVisible();
  await expect(page.locator('.search-add-layer')).toHaveCSS('backdrop-filter','none');
  await expect(page.locator('.search-management-layer .search-settings-dialog')).toHaveCSS('filter','none');
  expect(await page.evaluate(()=>performance.timeOrigin)).toBe(initialDocument);
});
