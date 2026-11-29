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
  await expect(page.getByRole('region',{name:'学习室入口'})).toBeVisible();
  await expect(page.locator('.study-clock')).toHaveCount(0);
  await page.getByRole('button', { name: '新对话', exact: true }).click();
  const input = page.getByLabel('输入学习问题', { exact: true });
  await expect(input).toBeEnabled();
  await input.fill('为什么 words[-1] 会取到最后一项？');
  await input.press('Shift+Enter');
  await expect(input).toHaveValue('为什么 words[-1] 会取到最后一项？\n');
  await page.getByRole('button', { name: '发送问题', exact: true }).click();
  await expect(page.getByRole('button', { name: '运行代码', exact: true })).toBeVisible({ timeout: 25000 });
  await finish(page);
  await expect(page.locator('.ai-message--user')).toContainText('words[-1]');
  await expect(page.locator('.room-title-badge')).not.toHaveText('学习室');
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
  const blades = page.locator('.room-title-badge i');
  await expect(blades.first()).toHaveCSS('background-color','rgb(239, 68, 45)');
  await expect(blades.last()).toHaveCSS('background-color','rgb(37, 85, 122)');
  await expect(page.locator('.room-title-badge')).toHaveCSS('font-size','18px');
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
  const menu=page.getByRole('dialog',{name:'对话操作',exact:true});
  await expect(menu.getByRole('button',{name:'对话历史'})).toHaveCount(0);
  await menu.getByRole('button',{name:'对话详情',exact:true}).click();
  const info=page.getByRole('dialog',{name:'对话详情',exact:true});
  await expect(info.getByRole('button',{name:'重新生成标题'})).toBeVisible();
  await expect(info.getByText('提示与回答记录')).toHaveCount(0);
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
  await input.fill('排队后取消的合成消息');
  await page.getByRole('button',{name:'排队',exact:true}).click();
  await expect(page.locator('.queue-item')).toHaveCount(1);
  await page.getByLabel('取消排队').click();
  await expect(page.locator('.queue-item')).toHaveCount(0);
  await input.fill('排队并在本轮结束后发送');
  await page.getByRole('button',{name:'排队',exact:true}).click();
  await input.fill('优先打断并发送');
  await page.getByRole('button',{name:'立即打断并发送'}).click();
  await expect(page.locator('.ai-user-bubble').filter({hasText:'优先打断并发送'})).toBeVisible({timeout:15000});
  await expect(page.locator('.queue-item')).toHaveCount(1);
  await page.locator('.queue-item').getByRole('button',{name:'立即插队'}).click();
  await expect(page.locator('.ai-user-bubble').filter({hasText:'排队并在本轮结束后发送'})).toBeVisible({timeout:15000});
  await stop.click();
  await finish(page);
  await expect(page.locator('.ai-message--canceled').last()).toBeVisible();
  expect(errors).toEqual([]);
});
test('room picker, message menu, reasoning and queued text use the selected conversation', async ({page}) => {
  test.setTimeout(80000);
  await page.setViewportSize({width:393,height:825});
  await authorize(page);
  await configure(page,'mock-reasoning');
  await page.reload();
  await page.getByRole('navigation',{name:'主导航'}).getByRole('button',{name:'学习室',exact:true}).click();
  await page.getByRole('button',{name:'新对话',exact:true}).click();
  await page.getByRole('button',{name:'选择对话模型'}).click();
  const picker = page.getByRole('dialog',{name:'选择对话模型'});
  await expect(picker.getByText('学习室隔离验证',{exact:true})).toBeVisible();
  await picker.getByRole('searchbox').fill('mock-reasoning');
  await expect(picker.locator('.deck-row .pm-tags')).toBeVisible();
  await picker.getByRole('button',{name:'收藏 mock-reasoning',exact:true}).click();
  await picker.getByRole('searchbox').fill('');
  await expect(picker.getByText('常用模型')).toBeVisible();
  await shot(page,'model-picker-393');
  await picker.getByRole('button',{name:'模型提供方',exact:true}).click();
  const provider = page.getByRole('dialog').filter({has:page.getByRole('heading',{name:'模型提供方',exact:true})});
  await expect(provider).toBeVisible();
  await provider.getByRole('button',{name:'关闭 AI 提供方设置',exact:true}).click();
  const input = page.getByLabel('输入学习问题',{exact:true});
  await input.fill('验证真实思考记录');
  await input.press('Enter');
  await expect(page.locator('.room-think-toggle').filter({hasText:'思考了'}).first()).toBeVisible({timeout:15000});
  const card = page.locator('.room-think-card').filter({hasText:'先识别题目条件'}).first();
  await card.getByRole('button').first().click();
  await expect(card.getByText(/先识别题目条件/).last()).toBeVisible();
  await card.getByRole('button').first().click();
  await page.locator('.ai-user-bubble').first().click({button:'right'});
  const actions = page.getByRole('dialog',{name:'消息操作'});
  await expect(actions.locator('time')).toHaveText(/^今天 \d\d:\d\d:\d\d$/);
  await expect(actions.getByRole('button',{name:'编辑消息'})).toBeVisible();
  await page.keyboard.press('Escape');
  await configure(page,'mock-slow');
  await page.reload();
  await input.fill('让当前回答自然结束');
  await input.press('Enter');
  await page.getByRole('button',{name:'停止生成',exact:true}).waitFor();
  await input.fill('完整回答结束后仅发送一次');
  await page.getByRole('button',{name:'排队',exact:true}).click();
  await input.fill('保留未发送草稿');
  await expect(page.locator('.ai-user-bubble').filter({hasText:'完整回答结束后仅发送一次'})).toHaveCount(1,{timeout:20000});
  await expect(input).toHaveValue('保留未发送草稿');
  await expect(page.locator('.queue-item')).toHaveCount(0);
});

test('a leftward reading swipe and browser Back each return to the direct parent answer', async ({page}) => {
  test.setTimeout(50000);
  await page.setViewportSize({width:393,height:825});
  await authorize(page);
  await configure(page,'mock-success');
  await page.reload();
  await page.getByRole('navigation',{name:'主导航'}).getByRole('button',{name:'学习室',exact:true}).click();
  await page.getByRole('button',{name:'新对话',exact:true}).click();
  const input=page.getByLabel('输入学习问题',{exact:true});
  async function send(text:string) {
    await input.fill(text);
    const accepted=page.waitForResponse(res=>/\/messages$/.test(res.url()) && res.request().method()==='POST');
    await input.press('Enter');
    const result=await (await accepted).json();
    await expect(page.locator('#answer-'+result.run.response_message_id).getByRole('button',{name:'从这里创建分支'})).toBeEnabled({timeout:12000});
    return result.run.response_message_id as string;
  }
  async function fork(answer:string) {
    const made=page.waitForResponse(res=>/\/branches$/.test(res.url()) && res.request().method()==='POST');
    await page.locator('#answer-'+answer).getByRole('button',{name:'从这里创建分支'}).click();
    const detail=await (await made).json();
    await expect(page.locator('.room-branch-origin')).toBeVisible();
    return detail.messages.at(-1).id as string;
  }
  const rootAnswer=await send('第一段对话的分出位置');
  const inheritedRoot=await fork(rootAnswer);
  const childAnswer=await send('子对话自己的新问题');
  const inheritedChild=await fork(childAnswer);
  await expect(page.locator('#answer-'+inheritedChild)).toBeVisible();
  const reading=await page.locator('.ai-message-list').boundingBox();
  const cdp=await page.context().newCDPSession(page);
  const y=Math.round(reading!.y+reading!.height*.48);
  const x=Math.round(reading!.x+reading!.width*.75);
  await cdp.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[{x,y}]});
  await cdp.send('Input.dispatchTouchEvent',{type:'touchMove',touchPoints:[{x:x-110,y}]});
  await cdp.send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
  await expect(page.locator('#answer-'+childAnswer)).toBeInViewport();
  await expect(page.locator('#answer-'+inheritedRoot)).toHaveCount(1);
  await page.evaluate(()=>history.back());
  await expect(page.locator('#answer-'+rootAnswer)).toBeInViewport();
  await expect(page.locator('.room-branch-origin')).toHaveCount(0);
});
