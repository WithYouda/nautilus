import { expect, test, type Page } from '@playwright/test';
import { authorize, checkDefaultTeachingSupport } from './fact-helpers';

async function configure(page: Page, model = 'mock-success', teaching = true) {
  await authorize(page);
  await page.request.put('/api/ai/provider', { data: { display_name: 'Synthetic remaining drafts', base_url: process.env.NAUTILUS_E2E_MOCK_PROVIDER_URL, model, api_key: 'synthetic-key', enabled: true, request_timeout_seconds: 15 } });
  if (teaching) await checkDefaultTeachingSupport(page);
}
const file = { name: '待发送草稿.txt', mimeType: 'text/plain', buffer: Buffer.from('合成附件，仅用于本机草稿恢复。') };

test('uploaded attachment and message-edit drafts reopen without altering original history', async ({ page }) => {
  test.setTimeout(60_000);
  await configure(page);
  await page.getByRole('button', { name: '学习室', exact: true }).click();
  await page.getByRole('button', { name: '新的学习 ＋', exact: true }).click();
  await page.getByLabel('输入学习问题', { exact: true }).fill('带附件的合成问题');
  const uploaded = page.waitForResponse(r => /\/api\/materials\/conversation\/[^/]+\/upload$/.test(r.url()) && r.request().method() === 'POST');
  await page.getByLabel('选择上传文件').setInputFiles(file);
  const attachment = await (await uploaded).json();
  const card = page.getByRole('button', { name: '查看附件：待发送草稿.txt', exact: true });
  await expect(card).toBeVisible();
  await page.reload();
  await expect(card).toBeVisible();
  await expect(page.getByLabel('输入学习问题', { exact: true })).toHaveValue('带附件的合成问题');
  const accepted = page.waitForResponse(r => /\/api\/ai\/conversations\/[^/]+\/messages$/.test(r.url()) && r.request().method() === 'POST');
  await page.getByRole('button', { name: '发送问题', exact: true }).click();
  const response = await accepted;
  expect(response.ok()).toBeTruthy();
  expect(response.request().postDataJSON().attachment_version_ids).toEqual([attachment.id]);
  const saved = await response.json();
  const id = saved.run.conversation_id;
  await expect(page.getByLabel('输入学习问题', { exact: true })).toBeEnabled();
  await expect(page.locator('.ai-composer .composer-attachment-card')).toHaveCount(0);
  await page.locator('.ai-message--user').getByRole('button', { name: '修改', exact: true }).click();
  await page.getByLabel('修改消息内容').fill('尚未发送的修改');
  await page.reload();
  await page.locator('.ai-message--user').getByRole('button', { name: '修改', exact: true }).click();
  await expect(page.getByLabel('修改消息内容')).toHaveValue('尚未发送的修改');
  const before = await (await page.request.get(`/api/ai/conversations/${id}`)).json();
  expect(before.messages.filter((m: {role:string}) => m.role === 'user').map((m: {content:string}) => m.content)).toEqual(['带附件的合成问题']);
  await page.getByRole('form', { name: '修改消息' }).getByRole('button', { name: '取消', exact: true }).click();
  await page.locator('.ai-message--user').getByRole('button', { name: '修改', exact: true }).click();
  await expect(page.getByLabel('修改消息内容')).toHaveValue('带附件的合成问题');
});

test('discussion drafts restore attachments and retry the same unaccepted request after page loss', async ({ page, context }) => {
  test.setTimeout(75_000);
  await configure(page, 'mock-review', false);
  const setup = await (await page.request.post('/api/learning/setup/confirm', { data: {
    original_intent: '讨论草稿检查', goal_title: '讨论草稿检查', plan_title: '讨论草稿检查', action_title: '讨论草稿检查', context_key: 'draft-check', object_description: '合成判断', behavior: '解释边界', outcome_context_key: 'draft-check', stop_conditions: '说明判断', idempotency_key: 'draft-check-setup',
  } })).json();
  const verification = await (await page.request.post('/api/learning/verifications', { data: { action_id: setup.action_id, delegation_id: setup.delegation_id, mode: 'ai_challenge', request_key: 'draft-check-verification' } })).json();
  const submitted = await (await page.request.post(`/api/learning/verifications/${verification.id}/submit`, { data: { responses: {q1: '合成作答', q2: '合成第二题作答'}, evidence_condition: 'independent', request_key: 'draft-check-submit' } })).json();
  expect((await page.request.post(`/api/learning/verifications/${verification.id}/evaluate`, { data: {submission_id: submitted.latest_submission_id, request_key: 'draft-check-evaluate'} })).ok()).toBeTruthy();
  const created = await page.request.post(`/api/learning/verifications/${verification.id}/discussions`, { data: {submission_id: submitted.latest_submission_id, question_id: 'q1', request_key: 'draft-check-discussion'} });
  expect(created.ok()).toBeTruthy(); const discussion = await created.json(); const id = discussion.id;
  const url = `/?view=records&discussion=${id}`;
  await page.goto(url);
  await page.getByLabel('继续提问或回答拓展问题').fill('讨论中的未发送问题');
  await page.getByLabel('选择上传文件').setInputFiles(file);
  await expect(page.getByRole('button', {name: '查看附件：待发送草稿.txt', exact:true})).toBeVisible();
  await page.close(); page = await context.newPage(); await page.goto(url);
  await expect(page.getByLabel('继续提问或回答拓展问题')).toHaveValue('讨论中的未发送问题');
  await expect(page.getByRole('button', {name: '查看附件：待发送草稿.txt', exact:true})).toBeVisible();
  let originalKey = '';
  await page.route(`**/api/learning/discussions/${id}/messages`, route => { originalKey = route.request().postDataJSON().request_key; return route.abort(); });
  await page.getByRole('button', {name:'发送问题',exact:true}).click();
  await expect.poll(() => originalKey).not.toBe('');
  await page.close(); page = await context.newPage(); await page.goto(url);
  await expect(page.getByRole('button', {name:'重试发送',exact:true})).toBeVisible();
  const response = page.waitForResponse(r => r.url().endsWith(`/discussions/${id}/messages`) && r.request().method() === 'POST');
  await page.getByRole('button', {name:'重试发送',exact:true}).click();
  const sent = await response; expect(sent.ok()).toBeTruthy(); expect(sent.request().postDataJSON().request_key).toBe(originalKey);
  await expect.poll(async () => (await (await page.request.get(`/api/learning/discussions/${id}`)).json()).turns.at(-1)?.status, { timeout: 15000 }).not.toBe('running');
  await expect(page.getByLabel('继续提问或回答拓展问题')).toBeEnabled();
  await page.reload();
  await expect(page.getByLabel('继续提问或回答拓展问题')).toHaveValue('');
  await expect(page.locator('.ai-composer .composer-attachment-card')).toHaveCount(0);
  const saved = await (await page.request.get(`/api/learning/discussions/${id}`)).json();
  expect(saved.turns).toHaveLength(1); expect(saved.turns[0].user_content).toBe('讨论中的未发送问题');
  await page.locator('.discussion-turn').getByRole('button', {name:'修改',exact:true}).click();
  await page.getByLabel('修改消息内容').fill('讨论修改草稿');
  await page.reload();
  await page.locator('.discussion-turn').getByRole('button', {name:'修改',exact:true}).click();
  await expect(page.getByLabel('修改消息内容')).toHaveValue('讨论修改草稿');
});

test('the optional public search query remains a device draft before sending', async ({ page }) => {
  await configure(page);
  await page.getByRole('button', { name: '学习室', exact: true }).click();
  await page.getByRole('button', { name: '新的学习 ＋', exact: true }).click();
  await page.getByRole('button', { name: '联网搜索：关闭', exact: true }).click();
  await page.getByRole('button', { name: /外部服务/ }).click();
  await expect(page.locator('.search-picker-trigger')).not.toHaveAttribute('aria-label', '联网搜索：关闭');
  if (!await page.getByRole('dialog', { name: '联网搜索选择' }).isVisible()) await page.locator('.search-picker-trigger').click();
  await page.getByText('指定检索词（可选）', {exact:true}).click();
  await page.getByPlaceholder('输入可公开发送的准确检索词').fill('合成待发送检索词');
  await page.reload();
  await expect(page.locator('.search-picker-trigger')).not.toHaveAttribute('aria-label', '联网搜索：关闭');
  if (!await page.getByRole('dialog', { name: '联网搜索选择' }).isVisible()) await page.locator('.search-picker-trigger').click();
  await page.getByText('指定检索词（可选）', {exact:true}).click();
  await expect(page.getByPlaceholder('输入可公开发送的准确检索词')).toHaveValue('合成待发送检索词');
});
