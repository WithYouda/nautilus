import { expect, test, type Page } from '@playwright/test';
import { mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { authorize, checkDefaultTeachingSupport } from './fact-helpers';

const out = fileURLToPath(new URL('../../tmp/interactive-learning-v21', import.meta.url));
const card = (page: Page) => page.locator('.interactive-card').last();
async function setup(page: Page, structured = false) {
  await page.setViewportSize({ width: 390, height: 844 });
  await authorize(page);
  expect((await page.request.put('/api/ai/provider', { data: { display_name: '交互学习合成检查', base_url: process.env.NAUTILUS_E2E_MOCK_PROVIDER_URL,
    model: 'mock-interactive', api_key: 'synthetic-interactive-key', api_protocol: 'openai_compatible', enabled: true, request_timeout_seconds: 20 } })).ok()).toBeTruthy();
  if (structured) await checkDefaultTeachingSupport(page);
  const created = await page.request.post('/api/ai/conversations', { data: { title: `交互学习检查 ${Date.now()}`, context_scope: 'independent' } });
  const { conversation } = await created.json();
  await page.reload();
  await page.getByRole('navigation', { name: '主导航' }).getByRole('button', { name: '学习室', exact: true }).click();
  await page.locator('.hub-list button').filter({ hasText: conversation.title }).first().click();
  await expect(page.getByLabel('输入学习问题', { exact: true })).toBeEnabled();
  mkdirSync(out, { recursive: true });
  return conversation.id as string;
}
async function send(page: Page, text: string) {
  const input = page.getByLabel('输入学习问题', { exact: true });
  await input.fill(text); await page.getByRole('button', { name: '发送问题', exact: true }).click();
  await expect(input).toBeEnabled({ timeout: 25000 });
  await expect(page.getByRole('button', { name: '取消生成', exact: true })).toHaveCount(0);
}
async function reopen(page: Page) {
  await page.reload();
  if (await page.locator('.conversation-hub').count()) await page.locator('.hub-list [data-open-chat]').first().click();
  await expect(page.getByLabel('输入学习问题', { exact: true })).toBeEnabled();
}
async function noOverflow(page: Page) {
  expect(await card(page).evaluate(n => n.scrollWidth <= n.clientWidth + 1)).toBe(true);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
}

test('generated exercise keeps predictions, controls and composer drafts; commits one immutable attempt and reopens on branches', async ({ page }) => {
  test.setTimeout(120000);
  const errors: string[] = []; page.on('pageerror', e => errors.push(e.message));
  const id = await setup(page, true);
  await send(page, '说明一下 Softmax。');
  await expect(page.getByRole('button', { name: '做个交互演示', exact: true })).toHaveCount(0);
  await send(page, '请做一个 Softmax 交互演示。');
  await expect(card(page).getByRole('heading', { name: '温度怎样改变选择？' })).toBeVisible();
  await expect(card(page).getByRole('slider')).toHaveCount(0);
  await card(page).getByRole('textbox', { name: '我的预测' }).fill('温度降低，概率会更集中。');
  await page.screenshot({ path: `${out}/prediction-390.png` });
  await reopen(page);
  await expect(card(page).getByRole('textbox', { name: '我的预测' })).toHaveValue('温度降低，概率会更集中。');
  await card(page).getByRole('button', { name: '开始探索', exact: true }).click();
  const temperature = card(page).getByRole('slider', { name: '温度', exact: true });
  await temperature.focus(); await temperature.press('Home'); await temperature.press('ArrowRight');
  await expect(temperature).toHaveValue('0.2');
  await expect(card(page).locator('.interactive-bar-row').last().getByRole('status')).toHaveText('99.33%');
  await expect(card(page).locator('.interactive-bar-row').first().getByRole('status')).not.toHaveText('0%');
  await expect(card(page).getByLabel('柱状图刻度')).toHaveText('0%100%');
  await card(page).getByRole('radio', { name: '不会改变' }).click();
  await expect(card(page).locator('.interactive-choice-feedback')).toContainText('不会颠倒大小关系');
  await card(page).getByRole('textbox', { name: '我的解释' }).fill('低温时最高分的概率接近 100%，但最高分还是 C。');
  await card(page).getByRole('heading').click();
  await page.getByLabel('输入学习问题', { exact: true }).fill('这是另一个还没有发送的问题。');
  await reopen(page);
  await expect(card(page).getByRole('slider', { name: '温度', exact: true })).toHaveValue('0.2');
  await expect(card(page).getByRole('textbox', { name: '我的解释' })).toHaveValue('低温时最高分的概率接近 100%，但最高分还是 C。');
  const requests: Record<string, unknown>[] = [];
  await page.route('**/api/ai/conversations/*/messages', async route => {
    requests.push(route.request().postDataJSON());
    if (requests.length === 1) await route.fulfill({ status: 503, json: { detail: 'synthetic send failure' } });
    else await route.continue();
  });
  await card(page).getByRole('button', { name: '记录尝试，请 AI 反馈' }).click();
  await expect(card(page).getByRole('alert')).toContainText('内容已保留');
  await card(page).getByRole('button', { name: '记录尝试，请 AI 反馈' }).click();
  await expect(card(page).getByText('这次尝试已记录', { exact: true })).toBeVisible();
  await expect(page.locator('.ai-message--assistant').last()).toContainText('已收到这次尝试');
  await expect(page.locator('.ai-message--assistant').last()).toContainText('本次温度为 0.2');
  expect(requests).toHaveLength(2);
  expect(requests[1].interactive_attempt).toEqual(requests[0].interactive_attempt);
  expect(requests[1].client_message_id).toEqual(requests[0].client_message_id);
  expect(requests[1].attachment_version_ids).toEqual([]);
  await expect(page.getByLabel('输入学习问题', { exact: true })).toHaveValue('这是另一个还没有发送的问题。');
  await page.unroute('**/api/ai/conversations/*/messages');
  await reopen(page);
  await expect(card(page).getByText('这次尝试已记录', { exact: true })).toBeVisible();
  const detail = await (await page.request.get(`/api/ai/conversations/${id}`)).json();
  const records = detail.messages.filter((m: { role: string; interactive_attempt?: unknown }) => m.role === 'user' && m.interactive_attempt);
  expect(records).toHaveLength(1);
  expect(records[0].interactive_attempt).toMatchObject({ prediction: '温度降低，概率会更集中。', skipped_prediction: false, parameters: { temperature: .2 }, selections: { ranking: 1 } });
  await page.locator('.ai-message--assistant').last().getByRole('button', { name: '从这里创建分支' }).click();
  await expect(card(page).getByText('这次尝试已记录', { exact: true })).toBeVisible();
  await card(page).getByRole('button', { name: '再试一次', exact: true }).click();
  await expect(card(page).getByRole('textbox', { name: '我的预测' })).toBeEmpty();
  await card(page).getByRole('button', { name: '先探索', exact: true }).click();
  await expect(card(page).getByText('开始前未写预测', { exact: true })).toBeVisible();
  await expect(card(page).getByLabel('交互学习步骤')).toContainText('未先预测');
  await noOverflow(page);
  await card(page).scrollIntoViewIfNeeded(); await page.screenshot({ path: `${out}/softmax-390.png` });
  expect((await page.request.delete('/api/ai/provider')).ok()).toBeTruthy();
  await page.reload();
  await expect(card(page)).toBeVisible();
  await expect(card(page).getByRole('slider', { name: '温度', exact: true })).toBeEnabled();
  await card(page).getByRole('slider', { name: '温度', exact: true }).focus();
  await card(page).getByRole('slider', { name: '温度', exact: true }).press('ArrowRight');
  await expect(card(page).getByRole('slider', { name: '温度', exact: true })).toHaveValue('1.1');
  expect(errors).toEqual([]);
});

test('curves and steps work at narrow and wide widths; malformed output has a text fallback', async ({ page }) => {
  test.setTimeout(100000);
  const errors: string[] = []; page.on('pageerror', e => errors.push(e.message));
  await setup(page);
  await send(page, '[interactive:newton] 比较恒力运动。');
  await card(page).getByRole('button', { name: '先探索', exact: true }).click();
  await expect(card(page).locator('.interactive-metric strong')).toHaveText('5m/s²');
  const mass = card(page).getByRole('slider', { name: '质量', exact: true });
  await mass.focus(); await mass.press('ArrowRight'); await mass.press('ArrowRight'); await mass.press('ArrowRight'); await mass.press('ArrowRight');
  await expect(mass).toHaveValue('4');
  await expect(card(page).locator('.interactive-metric strong')).toHaveText('2.5m/s²');
  await card(page).getByText('查看数值', { exact: true }).click();
  await expect(card(page).locator('tbody tr').last()).toHaveText('42010');
  for (const width of [360, 1280]) {
    await page.setViewportSize({ width, height: 900 }); await noOverflow(page);
    await card(page).scrollIntoViewIfNeeded(); await page.screenshot({ path: `${out}/newton-${width}.png` });
  }
  await page.setViewportSize({ width: 390, height: 844 });
  await send(page, '[interactive:sorting] 演示冒泡排序。');
  await card(page).getByRole('textbox', { name: '我的预测' }).fill('最后是 4，但其他位置还没排好。');
  await card(page).getByRole('button', { name: '开始探索', exact: true }).click();
  for (let i = 0; i < 3; i++) await card(page).getByRole('button', { name: '第一趟下一步' }).click();
  await expect(card(page).locator('.interactive-sequence')).toHaveText('2314');
  await expect(card(page).getByRole('button', { name: '第一趟下一步' })).toBeDisabled();
  await reopen(page);
  await expect(card(page).locator('.interactive-sequence')).toHaveText('2314');
  await card(page).scrollIntoViewIfNeeded(); await page.screenshot({ path: `${out}/sorting-390.png` });
  await send(page, '[interactive:invalid] 生成错误格式。');
  await expect(page.locator('.ai-message--assistant').last()).toContainText('保留这段文字解释');
  await expect(page.locator('.interactive-fallback').last()).toBeVisible();
  expect(await page.evaluate(() => 'untrustedExecuted' in window)).toBe(false);
  expect(errors).toEqual([]);
});

test('deleting an exercise conversation clears its indexed device draft without touching other input', async ({ page }) => {
  const id = await setup(page);
  await send(page, '[interactive:softmax] 生成可删除的合成练习。');
  await card(page).getByRole('textbox', { name: '我的预测' }).fill('PRIVATE-INTERACTIVE-DRAFT');
  const draftKey = await page.evaluate(scope => Object.keys(localStorage).find(key => key.startsWith('nautilus.device-draft:') && key.includes('interactive-conversation') && key.includes(scope)), id);
  expect(draftKey).toBeTruthy();
  await page.getByLabel('输入学习问题', { exact: true }).fill('保留的普通输入草稿');
  const detail = await (await page.request.get(`/api/ai/conversations/${id}`)).json();
  const unrelated = 'nautilus.device-draft:' + JSON.stringify([detail.conversation.identity_id, 'conversation', 'unrelated-draft-check']);
  await page.evaluate(key => localStorage.setItem(key, JSON.stringify({ text: 'KEEP-UNRELATED-INPUT' })), unrelated);
  await page.getByLabel('对话更多操作', { exact: true }).click();
  await page.getByRole('button', { name: '对话历史', exact: true }).click();
  await page.getByRole('button', { name: `删除对话：${detail.conversation.title}`, exact: true }).click();
  await page.getByRole('dialog').getByRole('button', { name: '确认删除', exact: true }).click();
  await expect.poll(() => page.evaluate(key => localStorage.getItem(key!), draftKey)).toBeNull();
  expect(await page.evaluate(() => Object.keys(localStorage).filter(key => key.includes('interactive-index')).map(key => localStorage.getItem(key)).join(''))).not.toContain(id);
  expect(await page.evaluate(key => JSON.parse(localStorage.getItem(key)!).text, unrelated)).toBe('KEEP-UNRELATED-INPUT');
});

test('question discussion submits the same interaction record and leaves the original verification unchanged', async ({ page }) => {
  test.setTimeout(90000);
  await setup(page);
  const post = async (url: string, data: unknown) => {
    const response = await page.request.post(url, { data });
    expect(response.ok(), await response.text()).toBeTruthy();
    return response.json();
  };
  const key = () => `interactive-${Date.now()}-${Math.random()}`;
  const setupData = await post('/api/learning/setup/confirm', { original_intent: '合成讨论交互检查', goal_title: '理解温度', plan_title: '交互学习', action_title: '解释概率变化', context_key: 'synthetic', object_description: '概率分布', behavior: '解释温度影响', outcome_context_key: 'synthetic', stop_conditions: '记录解释和未知', idempotency_key: key() });
  const session = { id: null };
  const verification = await post('/api/learning/verifications', { action_id: setupData.action_id, delegation_id: setupData.delegation_id, session_id: session.id, mode: 'ai_challenge', request_key: key() });
  const submitted = await post(`/api/learning/verifications/${verification.id}/submit`, { responses: Object.fromEntries(verification.challenge.questions.map((q: { id: string }) => [q.id, '合成原始作答'])), evidence_condition: 'independent', request_key: key() });
  const discussion = await post(`/api/learning/verifications/${verification.id}/discussions`, { submission_id: submitted.latest_submission_id, question_id: verification.challenge.questions[0].id, request_key: key() });
  const original = await (await page.request.get(`/api/learning/verifications/${verification.id}`)).json();
  await page.evaluate(() => sessionStorage.removeItem('nautilus.ai.learning-room'));
  await page.goto(`/?view=records&discussion=${discussion.id}`);
  const room = page.getByRole('region', { name: '题目学习室' });
  const input = room.getByLabel('继续提问或回答拓展问题');
  await input.fill('[interactive:softmax] 用交互继续解释。'); await input.press('Enter');
  await expect(card(page).getByRole('button', { name: '先探索', exact: true })).toBeEnabled();
  await card(page).getByRole('button', { name: '先探索', exact: true }).click();
  await card(page).getByRole('textbox', { name: '我的解释' }).fill('这是实际探索后的解释。');
  await card(page).getByRole('heading').click();
  await input.fill('题目讨论中的另一段草稿。');
  await card(page).getByRole('button', { name: '记录尝试，请 AI 反馈' }).click();
  await expect(card(page).getByText('这次尝试已记录', { exact: true })).toBeVisible();
  await expect(room.locator('.discussion-turn').last()).toContainText('已收到这次尝试');
  await expect(room.locator('.discussion-turn').last()).toContainText('未在操作前记录预测');
  await expect(room.locator('.discussion-turn').last()).not.toContainText('预测与观察一致');
  await expect(input).toHaveValue('题目讨论中的另一段草稿。');
  await page.reload();
  await expect(card(page).getByText('这次尝试已记录', { exact: true })).toBeVisible();
  const saved = await (await page.request.get(`/api/learning/discussions/${discussion.id}`)).json();
  expect(saved.turns.at(-1).interactive_attempt).toMatchObject({ skipped_prediction: true, prediction: '', explanation: '这是实际探索后的解释。' });
  const after = await (await page.request.get(`/api/learning/verifications/${verification.id}`)).json();
  const { discussions: _beforeDiscussions, ...beforeFacts } = original;
  const { discussions: _afterDiscussions, ...afterFacts } = after;
  expect(afterFacts).toEqual(beforeFacts);

});
