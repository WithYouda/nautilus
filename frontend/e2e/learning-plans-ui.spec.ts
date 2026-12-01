import { randomUUID } from 'node:crypto';
import { expect, test, type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { authorize } from './fact-helpers';

test.use({ viewport: { width: 393, height: 873 }, hasTouch: true });

async function post(request: APIRequestContext, url: string, data: object) {
  const response = await request.post(url, { data });
  expect(response.ok(), await response.text()).toBeTruthy();
  return response.json();
}

async function seedPlans(request: APIRequestContext) {
  for (const title of ['电磁学错题整理', 'Python 数据分析']) {
    await post(request, '/api/learning/plans', { title, description: '', goal_id: null, request_key: randomUUID() });
  }
  const setup = {
    original_intent: '复习定积分', goal_title: '两周内攻克定积分换元与分部积分',
    goal_description: '能独立处理三角换元与分部优先级，完成变式并写清边界。',
    plan_title: '微积分基础冲刺', action_title: '第一类换元（凑微分）典型结构识别',
    context_key: '定积分', object_description: '换元积分练习', behavior: '识别外层导数，并写出完整的换元边界。',
    outcome_context_key: '定积分', stop_conditions: '独立完成三道变式后停下',
  };
  const first = await post(request, '/api/learning/setup/confirm', { ...setup, idempotency_key: randomUUID() });
  const second = await post(request, '/api/learning/setup/confirm', { ...setup, plan_id: first.plan_id,
    action_title: '三角换元与根式消去练习', behavior: '验证回代区间符号。', idempotency_key: randomUUID() });
  const base = `/api/learning/plans/${first.plan_id}`;
  await post(request, `/api/learning/delegations/${second.delegation_id}/completion`, {
    verification_kind: 'unverified', note: '已完成练习', report: null, material: null, request_key: randomUUID(),
  });
  const structure = await (await request.get(base + '/organization')).json();
  const module = await post(request, base + '/modules', { title: '换元积分法', description: '', parent_module_id: null,
    expected_revision: structure.revision, request_key: randomUUID() });
  let revision = module.organization.revision;
  for (const task of [first, second]) {
    const result = await post(request, base + '/tasks/' + task.action_id + '/placement', {
      module_id: module.object_id, expected_revision: revision, request_key: randomUUID(),
    });
    revision = result.organization.revision;
  }

  const route = await (await request.get(base + '/path')).json();
  const draft = await post(request, base + '/path/drafts', {
    title: '定积分复习路线', nodes: [
      { id: 'substitution', title: '定积分换元与对称区间化简', action_ids: [first.action_id], outcome_ids: [] },
      { id: 'parts', title: '分部积分与综合真题检验', action_ids: [], outcome_ids: [] },
    ], edges: [{ source: 'substitution', target: 'parts' }], entry_node_id: 'substitution', current_node_id: 'substitution',
    reason: '', intent: 'create', expected_revision: route.revision, expected_organization_revision: route.organization_revision, request_key: randomUUID(),
  });
  const review = await post(request, base + '/path/previews', { draft_id: draft.draft_id });
  const adopted = await post(request, base + '/path/decisions', { draft_id: draft.draft_id, expected_revision: review.revision,
    expected_draft_revision: review.draft_revision, review_key: review.review_key, request_key: randomUUID() });
  const commitments = base + '/commitments';
  const view = await (await request.get(commitments)).json();
  const schedule = await post(request, commitments + '/drafts', { route_version_id: adopted.adopted_version_id,
    items: [{ id: null, node_id: 'substitution', action_id: first.action_id, delegation_id: first.delegation_id,
      estimate_min_minutes: 15, estimate_max_minutes: 25, due_at: null, timezone: null, reason: '', source_refs: [] }],
    reason: '', draft_id: null, expected_revision: view.revision, request_key: randomUUID() });
  const preview = await post(request, commitments + '/previews', { draft_id: schedule.draft_id });
  await post(request, commitments + '/confirm', { draft_id: schedule.draft_id, expected_revision: preview.revision,
    expected_draft_revision: preview.draft_revision, review_key: preview.review_key, request_key: randomUUID() });
  return first.plan_id;
}

async function screenshot(page: Page, name: string) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(393);
  await page.screenshot({ path: `../tmp/verify-20261202-plans/plans-${name}.png` });
}

async function verifyDark(surface: Locator) {
  await expect(surface).toBeVisible();
  const rgb = await surface.evaluate(el => getComputedStyle(el).backgroundColor);
  expect(rgb).toMatch(/^rgb\(/);
  expect(Math.max(...rgb.match(/\d+/g)!.map(Number))).toBeLessThan(65);
}

test('计划在手机上横滑切换，保留任务与模型入口，夜间三视图及弹窗使用深色表面', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await authorize(page);
  const id = await seedPlans(page.request);
  await page.goto('/?view=plans&plan=' + id);
  const list = page.getByRole('navigation', { name: '计划列表' });
  const create = page.getByRole('button', { name: '创建学习计划', exact: true });
  await expect(create).toHaveCSS('background-color', 'rgb(215, 53, 32)');
  await expect(create).toHaveCSS('width', '40px');
  await expect(list.getByRole('progressbar')).toHaveCount(3);
  await list.getByRole('button', { name: /电磁学错题整理/ }).click();
  await expect(page.locator('.learning-plan-hero h2')).toHaveText('电磁学错题整理');
  await list.getByRole('button', { name: /微积分基础冲刺/ }).click();
  expect(await list.evaluate(el => el.scrollWidth > el.clientWidth && el.scrollHeight === el.clientHeight && el.clientHeight < 100)).toBe(true);
  await expect(list.locator('[aria-pressed=true] .learning-plan-progress__track')).toHaveCSS('height', '3px');
  const hero = page.locator('.learning-plan-hero');
  await expect(hero.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '50');
  await expect(hero.getByRole('button', { name: '调整目标状态' })).toBeVisible();
  const task = page.locator('.learning-plan-task').first();
  await expect(task).toBeVisible();
  await screenshot(page, 'day-tasks');
  await page.getByRole('button', { name: '计划模型' }).click();
  await expect(page.locator('#plan-model-panel .model-control')).toBeVisible();
  await page.getByRole('button', { name: '计划模型' }).click();
  await task.locator('.model-control-entry > summary').click();
  await expect(task.locator('.model-control')).toBeVisible();
  await task.locator('.model-control-entry > summary').click();
  const coach = page.getByRole('button', { name: '自动复盘', exact: true });
  await coach.click();
  await expect(page.getByRole('region', { name: '计划后台教练' })).toBeVisible();
  await coach.click();
  await page.getByRole('button', { name: '添加任务', exact: true }).click();
  await expect(page.getByRole('dialog', { name: '添加任务' }).getByLabel('任务名称')).toBeVisible();
  await page.keyboard.press('Escape');

  await page.evaluate(() => localStorage.setItem('nautilus.ui.theme', 'night'));
  await page.reload();
  await expect(page.locator('html')).toHaveAttribute('data-nautilus-theme', 'night');
  const views = page.getByRole('navigation', { name: '计划视图' });
  for (const surface of [page.locator('.learning-plans'), hero, task, views]) await verifyDark(surface);
  await screenshot(page, 'night-tasks');
  await views.getByRole('button', { name: '路径图' }).click();
  await verifyDark(page.locator('.learning-path-canvas__stage.is-current'));
  await page.getByRole('button', { name: '全图', exact: true }).click();
  await page.locator('.learning-path-canvas').evaluate(canvas => canvas.scrollIntoView({ block: 'center' }));
  await screenshot(page, 'night-path');
  await views.getByRole('button', { name: '近期安排' }).click();
  await verifyDark(page.locator('.commitment-item--next'));
  await screenshot(page, 'night-commitments');
  await views.getByRole('button', { name: /任务/ }).click();
  await expect(task).toBeVisible();
  await create.click();
  const dialog = page.getByRole('dialog', { name: '创建学习计划' });
  await verifyDark(dialog);
  await verifyDark(dialog.getByLabel('计划名称'));
  await screenshot(page, 'night-dialog');
  expect(errors).toEqual([]);
});
