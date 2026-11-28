import { expect, test, type Page } from '@playwright/test';
import { mkdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { authorize } from './fact-helpers';

const output = fileURLToPath(new URL('../../tmp/formal-room-check', import.meta.url));
test.use({ actionTimeout: 10000 });
async function configure(page: Page, model: string) {
  const response = await page.request.put('/api/ai/provider', { data: {
    display_name: '学习室隔离验证', base_url: process.env.NAUTILUS_E2E_MOCK_PROVIDER_URL,
    model, api_key: 'synthetic-room-key', enabled: true, request_timeout_seconds: 20,
  } });
  expect(response.ok()).toBeTruthy();
}
async function finish(page: Page) {
  await expect(page.locator('.scene-send[aria-label="停止生成"]')).toHaveCount(0, { timeout: 25000 });
  await expect(page.getByLabel('输入学习问题', { exact: true })).toBeEnabled();
}
async function shot(page: Page, name: string) {
  await page.evaluate(() => document.fonts.ready);
  mkdirSync(output, { recursive: true });
  await page.screenshot({ path: resolve(output, `${name}.png`) });
}
async function fit(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
  const composer = await page.locator('.scene-composer').boundingBox();
  await expect(page.getByRole('navigation', { name: '主导航' })).toHaveCount(0);
  const messages = await page.locator('.ai-message-list').boundingBox();
  expect(composer!.y + composer!.height).toBeLessThanOrEqual(page.viewportSize()!.height);
  expect(messages!.height).toBeGreaterThan(100);
  expect(composer!.y + composer!.height).toBeGreaterThan(page.viewportSize()!.height - 20);
}

test('approved room keeps real message, attachment, edit, stop and menu flows usable', async ({ page }) => {
  test.setTimeout(90000);
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.setViewportSize({ width: 412, height: 915 });
  await authorize(page);
  await configure(page, 'mock-python');
  await page.reload();
  await page.getByRole('navigation', { name: '主导航' }).getByRole('button', { name: '学习室', exact: true }).click();
  await expect(page.locator('.conversation-hub')).toBeVisible();
  await expect(page.locator('.study-clock')).toHaveCount(0);
  await page.getByRole('button', { name: '新的学习 ＋', exact: true }).click();
  const input = page.getByLabel('输入学习问题', { exact: true });
  await expect(input).toBeEnabled();
  await input.fill('为什么 words[-1] 会取到最后一项？');
  await input.press('Shift+Enter');
  await expect(input).toHaveValue('为什么 words[-1] 会取到最后一项？\n');
  await page.getByRole('button', { name: '发送问题', exact: true }).click();
  await expect(page.getByRole('button', { name: '运行代码', exact: true })).toBeVisible({ timeout: 25000 });
  await finish(page);
  await expect(page.locator('.ai-message--user')).toContainText('words[-1]');
  await expect(page.locator('.room-conversation-title')).not.toHaveText('学习室');
  const teacherBody = page.locator('.ai-message--assistant .ai-message-content').first();
  const teacherActions = page.locator('.ai-message--assistant .ai-reply-actions').first();
  const teacherBodyBox = await teacherBody.boundingBox();
  const teacherActionsBox = await teacherActions.boundingBox();
  expect(teacherBodyBox).not.toBeNull();
  expect(teacherActionsBox).not.toBeNull();
  expect(teacherActionsBox!.y - (teacherBodyBox!.y + teacherBodyBox!.height)).toBeLessThan(28);
  const userBubble = page.locator('.ai-message--user .ai-user-bubble').first();
  const userActions = page.locator('.ai-message--user .ai-user-actions').first();
  const userBubbleBox = await userBubble.boundingBox();
  const userActionsBox = await userActions.boundingBox();
  expect(userBubbleBox).not.toBeNull();
  expect(userActionsBox).not.toBeNull();
  expect(userBubbleBox!.width).toBeLessThan(await page.locator('.ai-message-list').evaluate(node => node.clientWidth * 0.8));
  expect(userActionsBox!.y).toBeGreaterThanOrEqual(userBubbleBox!.y + userBubbleBox!.height - 1);
  const titleFrame = page.locator('.room-conversation-title svg');
  await expect(titleFrame.locator('path').first()).toHaveAttribute('fill', '#D73520');
  await expect(titleFrame.locator('path').nth(1)).toHaveAttribute('fill', '#161B1F');
  await expect(page.locator('.room-scroll-header')).toHaveCSS('transition-property', 'transform');
  await expect(page.locator('.ai-room-header')).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)');
  await fit(page);
  await shot(page, 'reading-412');

  await page.setViewportSize({ width: 412, height: 600 });
  const messageList = page.locator('.ai-message-list');
  await messageList.evaluate(node => { node.scrollTop = 0; });
  const listBox = await messageList.boundingBox();
  await page.mouse.move(listBox!.x + listBox!.width / 2, listBox!.y + listBox!.height / 2);
  await page.mouse.wheel(0, 650);
  await expect(page.locator('.ai-room-chat')).toHaveClass(/room-header-hidden/);
  // Hiding must not resize the scroller or bounce back on its own.
  await page.waitForTimeout(220);
  await expect(page.locator('.ai-room-chat')).toHaveClass(/room-header-hidden/);
  const hiddenBox = await messageList.boundingBox();
  expect(hiddenBox!.height).toBeCloseTo(listBox!.height, 0);
  expect(hiddenBox!.y).toBeCloseTo(listBox!.y, 0);
  await page.mouse.wheel(0, -650);
  await expect(page.locator('.ai-room-chat')).not.toHaveClass(/room-header-hidden/);
  await page.waitForTimeout(220);
  await expect(page.locator('.ai-room-chat')).not.toHaveClass(/room-header-hidden/);
  expect((await messageList.boundingBox())!.height).toBeCloseTo(listBox!.height, 0);
  await page.setViewportSize({ width: 412, height: 915 });

  await page.getByRole('button', { name: '复制代码', exact: true }).click();
  await expect(page.locator('.python-block')).toContainText('已复制');
  await page.getByRole('button', { name: '运行代码', exact: true }).click();
  await expect(page.getByRole('dialog', { name: '运行 Python 代码' })).toBeVisible();
  await page.getByRole('button', { name: '关闭代码运行' }).click();
  await page.getByRole('button',{name:'对话更多操作'}).click();
  await page.getByRole('button', { name: '对话历史', exact: true }).click();
  await expect(page.getByLabel('对话列表')).toBeVisible();
  await page.keyboard.press('Escape');
  const menu=page.getByRole('dialog',{name:'对话操作',exact:true});
  await expect(menu).toBeVisible();
  await menu.getByRole('button',{name:'对话信息',exact:true}).click();
  await expect(page.getByRole('dialog',{name:'对话信息',exact:true})).toBeVisible();
  await page.keyboard.press('Escape');
  await page.keyboard.press('Escape');
  await page.locator('.room-clock').getByLabel('学习计时', { exact: true }).click();
  await expect(page.getByRole('button', { name: '计时', exact: true })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('button', { name: '进入沉浸', exact: true })).toHaveCount(0);
  await expect(page.getByRole('navigation', { name: '主导航' })).toHaveCount(0);

  await page.locator('.ai-message--user').hover();
  await page.locator('.ai-message--user').getByRole('button', { name: '修改', exact: true }).click();
  await expect(page.getByLabel('修改消息内容')).toBeFocused();
  await page.getByLabel('修改消息内容').fill('改问：如何读取倒数第二项？');
  await page.getByRole('button', { name: '取消', exact: true }).click();
  await expect(page.locator('.ai-message--user')).toContainText('words[-1]');
  await page.locator('.ai-message--user').hover();
  await page.locator('.ai-message--user').getByRole('button', { name: '修改', exact: true }).click();
  await page.getByLabel('修改消息内容').fill('改问：如何读取倒数第二项？');
  await page.getByRole('button', { name: '发送', exact: true }).click();
  await finish(page);
  await expect(page.locator('.ai-message--user')).toContainText('倒数第二项');
  await page.locator('.ai-message--user').hover();
  await expect(page.getByLabel('消息 2/2')).toBeVisible();

  await page.getByRole('button', { name: '更多输入功能' }).click();
  await expect(page.getByRole('button', { name: '文件', exact: true })).toBeVisible();
  const chooser=page.waitForEvent('filechooser');
  await page.getByRole('button',{name:'文件',exact:true}).click();
  await (await chooser).setFiles({ name: 'room-check.txt', mimeType: 'text/plain', buffer: Buffer.from('合成学习资料：负数索引从末尾计算。') });
  await expect(page.getByLabel('待发送附件')).toContainText('room-check.txt');
  await input.fill('结合附件继续解释');
  await shot(page, 'attachment-412');
  await page.getByRole('button', { name: '发送问题', exact: true }).click();
  await finish(page);
  await expect(page.locator('.ai-message--user').last()).toContainText('room-check.txt');
  await expect(page.locator('.scene-composer-tools')).toHaveCount(0);
  await page.getByRole('button', { name: '更多输入功能', exact: true }).click();
  await expect(page.getByRole('button', { name: '本次对话资料', exact: true })).toBeVisible();
  await expect(page.getByRole('dialog',{name:'更多输入功能',exact:true}).getByRole('button',{name:/^联网搜索/})).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog', { name: '更多输入功能', exact: true })).toHaveCount(0);

  await page.setViewportSize({ width: 1280, height: 900 });
  await fit(page);
  await shot(page, 'reading-wide');
  await page.setViewportSize({ width: 360, height: 600 });
  await input.fill('键盘空间检查\n第二行\n第三行');
  await fit(page);
  await shot(page, 'input-short-360');

  await configure(page, 'mock-slow');
  await page.reload();
  await expect(input).toBeEnabled();
  await input.fill('合成慢速回答，用于停止检查');
  await input.press('Enter');
  const stop = page.getByRole('button', { name: '停止生成', exact: true });
  await expect(stop).toBeVisible();
  await stop.click();
  await finish(page);
  await expect(page.locator('.ai-message--canceled').last()).toBeVisible();
  expect(errors).toEqual([]);
});
