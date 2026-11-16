import { expect, test } from '@playwright/test';
import { authorize } from './fact-helpers';

test.beforeEach(async ({ page }) => {
  await authorize(page);
  const conversations = await (await page.request.get('/api/ai/conversations')).json();
  for (const conversation of conversations) expect((await page.request.delete(`/api/ai/conversations/${conversation.id}`)).ok()).toBeTruthy();
});

test('saved process trace keeps reasoning, tools, and answer in order', async ({ page }) => {
  const mockBase = process.env.NAUTILUS_E2E_MOCK_PROVIDER_URL ?? 'http://127.0.0.1:8013/v1';
  const provider = await page.request.put('/api/ai/provider', { data: {
    display_name: 'Process trace test provider', base_url: mockBase, model: 'mock-success',
    api_key: 'synthetic-process-test-key', enabled: true, request_timeout_seconds: 15,
    api_protocol: 'openai_compatible',
  } });
  expect(provider.ok()).toBeTruthy();
  await page.reload();
  await page.getByRole('button', { name: '学习室', exact: true }).click();
  await page.getByRole('button', { name: '新的学习', exact: false }).click();
  const input = page.getByLabel('输入学习问题');
  await input.fill('Synthetic process question');
  const sent = page.waitForRequest(request => request.url().endsWith('/messages') && request.method() === 'POST');
  await input.press('Enter');
  const response = await (await sent).response();
  const { run } = await response!.json();
  await expect(page.locator('.ai-message--assistant').first()).toContainText('完成');
  const now = '2026-09-26T12:00:00Z';
  const part = (id: string, type: 'activity' | 'reasoning' | 'text' | 'tool', extra: Record<string, unknown> = {}) => ({ id, type, status: 'succeeded', started_at: now, finished_at: now, duration_ms: 1250, ...extra });
  let routeHits = 0;
  await page.route(`**/api/ai/conversations/${run.conversation_id}`, async route => {
    routeHits += 1;
    const original = await route.fetch();
    const data = await original.json();
    const assistant = data.messages.find((message: { id: string }) => message.id === run.response_message_id);
    assistant.generation_trace = { version: 1, status: 'failed', started_at: now, finished_at: now, elapsed_ms: 6000, parts: [
      part('r1', 'reasoning', { text: '先辨认问题' }),
      part('t1', 'tool', { name: 'search_web', query: 'synthetic evidence', service_name: 'Synthetic JS', result: { mode: 'external', status: 'succeeded', service_name: 'Synthetic JS', query: 'synthetic evidence', items: [{ title: 'Synthetic source', url: 'https://example.com/process-proof', text: 'Evidence' }] } }),
      part('r2', 'reasoning', { text: '对比来源' }),
      part('t2', 'tool', { name: 'artifact_create', label: '制作象棋棋盘', status: 'failed', summary: '提交完整作品定义；开始执行作品检查。', message: '前 1 项通过；第 2 项文字检查未通过。原因：预期显示黑方先行，实际显示白方先行。', check_steps: [
        { index: 1, op: 'visible', status: 'succeeded', selector: '#board' },
        { index: 2, op: 'text', status: 'failed', selector: '.turn', value: '黑方先行', feedback: '预期显示黑方先行，实际显示白方先行。' },
        { index: 3, op: 'reload', status: 'not_run' },
      ] }),
      part('net', 'activity', { label: '模型调用', status: 'failed', message: '无法连接提供方：RemoteProtocolError' }),
      part('mid', 'text', { text: '中途说明。' }),
      part('r3', 'reasoning', { text: '完成核对' }),
      part('answer', 'text', { text: '最终回答。' }),
    ] };
    await route.fulfill({ response: original, contentType: 'application/json', body: JSON.stringify(data) });
  });
  await page.reload();
  await expect.poll(() => routeHits).toBeGreaterThan(0);
  const answer = page.locator('.ai-message--assistant').first();
  const responseView = answer.locator('.ai-assistant-response');
  await expect(responseView.getByRole('button', { name: /思考与工具/ })).toHaveAttribute('aria-expanded', 'true');
  await expect(responseView.getByText('中途说明。')).toBeVisible();
  await expect(responseView.getByText('最终回答。')).toBeVisible();
  await expect(responseView.getByRole('button', { name: /制作象棋棋盘.*失败.*1.3 秒/ })).toBeVisible();
  const search = responseView.getByRole('button', { name: /联网搜索/ });
  await expect(search).toHaveAttribute('aria-expanded', 'false');
  await search.click();
  await expect(responseView.getByText('工具：search_web')).toBeVisible();
  const check = responseView.getByRole('button', { name: /制作象棋棋盘.*失败/ });
  await expect(check).toHaveAttribute('aria-expanded', 'false');
  await check.click();
  await expect(responseView.getByText('artifact_create(…)')).toBeVisible();
  await responseView.locator('.artifact-inline-checks > summary').click();
  await responseView.locator('.ai-process-check-steps li').nth(1).locator('summary').click();
  await expect(responseView.locator('.ai-process-check-steps li')).toHaveCount(3);
  await expect(responseView.locator('.ai-process-check-steps li').nth(0)).toHaveAttribute('data-status', 'succeeded');
  await expect(responseView.locator('.ai-process-check-steps li').nth(1)).toHaveAttribute('data-status', 'failed');
  await expect(responseView.locator('li[data-status=failed] [role=alert]')).toContainText('实际显示白方先行');
  await expect(responseView.getByText('预期显示黑方先行，实际显示白方先行。').first()).toBeVisible();
  await expect(responseView.getByText('无法连接提供方：RemoteProtocolError')).toBeVisible();
  await expect(responseView.getByText('先辨认问题')).toHaveCount(0);
  await expect(responseView.getByText('对比来源')).toHaveCount(0);
  await responseView.getByRole('button', { name: '查看来源与检索过程' }).first().click();
  const detail = page.getByRole('dialog', { name: '联网搜索详情' });
  await expect(detail.getByRole('link', { name: 'Synthetic source' })).toHaveAttribute('href', 'https://example.com/process-proof');
  await detail.getByRole('button', { name: '关闭搜索详情' }).click();
  await page.screenshot({ path: '/tmp/nautilus-process-trace-failed.png', fullPage: true });
  await expect(answer.locator(':scope > .search-result-block')).toHaveCount(0);
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(responseView.locator('li[data-status=failed] [role=alert]')).toContainText('实际显示白方先行');
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
  await page.screenshot({ path: '/tmp/nautilus-process-trace-failed-mobile.png', fullPage: true });
});

test('long live reasoning follows new text, pauses for reading, and collapses when complete', async ({ page }) => {
  const mockBase = process.env.NAUTILUS_E2E_MOCK_PROVIDER_URL ?? 'http://127.0.0.1:8013/v1';
  const provider = await page.request.put('/api/ai/provider', { data: {
    display_name: 'Long reasoning preview provider', base_url: mockBase, model: 'mock-long-reasoning',
    api_key: 'synthetic-process-test-key', enabled: true, request_timeout_seconds: 15,
    api_protocol: 'openai_compatible',
  } });
  expect(provider.ok()).toBeTruthy();
  await page.reload();
  await page.getByRole('button', { name: '学习室', exact: true }).click();
  await page.getByRole('button', { name: '新的学习', exact: false }).click();
  const input = page.getByLabel('输入学习问题');
  await input.fill('检查长思考的自动滚动。');
  const sent = page.waitForResponse(response => response.url().endsWith('/messages') && response.request().method() === 'POST');
  await input.press('Enter');
  const { run } = await (await sent).json();
  const answer = page.locator('.ai-message--assistant').last();
  const indicator = answer.getByRole('status', { name: '正在生成回答' });
  const scroll = answer.getByLabel('思考内容');
  await expect.poll(() => scroll.evaluate(node => node.scrollHeight - node.clientHeight)).toBeGreaterThan(100);
  await expect.poll(() => scroll.evaluate(node => node.scrollHeight - node.clientHeight - node.scrollTop)).toBeLessThan(5);
  await expect(indicator).toBeVisible();
  await scroll.hover();
  await page.mouse.wheel(0, -140);
  await expect(answer.getByRole('button', { name: '回到最新' })).toBeVisible();
  const heldTop = await scroll.evaluate(node => node.scrollTop);
  const heldLength = (await scroll.textContent() ?? '').length;
  await expect.poll(async () => (await scroll.textContent() ?? '').length).toBeGreaterThan(heldLength + 12);
  expect(Math.abs(await scroll.evaluate(node => node.scrollTop) - heldTop)).toBeLessThan(5);
  await answer.getByRole('button', { name: '回到最新' }).click();
  await expect.poll(() => scroll.evaluate(node => node.scrollHeight - node.clientHeight - node.scrollTop)).toBeLessThan(5);
  await expect(answer.locator('.ai-message-content')).toContainText('思考完成', { timeout: 15000 });
  await expect(answer.getByRole('button', { name: /已思考/ })).toBeVisible();
  await expect(answer.getByRole('button', { name: /已思考/ })).toHaveAttribute('aria-expanded', 'false');
  await expect(scroll).toHaveCount(0);
  await expect(answer.getByLabel('最新作品代码片段')).toContainText('svg');
  await expect(indicator).toBeVisible();
  const overview = answer.getByRole('button', { name: /思考与工具/ });
  await expect(overview).toHaveAttribute('aria-expanded', 'false');
  await expect(indicator).toHaveCount(0);
  await expect(answer.locator('.ai-process-reasoning')).toHaveCount(0);
  await overview.click();
  await answer.getByRole('button', { name: /已思考/ }).click();
  await expect(answer.getByLabel('思考内容')).toContainText('用户上翻回看时先停在原处');
  const saved = await (await page.request.get(`/api/ai/conversations/${run.conversation_id}`)).json();
  const assistant = saved.messages.find((message: { id: string }) => message.id === run.response_message_id);
  expect(assistant.generation_trace?.status).toBe('succeeded');
  expect(assistant.generation_trace?.parts.find((part: { type: string; text?: string }) => part.type === 'reasoning')?.text.length).toBeGreaterThan(500);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
});

test('live tool run preserves process and sources after reload', async ({ page }) => {
  test.setTimeout(60_000);
  const mockBase = process.env.NAUTILUS_E2E_MOCK_PROVIDER_URL ?? 'http://127.0.0.1:8013/v1';
  const provider = await page.request.put('/api/ai/provider', { data: {
    display_name: 'Process trace live provider', base_url: mockBase, model: 'mock-process-tools',
    api_key: 'synthetic-process-test-key', enabled: true, request_timeout_seconds: 15,
    api_protocol: 'openai_compatible',
  } });
  expect(provider.ok()).toBeTruthy();
  const settings = await (await page.request.get('/api/search/settings')).json();
  const service = { id: crypto.randomUUID(), kind: 'custom_js', name: 'Synthetic JS', options: {
    name: '', search_script: `function search(query,maxResults){ return {items:[{title:'Source for '+query,url:'https://example.com/process-proof',text:'Synthetic evidence for '+query,publishedDate:'2026-01-01'}]}; }`, scrape_script: '',
  }, secret_updates: {} };
  expect((await page.request.put('/api/search/settings', { data: {
    revision: settings.revision, services: [service], selected_service_id: service.id,
    result_size: 5, timeout_seconds: 15, max_requests: 3,
  } })).ok()).toBeTruthy();
  await page.reload();
  await page.getByRole('button', { name: '学习室', exact: true }).click();
  await page.getByRole('button', { name: '新的学习', exact: false }).click();
  await page.getByRole('button', { name: '更多输入功能', exact: true }).click();
  await page.getByRole('dialog', { name: '更多输入功能' }).getByRole('button', { name: /联网搜索：/ }).click();
  await page.getByRole('dialog', { name: '联网搜索选择' }).getByRole('button', { name: /外部服务/ }).click();
  await page.keyboard.press('Escape');
  await page.keyboard.press('Escape');
  const input = page.getByLabel('输入学习问题');
  await expect(input).toBeEnabled();
  await input.fill('Synthetic live process question');
  const sent = page.waitForRequest(request => request.url().endsWith('/messages') && request.method() === 'POST');
  await input.press('Enter');
  const answer = page.locator('.ai-message--assistant').last();
  await expect(answer.getByRole('button', { name: /正在思考|等待模型回复|思考与工具/ })).toBeVisible();
  const response = await (await sent).response();
  const { run } = await response!.json();
  await expect(answer).toContainText('思考与工具步骤已按发生顺序保留。', { timeout: 30000 });
  const saved = await (await page.request.get(`/api/ai/conversations/${run.conversation_id}`)).json();
  const assistant = saved.messages.find((message: { id: string }) => message.id === run.response_message_id);
  expect(assistant.generation_trace?.parts.map((part: {type:string}) => part.type)).toEqual(['activity', 'reasoning', 'text', 'tool', 'activity', 'reasoning', 'tool', 'activity', 'reasoning', 'text']);
  const processOverview = answer.getByRole('button', { name: /思考与工具/ });
  await expect(processOverview).toHaveAttribute('aria-expanded', 'false');
  await processOverview.click();
  await expect(processOverview).toHaveAttribute('aria-expanded', 'true');
  await expect(answer.locator('.ai-process-activity')).toHaveCount(0);
  await expect(answer.locator('.ai-process-tool')).toHaveCount(2);
  await expect(answer.locator('.ai-process-reasoning')).toHaveCount(3);
  await answer.getByRole('button', { name: /已思考/ }).first().click();
  await expect(answer.getByText('先核对这个问题需要哪些外部依据。')).toBeVisible();
  await page.reload();
  const restored = page.locator('.ai-message--assistant').first();
  await expect(restored.getByRole('button', { name: /思考与工具/ })).toHaveAttribute('aria-expanded', 'false');
  await restored.getByRole('button', { name: /思考与工具/ }).click();
  await restored.getByRole('button', { name: /已思考/ }).first().click();
  await restored.locator('.ai-process-tool').filter({ hasText: '联网搜索' }).first().getByRole('button', { name: /联网搜索/ }).click();
  await restored.getByRole('button', { name: '查看来源与检索过程' }).first().click();
  await expect(page.getByRole('dialog', { name: '联网搜索详情' })).toBeVisible();
  await expect(restored.locator('.ai-process-tool')).toHaveCount(2); // Opening detail keeps its step mounted as the group expands.
  await page.getByRole('dialog', { name: '联网搜索详情' }).getByRole('button', { name: '关闭搜索详情' }).click();
  await expect(restored.locator('.ai-process-tool')).toHaveCount(2);
  await page.screenshot({ path: '/tmp/nautilus-process-trace.png' });
  await restored.getByRole('button', { name: '查看来源与检索过程' }).first().click();
  await expect(page.getByRole('dialog', { name: '联网搜索详情' }).getByRole('link', { name: /Source for Nautilus process reference/ })).toHaveAttribute('href', 'https://example.com/process-proof');
  await page.screenshot({ path: '/tmp/nautilus-process-source-detail.png' });
  await page.getByRole('dialog', { name: '联网搜索详情' }).getByRole('button', { name: '关闭搜索详情' }).click();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: '/tmp/nautilus-process-trace-mobile.png' });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
  await restored.getByRole('button', { name: '查看来源与检索过程' }).first().click();
  await expect(page.getByRole('dialog', { name: '联网搜索详情' })).toBeVisible();
  await page.screenshot({ path: '/tmp/nautilus-process-source-detail-mobile.png' });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
});

test('streamed artifact arguments paint code before execution, then fold into the process', async ({ page }) => {
  const provider = await page.request.put('/api/ai/provider', { data: {
    display_name: 'Streaming code fixture', base_url: process.env.NAUTILUS_E2E_MOCK_PROVIDER_URL,
    model: 'mock-code-preview', api_key: 'synthetic-preview-key', enabled: true, api_protocol: 'openai_compatible',
  } });
  expect(provider.ok()).toBeTruthy();
  await page.reload();
  await page.getByRole('button', {name:'学习室',exact:true}).click();
  await page.getByRole('button', {name:'新的学习',exact:false}).click();
  const input = page.getByLabel('输入学习问题');
  await input.fill('制作一个小作品');
  await input.press('Enter');
  const creation = page.locator('.artifact-creation-step');
  const pane = creation.getByLabel('作品代码片段');
  await expect(creation.getByRole('button', {name:/编写代码/})).toHaveAttribute('aria-expanded', 'true');
  await expect(creation.getByRole('button', {name:/artifact_create/})).toHaveCount(0);
  await expect(pane).toContainText('drawing tile 20');
  const observation = await pane.evaluate(async el => {
    const heights = new Set<number>(), lengths = new Set<number>(), tops = new Set<number>(), frames: number[] = [];
    const start = performance.now(); let last = start;
    await new Promise<void>(resolve => {
      function sample(now: number) {
        frames.push(now - last); last = now;
        heights.add(el.clientHeight); lengths.add(el.textContent?.length ?? 0); tops.add(el.firstElementChild!.getBoundingClientRect().top);
        if (now - start < 1100) requestAnimationFrame(sample); else resolve();
      }
      requestAnimationFrame(sample);
    });
    return {heights: [...heights], changes: lengths.size, scrollPositions: tops.size,
            p95ms: frames.sort((a,b) => a-b)[Math.floor(frames.length * .95)]};
  });
  console.log('Live code sample', observation);
  expect(observation.heights.length).toBe(1);
  expect(observation.changes).toBeGreaterThan(3);
  expect(observation.scrollPositions).toBeGreaterThan(8);
  await expect(page.locator('.generative-widget')).toBeVisible({timeout:30000});
  await expect(pane).toBeHidden();
  await page.getByRole('button', {name:/思考与工具/}).last().click();
  await creation.getByRole('button', {name:/制作/}).first().click();
  await expect(creation.getByRole('button', {name:/编写代码/})).toHaveAttribute('aria-expanded', 'false');
  const command = creation.getByRole('button', {name:'artifact_create 检查参数'});
  await command.click();
  await expect(creation.getByLabel('检查参数', {exact:true})).toContainText('#ready');
  await expect(creation.locator('summary').filter({hasText:'检查作品'})).toBeVisible();
  await expect(page.getByRole('button', {name:'artifact_create 检查参数'})).toHaveCount(1);

  // Reopen the same saved conversation in its v46 representation.
  await page.route('**/api/ai/conversations/*', async route => {
    if (route.request().method() !== 'GET') return route.continue();
    const response = await route.fetch();
    const detail = await response.json();
    for (const message of detail.messages ?? []) {
      for (const part of message.generation_trace?.parts ?? []) {
        if (part.type === 'code') { delete part.name; delete part.label; }
        delete part.code_ref;
      }
    }
    await route.fulfill({response, json:detail});
  });
  await page.reload();
  await page.getByRole('button', {name:/思考与工具/}).last().click();
  await creation.getByRole('button', {name:/制作/}).first().click();
  await expect(creation.getByRole('button', {name:/编写代码/})).toBeVisible();
  await expect(creation.getByRole('button', {name:'artifact_create 检查参数'})).toBeVisible();
});
