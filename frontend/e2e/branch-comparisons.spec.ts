import { expect, test } from '@playwright/test';
import { authorize } from './fact-helpers';

for (const kind of ['conversation', 'discussion']) test(`${kind}: compare, edit, save, source graph and continue`, async ({ page }) => {
  test.setTimeout(90_000);page.setDefaultTimeout(9_000);
  const errors: string[] = []; page.on('pageerror', error => errors.push(error.message));
  const routes = await (await page.request.get(`http://127.0.0.1:${process.env.NAUTILUS_E2E_BACKEND_PORT}/openapi.json`)).json();
  expect(routes.paths['/api/branch-comparisons/{kind}/{identifier}/previews']).toBeTruthy();
  await authorize(page);
  expect((await page.request.put('/api/ai/provider', { data: { display_name: 'Synthetic comparison', base_url: process.env.NAUTILUS_E2E_MOCK_PROVIDER_URL, model: 'mock-review', api_key: 'synthetic-comparison', enabled: true, request_timeout_seconds: 15 } })).ok()).toBeTruthy();
  await page.reload();
  if (kind === 'conversation') {
    await page.getByRole('button', { name: '学习室', exact: true }).click();
    await page.getByRole('button', { name: '新对话',exact:true }).click();
  } else {
    async function post(url:string,data:unknown) {
      const response=await page.request.post(url,{data});expect(response.ok(),await response.text()).toBeTruthy();return response.json();
    }
    const key=()=>crypto.randomUUID();
    const setup=await post('/api/learning/setup/confirm',{original_intent:'分支比较',goal_title:'解释边界',plan_title:'合成计划',action_title:'讨论两种学习顺序',
      context_key:'branches',object_description:'边界',behavior:'解释',outcome_context_key:'branches',stop_conditions:'说明判断',idempotency_key:key()});
    const verification=await post('/api/learning/verifications',{action_id:setup.action_id,delegation_id:setup.delegation_id,mode:'ai_challenge',request_key:key()});
    const questions=verification.challenge.questions as {id:string}[];
    const submitted=await post(`/api/learning/verifications/${verification.id}/submit`,{responses:Object.fromEntries(questions.map(q=>[q.id,'合成作答'])),evidence_condition:'independent',request_key:key()});
    const discussion=await post(`/api/learning/verifications/${verification.id}/discussions`,{submission_id:submitted.latest_submission_id,question_id:questions[0].id,request_key:key()});
    await page.goto(`/?view=records&discussion=${discussion.id}`);
  }
  const input = page.getByLabel(kind === 'conversation' ? '输入学习问题' : '继续提问或回答拓展问题', { exact: true });
  async function send(text: string) {
    const posted = page.waitForResponse(response => /\/messages$/.test(response.url()) && response.request().method() === 'POST');
    await input.fill(text); await input.press('Enter');
    const response = await posted; expect(response.ok()).toBeTruthy(); const data = await response.json();
    const id = kind === 'conversation' ? data.run.conversation_id : data.id;
    const path = kind === 'conversation' ? '/api/ai/conversations' : '/api/learning/discussions';
    await expect.poll(async () => { const result = await (await page.request.get(`${path}/${id}`)).json(); return kind === 'conversation' ? result.active_run === null : result.turns.at(-1)?.status === 'succeeded'; }, { timeout: 15_000 }).toBeTruthy();
    await expect(page.getByRole('button', { name: '取消生成', exact: true })).toHaveCount(0);
    return id as string;
  }
  const base = kind === 'conversation' ? '/api/ai/conversations' : '/api/learning/discussions';
  const rootId = await send('合成原思路：先理解问题。');
  const original = await (await page.request.get(`${base}/${rootId}`)).json();
  const answerId = kind === 'conversation' ? original.messages.find((item: { role: string }) => item.role === 'assistant').id : original.turns[0].id;
  const branchResponse = page.waitForResponse(response => response.url().endsWith('/branches') && response.request().method() === 'POST');
  await page.getByRole('button', { name: '从这里创建分支' }).first().click();
  expect((await branchResponse).ok()).toBeTruthy();
  const leftId = await send('合成分支甲：先检查边界。');
  const renamePath = (id: string) => `${base}/${id}${kind === 'discussion' ? '/title' : ''}`;
  expect((await page.request.patch(renamePath(leftId), { data: { title: '合成分支甲' } })).ok()).toBeTruthy();
  const added = await page.request.post(`${base}/${rootId}/branches`, { data: { [kind === 'conversation' ? 'message_id' : 'turn_id']: answerId, request_key: crypto.randomUUID() } });
  expect(added.ok()).toBeTruthy(); const branch = await added.json();
  const rightId = kind === 'conversation' ? branch.conversation.id : branch.id;
  expect((await page.request.patch(renamePath(rightId), { data: { title: '合成分支乙' } })).ok()).toBeTruthy();
  if(kind==='conversation') await page.getByRole('button',{name:'对话更多操作'}).click();
  await page.getByRole('button', { name: '分支图', exact: true }).click();
  const graph = page.getByRole('dialog', { name: '分支图', exact: true });
  await graph.locator('.branch-map-node').filter({ hasText: '合成分支乙' }).click();
  await graph.getByRole('button', { name: kind === 'conversation' ? '打开对话' : '打开讨论', exact: true }).click();
  async function pickInGraph(first: string, second: string) {
    await graph.getByRole('button', {name:'合并对话',exact:true}).click();
    const compare=graph.getByRole('button',{name:'比较来源',exact:true});
    await expect(compare).toBeDisabled();
    const firstNode = graph.locator(`.branch-map-node[data-node-id="${first}"]`);
    const secondNode = graph.locator(`.branch-map-node[data-node-id="${second}"]`);
    await firstNode.click();await expect(firstNode).toHaveAttribute('aria-pressed','true');
    await firstNode.click();await expect(firstNode).toHaveAttribute('aria-pressed','false');
    await firstNode.click();await secondNode.click();
    await expect(graph.locator('.br-ticket')).toHaveText(['A','B']);
    await expect(graph.locator('.branch-map-node:not(.is-merge-selected)').first()).toBeDisabled();
    await compare.click();
    const preview = graph.getByRole('region', { name: '分支比较' });
    await expect(preview).toBeVisible();
    await expect(preview.locator('select')).toHaveCount(0);
    return preview;
  }
  if(kind==='conversation') await page.getByRole('button',{name:'对话更多操作'}).click();
  await page.getByRole('button', { name: '分支图', exact: true }).click();
  const emptyComparison = await pickInGraph(rootId, rightId);
  await expect(emptyComparison.getByRole('status')).toContainText('内容相同，没有新增内容可合并');
  await expect(emptyComparison.getByRole('button', { name: '创建合并对话', exact: true })).toHaveCount(0);
  await graph.getByRole('button', { name: '返回图中选取', exact: true }).click();
  await expect(graph.getByRole('heading',{name:'选择来源 2/2'})).toBeVisible();
  await graph.getByRole('button', { name: '取消合并', exact: true }).click();
  await expect(graph.locator('.branch-map-pick-badge')).toHaveCount(0);
  await graph.getByRole('button', { name: '关闭分支图', exact: true }).click();
  await send('合成分支乙：换一个例子理解。');
  if(kind==='conversation') await page.getByRole('button',{name:'对话更多操作'}).click();
  await page.getByRole('button', { name: '分支图', exact: true }).click();
  const compare = await pickInGraph(leftId, rightId);
  await expect(compare.getByRole('button',{name:'创建合并对话'})).toBeDisabled();
  await compare.getByRole('button',{name:'采用 A · 学习顺序'}).click();
  await expect(compare.getByRole('button',{name:'创建合并对话'})).toBeEnabled();
  await compare.getByRole('button',{name:'手动合并'}).click();
  await compare.getByLabel('手动合并 · 学习顺序').fill('本人整理：理解问题后，补充边界例子。');
  await compare.getByRole('button',{name:'采用这段'}).click();
  await compare.getByRole('button',{name:'查看原文 B · 学习顺序'}).click();
  await expect(graph.getByRole('heading',{name:'原回答'})).toBeVisible();
  await expect(graph.getByRole('button',{name:'取消合并'})).toBeVisible();
  await expect.poll(()=>page.evaluate(()=>Boolean(history.state?.nautilusBranchMap))).toBe(true);
  await page.goBack();
  await expect(compare.getByText('本人整理：理解问题后，补充边界例子。')).toBeVisible();
  await compare.getByRole('button',{name:'编辑标题'}).click();
  await compare.getByRole('textbox',{name:'新对话标题'}).fill('合成两路结论');
  await compare.getByRole('button',{name:'完成编辑'}).click();
  await graph.screenshot({ path: `/tmp/nautilus-e1-${kind}-desktop.png` });
  await page.setViewportSize({ width: 390, height: 900 });
  await compare.getByRole('button', { name: '创建合并对话' }).scrollIntoViewIfNeeded();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
  await page.screenshot({ path: `/tmp/nautilus-e1-${kind}-390.png` });
  const accepted = page.waitForResponse(response => response.url().endsWith('/api/branch-comparisons/confirm'));
  await compare.getByRole('button', { name: '创建合并对话' }).click();
  const response = await accepted; expect(response.ok()).toBeTruthy(); const merged = (await response.json()).id;
  await expect(graph).toBeHidden();
  const context = page.getByRole('region', { name: '合并对话起点' });
  await expect(context).toBeVisible();
  await expect(context.getByText('本人整理：理解问题后，补充边界例子。', { exact: true })).toBeVisible();
  await expect(page.getByText('整理这两条分支的结论（已确认）', { exact: true })).toHaveCount(0);
  await expect(context.locator('.merged-context__sources button')).toHaveCount(2);
  await page.screenshot({ path: `/tmp/nautilus-merge-context-${kind}-390.png`, fullPage: true });
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.screenshot({ path: `/tmp/nautilus-merge-context-${kind}-desktop.png`, fullPage: true });
  expect(await send('从结论继续举一个例子。')).toBe(merged);
  await expect(context.locator('.merged-context__content')).not.toHaveAttribute('open', '');
  await context.getByText('这次合并保留的内容', { exact: true }).click();
  await expect(context.getByText('本人整理：理解问题后，补充边界例子。', { exact: true })).toBeVisible();
  if(kind==='conversation') await page.getByRole('button',{name:'对话更多操作'}).click();
  await page.getByRole('button', { name: '分支图', exact: true }).click();
  await expect(graph.locator('.branch-map-node')).toHaveCount(4);
  await expect(graph.locator('.branch-map-lines path')).toHaveCount(4);
  const incoming = graph.locator(`.branch-map-lines path[data-target-id="${merged}"]`);
  expect(await incoming.evaluateAll(elements => elements.map(element => element.getAttribute('data-source-id')).sort())).toEqual([leftId, rightId].sort());
  await expect(graph.locator(`.branch-map-lines path[data-source-id="${rootId}"][data-target-id="${merged}"]`)).toHaveCount(0);
  await graph.locator(`.branch-map-node[data-node-id="${merged}"]`).click();
  await expect(graph.locator('.branch-map-merge-sources button')).toHaveCount(2);
  await graph.screenshot({ path: `/tmp/nautilus-merge-graph-${kind}-desktop.png` });
  await page.setViewportSize({ width: 390, height: 900 });
  await graph.screenshot({ path: `/tmp/nautilus-merge-graph-${kind}-390.png` });
  await graph.locator('.branch-map-viewport').click({position:{x:1,y:1}});
  await graph.getByRole('button', { name: '关闭分支图', exact: true }).click();
  await context.locator('.merged-context__sources button').last().click();
  await expect(input).toBeEnabled();
  if(kind==='discussion'){
    await expect.poll(()=>new URL(page.url()).searchParams.get('discussion')).toBe(rightId);
    await page.goBack();
    await expect.poll(()=>new URL(page.url()).searchParams.get('discussion')).toBe(rootId);
    await expect(page.locator(`#turn-${answerId}`)).toBeInViewport();
  }
  expect(errors).toEqual([]);
});
