import {expect,test,type Locator,type Page} from '@playwright/test';
import {mkdirSync,writeFileSync} from 'node:fs';
import {join} from 'node:path';
import {authorize} from './fact-helpers';

async function capture(page:Page,name:string){
  const path=process.env.NAUTILUS_REVIEW_DIR;
  if(path){mkdirSync(path,{recursive:true});await page.screenshot({path:join(path,name+'.png')});}
}
async function settled(item:Locator){
  await item.evaluate(async el=>{await Promise.allSettled(el.getAnimations({subtree:true}).filter(a=>a.effect?.getTiming().iterations!==Infinity).map(a=>a.finished))});
}
test('settings directory opens only the requested feature, preserves return and drafts',async({page})=>{
  test.setTimeout(100000);
  await page.route('**/api/sync/devices',r=>r.fulfill({json:{available:true,bound:false,peers:[],pending:[]}}));
  await page.setViewportSize({width:390,height:844});await authorize(page);
  const errors:string[]=[];page.on('pageerror',e=>errors.push(e.message));
  await page.getByRole('navigation',{name:'主导航'}).getByRole('button',{name:'我的',exact:true}).click();
  await expect(page.getByRole('button',{name:'AI 提供方',exact:true})).toHaveCount(0);
  await capture(page,'my');
  await page.getByRole('button',{name:'设置',exact:true}).click();
  const directory=page.getByRole('dialog',{name:'设置',exact:true});
  await settled(directory);await capture(page,'directory');
  const rows=await directory.locator('[data-page]').evaluateAll(items=>items.map(el=>({key:el.getAttribute('data-page')!,title:el.textContent!})));
  expect(rows.length).toBe(18);
  for(const {key,title} of rows){
    await directory.getByRole('button',{name:title,exact:true}).click();
    if(key==='provider'){
      const dialog=page.getByRole('dialog',{name:'AI 提供方设置',exact:true});await expect(dialog).toBeVisible();await settled(dialog);await capture(page,'settings-'+key);await dialog.getByRole('button',{name:'关闭 AI 提供方设置'}).click();
    }else{
      const detail=page.getByRole('dialog',{name:title,exact:true});
      await expect(detail.locator('.settings-detail')).toBeVisible();
      await expect(detail.locator('.settings-directory')).toHaveCount(0);
      await expect.poll(()=>detail.locator('.settings-detail').innerText()).not.toMatch(/^正在读取…$|^$/);
      await settled(detail);await capture(page,'settings-'+key);
      expect(await detail.locator('.settings-detail').evaluate(el=>el.scrollWidth<=el.clientWidth+1),key).toBe(true);
      if(key==='general'){
        const name=detail.getByLabel('老师展示名',{exact:true});const previous=await name.inputValue();
        await name.fill('仅供审稿');await detail.getByRole('button',{name:'返回上一级设置'}).click();const confirm=page.getByRole('dialog',{name:'放弃未保存的修改？'});
        await confirm.getByRole('button',{name:'继续编辑'}).click();await expect(name).toHaveValue('仅供审稿');
        await detail.getByRole('button',{name:'返回上一级设置'}).click();await confirm.getByRole('button',{name:'放弃修改'}).click();
        await directory.getByRole('button',{name:title,exact:true}).click();await expect(name).toHaveValue(previous);
      }
      if(key==='persona'){
        await detail.getByRole('button',{name:'新建人格'}).click();
        const name=detail.getByLabel('人格名称',{exact:true});
        await name.fill('未保存的人格');
        await detail.getByRole('button',{name:'返回上一级设置'}).click();
        const confirm=page.getByRole('dialog',{name:'放弃未保存的修改？'});
        await confirm.getByRole('button',{name:'继续编辑'}).click();
        await expect(name).toHaveValue('未保存的人格');
        await detail.getByRole('button',{name:'返回上一级设置'}).click();
        await confirm.getByRole('button',{name:'放弃修改'}).click();
        await directory.getByRole('button',{name:title,exact:true}).click();
        await expect(name).toHaveCount(0);
      }
      if(key==='display'){await detail.getByRole('checkbox').check();await detail.getByRole('button',{name:'保存修改'}).click();await expect(detail.locator('.settings-save')).toHaveCount(0)}
      if(key==='search'){await detail.getByRole('button',{name:'管理搜索服务与高级设置'}).click();const nested=page.getByRole('dialog',{name:'联网搜索设置',exact:true});await expect(nested).toBeVisible();await nested.getByRole('button',{name:'返回上一级',exact:true}).click();await expect(detail).toBeVisible()}
      await page.keyboard.press('Escape');
    }
    await expect(directory.locator('[data-page="'+key+'"]')).toBeFocused();
  }
  await page.setViewportSize({width:1100,height:760});await settled(directory);await capture(page,'directory-desktop');
  await page.getByRole('button',{name:'返回我的'}).click();await expect(directory).toHaveCount(0);await expect(page.getByRole('heading',{name:'我的',exact:true})).toBeVisible();expect(errors).toEqual([]);
});

test('returning home preserves summaries, artwork and type through revalidation',async({page})=>{
  await page.setViewportSize({width:390,height:844});await authorize(page);
  const home=page.locator('.scene-home');await expect(home).toHaveAttribute('data-artwork-ready','true');
  await expect(home.locator('.scene-module em').first()).toBeVisible();
  const initial=await home.elementHandle();
  const events:string[]=[];
  await page.exposeFunction('observeHomeText',(text:string)=>events.push(text));
  await home.evaluate(el=>new MutationObserver(()=>{if(el.getClientRects().length)(window as any).observeHomeText(el.textContent)}).observe(el,{subtree:true,childList:true,characterData:true}));
  const nav=page.getByRole('navigation',{name:'主导航'});
  const before=await page.evaluate(()=>performance.getEntriesByType('resource').filter(e=>/\/home\/.*\.(png|woff2)/.test(e.name)).length);
  for(const target of ['我的','学习室','计划']){
    await nav.getByRole('button',{name:target,exact:true}).click();
    await expect(home).toBeHidden();
    await nav.getByRole('button',{name:'首页',exact:true}).click();
    await expect(home).toBeVisible();expect(await initial!.evaluate(el=>el===document.querySelector('.scene-home'))).toBe(true);
    await expect(home.locator('.scene-module em').first()).toBeVisible();
  }
  await nav.getByRole('button',{name:'首页',exact:true}).click();
  await page.getByRole('button',{name:'展开今日学习',exact:true}).click();await expect(home).toHaveAttribute('data-motion-progress','1.00000');
  await nav.getByRole('button',{name:'首页',exact:true}).click();await expect(home).toHaveAttribute('data-panel','home');
  expect(events.join('')).not.toMatch(/正在读取记录|正在寻找上次学习/);
  expect(await page.evaluate(()=>performance.getEntriesByType('resource').filter(e=>/\/home\/.*\.(png|woff2)/.test(e.name)).length)).toBe(before+1);
});

test('conversation actions preserve history editing, subpages, branches and fresh chat',async({page})=>{
  test.setTimeout(65000);
  await page.setViewportSize({width:390,height:844});await authorize(page);
  const created=await page.request.put('/api/ai/provider',{data:{display_name:'交互核对',request_timeout_seconds:15,base_url:process.env.NAUTILUS_E2E_MOCK_PROVIDER_URL,model:'mock-success',api_key:'synthetic',enabled:true}});
  expect(created.ok()).toBe(true);
  await page.reload();await page.getByRole('navigation',{name:'主导航'}).getByRole('button',{name:'学习室',exact:true}).click();
  await page.getByRole('button',{name:/新的学习/}).click();
  const more=page.getByRole('button',{name:'对话更多操作',exact:true});
  const dialog=(name:string)=>page.getByRole('dialog',{name,exact:true});
  await more.click();const menu=dialog('对话操作');
  await settled(menu);await capture(page,'room-new');
  const triggerBox=(await more.boundingBox())!, popupBox=(await menu.boundingBox())!;
  expect(Math.abs(popupBox.x+popupBox.width-triggerBox.x-triggerBox.width)).toBeLessThan(2);
  expect(popupBox.y-triggerBox.y-triggerBox.height).toBeCloseTo(4,0);
  await expect(menu.locator('.composer-drawer-handle')).toHaveCount(0);
  await expect(menu.getByRole('button',{name:'分支图',exact:true})).toHaveCount(0);
  await expect(menu.getByRole('button',{name:'AI 提供方设置'})).toHaveCount(0);
  await page.mouse.click(10,20);await expect(menu).toHaveCount(0);await expect(more).toBeFocused();
  const input=page.getByLabel('输入学习问题',{exact:true});await input.fill('请简短回答。');await page.getByRole('button',{name:'发送问题',exact:true}).click();
  await expect(page.locator('.ai-message--assistant .ai-message-content').first()).toBeVisible();await expect(input).toBeEnabled();
  await more.click();
  await menu.getByRole('button',{name:'对话历史',exact:true}).click();
  const history=dialog('对话历史'),row=history.locator('.ai-history-item.is-current');
  await expect(history.getByText('独立对话',{exact:true})).toHaveCount(0);
  await row.getByRole('button',{name:/编辑对话标题/}).click();await row.getByRole('textbox').fill('菜单验收对话');await row.getByRole('button',{name:'保存对话标题'}).click();
  await expect(row).toContainText('菜单验收对话');await row.getByRole('button',{name:/删除对话/}).click();
  await page.getByRole('button',{name:'取消',exact:true}).click();await expect(history).toBeVisible();
  await settled(history);await capture(page,'room-history');await row.locator('.ai-history-select').click();
  await expect(history).toHaveCount(0);
  await more.click();await settled(menu);await capture(page,'room-menu');
  await expect(menu.getByRole('button',{name:'提示与回答记录',exact:true})).toHaveCount(0);
  await menu.getByRole('button',{name:'对话信息',exact:true}).click();
  await dialog('对话信息').getByRole('button',{name:'提示与回答记录',exact:true}).click();
  const help=dialog('提示与回答记录');await expect(help).toBeVisible();await settled(help);
  await expect(help.getByText('已生成正文：',{exact:false})).toBeHidden();
  await help.getByText('查看记录详情',{exact:true}).first().click();
  await expect(help.getByText('已生成正文：',{exact:false}).first()).toBeVisible();
  await help.getByText('查看记录详情',{exact:true}).first().click();
  await capture(page,'room-help');
  await help.getByRole('button',{name:'返回对话信息'}).click();
  await dialog('对话信息').getByRole('button',{name:'返回对话操作'}).click();
  await menu.getByRole('button',{name:'学习方式与安排'}).click();const learning=dialog('学习方式与安排');
  await settled(learning);await capture(page,'room-learning');
  await learning.getByRole('combobox',{name:'讲解方式'}).click();await page.getByRole('option',{name:'提问引导'}).click();
  await expect(learning.getByRole('combobox',{name:'讲解方式'})).toHaveText('提问引导');await learning.getByRole('button',{name:'返回对话操作'}).click();
  await menu.getByRole('button',{name:'对话信息',exact:true}).click();const info=dialog('对话信息');
  await expect(info.getByText('菜单验收对话',{exact:true})).toBeVisible();await capture(page,'room-info');
  const regenerated=page.waitForResponse(r=>r.request().method()==='POST'&&r.url().endsWith('/title/regenerate'));
  await info.getByRole('button',{name:'重新生成标题',exact:true}).click();
  expect((await regenerated).ok()).toBe(true);
  await expect(info.getByText('菜单验收对话',{exact:true})).toHaveCount(0);
  await info.getByRole('button',{name:'对话配置',exact:true}).click();await expect(dialog('对话配置')).toBeVisible();await settled(dialog('对话配置'));await capture(page,'room-config');
  const config=dialog('对话配置');
  await expect(config.getByRole('button',{name:'保存配置'})).toHaveCount(0);
  await config.getByRole('combobox',{name:'模型配置选择'}).click();
  await page.getByRole('option',{name:'交互核对 · mock-success',exact:true}).click();
  await config.getByRole('button',{name:'保存配置'}).click();
  await expect(config.getByRole('button',{name:'恢复继承'})).toBeVisible();
  await config.getByRole('button',{name:'恢复继承'}).click();
  await expect(config.getByRole('button',{name:'恢复继承'})).toHaveCount(0);
  await config.getByText('老师人格',{exact:true}).click();
  await expect(config.getByRole('combobox',{name:'人格选择'})).toBeEnabled();
  await config.getByRole('button',{name:'仅本次',exact:true}).click();
  await expect(config.getByRole('combobox',{name:'人格选择'})).toHaveCount(0);
  await config.getByText('请求超时',{exact:true}).click();
  await expect(config.getByLabel('模型配置超时')).toBeVisible();
  await config.getByRole('combobox',{name:'模型配置选择'}).click();await page.keyboard.press('Escape');await expect(config).toBeVisible();
  await page.keyboard.press('Escape');await expect(info).toBeVisible();await page.keyboard.press('Escape');await expect(menu).toBeVisible();
  await menu.getByRole('button',{name:'分支图',exact:true}).click();await expect(dialog('分支图')).toBeVisible();await page.keyboard.press('Escape');await expect(dialog('分支图')).toHaveCount(0);
  await more.click();await menu.getByRole('button',{name:'新建对话',exact:true}).click();await expect(menu).toHaveCount(0);await expect(input).toHaveValue('');
});

test('task room keeps verification and completion on the task-specific page',async({page})=>{
  await page.setViewportSize({width:390,height:844});await authorize(page);
  const setup=await page.request.post('/api/learning/setup/confirm',{data:{
    original_intent:'练习解释边界',goal_title:'任务菜单检查',plan_title:'任务菜单检查',action_title:'解释一个边界条件',
    context_key:'menu-task',object_description:'边界条件',behavior:'解释一个例子',outcome_context_key:'menu-task',
    stop_conditions:'写下例子',idempotency_key:'menu-task-'+Date.now()
  }});
  expect(setup.ok()).toBe(true);const {plan_id}=await setup.json();
  await page.goto('/?view=plans&plan='+plan_id);
  await page.getByRole('region',{name:'计划详情'}).getByRole('button',{name:'开始学习',exact:true}).click();
  const more=page.getByRole('button',{name:'对话更多操作',exact:true});
  async function arrangement(){await more.click();await page.getByRole('button',{name:'学习方式与安排',exact:true}).click()}
  await arrangement();
  const panel=page.getByRole('dialog',{name:'学习方式与安排',exact:true});
  await expect(panel.getByRole('button',{name:'进入验证',exact:true})).toBeVisible();
  await expect(panel.getByRole('button',{name:'记录本次完成',exact:true})).toBeVisible();
  await settled(panel);await capture(page,'room-task');
  await panel.getByRole('button',{name:'进入验证',exact:true}).click();
  await expect(panel).toHaveCount(0);await page.getByRole('button',{name:'返回学习室',exact:true}).first().click();
  await arrangement();await panel.getByRole('button',{name:'记录本次完成',exact:true}).click();await expect(page.getByRole('region',{name:'本次执行完成记录'})).toBeVisible();
});

test('menu and settings motion reaches its destination and respects reduced motion',async({page})=>{
  await page.setViewportSize({width:390,height:844});await authorize(page);
  const output=process.env.NAUTILUS_REVIEW_DIR;
  const recorder=output?await page.context().newCDPSession(page):null;
  const frames:{file:string;time:number}[]=[];
  if(output&&recorder){
    mkdirSync(join(output,'frames'),{recursive:true});
    recorder.on('Page.screencastFrame',frame=>{
      const file=String(frames.length).padStart(4,'0')+'.jpg';
      frames.push({file,time:frame.metadata.timestamp??Date.now()/1000});
      void recorder.send('Page.screencastFrameAck',{sessionId:frame.sessionId});
      writeFileSync(join(output,'frames',file),Buffer.from(frame.data,'base64'));
    });
    await recorder.send('Page.startScreencast',{format:'jpeg',quality:72,maxWidth:390,maxHeight:844});
  }
  await page.evaluate(()=>{
    const results:{name:string;start:string;mid?:string;end?:string}[]=[];
    (window as any).motionSamples=results;
    document.addEventListener('animationstart',event=>{
      const node=event.target as HTMLElement;
      if(!node.matches('.settings-directory,.settings-detail,.app-settings-page,.room-actions-sheet,.room-action-content'))return;
      const sample={name:event.animationName,start:getComputedStyle(node).transform,mid:'',end:''};results.push(sample);
      requestAnimationFrame(()=>requestAnimationFrame(()=>{sample.mid=getComputedStyle(node).transform}));
      node.addEventListener('animationend',e=>{if(e.target===node)sample.end=getComputedStyle(node).transform},{once:true});
    });
  });
  const nav=page.getByRole('navigation',{name:'主导航'});await nav.getByRole('button',{name:'我的',exact:true}).click();
  await page.getByRole('button',{name:'设置',exact:true}).click();await settled(page.getByRole('dialog',{name:'设置',exact:true}));
  await page.getByRole('button',{name:'回答显示',exact:true}).click();await settled(page.locator('.settings-detail'));
  await page.getByRole('button',{name:'返回上一级设置'}).click();await page.getByRole('button',{name:'返回我的'}).click();
  await expect(page.locator('.app-settings-page')).toHaveCount(0);
  await nav.getByRole('button',{name:'学习室',exact:true}).click();await page.getByRole('button',{name:/新的学习/}).click();
  const more=page.getByRole('button',{name:'对话更多操作'});await more.click();await settled(page.locator('.room-actions-sheet'));
  await page.keyboard.press('Escape');await expect(page.locator('.room-actions-sheet')).toHaveCount(0);
  const samples=await page.evaluate(()=>(window as any).motionSamples as {name:string;start:string;mid:string;end:string}[]);
  if(process.env.NAUTILUS_REVIEW_DIR)writeFileSync(join(process.env.NAUTILUS_REVIEW_DIR,'motion.json'),JSON.stringify(samples,null,2));
  for(const name of ['settings-enter','room-popup-in','room-popup-out']){
    expect(samples.some(s=>s.name===name&&s.mid&&s.start!==s.mid),name).toBe(true)
  }
  if(output&&recorder){await recorder.send('Page.stopScreencast');writeFileSync(join(output,'frames.json'),JSON.stringify(frames));await recorder.detach()}
  await page.emulateMedia({reducedMotion:'reduce'});await more.click();
  expect(await page.locator('.room-actions-sheet').evaluate(el=>el.getAnimations({subtree:true}).length)).toBe(0);
});
