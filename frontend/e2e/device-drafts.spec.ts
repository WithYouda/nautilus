import { expect, test, type Page } from '@playwright/test';
import { authorize, checkDefaultTeachingSupport } from './fact-helpers';

test('device drafts survive page loss without crossing conversations or duplicating an accepted send', async ({ page, context }) => {
  test.setTimeout(90_000);
  await authorize(page);
  await page.request.put('/api/ai/provider', { data: { display_name: 'Synthetic draft model', base_url: process.env.NAUTILUS_E2E_MOCK_PROVIDER_URL,
    model: 'mock-success', api_key: 'synthetic-key', enabled: true, request_timeout_seconds: 15 } });
  await checkDefaultTeachingSupport(page);
  async function create(title: string) {
    const result = await (await page.request.post('/api/ai/conversations', { data: { context_scope: 'independent' } })).json();
    const id = result.conversation.id as string;
    await page.request.patch(`/api/ai/conversations/${id}`, { data: { title } });
    return id;
  }
  const a = await create('草稿甲'), b = await create('草稿乙');
  async function open(target: Page, title: string) {
    await target.goto('/?view=room');
    await target.getByRole('button', { name: new RegExp(title) }).click();
    await expect(target.getByLabel('输入学习问题', { exact: true })).toBeEnabled();
  }
  await open(page, '草稿甲');
  await page.getByLabel('输入学习问题', { exact: true }).fill('甲的未发送问题');
  await page.getByRole('button', { name: '返回工作区', exact: true }).click();
  await page.getByRole('button', { name: /草稿乙/ }).click();
  await expect(page.getByLabel('输入学习问题', { exact: true })).toHaveValue('');
  await page.getByLabel('输入学习问题', { exact: true }).fill('乙的未发送问题');
  await page.close();
  page = await context.newPage();
  await open(page, '草稿甲');
  await expect(page.getByLabel('输入学习问题', { exact: true })).toHaveValue('甲的未发送问题');
  expect((await (await page.request.get(`/api/ai/conversations/${a}`)).json()).messages).toHaveLength(0);

  // The server accepts the real request, but the tab never receives its reply.
  let accepted!: () => void;
  const acceptedByServer = new Promise<void>(resolve => { accepted = resolve; });
  await page.route(`**/api/ai/conversations/${a}/messages`, async route => {
    const response = await route.fetch();
    expect(response.ok()).toBeTruthy();
    accepted();
    await route.abort();
  });
  await page.getByRole('button', { name: '发送问题', exact: true }).click();
  await acceptedByServer;
  await page.close();
  page = await context.newPage();
  await open(page, '草稿甲');
  await expect(page.getByLabel('输入学习问题', { exact: true })).toHaveValue('');
  const saved = await (await page.request.get(`/api/ai/conversations/${a}`)).json();
  expect(saved.messages.filter((m: { role: string }) => m.role === 'user')).toHaveLength(1);
  expect(saved.messages.find((m: { role: string }) => m.role === 'user').content).toBe('甲的未发送问题');
  await page.getByRole('button', { name: '返回工作区', exact: true }).click();
  await page.getByRole('button', { name: /草稿乙/ }).click();
  await expect(page.getByLabel('输入学习问题', { exact: true })).toHaveValue('乙的未发送问题');
  expect((await (await page.request.get(`/api/ai/conversations/${b}`)).json()).messages).toHaveLength(0);

  // A request which never reached the server retains its original idempotency key.
  let firstKey = '';
  await page.route(`**/api/ai/conversations/${b}/messages`, route => {
    firstKey = route.request().postDataJSON().client_message_id;
    return route.abort();
  });
  await page.getByRole('button', { name: '发送问题', exact: true }).click();
  await expect.poll(() => firstKey).not.toBe('');
  await page.close();
  page = await context.newPage();
  await open(page, '草稿乙');
  await expect(page.getByLabel('输入学习问题', { exact: true })).toHaveValue('乙的未发送问题');
  const request = page.waitForRequest(r => r.url().endsWith(`/conversations/${b}/messages`) && r.method() === 'POST');
  await page.getByRole('button', { name: '发送问题', exact: true }).click();
  expect((await request).postDataJSON().client_message_id).toBe(firstKey);
  await expect.poll(async () => (await (await page.request.get(`/api/ai/conversations/${b}`)).json()).active_run).toBeNull();
  await page.close();
  page = await context.newPage();
  await open(page, '草稿乙');
  await expect(page.getByLabel('输入学习问题', { exact: true })).toHaveValue('');
  expect((await (await page.request.get(`/api/ai/conversations/${b}`)).json()).messages.filter((m: { role: string }) => m.role === 'user')).toHaveLength(1);
});

test('an unnamed draft survives reload and follows its newly created conversation', async ({ page }) => {
  await authorize(page);
  await page.request.put('/api/ai/provider', { data: { display_name: 'Synthetic draft model', base_url: process.env.NAUTILUS_E2E_MOCK_PROVIDER_URL,
    model: 'mock-success', api_key: 'synthetic-key', enabled: true, request_timeout_seconds: 15 } });
  await checkDefaultTeachingSupport(page);
  await page.getByRole('button', { name: '学习室', exact: true }).click();
  await page.getByRole('button', { name: '新的学习 ＋', exact: true }).click();
  const input = page.getByLabel('输入学习问题', { exact: true });
  await input.fill('尚未创建对话的草稿');
  await page.reload();
  await expect(input).toHaveValue('尚未创建对话的草稿');
  const sent = page.waitForResponse(r => /\/api\/ai\/conversations\/[^/]+\/messages$/.test(r.url()) && r.request().method() === 'POST');
  await page.getByRole('button', { name: '发送问题', exact: true }).click();
  expect((await sent).ok()).toBeTruthy();
  await expect(input).toBeEnabled();
  await page.reload();
  await expect(input).toHaveValue('');
  await expect(page.getByText('尚未创建对话的草稿', { exact: true })).toBeVisible();
  expect(await page.evaluate(() => Object.keys(localStorage).filter(k => k.startsWith('nautilus.device-draft:')))).toEqual([]);
});

test('an automatic opening question preserves the user draft restored for that entry', async ({ page }) => {
  await authorize(page);
  await page.request.put('/api/ai/provider', { data: { display_name: 'Synthetic draft model', base_url: process.env.NAUTILUS_E2E_MOCK_PROVIDER_URL,
    model: 'mock-success', api_key: 'synthetic-key', enabled: true, request_timeout_seconds: 15 } });
  await checkDefaultTeachingSupport(page);
  await page.getByRole('button', { name: '学习室', exact: true }).click();
  await page.getByRole('button', { name: '新的学习 ＋', exact: true }).click();
  const input = page.getByLabel('输入学习问题', { exact: true });
  await input.fill('用户尚未发送的想法');
  // Reproduce a persisted learning entry carrying an automatic opening prompt.
  await page.evaluate(() => {
    const key = 'nautilus.ai.learning-room';
    sessionStorage.setItem(key, JSON.stringify({ ...JSON.parse(sessionStorage.getItem(key)!), initialDraft: '合成自动学习开场', open: true }));
  });
  const response = page.waitForResponse(r => /\/api\/ai\/conversations\/[^/]+\/messages$/.test(r.url()) && r.request().method() === 'POST');
  await page.reload();
  const sent = await response;
  expect(sent.ok()).toBeTruthy();
  expect(sent.request().postDataJSON().content).toBe('合成自动学习开场');
  await expect(input).toBeEnabled();
  await expect(input).toHaveValue('用户尚未发送的想法');
  await page.reload();
  await expect(input).toHaveValue('用户尚未发送的想法');
});
