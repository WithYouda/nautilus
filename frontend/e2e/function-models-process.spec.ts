import {expect,test,type Page} from '@playwright/test';
import {createServer,type ServerResponse} from 'node:http';
import type {AddressInfo} from 'node:net';
import {authorize} from './fact-helpers';

const shots = '../tmp/verify-20261201/';
test.use({viewport:{width:393,height:873}});
test.setTimeout(75000);

async function addModels(page:Page,name:string,base:string,protocol:string,models:string[]) {
  const response = await page.request.post('/api/ai/providers',{data:{display_name:name,model:models[0],model_ids:models,
    is_default:true,enabled:true,api_protocol:protocol,base_url:base,api_key:'synthetic-ui-fixture'}});
  expect(response.ok()).toBeTruthy();
  return (await response.json()).provider as {id:string;models:Array<{id:string;model_id:string}>};
}
async function settings(page:Page) {
  await page.getByRole('button',{name:'打开设置',exact:true}).click();
}

test('room streams reasoning and Markdown, then retains a compact, reopenable timeline',async({page})=>{
  let stream:ServerResponse|undefined;
  const server=createServer(async(req,res)=>{
    let data='';for await(const chunk of req)data+=chunk;
    if (!JSON.parse(data||'{}').stream) {
      res.writeHead(200,{'Content-Type':'application/json'});
      res.end(JSON.stringify({choices:[{message:{content:'生成流验收'},finish_reason:'stop'}]}));return;
    }
    res.writeHead(200,{'Content-Type':'text/event-stream'});res.flushHeaders();stream=res;
  });
  await new Promise<void>(resolve=>server.listen(0,'127.0.0.1',resolve));
  const send=(delta:Record<string,string>)=>stream!.write('data: '+JSON.stringify({choices:[{delta}]})+'\n\n');
  try {
    await authorize(page);
    await addModels(page,'生成流验收','http://127.0.0.1:'+(server.address() as AddressInfo).port+'/v1','openai_compatible',['gpt-study']);
    await page.reload();await page.getByRole('navigation',{name:'主导航'}).getByRole('button',{name:'学习室',exact:true}).click();
    await page.getByRole('button',{name:'新对话',exact:true}).click();
    const input=page.getByLabel('输入学习问题',{exact:true});await input.fill('解释单摆周期');
    const started=page.waitForResponse(r=>r.url().endsWith('/messages') && r.request().method()==='POST');
    await input.press('Enter');
    const {run}=await (await started).json();
    await expect.poll(()=>!!stream).toBeTruthy();
    send({reasoning_content:'先确定摆长，再比较周期。'.repeat(100)});
    const thought=page.locator('.study-thought-scroll.is-live'), head=page.locator('.study-process-head').last();
    await expect(thought).toBeVisible();
    expect(await thought.evaluate(e=>e.clientHeight)).toBe(144);
    await expect.poll(()=>thought.evaluate(e=>e.scrollHeight-e.clientHeight-e.scrollTop)).toBeLessThan(4);
    const touch=await page.context().newCDPSession(page);
    const bounds=(await thought.boundingBox())!;
    const contact={x:bounds.x+bounds.width/2, y:bounds.y+20};
    await touch.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[contact]});
    for(let dy=10;dy<=90;dy+=10) {
      await touch.send('Input.dispatchTouchEvent',{type:'touchMove',touchPoints:[{...contact,y:contact.y+dy}]});
    }
    const latest=page.getByRole('button',{name:/回到最新/});
    await expect(latest).toBeVisible();
    const pausedTop=await thought.evaluate(e=>e.scrollTop);
    send({reasoning_content:'再核对变化量。'.repeat(30)});
    await expect(thought).toContainText('再核对变化量');
    expect(await thought.evaluate(e=>e.scrollTop)).toBeCloseTo(pausedTop,0);
    expect(await thought.evaluate(e=>e.scrollHeight-e.clientHeight-e.scrollTop)).toBeGreaterThan(20);
    await touch.send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
    await page.screenshot({path:'../tmp/verify-20261201-fix/thought-paused.png'});
    await latest.click();
    await expect(latest).toBeHidden();
    await expect.poll(()=>thought.evaluate(e=>e.scrollHeight-e.clientHeight-e.scrollTop)).toBeLessThan(4);
    await page.screenshot({path:'../tmp/verify-20261201-fix/thought-following.png'});
    await page.evaluate(()=>{
      const w=window as Window & {flowLog?:number[]; observeFlow?:MutationObserver};
      w.flowLog=[];
      w.observeFlow=new MutationObserver(()=>{
        const tail=document.querySelector('.study-answer-flow');
        if(tail?.querySelector('.study-answer-chunk'))w.flowLog!.push(tail.textContent!.length);
      });
      w.observeFlow.observe(document.body,{subtree:true,childList:true,characterData:true});
    });
    send({content:'### 单摆周期\n\n保持小角度摆动。'+'比较摆长和重力加速度。'.repeat(35)});
    await expect(head).toHaveAttribute('aria-expanded','false');
    await expect(page.locator('.study-step-action').first()).toHaveAttribute('aria-expanded','false');
    await expect.poll(()=>page.evaluate(()=>new Set((window as Window & {flowLog:number[]}).flowLog).size)).toBeGreaterThan(1);
    send({content:'\n\n- 代码 `period()`\n- 公式 $T=2\\pi$'});
    await expect(page.locator('.study-answer-flow .katex')).toBeVisible();
    stream!.end('data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n');
    await expect(page.locator('.study-answer-flow,.study-answer-chunk')).toHaveCount(0);
    await expect(page.locator('.room-response code')).toHaveText('period()');
    await expect(page.locator('.room-response .katex')).toBeVisible();
    await expect(page.getByText('本轮搜索来源',{exact:true})).toHaveCount(0);
    const samples=await head.evaluate(async button=>{
      const card=button.closest('section')!,steps=card.querySelector('.study-steps')!;
      const result:number[][]=[];button.click();const start=performance.now();
      do {await new Promise(requestAnimationFrame);const r=card.getBoundingClientRect();result.push([r.width,r.height,steps.getBoundingClientRect().width]);}while(performance.now()-start<450);
      return result;
    });
    expect(new Set(samples.map(s=>s[0])).size).toBeGreaterThan(3);
    expect(new Set(samples.map(s=>s[1])).size).toBeGreaterThan(3);
    expect(new Set(samples.map(s=>s[2])).size).toBe(1);
    await head.click();await page.screenshot({path:'../tmp/verify-20261201-fix/room-answer.png',animations:'disabled'});
    await page.route('**/api/ai/conversations/'+run.conversation_id,async route=>{
      const response=await route.fetch(),data=await response.json();
      const reply=data.messages.find((m:{id:string})=>m.id===run.response_message_id);
      reply.search_trace={mode:'native',status:'succeeded',items:[{url:'https://example.test/period',title:'周期参考',text:'周期公式'}]};
      reply.generation_trace.parts.unshift({id:'ocr',type:'tool',name:'auto_ocr',status:'succeeded',started_at:'',duration_ms:10});
      await route.fulfill({json:data});
    });
    await page.getByRole('button',{name:'返回工作区'}).click();
    await page.locator('[data-open-chat]').first().click();
    await expect(head).toHaveAttribute('aria-expanded','false');
    await head.click();
    await expect(page.locator('.study-steps .study-source-choice')).toContainText('周期参考');
    await page.locator('.study-early-toggle').click();
    await expect(page.getByRole('button',{name:/识别图片文字/})).toBeVisible();
    await expect(page.getByText('本轮搜索来源',{exact:true})).toHaveCount(0);
    await page.getByRole('button',{name:'更多回答操作'}).click();
    await page.getByRole('menuitem',{name:'搜索来源'}).click();
    await expect(page.getByRole('dialog',{name:'搜索来源'}).getByRole('link')).toHaveAttribute('href','https://example.test/period');
  } finally {server.closeAllConnections();server.close();}
});

for (const theme of ['day','night']) test('model and prompt settings in '+theme,async({page})=>{
  await page.addInitScript(theme=>localStorage.setItem('nautilus.ui.theme',theme),theme);
  await authorize(page);
  const profile=await addModels(page,'模型设置'+theme,process.env.NAUTILUS_E2E_MOCK_PROVIDER_URL!,'openai_responses',['gpt-vision','gpt-image-1','custom-local']);
  const vision=profile.models.find(m=>m.model_id==='gpt-vision')!;
  expect((await page.request.put('/api/ai/providers/'+profile.id+'/models/'+vision.id+'/image-capability',{data:{supports_image_input:true}})).ok()).toBeTruthy();
  const preferences=await (await page.request.get('/api/preferences')).json();
  const defaults=preferences.default_prompts;
  expect(Object.keys(defaults).sort()).toEqual(['chat','ocr','suggestion','title']);
  expect((await page.request.put('/api/preferences',{data:{conflict_policy:preferences.conflict_policy,search:preferences.search,
    prompts:{chat:null,ocr:null,suggestion:null,title:null}}})).ok()).toBeTruthy();
  await page.reload();await settings(page);await page.getByRole('button',{name:'默认模型和提示词',exact:true}).click();
  const panel=page.getByRole('dialog',{name:'默认模型和提示词',exact:true});
  await expect(panel.getByRole('combobox')).toHaveCount(4);await expect(panel.locator('.prompt-card')).toHaveCount(4);
  await expect(page.locator('html')).toHaveAttribute('data-nautilus-theme',theme);
  for (const [label,id] of [['图像生成模型','gpt-image-1'],['默认 OCR 模型','gpt-vision']]) {
    const select=panel.getByRole('combobox',{name:label,exact:true});
    await select.click();const list=page.getByRole('listbox',{name:label});
    const option=list.getByRole('option',{name:'模型设置'+theme+' · '+id,exact:true});
    await option.click();
    expect(await select.locator('img').evaluate(async (e:HTMLImageElement)=>{await e.decode();return e.naturalWidth})).toBeGreaterThan(0);
    if(theme==='night')await expect(select.locator('img')).toHaveCSS('filter','invert(1) brightness(1.08)');
    await select.click();
    const selected=list.getByRole('option',{selected:true});
    expect((await selected.boundingBox())!.height).toBeLessThanOrEqual(46);
    expect((await selected.locator('.lucide-check').boundingBox())!.width).toBeLessThanOrEqual(16);
    if(label==='图像生成模型'){
      await expect(list.getByRole('option',{name:'模型设置'+theme+' · custom-local'}).locator('.brand-slot.is-fallback')).toBeVisible();
      await page.screenshot({path:shots+'models-'+theme+'.png'});
    }
    await page.keyboard.press('Escape');
  }
  for(const [key,title] of Object.entries({title:'标题生成提示词',chat:'聊天回复提示词',suggestion:'建议生成提示词',ocr:'OCR 识别提示词'})){
    const card=panel.locator('.prompt-card').filter({has:page.getByText(title,{exact:true})});
    await card.getByRole('button').first().click();const editor=card.getByRole('textbox');
    await expect(editor).toHaveValue(defaults[key as keyof typeof defaults]);await editor.fill(title+'修改');
    await card.getByRole('button',{name:'恢复默认'}).click();await expect(editor).toHaveValue(defaults[key as keyof typeof defaults]);
    await expect(card.getByRole('button',{name:'恢复默认'})).toBeDisabled();
    if(key==='ocr' && theme==='night')await page.screenshot({path:shots+'prompts-night.png'});
  }
  await panel.getByLabel('OCR 识别提示词',{exact:true}).fill('保留换行');
  await panel.getByRole('button',{name:'返回上一级设置'}).click();await page.getByRole('button',{name:'继续编辑'}).click();
  await panel.getByRole('button',{name:'保存修改'}).click();await expect(panel.locator('.settings-save')).toHaveCount(0);
  expect((await (await page.request.get('/api/preferences')).json()).prompts.ocr).toBe('保留换行');
  expect((await (await page.request.get('/api/material-ocr/settings')).json()).provider_model_id).toBe(vision.id);
  expect((await (await page.request.get('/api/ai/image-generation-model')).json()).provider_model_id).toBe(profile.models.find(m=>m.model_id==='gpt-image-1')!.id);
});

test('hosted tools align and use registered image IDs only on chat models',async({page})=>{
  await authorize(page);
  await addModels(page,'工具模型',process.env.NAUTILUS_E2E_MOCK_PROVIDER_URL!,'openai_responses',['gpt-study','gpt-image-2']);
  await page.reload();await settings(page);await page.getByRole('button',{name:'AI 提供方',exact:true}).click();
  const directory=page.getByRole('dialog',{name:'AI 提供方设置'});
  await directory.getByRole('button',{name:'工具模型',exact:true}).click();
  await directory.getByRole('tab',{name:'模型',exact:true}).click();await directory.getByRole('button',{name:'编辑 gpt-study',exact:true}).click();
  const panel=page.getByRole('dialog',{name:'编辑模型'});
  await panel.getByRole('button',{name:'内置工具'}).click();
  const toggle=panel.getByRole('switch',{name:'提供方内置生图'});await toggle.click();await expect(toggle).toBeChecked();
  const box=(await toggle.boundingBox())!, title=(await panel.locator('.tool-toggle-copy').first().boundingBox())!;
  expect(box.x).toBeGreaterThan(title.x+title.width);expect(Math.abs(box.y+box.height/2-title.y-title.height/2)).toBeLessThan(2);
  await panel.getByRole('combobox',{name:'工具型号'}).click();await page.screenshot({path:shots+'hosted-tools.png'});
  await page.getByRole('option',{name:/gpt-image-2/}).click();await expect(panel.getByRole('combobox',{name:'工具型号'})).toContainText('gpt-image-2');
  await panel.getByRole('combobox',{name:'工具型号'}).click();await page.getByRole('option',{name:/手动输入/}).click();
  await panel.getByRole('textbox',{name:'自定义工具型号'}).fill('custom-image');
  await panel.locator('.tool-save-btn').click();await expect(panel.locator('.tool-save-btn')).toBeDisabled();
  await panel.getByRole('button',{name:'基本设置'}).click();
  for (const kind of ['图像','嵌入']) {
    await panel.getByRole('button',{name:kind,exact:true}).first().click();
    await expect(panel.getByRole('button',{name:'内置工具'})).toHaveCount(0);
  }
});
