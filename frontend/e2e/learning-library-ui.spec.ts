import { expect, test, type Locator, type Page } from '@playwright/test';
import { authorize } from './fact-helpers';

test.use({ viewport: { width: 393, height: 873 }, hasTouch: true });

const titles = ['第一类换元（凑微分）识别', '三角换元与根式消去练习', '高斯定理的对称性条件', '单摆的小角度近似', '函数的极限与连续', '整理周末学习笔记'];
const records = titles.map((title, i) => ({
  id: 'r' + i, title, outcome_id: 'o' + i, action_id: 'a' + i, status: ['active', 'completed', 'active', 'completed', 'ready', 'paused'][i],
  goal_title: ['微积分基础', '微积分基础', '电磁学', '力学基础', '高等数学', ''][i],
  plan_title: ['换元积分练习', '换元积分练习', '错题整理', '', '', ''][i], verification_count: [2, 1, 1, 1, 0, 0][i],
}));
const samples = [
  { id: 'orbit', title: '椭圆轨道与焦点', version: 1, content: null, original: { media_type: 'image/svg+xml', filename: 'ellipse.svg' } },
  { id: 'table', title: '定积分常见换元公式', version: 2, content: '遇到根式先观察符号，再选取合适的三角代换。\n\n**留意边界**：换元后重新计算积分上下限。' },
  { id: 'notes', title: '高斯定理复习笔记', version: 1, content: '选择高斯面前，先检查电场是否具有足够的对称性。' },
];
async function fixtures(page: Page) {
  await page.route('**/api/learning/records', r => r.fulfill({ json: records }));
  await page.route('**/api/learning/records/r0', r => r.fulfill({ json: { record: records[0], brief: { delegation_id: 'r0' },
    sessions: [{ id: 's0', started_at: '2026-12-01T10:10:00Z' }],
    verifications: [{ id: 'v2', mode: 'ai_challenge', status: 'submitted' }, { id: 'v1', mode: 'user_material', status: 'passed' }] } }));
  await page.route('**/api/learning/delegations/r0/completion', r => r.fulfill({ body: 'null', contentType: 'application/json' }));
  await page.route('**/api/learning/verifications', r => r.fulfill({ json: [{ delegation_id: 'r2', result: { passed: false } }, { delegation_id: 'r0', result: { passed: true } }] }));
  await page.route('**/api/learning/verifications/v2*', r => r.fulfill({ json: { verification: { verification_purged: false, challenge: {} }, submissions: [], evaluations: [], discussions: [], content: null, result: null } }));
  await page.route('**/api/materials/library', r => r.fulfill({ json: { versions: samples } }));
  await page.route('**/api/materials/library/versions/orbit/image', r => r.fulfill({ contentType: 'image/svg+xml', body:
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 116"><rect width="320" height="116" fill="#203752"/><g fill="none" stroke="#87a7c4"><path d="M25 58H295M160 12V104" stroke-dasharray="3 5"/><ellipse cx="160" cy="58" rx="104" ry="37" stroke="#99cbed" stroke-width="2"/></g><circle cx="63" cy="58" r="6" fill="#f2bc82"/><circle cx="235" cy="32" r="4.5" fill="#def0ff"/></svg>' }));
  const nodes = ['换元积分', '识别复合函数', '验证积分边界'].map((title, i) => ({ id: 'o' + i, kind: i === 0 ? 'composite' : 'atomic', object_description: title, behavior: '独立完成换元步骤', context_key: '微积分', coverage: { status: 'unknown', standards: [] }, plan_ids: [], task_links: [], evidence_links: [] }));
  await page.route('**/api/learning/outcome-graph*', r => r.fulfill({ json: { nodes, runs: [], plans: [],
    relations: [1, 2].map(i => ({ id: 'rel' + i, source_outcome_id: 'o0', target_outcome_id: 'o' + i, relation_type: 'contains', status: 'active', available: true })) } }));
  await page.route('**/api/learning/outcomes/o0/review', r => r.fulfill({ json: {
    outcome: nodes[0], records: [records[0]], standards: [], attempts: [], artifacts: [], claims: [], follow_ups: [], completions: [],
  } }));
}

async function capture(page: Page, name: string) {
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  await page.screenshot({ path: '../tmp/verify-20261202-library/lib-' + name + '.png', animations: 'disabled' });
}
async function dark(locator: Locator) {
  await expect(locator).toBeVisible();
  const rgb = await locator.evaluate(el => getComputedStyle(el).backgroundColor);
  expect(rgb).toMatch(/^rgb\(/);
  expect(Math.max(...rgb.match(/\d+/g)!.map(Number))).toBeLessThan(65);
}

test('学习库的记录、资料、成果图与昼夜切换', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await authorize(page);
  await fixtures(page);
  await page.goto('/?view=records');
  const button = (name: string) => page.getByRole('button', { name, exact: true });
  const title = page.getByRole('heading', { name: '学习库', exact: true });
  await expect(title).toBeVisible();
  expect(await title.evaluate(el => getComputedStyle(el, '::before').width)).toBe('4px');
  await expect(button('成果图')).toHaveCSS('color', 'rgb(37, 85, 122)');
  await expect(button('成果与记录').locator('.lib-tab-count')).toHaveText('6');
  await expect(button('资料').locator('.lib-tab-count')).toHaveText('3');
  await expect(page.getByRole('heading', { name: '学习记录', exact: true })).toHaveCount(0);
  await expect(button('返回首页')).toHaveCount(0);
  await expect(page.locator('.learning-records-list')).toHaveCSS('max-height', 'none');
  const cards = page.locator('.lib-record');
  await expect(cards.nth(2)).toContainText('待补强');
  await capture(page, 'day-records');
  for (const [filter, count] of [['进行中', 1], ['已完成', 2], ['待补强', 1]] as const) {
    await button(filter).click();
    await expect(cards).toHaveCount(count);
  }
  await page.evaluate(() => localStorage.setItem('nautilus.ui.theme', 'night'));
  await page.reload();
  await dark(page.locator('.workspace-library'));
  await dark(cards.first());
  await expect(cards.nth(2)).toContainText('待补强');
  await capture(page, 'night-records');
  await cards.first().click();
  await expect(page).toHaveURL(/record=r0/);
  await expect(cards.first()).toBeHidden();
  await expect(button('查看原学习对话')).toBeVisible();
  await expect(button('查看这个成果的依据')).toBeVisible();
  const review = page.getByRole('button', { name: /验证 2 · AI 出题/ });
  await expect(review).toBeVisible();
  await dark(page.getByRole('region', { name: '本次执行完成记录' }).getByRole('combobox'));
  await capture(page, 'night-detail');
  await review.click();
  await expect(page.getByRole('region', { name: '验证回看' })).toBeVisible();
  await button('收起验证回看').click();
  await button('查看这个成果的依据').click();
  await dark(page.locator('.outcome-review'));
  await button('返回记录详情').click();
  await button('← 返回记录列表').click();
  await expect(page).not.toHaveURL(/record=/);
  await button('资料').click();
  await expect(page).toHaveURL(/library=materials/);
  await page.reload();
  await expect(page.getByRole('heading', { name: '资料', exact: true })).toBeAttached();
  const search = page.getByPlaceholder('搜索资料标题或内容…');
  await dark(search);
  const image = button('查看图片：ellipse.svg');
  await expect(image).toBeVisible();
  await image.locator('img').evaluate(img => (img as HTMLImageElement).decode());
  await capture(page, 'night-materials');
  await image.click();
  await expect(page.getByRole('dialog')).toBeVisible();
  await page.keyboard.press('Escape');
  await search.fill('ellipse');
  await expect(page.locator('.lib-material')).toHaveCount(1);
  await button('清空搜索').click();
  await button('文本笔记').click();
  await expect(image).toBeHidden();
  await search.fill('积分上下限');
  await expect(page.locator('.lib-material')).toHaveCount(1);
  await page.locator('.lib-material-head').click();
  await expect(page.locator('.lib-material-body strong')).toHaveText('留意边界');
  await button('图片').click();
  await expect(page.getByText('没有匹配的资料，试试其他关键词或类型。')).toBeVisible();
  await button('成果图').click();
  await expect(page).toHaveURL(/graph=1/);
  await dark(page.locator('.outcome-graph__viewport'));
  await dark(page.locator('.outcome-graph__node').first());
  await button('查看全图').click();
  await capture(page, 'night-graph');
  await page.locator('.outcome-graph__node').first().click();
  await dark(page.locator('.outcome-graph__drawer'));
  await page.keyboard.press('Escape');
  await button('新建成果').click();
  await dark(page.locator('.outcome-graph__dialog'));
  await page.keyboard.press('Escape');
  await button('返回学习记录').click();
  await expect(page).not.toHaveURL(/graph=|graph_node=|library=/);
  await page.setViewportSize({ width: 1100, height: 800 });
  await cards.first().click();
  await expect(cards.first()).toBeVisible();
  await expect(page.getByRole('region', { name: '委托历史' })).toBeVisible();
  await expect(page.locator('.lib-master')).toHaveCSS('width', '360px');
  expect(errors).toEqual([]);
});
