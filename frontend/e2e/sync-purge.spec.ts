import { expect, test } from '@playwright/test';
import { authorize } from './fact-helpers';

test('material confirmation binds displayed scope, refuses a stale scope and shows pending devices', async ({ page }) => {
  await authorize(page);
  let previews = 0;
  const submitted: string[] = [];
  await page.route('**/api/sync/purges/material/*/preview', route => {
    previews++;
    return route.fulfill({ json: { enabled: true, digest: String(previews).repeat(64), target_devices: previews === 1 ? ['a', 'b'] : ['a', 'b', 'c'] } });
  });
  await page.route('**/api/materials/**/purge', async route => {
    if (route.request().method() !== 'POST') return route.continue();
    submitted.push(route.request().headers()['x-nautilus-purge-scope']);
    if (submitted.length === 1) return route.fulfill({ status: 409, json: { detail: 'sync_purge_preview_changed' } });
    return route.fulfill({ json: { purge: { status: 'pending', files: [], external_limits: [], sync: { purge_id: 'synthetic', complete: false, devices: { a: 'erased', b: 'pending', c: 'unreachable' } } } } });
  });
  await page.getByRole('button', { name: '学习室', exact: true }).click();
  await page.getByRole('button', { name: '新的学习 ＋', exact: true }).click();
  await page.locator('.ai-composer').getByRole('button', { name: '本次对话资料', exact: true }).click();
  const panel = page.locator('.task-materials-panel');
  await expect(panel.getByLabel(/上传资料/)).toBeEnabled();
  const upload = page.waitForResponse(response => /\/api\/materials\/conversation\/[^/]+\/upload$/.test(response.url()));
  await panel.getByLabel(/上传资料/).setInputFiles({ name: '同步范围.txt', mimeType: 'text/plain', buffer: Buffer.from('synthetic scope check') });
  expect((await upload).ok()).toBeTruthy();
  await expect(panel.getByRole('checkbox', { name: '同步范围.txt · 文本资料' })).toBeChecked();
  await panel.getByRole('button', { name: '清除', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: '清除这份资料？' });
  await expect(dialog).toContainText('2 台设备');
  await dialog.getByRole('button', { name: '确认清除', exact: true }).click();
  await expect(dialog).toContainText('清除范围已变化');
  expect(submitted).toEqual(['1'.repeat(64)]);
  await dialog.getByRole('button', { name: '重新核对范围', exact: true }).click();
  await expect(dialog).toContainText('3 台设备');
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(dialog.getByRole('button', { name: '确认清除', exact: true })).toBeInViewport();
  expect(await dialog.evaluate(element => element.scrollWidth <= element.clientWidth)).toBeTruthy();
  await page.screenshot({ path: '/tmp/nautilus-s4-purge-scope-mobile.png' });
  await dialog.getByRole('button', { name: '确认清除', exact: true }).click();
  expect(submitted).toEqual(['1'.repeat(64), '2'.repeat(64)]);
  await expect(panel).toContainText('1 / 3 台设备已确认清除');
  await expect(panel).toContainText('1 台当前无法连接');
});

test('completion uses one confirmation with the current device scope and sends its digest', async ({ page }) => {
  await authorize(page);
  const setup = await page.request.post('/api/learning/setup/confirm', { data: {
    original_intent: '同步清除确认', goal_title: '同步清除确认', plan_title: '同步清除确认', action_title: '同步清除确认',
    context_key: 'sync-purge', object_description: '合成作品', behavior: '解释例子', outcome_context_key: 'sync-purge',
    stop_conditions: '保存作品', idempotency_key: 'sync-purge-browser',
  } });
  expect(setup.ok()).toBeTruthy();
  const context = await setup.json();
  await page.goto(`/?view=records&record=${context.delegation_id}`);
  const completion = page.getByRole('region', { name: '本次执行完成记录' });
  await completion.getByRole('button', { name: '记录本次完成', exact: true }).click();
  await page.route('**/api/sync/purges/completion/*/preview', route => route.fulfill({ json: { enabled: true, digest: 'a'.repeat(64), target_devices: ['a', 'b'] } }));
  let confirmations = 0;
  page.on('dialog', async dialog => { confirmations++; expect(dialog.message()).toContain('2 台设备'); await dialog.accept(); });
  const sent = page.waitForRequest(request => /\/completions\/[^/]+\/purge$/.test(request.url()) && request.method() === 'POST');
  await completion.getByRole('button', { name: '删除完成记录内容' }).click();
  expect((await sent).headers()['x-nautilus-purge-scope']).toBe('a'.repeat(64));
  await expect(completion.getByLabel('副本清除结果')).toContainText('已处理完成');
  expect(confirmations).toBe(1);
});
