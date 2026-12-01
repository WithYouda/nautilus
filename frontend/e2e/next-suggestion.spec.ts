import { expect, test } from '@playwright/test';
import { mkdirSync } from 'node:fs';
import { authorize } from './fact-helpers';
const suggestion = '我想试着解释一下 words[-2] 的含义。';
test('global auxiliary models and editable cached suggestions work in the real room', async ({ page }) => {
  test.setTimeout(90000);
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.setViewportSize({ width: 412, height: 915 });
  await authorize(page);
  const { provider } = await (await page.request.put('/api/ai/provider', { data: {
    display_name: '辅助功能验证', base_url: process.env.NAUTILUS_E2E_MOCK_PROVIDER_URL,
    model: 'mock-python', api_key: 'synthetic-aux-key', enabled: true, request_timeout_seconds: 20,
  } })).json();
  const { model } = await (await page.request.post(`/api/ai/providers/${provider.id}/models/manual`, { data: { model_id: 'mock-success', display_name: '建议专用模型' } })).json();
  await page.reload();
  await page.getByRole('navigation', { name: '主导航' }).getByRole('button', { name: '我的', exact: true }).click();
  await page.getByRole('button',{name:'设置',exact:true}).click();await page.getByRole('button',{name:'默认模型和提示词',exact:true}).click();
  const settings = page.getByRole('dialog', { name: '默认模型和提示词', exact: true });
  await expect(settings.getByLabel('建议生成模型')).toHaveText('跟随当前对话模型');
  await expect(settings.getByLabel('标题生成模型')).toHaveText('跟随当前对话模型');
  await settings.getByLabel('建议生成模型').click();await page.getByRole('option',{name:/建议专用模型/}).click();
  await settings.getByRole('button', { name: '保存修改' }).click();
  await expect(page.locator('.settings-save')).toHaveCount(0);
  const prefs = await (await page.request.get('/api/preferences')).json();
  expect(prefs.suggestion_model.provider_model_id).toBe(model.id);
  expect(prefs.title_model).toBeNull();
  mkdirSync('../tmp/next-suggestion-check', { recursive: true });
  await page.screenshot({ path: '../tmp/next-suggestion-check/settings-412.png' });
  await settings.getByRole('button',{name:'返回上一级设置'}).click();await page.getByRole('button',{name:'返回我的'}).click();
  await page.getByRole('navigation', { name: '主导航' }).getByRole('button', { name: '学习室', exact: true }).click();
  await page.getByRole('button', { name: '新对话', exact: true }).click();
  const input = page.getByLabel('输入学习问题', { exact: true });
  await input.fill('为什么 words[-1] 会取到最后一项？');
  const sent = page.waitForResponse(r => /\/api\/ai\/conversations\/[^/]+\/messages$/.test(r.url()) && r.request().method() === 'POST');
  await input.press('Enter');
  const accepted = await (await sent).json();
  const cid = accepted.run.conversation_id;
  await expect(page.getByRole('button', { name: '编辑建议' })).toHaveText(suggestion, { timeout: 25000 });
  await expect(input).toHaveValue('');
  const send = page.getByRole('button', { name: '发送问题', exact: true });
  await expect(send).toHaveClass(/is-suggested/);
  await expect(send).toBeEnabled();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
  const composer = await page.locator('.scene-composer').boundingBox();
  expect(composer!.y + composer!.height).toBeLessThanOrEqual(page.viewportSize()!.height);
  const hint = await page.getByRole('button', { name: '编辑建议' }).boundingBox();
  expect(hint!.width).toBeGreaterThan(250);
  expect(hint!.height).toBeLessThan(70);
  await page.screenshot({ path: '../tmp/next-suggestion-check/suggestion-412.png' });
  await page.getByRole('button', { name: '编辑建议' }).click();
  await expect(input).toHaveValue(suggestion);
  await expect(input).toBeFocused();
  await expect(send).not.toHaveClass(/is-suggested/);
  await input.fill('我自己的草稿');
  await expect(page.getByRole('button', { name: '编辑建议' })).toHaveCount(0);
  await expect(input).toHaveValue('我自己的草稿');
  await input.fill('');
  await page.reload();
  await expect(page.getByRole('button', { name: '编辑建议' })).toHaveText(suggestion);
  const statsUrl = `http://127.0.0.1:${process.env.NAUTILUS_E2E_MOCK_PROVIDER_PORT ?? 8013}/__mock__/stats`;
  const stats = await (await page.request.get(statsUrl)).json();
  expect(stats.requests['suggestion:mock-success']).toBe(1);
  const next = page.waitForResponse(r => r.url().endsWith(`/api/ai/conversations/${cid}/messages`) && r.request().method() === 'POST');
  await send.click();
  const nextResponse = await next;
  expect(nextResponse.request().postDataJSON().content).toBe(suggestion);
  await expect(page.getByRole('button', { name: '编辑建议' })).toHaveCount(0);
  await expect(page.locator('.ai-message--user').last()).toContainText(suggestion);
  await expect(page.getByRole('button', { name: '编辑建议' })).toBeVisible({ timeout: 25000 });
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.screenshot({ path: '../tmp/next-suggestion-check/suggestion-wide.png' });
  expect(errors).toEqual([]);
});

test.describe('touch composer', () => {
  test.use({ hasTouch: true, isMobile: true, viewport: {width:390, height:844} });
  test('focuses on the first tap and accepts a suggestion on a subsequent double tap', async ({ page }) => {
    await authorize(page);
    await page.request.put('/api/ai/provider', {data:{
      display_name:'触屏输入验证', base_url:process.env.NAUTILUS_E2E_MOCK_PROVIDER_URL,
      model:'mock-success', api_key:'synthetic-touch-key', enabled:true, api_protocol:'openai_compatible',
    }});
    await page.route('**/api/next-suggestion/conversation/**', route =>
      route.fulfill({json:{status:'ready', content:suggestion}}));
    await page.reload();
    await page.getByRole('navigation', {name:'主导航'}).getByRole('button', {name:'学习室',exact:true}).click();
    await page.getByRole('button', {name:'新对话',exact:true}).click();
    const input = page.getByRole('textbox', {name:'输入学习问题',exact:true});
    await input.fill('为什么俄罗斯方块越到后面越难？');
    await page.getByRole('button', {name:'发送问题',exact:true}).tap();
    const hint = page.getByRole('button', {name:'编辑建议'});
    await expect(hint).toHaveText(suggestion, {timeout:25000});
    const bounds = (await hint.boundingBox())!;
    const tap = () => page.touchscreen.tap(bounds.x+16, bounds.y+10);
    await tap(); await expect(input).toBeFocused(); await expect(input).toHaveValue('');
    await tap(); await expect(input).toHaveValue('');
    await tap(); await expect(input).toHaveValue(suggestion);
    await input.fill('');
    await tap(); await tap();
    await input.evaluate(node => node.blur());
    await tap(); await expect(input).toHaveValue('');
    await input.pressSequentially('my draft');
    await tap(); await tap();
    await expect(input).toHaveValue('my draft');
  });
});
