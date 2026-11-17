import { expect, test, type Page } from '@playwright/test';
import { authorize } from './fact-helpers';

const mockBase = process.env.NAUTILUS_E2E_MOCK_PROVIDER_URL ?? 'http://127.0.0.1:8013/v1';
const mockOrigin = mockBase.replace(/\/v1$/, '');

async function provider(page: Page, model: string) {
  expect((await page.request.put('/api/ai/provider', { data: {
    display_name: 'Synthetic outbound provider', base_url: mockBase, model,
    api_key: 'synthetic-outbound-key', enabled: true, request_timeout_seconds: 15,
    api_protocol: 'openai_compatible',
  } })).ok()).toBeTruthy();
}

async function searchService(page: Page) {
  const before = await (await page.request.get('/api/search/settings')).json();
  const id = crypto.randomUUID();
  expect((await page.request.put('/api/search/settings', { data: {
    revision: before.revision,
    services: [{ id, kind: 'searxng', name: '合成外部搜索', options: { url: mockOrigin, engines: '', language: '' }, secret_updates: {} }],
    selected_service_id: id, result_size: 5, timeout_seconds: 15, max_requests: 1,
  } })).ok()).toBeTruthy();
}

async function outboundCount(page: Page) {
  const stats = await (await page.request.get(`${mockOrigin}/__mock__/stats`)).json();
  return stats.requests['outbound-search'] ?? 0;
}

test.beforeEach(async ({ page }) => {
  await authorize(page);
  expect((await page.request.post(`${mockOrigin}/__mock__/reset`)).ok()).toBeTruthy();
  const conversations = await (await page.request.get('/api/ai/conversations')).json();
  for (const item of conversations) expect((await page.request.delete(`/api/ai/conversations/${item.id}`)).ok()).toBeTruthy();
});

test('question discussion sends a standard search directly', async ({ page }) => {
  test.setTimeout(120_000);
  await provider(page, 'mock-review');
  await searchService(page);
  const prefs = await (await page.request.get('/api/preferences')).json();
  expect((await page.request.put('/api/preferences',{data:{...prefs,search:{mode:'external'}}})).ok()).toBeTruthy();
  const setup = await (await page.request.post('/api/learning/setup/confirm', { data: {
    original_intent: '讨论联网验证', goal_title: '讨论联网验证', plan_title: '讨论联网验证', action_title: '讨论联网验证', context_key: 'draft-check', object_description: '合成判断', behavior: '解释边界', outcome_context_key: 'draft-check', stop_conditions: '说明判断', idempotency_key: 'draft-check-setup',
  } })).json();
  const verification = await (await page.request.post('/api/learning/verifications', { data: { action_id: setup.action_id, delegation_id: setup.delegation_id, mode: 'ai_challenge', request_key: 'draft-check-verification' } })).json();
  const submitted = await (await page.request.post(`/api/learning/verifications/${verification.id}/submit`, { data: { responses: {q1: '合成作答', q2: '合成第二题作答'}, evidence_condition: 'independent', request_key: 'draft-check-submit' } })).json();
  expect((await page.request.post(`/api/learning/verifications/${verification.id}/evaluate`, { data: {submission_id: submitted.latest_submission_id, request_key: 'draft-check-evaluate'} })).ok()).toBeTruthy();
  await provider(page, 'mock-search-tools');
  const created = await page.request.post(`/api/learning/verifications/${verification.id}/discussions`, { data: {submission_id: submitted.latest_submission_id, question_id: 'q1', request_key: 'draft-check-discussion'} });
  expect(created.ok()).toBeTruthy(); const discussion = await created.json(); const id = discussion.id;
  const url = `/?view=records&discussion=${id}`;
  await page.goto(url);
  const input = page.getByLabel('继续提问或回答拓展问题');
  await expect(page.getByRole('button',{name:'关闭外部搜索'})).toHaveCount(0);
  await input.fill('请检索合成资料');
  await input.press('Enter');
  await expect.poll(() => outboundCount(page),{timeout:20000}).toBe(1);
  await expect(page.locator('.outbound-approval')).toHaveCount(0);
});
