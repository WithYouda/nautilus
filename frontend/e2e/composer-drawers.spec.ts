import { expect, test, type Page } from '@playwright/test';
import { mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { authorize } from './fact-helpers';

const out = fileURLToPath(new URL('../../tmp/composer-drawers-production', import.meta.url));
test.use({ actionTimeout: 12000 });
async function setup(page: Page) {
  await page.setViewportSize({ width: 390, height: 844 });
  await authorize(page);
  const response = await page.request.put('/api/ai/provider', { data: { display_name: '合成界面检查', base_url: process.env.NAUTILUS_E2E_MOCK_PROVIDER_URL, model: 'mock-success', api_key: 'synthetic-drawer-key', enabled: true, request_timeout_seconds: 20 } });
  expect(response.ok()).toBeTruthy();
  const { provider } = await response.json();
  const supportPath = `/api/ai/providers/${provider.id}/models/${provider.default_model_id}/reasoning-support`;
  const support = await (await page.request.get(supportPath)).json();
  expect((await page.request.put(supportPath, { data: { expected_revision: support.revision, profile_id: 'openai_gpt56', default_choice: { mode: 'effort', effort: 'high' } } })).ok()).toBeTruthy();
  await page.reload();
  await page.getByRole('navigation', { name: '主导航' }).getByRole('button', { name: '学习室', exact: true }).click();
  await page.getByRole('button', { name: '新的学习 ＋', exact: true }).click();
  await expect(page.getByLabel('输入学习问题', { exact: true })).toBeEnabled();
  mkdirSync(out, { recursive: true });
  return supportPath;
}
async function dismiss(page: Page, name: string) {
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog', { name, exact: true })).toHaveCount(0);
}
async function fit(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  const buttons = await page.locator('.scene-composer').getByRole('button').evaluateAll(ns => ns.filter(n => n.getClientRects().length && !n.closest('.composer-attachment-cards')).map(n => ({ name: n.getAttribute('aria-label'), x: n.getBoundingClientRect().x, r: n.getBoundingClientRect().right, y: n.getBoundingClientRect().y })).filter(n => n.name !== '编辑建议' && !n.name?.includes('全屏输入')).sort((a,b) => a.x-b.x));
  for (let i=1;i<buttons.length;i++) expect(buttons[i].x, JSON.stringify(buttons)).toBeGreaterThanOrEqual(buttons[i-1].r - .5);
}

test('C dial persists actual supported reasoning and route follows drag without premature writes', async ({ page }) => {
  test.setTimeout(90000); const errors:string[]=[]; page.on('pageerror', e=>errors.push(e.message));
  const supportPath = await setup(page);
  const input=page.getByLabel('输入学习问题', { exact:true }); await input.fill('保留这段合成草稿');
  const quick=page.getByRole('button',{name:'思考设置',exact:true}); await quick.click();
  const dialog=page.getByRole('dialog',{name:'思考设置',exact:true}), slider=dialog.getByRole('slider');
  await expect(slider).toBeEnabled(); await expect(slider).toHaveAttribute('max','6');
  await expect(dialog.locator('.reasoning-slider-labels button')).toHaveText(['关闭','自动','低','中等','高','极高','最高']);
  const id=JSON.parse(await page.evaluate(()=>sessionStorage.getItem('nautilus.ai.learning-room')) ?? '{}').conversationId;
  const read=async()=> (await page.request.get(`/api/model-config/conversation/${id}`)).json();
  const before=await read();
  const box=(await slider.boundingBox())!;
  await page.mouse.move(box.x+box.width/2,box.y+box.height/2);await page.mouse.down();await page.mouse.move(box.x+box.width-5,box.y+box.height/2,{steps:15});
  await expect(slider).toHaveAttribute('aria-valuetext','最高'); expect((await read()).override.reasoning).toEqual(before.override.reasoning);
  await page.mouse.up(); await expect.poll(async()=> (await read()).override.reasoning).toEqual({mode:'effort',effort:'max'});
  await expect(dialog.locator('.reasoning-route')).toHaveAttribute('data-moving','false');
  await page.screenshot({path:`${out}/reasoning-390.png`});
  await dismiss(page,'思考设置');
  await expect(quick.locator('svg')).toHaveAttribute('data-level','6');
  await expect(quick.locator('svg')).toHaveCSS('color','rgb(213, 43, 43)');
  expect(await quick.locator('[data-rim]').evaluate(n=>(n as SVGPathElement).getTotalLength())).toBeCloseTo(10*225*Math.PI/180,1);
  await page.reload();await expect(quick).toHaveAttribute('title','思考：最高');await expect(input).toHaveValue('保留这段合成草稿');
  await quick.click();await expect(slider).toBeEnabled();
  await page.route('**/api/model-config/conversation/*',r=>r.request().method()==='PUT'?r.fulfill({status:400,json:{detail:'合成保存失败'}}):r.continue());
  await dialog.getByRole('button',{name:'设为低',exact:true}).click();await expect(dialog.getByRole('alert')).toContainText('合成保存失败');await expect(slider).toHaveAttribute('aria-valuetext','最高');
  await page.unroute('**/api/model-config/conversation/*');
  for(const [name,level] of [['关闭','0'],['自动','1'],['低','2'],['中等','3'],['高','4'],['极高','5']] as const){await dialog.getByRole('button',{name:`设为${name}`,exact:true}).click();await expect(slider).toBeEnabled();await expect(quick.locator('svg')).toHaveAttribute('data-level',level);}
  await dismiss(page,'思考设置');await fit(page);
  // Budget-only models retain the numeric budget, rather than inventing effort tiers.
  const support=await (await page.request.get(supportPath)).json();
  expect((await page.request.put(supportPath,{data:{expected_revision:support.revision,profile_id:'qwen_budget',default_choice:{mode:'budget',budget_tokens:256}}})).ok()).toBeTruthy();
  await page.reload();await quick.click();await expect(dialog.getByLabel('思考预算方式')).toBeEnabled();
  await dialog.getByLabel('思考预算方式').selectOption('budget');await dialog.getByLabel('思考预算（Token）').fill('512');await dialog.getByRole('button',{name:'保存',exact:true}).click();
  await expect.poll(async()=> (await read()).override.reasoning).toEqual({mode:'budget',budget_tokens:512});
  await dismiss(page,'思考设置');expect(errors).toEqual([]);
});

test('more drawers, attachments and running timer fit narrow/full-screen composer and dismiss in order',async({page})=>{
  test.setTimeout(90000);const errors:string[]=[];page.on('pageerror',e=>errors.push(e.message));await setup(page);
  const more=page.getByRole('button',{name:'更多输入功能',exact:true}), input=page.getByLabel('输入学习问题',{exact:true});
  await more.click();const extras=page.getByRole('dialog',{name:'更多输入功能',exact:true});
  await extras.getByRole('button',{name:'联网搜索：关闭',exact:true}).click();await expect(page.getByRole('dialog',{name:'联网搜索选择',exact:true})).toBeVisible();
  await dismiss(page,'联网搜索选择');await expect(extras).not.toHaveAttribute('inert');
  await extras.getByRole('button',{name:'本次对话资料',exact:true}).click();await expect(page.getByRole('dialog',{name:'本对话资料',exact:true})).toBeVisible();await dismiss(page,'本对话资料');await expect(extras).toBeVisible();
  await page.screenshot({path:`${out}/more-390.png`});
  await page.getByLabel('选择上传文件').setInputFiles({name:'drawer-check.txt',mimeType:'text/plain',buffer:Buffer.from('合成附件：抽屉交互检查。')});
  await expect(page.getByLabel('待发送附件')).toContainText('drawer-check.txt');await expect(extras).toHaveCount(0);
  await more.click();await extras.getByRole('button',{name:'已上传',exact:true}).click();const history=page.getByRole('dialog',{name:'已上传',exact:true});await expect(history).toHaveClass(/composer-drawer/);await expect(history).toContainText('drawer-check.txt');await dismiss(page,'已上传');await dismiss(page,'更多输入功能');
  await page.getByRole('button',{name:'选择对话模型',exact:true}).click();await expect(page.getByRole('dialog',{name:'选择对话模型',exact:true})).toBeVisible();await dismiss(page,'选择对话模型');
  await input.fill('第一行\n第二行\n第三行\n第四行\n第五行');await page.getByRole('button',{name:'展开全屏输入',exact:true}).click();await page.setViewportSize({width:360,height:460});
  const clock=page.locator('.room-clock');await clock.getByRole('button',{name:'学习计时',exact:true}).click();
  const timer=page.getByRole('dialog',{name:'计时设置',exact:true});await timer.getByRole('button',{name:'倒计时',exact:true}).click();await timer.getByRole('button',{name:'调整分钟',exact:true}).click();
  await expect(page.getByRole('dialog',{name:'选择分钟',exact:true})).toBeVisible();await dismiss(page,'选择分钟');await expect(timer).toBeVisible();await dismiss(page,'计时设置');
  await clock.getByRole('button',{name:'学习计时',exact:true}).click();await expect(timer).toHaveClass(/countdown/);await timer.getByRole('button',{name:'60 分钟',exact:true}).click();await timer.getByRole('button',{name:'开始',exact:true}).click();await expect(timer).toHaveCount(0);
  await expect(clock.getByRole('button',{name:'暂停计时',exact:true})).toBeVisible();await fit(page);await page.screenshot({path:`${out}/running-360.png`});
  await clock.getByRole('button',{name:'暂停计时',exact:true}).click();await expect(clock.getByRole('button',{name:'继续计时',exact:true})).toBeVisible();await more.click();await dismiss(page,'更多输入功能');await expect(page.getByRole('button',{name:'收起全屏输入',exact:true})).toBeVisible();
  await clock.getByRole('button',{name:'结束计时',exact:true}).click();await page.getByRole('button',{name:'收起全屏输入',exact:true}).click();await page.setViewportSize({width:390,height:844});await fit(page);await page.screenshot({path:`${out}/idle-390.png`});
  await page.emulateMedia({reducedMotion:'reduce'});await more.click();expect(await extras.evaluate(n=>n.getAnimations({subtree:true}).length)).toBe(0);await dismiss(page,'更多输入功能');expect(errors).toEqual([]);
});

test('reasoning sheet stays still between auto and low and dismisses without a completion button', async ({ page }) => {
  await setup(page);
  const quick = page.getByRole('button', { name: '思考设置', exact: true });
  const dialog = page.getByRole('dialog', { name: '思考设置', exact: true });
  await quick.click();
  await expect(dialog.getByRole('slider')).toBeEnabled();
  await dialog.evaluate(n => Promise.all(n.getAnimations({ subtree: true }).map(a => a.finished.catch(() => {}))));
  const original = (await dialog.boundingBox())!;
  await expect(dialog.getByRole('button', { name: '完成', exact: true })).toHaveCount(0);
  for (const name of ['低', '自动', '低', '自动']) {
    await dialog.getByRole('button', { name: `设为${name}`, exact: true }).click();
    const frames = await dialog.evaluate(n => new Promise<Array<{ y: number; height: number }>>(resolve => {
      const result: Array<{ y: number; height: number }> = [];
      const sample = () => { const { y, height } = n.getBoundingClientRect(); result.push({ y, height }); if (result.length === 12) resolve(result); else requestAnimationFrame(sample); };
      requestAnimationFrame(sample);
    }));
    for (const frame of frames) { expect(Math.abs(frame.y - original.y)).toBeLessThan(.5); expect(Math.abs(frame.height - original.height)).toBeLessThan(.5); }
    await expect(dialog.getByRole('slider')).toBeEnabled();
    await expect(quick).toHaveAttribute('title', `思考：${name}`);
  }
  await page.screenshot({ path: `${out}/reasoning-stable-auto.png` });
  await dialog.getByRole('button', { name: '设为低', exact: true }).click();
  await expect(quick).toHaveAttribute('title', '思考：低');
  await page.mouse.click(16, original.y - 25);
  await expect(dialog).toHaveCount(0);
  await quick.click(); await expect(dialog.getByRole('slider')).toHaveAttribute('aria-valuetext', '低');
  await dialog.evaluate(n => Promise.all(n.getAnimations({ subtree: true }).map(a => a.finished.catch(() => {}))));
  const heading = (await dialog.getByRole('heading', { name: '思考设置' }).boundingBox())!;
  await page.mouse.move(heading.x + 30, heading.y + 10); await page.mouse.down(); await page.mouse.move(heading.x + 30, heading.y + 95, { steps: 8 }); await page.mouse.up();
  await expect(dialog).toHaveCount(0); await expect(quick).toBeFocused();
  await page.reload(); await expect(quick).toHaveAttribute('title', '思考：低');
});

test('uploaded photos and documents stay selected across filters and search', async ({page}) => {
  await setup(page);
  const pngUrl = await page.evaluate(() => document.createElement('canvas').toDataURL('image/png'));
  const photo = Buffer.from(pngUrl.split(',')[1], 'base64');
  for (const file of [
    {name:'附件布局图.png', mimeType:'image/png', buffer:photo},
    {name:'课前清单.txt', mimeType:'text/plain', buffer:Buffer.from('课前准备')},
  ]) {
    await page.getByLabel(file.mimeType === 'image/png' ? '选择上传图片' : '选择上传文件').setInputFiles(file);
    await page.getByRole('button', {name:'移除附件：'+file.name, exact:true}).click();
  }
  await page.getByRole('button', {name:'更多输入功能', exact:true}).click();
  await page.getByRole('button', {name:'已上传', exact:true}).click();
  const picker = page.getByRole('dialog', {name:'已上传', exact:true});
  await picker.getByRole('button', {name:'图片', exact:true}).click();
  await picker.getByRole('checkbox', {name:'附件布局图.png'}).check();
  await picker.getByRole('button', {name:'文件', exact:true}).click();
  await picker.getByRole('button', {name:'搜索', exact:true}).click();
  await picker.getByRole('searchbox').fill('清单');
  await picker.getByRole('checkbox', {name:'课前清单.txt'}).check();
  await expect(picker).toContainText('已选 2 项');
  await picker.getByRole('button', {name:'添加', exact:true}).click();
  await expect(page.locator('.composer-attachment-card')).toHaveCount(2);
});

test('camera captures a JPEG attachment and releases the camera', async ({page}) => {
  await page.addInitScript(() => {
    navigator.mediaDevices.getUserMedia = async () => {
      const canvas = document.createElement('canvas');
      canvas.width = 160; canvas.height = 120;
      const context = canvas.getContext('2d')!;
      context.fillStyle = '#416b91'; context.fillRect(0, 0, 160, 120);
      const stream = canvas.captureStream(5);
      (window as unknown as { captureStream: MediaStream }).captureStream = stream;
      return stream;
    };
  });
  await setup(page);
  await page.getByRole('button', {name:'更多输入功能', exact:true}).click();
  await page.getByRole('button', {name:'拍照', exact:true}).click();
  const saved = page.waitForResponse(r => r.request().method() === 'POST' && r.url().endsWith('/upload'));
  await page.getByRole('button', {name:'拍摄', exact:true}).click();
  const response = await saved;
  expect(response.ok()).toBeTruthy();
  expect((await response.json()).original.media_type).toBe('image/jpeg');
  await expect(page.locator('.composer-attachment-card')).toHaveCount(1);
  expect(await page.evaluate(() => (window as unknown as {captureStream:MediaStream}).captureStream.getTracks().every(t => t.readyState === 'ended'))).toBe(true);
});
