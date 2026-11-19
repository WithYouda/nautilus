import { expect, test, type Page } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import { mkdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { localAuthorizationCode } from './fact-helpers';

test.use({ timezoneId: 'Asia/Shanghai' });
test.setTimeout(60000);
const screenshots=resolve('../tmp/formal-home-check');
async function authorize(page:Page){await page.goto('/');await page.getByLabel('授权码',{exact:true}).fill(localAuthorizationCode());await page.getByRole('button',{name:'进入工作区'}).click();await expect(page.getByRole('navigation',{name:'主导航'})).toBeVisible();}
async function shot(page:Page,name:string){mkdirSync(screenshots,{recursive:true});await page.evaluate(async()=>{await Promise.all(Array.from(document.images).map(i=>i.decode().catch(()=>undefined)));await Promise.all(document.getAnimations().filter(a=>a.effect?.getComputedTiming().iterations!==Infinity).map(a=>a.finished.catch(()=>undefined)));});await page.screenshot({path:resolve(screenshots,`${name}.png`),fullPage:true});}
async function seedChat(page:Page,title:string,content:string,stamp:string){
  const created=await page.request.post('/api/ai/conversations',{data:{context_scope:'independent',title}});expect(created.ok()).toBeTruthy();const id=(await created.json()).conversation.id;
  execFileSync(resolve('../.venv/bin/python'),['-c',`import sys,json,sqlite3,uuid
from pathlib import Path
value=json.load(sys.stdin)
p=Path(value['directory']).resolve()
assert p.parent==Path('/tmp') and p.name.startswith('nautilus-playwright.')
with sqlite3.connect(p/'nautilus.sqlite3') as c:
 for seq,role,content in [(1,'user','合成学习问题'),(2,'assistant',value['content'])]:
  c.execute("INSERT INTO message(id,conversation_id,role,content,sequence,status,created_at,updated_at) VALUES (?,?,?,?,?,'complete',?,?)",(str(uuid.uuid4()),value['id'],role,content,seq,value['stamp'],value['stamp']))
 c.execute('UPDATE conversation SET last_message_at=? WHERE id=?',(value['stamp'],value['id']))
`],{input:JSON.stringify({directory:process.env.NAUTILUS_E2E_DATA_DIR,id,content,stamp})});return id;
}

async function seedFiveLearningDates(page:Page){
  const owner=(await (await page.request.get('/api/auth/status')).json()).identity.id;
  execFileSync(resolve('../.venv/bin/python'),['-c',`import sys,json,sqlite3,uuid
from pathlib import Path
from datetime import datetime,time,timedelta,timezone
from zoneinfo import ZoneInfo
v=json.load(sys.stdin);p=Path(v['directory']).resolve()
assert p.parent==Path('/tmp') and p.name.startswith('nautilus-playwright.')
today=datetime.now(ZoneInfo('Asia/Shanghai')).date();monday=today-timedelta(days=today.weekday())
with sqlite3.connect(p/'learning.sqlite3') as c:
 for offset,minutes in enumerate([42,24,35,48,17]):
  day=monday+timedelta(days=(today.weekday()+offset)%7)
  start=datetime.combine(day,time(9),ZoneInfo('Asia/Shanghai')).astimezone(timezone.utc)
  end=start+timedelta(minutes=minutes);pid=str(uuid.uuid4())
  c.execute("INSERT INTO study_clock_period(id,owner_id,status,started_at,finished_at) VALUES (?,?,'finished',?,?)",(pid,v['owner'],start.isoformat(),end.isoformat()))
  c.execute('INSERT INTO study_clock_interval VALUES (?,?,?,?)',(str(uuid.uuid4()),pid,start.isoformat(),end.isoformat()))
`],{input:JSON.stringify({directory:process.env.NAUTILUS_E2E_DATA_DIR,owner})});
}

test('formal home timing survives navigation; calendar, preferences and five entries work',async({page})=>{
  const errors:string[]=[];page.on('pageerror',e=>errors.push(e.message));await page.setViewportSize({width:412,height:915});await authorize(page);
  await expect(page.locator('.scene-module').first()).toContainText('本周学习 0 天');await shot(page,'home-empty-412');
  await page.getByRole('button',{name:'查看记录',exact:true}).click();await expect(page.locator('.dial-slot')).toHaveCount(42);
  await expect(page.getByRole('button',{name:'开始计时',exact:true})).toHaveCount(0);await expect(page.getByRole('combobox',{name:'统计时区',exact:true})).toHaveCount(0);
  await page.getByRole('navigation',{name:'主导航'}).getByRole('button',{name:'学习室',exact:true}).click();
  await page.getByRole('button',{name:'开始计时',exact:true}).click();await expect(page.getByRole('region',{name:'学习计时'}).first()).toContainText('计时中');
  const nav=page.getByRole('navigation',{name:'主导航'});await nav.getByRole('button',{name:'计划',exact:true}).click();await expect(page.getByRole('region',{name:'学习计时'})).toContainText('计时中');
  await expect.poll(async()=>{const r=await page.request.get('/api/learning/home/clock');return (await r.json()).period.seconds;}).toBeGreaterThan(1);
  await page.getByRole('button',{name:'暂停',exact:true}).click();await page.reload();await expect(page.getByRole('region',{name:'学习计时'})).toContainText('已暂停');
  await page.getByRole('button',{name:'结束',exact:true}).click();await nav.getByRole('button',{name:'首页',exact:true}).click();await page.getByRole('button',{name:'查看记录',exact:true}).click();await expect(page.locator('.dial-days')).toHaveText('1天');
  await shot(page,'statistics-42-412');
  for(const [label,count] of [['日',24],['月',new Date(new Date().getFullYear(),new Date().getMonth()+1,0).getDate()],['年',12]] as const){
    await page.getByRole('button',{name:label,exact:true}).click();await expect(page.locator('.dial-slot')).toHaveCount(count);
  }
  await page.locator('.dial-slot').first().click();await expect(page.getByRole('region',{name:'时长明细'})).toBeVisible();
  await nav.getByRole('button',{name:'学习库',exact:true}).click();await page.getByRole('button',{name:'资料',exact:true}).click();await expect(page.getByRole('heading',{name:'资料',exact:true})).toBeVisible();
  await nav.getByRole('button',{name:'我的',exact:true}).click();await page.getByRole('button',{name:'设置',exact:true}).click();await page.getByRole('button',{name:'学习方式',exact:true}).click();await page.getByLabel('老师展示名',{exact:true}).fill('阿澜');await page.getByRole('button',{name:'保存修改',exact:true}).click();await expect(page.locator('.settings-save')).toHaveCount(0);await page.getByRole('button',{name:'返回上一级设置'}).click();await page.getByRole('button',{name:'返回我的'}).click();
  await page.getByRole('button',{name:'设置',exact:true}).click();await page.getByRole('button',{name:'学习统计',exact:true}).click();
  await page.getByRole('combobox',{name:'统计时区',exact:true}).click();await page.getByRole('option',{name:'指定时区'}).click();await page.getByRole('combobox',{name:'指定时区',exact:true}).fill('America/New_York');
  await page.getByRole('button',{name:'保存修改',exact:true}).click();await expect(page.locator('.settings-save')).toHaveCount(0);await page.getByRole('button',{name:'返回上一级设置'}).click();await page.getByRole('button',{name:'返回我的'}).click();
  await page.reload();await page.getByRole('button',{name:'设置',exact:true}).click();await page.getByRole('button',{name:'学习统计',exact:true}).click();await expect(page.getByRole('combobox',{name:'指定时区',exact:true})).toHaveValue('America/New_York');await page.getByRole('button',{name:'返回上一级设置'}).click();await page.getByRole('button',{name:'返回我的'}).click();
  const statsResponse=page.waitForResponse(r=>r.url().includes('/home/statistics?')&&new URL(r.url()).searchParams.get('timezone')==='America/New_York'&&r.ok());
  await nav.getByRole('button',{name:'首页',exact:true}).click();await statsResponse;await expect(page.getByRole('button',{name:'阿澜',exact:true})).toBeVisible();
  await page.setViewportSize({width:1280,height:900});await shot(page,'home-wide');expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();expect(errors).toEqual([]);
});

test('resume opens the exact conversation and new learning stays empty; long text is contained',async({page})=>{
  const errors:string[]=[];page.on('pageerror',e=>errors.push(e.message));await page.setViewportSize({width:360,height:800});await authorize(page);
  await seedChat(page,'较早的一段学习','这段旧回答不应自动打开。','2026-10-20T10:00:00Z');
  const content='这是正在学习的列表与切片。先观察索引，再看边界。\n\n```python\nitems = ["a", "b", "c"]\nprint(items[-1])\n'+`print("${'long_value_'.repeat(20)}")\n`+'```\n\n'+('解释与例子应当保留自然换行，长内容可以继续阅读。'.repeat(25));
  const wanted=await seedChat(page,'列表、切片与负索引：长标题在手机屏幕中自然换行',content,'2026-10-21T10:00:00Z');
  await page.reload();await page.locator('.scene-title').filter({hasText:'继续学习'}).click();await expect(page.locator('.resume-preview')).toContainText('items[-1]');await shot(page,'resume-long-360');expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
  await page.getByRole('button',{name:'继续提问',exact:false}).click();await expect(page.locator('.ai-message--assistant')).toContainText('这是正在学习的列表与切片');
  expect(await page.evaluate(()=>JSON.parse(sessionStorage.getItem('nautilus.ai.learning-room')!).conversationId)).toBe(wanted);
  const nav=page.getByRole('navigation',{name:'主导航'});await expect(nav).toHaveCount(0);await shot(page,'room-360');
  await page.getByRole('button',{name:'返回工作区'}).click();
  await nav.getByRole('button',{name:'学习室',exact:true}).click();await page.getByRole('button',{name:'新的学习',exact:false}).click();await expect(page.locator('.ai-message--assistant')).toHaveCount(0);await expect(page.getByLabel('输入学习问题',{exact:true})).toBeVisible();expect(errors).toEqual([]);
});


test('settled expanded scenes keep figures and controls readable',async({page})=>{
  const errors:string[]=[];page.on('pageerror',e=>errors.push(e.message));
  await page.setViewportSize({width:412,height:915});await authorize(page);
  await seedChat(page,'列表与切片','用负索引取出列表最后一项。\n\n```python\nitems = ["a", "b", "c"]\nprint(items[-1])\n```\n\n先运行这段代码，再试着换一个索引。','2026-10-23T10:00:00Z');
  await seedFiveLearningDates(page);await page.reload();
  await expect(page.locator('.scene-module').first()).toContainText('本周学习 5 天');
  for(const [width,height] of [[412,915],[393,825],[360,800]]){
    await page.setViewportSize({width,height});await shot(page,`closed-home-${width}`);
    const boxes=await page.locator('.scene-module').evaluateAll(nodes=>nodes.map(n=>({top:n.getBoundingClientRect().top,bottom:n.getBoundingClientRect().bottom})));
    expect(boxes[0].top).toBeLessThan(height*.06);
    const nav=(await page.getByRole('navigation',{name:'主导航'}).boundingBox())!;
    expect(boxes[3].bottom).toBeLessThan(nav.y);
    for(let i=1;i<boxes.length;i++)expect(boxes[i].top-boxes[i-1].bottom).toBeGreaterThan(14);
  }
  await page.setViewportSize({width:393,height:825});
  for(const [label,name] of [['继续学习','resume-settled-412'],['学习记录','statistics-settled-412'],['今日学习','today-settled-412'],['老师','teacher-settled-412']]){
    if(process.env.NAUTILUS_SCENE_PREVIEW_ONLY && process.env.NAUTILUS_SCENE_PREVIEW_ONLY!==label)continue;
    await (label==='老师'?page.locator('.scene-title').last():page.locator('.scene-title').filter({hasText:label})).click();
    await shot(page,`closed-${name}`);
    if(label==='学习记录'){
      await expect(page.getByRole('progressbar',{name:'学习天数占比'})).toHaveAttribute('aria-valuenow','71.43');
      await expect(page.locator('.dial-days')).toHaveText('5天');
      await expect(page.getByText('今天 42 分钟',{exact:true})).toHaveCount(0);
      await page.getByRole('button',{name:'日',exact:true}).click();
      await expect(page.getByRole('progressbar',{name:'当天学习时长占比'})).toHaveAttribute('aria-valuenow','2.92');
      await page.getByRole('button',{name:'周',exact:true}).click();
    }
    await expect(page.locator('.scene-home')).toHaveAttribute('data-motion','false');await expect(page.locator('.scene-home')).toHaveAttribute('data-motion-progress','1.00000');
    await page.getByRole('button',{name:'返回首页',exact:true}).click();
  }
  expect(errors).toEqual([]);
});


test('v48 wipe survives interrupted return and fits the Mi 13 available viewport',async({page})=>{
  await page.setViewportSize({width:393,height:825});await authorize(page);
  const home=page.locator('.scene-home');await expect(home).toHaveCSS('background-color','rgb(255, 255, 255)');
  await page.locator('.scene-title').filter({hasText:'今日学习'}).click();
  await expect(home).toHaveAttribute('data-motion','true');
  await page.waitForFunction(()=>((document.querySelector('.scene-home') as HTMLElement & {sceneMotionState:{band:number}})?.sceneMotionState.band??0)>20);
  expect(await home.evaluate(el=>(el as HTMLElement & {sceneMotionState:{radius:number}}).sceneMotionState.radius)).toBeGreaterThan(0);
  await page.keyboard.press('Escape');await expect(page.locator('.scene-detail')).toHaveCount(0);
  await page.locator('.scene-title').last().click();await expect(home).toHaveAttribute('data-motion-progress','1.00000');
  await page.getByRole('button',{name:'返回首页',exact:true}).click();await expect(page.locator('.scene-detail')).toHaveCount(0);
  const last=await page.locator('.scene-module').last().boundingBox(),nav=await page.getByRole('navigation',{name:'主导航'}).boundingBox();
  expect(last!.y+last!.height).toBeLessThan(nav!.y);expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
});


test('records inline calendar selects an inclusive range and reflows the chart',async({page})=>{
  const errors:string[]=[];page.on('pageerror',e=>errors.push(e.message));
  await page.setViewportSize({width:393,height:825});await authorize(page);
  await page.getByRole('button',{name:'查看记录',exact:true}).click();
  await expect(page.locator('.scene-home')).toHaveAttribute('data-motion','false');
  await expect(page.locator('.scene-home')).toHaveAttribute('data-artwork-ready','true');
  await expect(page.locator('.dial-slot')).toHaveCount(42);
  await expect(page.locator('input[type=date]')).toHaveCount(0);
  const closedTop=(await page.locator('.stat-dial').boundingBox())!.y;
  await shot(page,'records-framed-393');
  await page.getByRole('button',{name:'选择统计日期范围'}).click();
  const calendar=page.getByRole('region',{name:'统计日期范围'});
  await expect(calendar).toBeVisible();
  const shown=await page.locator('.stats-calendar-heading strong').innerText();
  const [year,month]=shown.match(/\d+/g)!.map(Number);
  await page.getByRole('button',{name:'上一年',exact:true}).click();await expect(page.locator('.stats-calendar-heading strong')).toHaveText(`${year-1}年${month}月`);
  await page.getByRole('button',{name:'下一年',exact:true}).click();await expect(page.locator('.stats-calendar-heading strong')).toHaveText(shown);
  await page.getByRole('button',{name:'上个月',exact:true}).click();await page.getByRole('button',{name:'下个月',exact:true}).click();await expect(page.locator('.stats-calendar-heading strong')).toHaveText(shown);
  const prefix=`${year}-${String(month).padStart(2,'0')}`;
  await calendar.getByRole('button',{name:`${prefix}-10`,exact:true}).click();await expect(page.locator('.stats-calendar-selection')).toContainText('选择结束日期');
  await calendar.getByRole('button',{name:`${prefix}-09`,exact:true}).click();await expect(page.locator('.stats-calendar-selection')).toContainText('结束日期不能早于');
  const response=page.waitForResponse(r=>r.url().includes('/statistics?')&&new URL(r.url()).searchParams.get('kind')==='range'&&r.ok());
  await calendar.getByRole('button',{name:`${prefix}-14`,exact:true}).click();
  const data=await (await response).json();expect(data.first).toBe(`${prefix}-10`);expect(data.last).toBe(`${prefix}-15`);
  await expect(page.locator('.dial-slot')).toHaveCount(5);await expect(calendar.locator('.stats-calendar-days button[aria-pressed=true]')).toHaveCount(5);
  await shot(page,'records-calendar-open-393');
  expect((await page.locator('.stat-dial').boundingBox())!.y).toBeGreaterThan(closedTop+220);
  const weekdays=await page.locator('.stats-calendar-weekdays span').evaluateAll(nodes=>nodes.map(n=>({x:n.getBoundingClientRect().x,right:n.getBoundingClientRect().right})));
  expect(weekdays).toHaveLength(7);expect(weekdays[6].right).toBeLessThan(393);
  expect(await page.locator('.scene-home').evaluate(el=>el.scrollHeight-el.clientHeight)).toBeGreaterThan(220);
  await page.locator('.scene-home').evaluate(el=>{el.scrollTop=100;});
  await page.locator('.scene-home').evaluate(el=>{el.scrollTop=0;});
  await page.locator('.scene-detail>header').click({position:{x:5,y:5}});
  await expect(page.getByRole('button',{name:'选择统计日期范围'})).toHaveAttribute('aria-expanded','false');
  await shot(page,'records-range-393');
  expect(Math.abs((await page.locator('.stat-dial').boundingBox())!.y-closedTop)).toBeLessThan(3);
  await expect(page.locator('.stat-range')).toHaveCSS('text-align','center');
  await page.getByRole('button',{name:'周',exact:true}).click();await expect(page.locator('.dial-slot')).toHaveCount(42);
  expect(errors).toEqual([]);
});


test('today history expansion keeps plans visible and restores pending items',async({page})=>{
  await page.setViewportSize({width:393,height:825});
  const date='2026-10-24';
  const task=(id:string,title:string,status='planned')=>({id,kind:'task',title,plan_id:null,plan_title:'Python 基础',action_id:null,due_at:`${date}T09:00:00Z`,status,estimate_min:15,estimate_max:25});
  await page.route('**/api/learning/home/overview?**',route=>route.fulfill({json:{today:date,resume:null,items:[task('p1','列表与切片练习'),task('p2','整理今天的疑问'),task('c1','阅读函数笔记','completed')],overdue:Array.from({length:5},(_,i)=>task(`o${i}`,`回看索引边界与练习记录 ${i+1}`))}}));
  await authorize(page);await page.getByRole('button',{name:'看安排',exact:true}).click();
  await expect(page.locator('.scene-home')).toHaveAttribute('data-motion','false');
  const today=page.getByRole('region',{name:'今日学习',exact:true});
  const plans=page.getByRole('button',{name:'查看计划',exact:true});
  await today.getByText('已完成 · 1 项',{exact:true}).click();
  await expect(plans).toBeInViewport({ratio:1});
  await expect(today.getByText('列表与切片练习',{exact:true})).toBeHidden();
  await shot(page,'today-completed-fixed-393');
  await today.getByText('已完成 · 1 项',{exact:true}).click();
  await expect(today.getByText('列表与切片练习',{exact:true})).toBeVisible();
  await today.getByText('此前未完成 · 5 项',{exact:true}).click();
  await expect(plans).toBeInViewport({ratio:1});
  await expect(today.getByText('列表与切片练习',{exact:true})).toBeHidden();
  const top=(await plans.boundingBox())!.y;
  await page.locator('.today-content-scroll').evaluate(el=>{el.scrollTop=el.scrollHeight;});
  expect(Math.abs((await plans.boundingBox())!.y-top)).toBeLessThan(1);
  await page.setViewportSize({width:360,height:800});
  await expect(page.getByRole('navigation',{name:'主导航'})).toBeInViewport({ratio:1});
  await shot(page,'today-overdue-fixed-360');
  await expect(plans).toBeInViewport({ratio:1});
  const nav=(await page.getByRole('navigation',{name:'主导航'}).boundingBox())!;
  expect((await plans.boundingBox())!.y+(await plans.boundingBox())!.height).toBeLessThan(nav.y);
  await page.locator('.today-content-scroll').evaluate(el=>{el.scrollTop=0;});
  await today.getByText('已完成 · 1 项',{exact:true}).click();
  await today.getByText('此前未完成 · 5 项',{exact:true}).click();
  await expect(today.getByText('列表与切片练习',{exact:true})).toBeHidden();
  await today.getByText('已完成 · 1 项',{exact:true}).click();
  await expect(today.getByText('列表与切片练习',{exact:true})).toBeVisible();
  await expect(plans).toBeInViewport({ratio:1});
  await plans.click();await expect(page.getByRole('navigation',{name:'主导航'}).getByRole('button',{name:'计划',exact:true})).toHaveAttribute('aria-current','page');
});


test('teacher suggestions refresh on return without generating a review and keep chat below',async({page})=>{
  await page.setViewportSize({width:393,height:825});
  let failReads=false, suggest=false, checks=0;
  const errors:string[]=[];page.on('pageerror',error=>errors.push(error.message));
  page.on('request',request=>{if(request.method()==='POST'&&request.url().includes('/api/learning/coach/checks'))checks++;});
  await page.route('**/api/learning/coach?**',async route=>{
    if(failReads){await route.fulfill({status:503,json:{detail:'建议暂时读取失败'}});return;}
    const response=await route.fetch(),data=await response.json();
    data.settings.enabled=true;
    data.candidates=suggest?[{id:'visual-suggestion',run_id:'visual-run',revision:1,scope:'global',plan_id:null,status:'pending',title:'先回看索引边界',explanation:'把已经记录的问题按来源梳理，再决定下一步练习。'.repeat(8),unknowns:[],target:null,sources:[],content_available:true,created_at:'2026-10-24T00:00:00Z',decided_at:null}]:[];
    await route.fulfill({json:data});
  });
  await authorize(page);failReads=true;await page.evaluate(()=>window.dispatchEvent(new Event('focus')));await page.locator('.scene-title').last().click();
  await expect(page.locator('.scene-home')).toHaveAttribute('data-motion','false');
  const panel=page.locator('.scene-detail--teacher');
  await expect(panel.getByRole('alert')).toBeVisible();
  await expect(panel.getByText('正在读取建议…',{exact:true})).toHaveCount(0);
  failReads=false;await page.evaluate(()=>window.dispatchEvent(new Event('focus')));
  await expect(panel.getByText('暂无待处理建议。',{exact:true})).toBeVisible();
  await expect(panel.getByRole('button',{name:'手动复盘',exact:true})).toHaveCount(0);
  await expect(panel.getByRole('button',{name:'刷新',exact:true})).toHaveCount(0);
  const chat=panel.getByRole('button',{name:'和老师聊聊',exact:true});
  const heading=(await panel.getByRole('heading',{name:'学习建议',exact:true}).boundingBox())!;
  expect((await chat.boundingBox())!.y).toBeGreaterThan(heading.y+heading.height+20);
  await expect(chat).toBeInViewport({ratio:1});await shot(page,'teacher-actions-below-393');
  suggest=true;await page.evaluate(()=>window.dispatchEvent(new Event('focus')));
  await expect(panel.getByRole('heading',{name:'先回看索引边界',exact:true})).toBeVisible();
  await expect(panel.getByRole('alert')).toHaveCount(0);
  await page.setViewportSize({width:360,height:800});await expect(page.getByRole('navigation',{name:'主导航'})).toBeInViewport({ratio:1});
  const y=(await chat.boundingBox())!.y;await page.locator('.teacher-suggestions').evaluate(el=>{el.scrollTop=el.scrollHeight;});
  expect(Math.abs((await chat.boundingBox())!.y-y)).toBeLessThan(1);await expect(chat).toBeInViewport({ratio:1});
  await shot(page,'teacher-long-suggestion-360');expect(checks).toBe(0);expect(errors).toEqual([]);
});
