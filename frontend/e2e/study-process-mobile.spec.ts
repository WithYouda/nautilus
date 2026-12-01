import { expect, test } from '@playwright/test';
import { createServer, type ServerResponse } from 'node:http';
import type { AddressInfo } from 'node:net';
import { authorize } from './fact-helpers';

const output = '../tmp/verify-20261201-fix/';
const prompt = '绘制一张说明月相变化的示意图';
const revised = '将日光方向和月球的受光面并排列出';
const query = '月相变化与日地月的相对位置，以及观察者所见受光面之间的关系';
const moonPng = 'iVBORw0KGgoAAAANSUhEUgAAAEAAAAAwCAIAAAAuKetIAAAA+0lEQVR4nO2ZyQ3CQAxFHUQpFMCdKhBdpCDaSCspiUMkhDQK43W+R/I75ZT4xX+yeJbb40Uzc0EXYKUE0JQAmuvIi+3b+j2+P98u51zGP0Z/NchsAhCgxoEMGpg10JbbKjFJtIj3bVVowATOMiN1QHbAxSFRhHSABexNyNsBpkNeASZ4gT+vME4T8AJGSiCYboqyC3QpATQlYEb9J3CAFzBSAja6+en+K1cHDBiX7wFMgFM9Z9ZSEVLhdfsJIuBYPQGHu16M6wC/etGcdEQHRDdeOuUNFJAGRjeg9hfQBV09Xo/aHwhKfEv4BseZycRbTL7UpwSaEkAzvcAHGwJH8MClgQ0AAAAASUVORK5CYII=';
test.use({viewport:{width:393,height:873}, hasTouch:true});

test('hosted image clock and historical calls, enriched search sources and citations', async ({page}) => {
  test.setTimeout(60000);
  page.setDefaultTimeout(8000);
  let stream:ServerResponse | undefined;
  const item = {id:'ig-test',type:'image_generation_call',prompt,revised_prompt:revised};
  const server = createServer(async (req,res) => {
    let raw = '';
    for await (const chunk of req) raw += chunk;
    if (!JSON.parse(raw || '{}').stream) {
      res.writeHead(200,{'Content-Type':'application/json'});
      res.end(JSON.stringify({output_text:'月相变化'}));
      return;
    }
    res.writeHead(200,{'Content-Type':'text/event-stream'});
    res.write('data: '+JSON.stringify({type:'response.output_item.added',output_index:0,item:{...item,status:'in_progress'}})+'\n\n');
    stream = res;
  });
  await new Promise<void>(resolve=>server.listen(0,'127.0.0.1',resolve));
  try {
    await authorize(page);
    const provider = await page.request.post('/api/ai/providers',{data:{display_name:'月相课堂',model:'gpt-study',is_default:true,
      enabled:true, api_protocol:'openai_responses',api_key:'local-fixture',base_url:'http://127.0.0.1:'+(server.address() as AddressInfo).port+'/v1'}});
    expect(provider.ok()).toBeTruthy();
    expect((await page.request.put('/api/ai/hosted-tools',{data:{image_generation:true,image_model:'gpt-image-1'}})).ok()).toBeTruthy();
    await page.reload();
    await page.getByRole('navigation',{name:'主导航'}).getByRole('button',{name:'学习室',exact:true}).click();
    await page.getByRole('button',{name:'新对话',exact:true}).click();
    const input = page.getByLabel('输入学习问题',{exact:true});
    await input.fill(prompt);
    const sent = page.waitForResponse(r=>r.url().endsWith('/messages') && r.request().method()==='POST');
    await input.press('Enter');
    const {run} = await (await sent).json();
    const head = page.locator('.study-process-head');
    await expect(head).toHaveAttribute('data-phase','tool');
    await expect(page.locator('.study-thought-scroll')).toHaveCount(0);
    const timer = head.locator('time');
    const first = parseFloat(await timer.innerText());
    await expect.poll(async()=>parseFloat(await timer.innerText())).toBeGreaterThan(first+0.5);
    await expect(timer).toHaveAttribute('aria-label',/^整体耗时 /);
    await page.screenshot({animations:'disabled',path:output+'image-clock.png'});
    const done = {...item,status:'completed',result:moonPng};
    stream!.write('data: '+JSON.stringify({type:'response.output_item.done',output_index:0,item:done})+'\n\n');
    stream!.end('data: '+JSON.stringify({type:'response.completed',response:{status:'completed',output:[done]}})+'\n\n');
    await expect(head).toHaveAttribute('data-phase','done');
    await expect(page.locator('.room-response .ai-message-content img')).toBeVisible();
    await head.click();
    await page.getByRole('button',{name:/内置工具生成图片/}).click();
    const sheet = page.getByRole('dialog',{name:'工具详情'});
    await expect(sheet.locator('.study-call-head')).toContainText('image_generation');
    await expect(sheet.locator('.study-call-head')).toContainText('已完成');
    expect(parseFloat(await sheet.locator('.study-call-head time').innerText())).toBeGreaterThan(0);
    await expect(sheet.locator('dd')).toHaveText([prompt,revised,'gpt-image-1']);
    const call = await sheet.locator('pre code').innerText();
    expect(call.startsWith('image_generation(')).toBeTruthy();
    expect(JSON.parse(call.slice(call.indexOf('(')+1,-1))).toMatchObject({model:'gpt-image-1',prompt,revised_prompt:revised,output_format:'png'});
    await expect(sheet.locator('section').filter({has:page.getByRole('heading',{name:'执行结果'})})).toContainText('gpt-image-1');
    await page.screenshot({animations:'disabled',path:output+'image-call.png'});
    await sheet.getByRole('button',{name:'收起工具详情'}).click();
    await page.getByRole('button',{name:'返回工作区'}).click();

    // Historical search traces may lack images and contain literal citation controls.
    const url = 'https://lesson.example.test/moon';
    const answer = '月相随观测位置改变。\ue200cite\ue202turn0view0\ue201 cite turn12345view()\n\n`cite turn77news1`';
    const start = Date.UTC(2026,10,30);
    const iso = (offset:number)=>new Date(start+offset).toISOString();
    const search = {mode:'native',status:'succeeded',query,items:[{url,title:'月相变化图解',favicon_url:'https://lesson.example.test/favicon.ico'}]};
    await page.route('**/api/ai/conversations/'+run.conversation_id,async route=>{
      const data = await (await route.fetch()).json();
      const reply = data.messages.find((m:{id:string})=>m.id===run.response_message_id);
      reply.content = answer;
      reply.search_trace = search;
      reply.generation_trace = {version:1,status:'succeeded',started_at:iso(0),elapsed_ms:12000,parts:[
        {type:'tool',id:'search',name:'native_search',status:'succeeded',started_at:iso(5400),
          finished_at:iso(8000),duration_ms:2600,result:search},
        {type:'text',id:'text',status:'succeeded',started_at:iso(9500),finished_at:iso(12000),duration_ms:2500,text:answer},
      ]};
      await route.fulfill({json:data});
    });
    let lookups = 0;
    await page.route('**/api/search/page-preview?*',async route=>{
      expect(new URL(route.request().url()).searchParams.get('url')).toBe(url);
      lookups++;
      await route.fulfill({json:{url,site_name:'月相课堂',favicon_url:url+'/icon.svg',thumbnail_url:url+'/preview.svg'}});
    });
    await page.route('https://lesson.example.test/favicon.ico',route=>route.fulfill({status:404,body:''}));
    await page.route(url+'/*.svg',route=>route.fulfill({contentType:'image/svg+xml',body:
      '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 180 100"><rect width="180" height="100" fill="#203954"/><circle cx="90" cy="50" r="32" fill="#f2ebb7"/><circle cx="72" cy="43" r="32" fill="#203954"/></svg>'}));
    await page.locator('[data-open-chat]').first().click();
    await expect(timer).toHaveText('9.5 秒');
    const body = page.locator('.room-response .ai-message-content');
    await expect(body.locator('p').first()).toHaveText('月相随观测位置改变。');
    await expect(body.locator('code')).toHaveText('cite turn77news1');
    await head.click();
    const title = page.locator('.study-search-title');
    await expect(title).toHaveAttribute('title','搜索网页：'+query);
    expect(await title.evaluate(el=>el.scrollWidth>el.clientWidth && getComputedStyle(el).whiteSpace==='nowrap' && getComputedStyle(el).textOverflow==='ellipsis')).toBeTruthy();
    await expect(page.locator('.study-step-action small')).toHaveText('1 条结果');
    for (const selector of ['.study-source-choice img','.study-source-card .study-shot']) {
      await expect.poll(()=>page.locator(selector).evaluate((el:HTMLImageElement)=>el.naturalWidth)).toBeGreaterThan(0);
      await expect(page.locator(selector)).toHaveCSS('opacity','1');
    }
    await page.screenshot({animations:'disabled',path:output+'search-row.png'});
    await title.click();
    await expect(page.locator('.study-result-query')).toContainText(query);
    await page.getByRole('button',{name:'收起搜索结果'}).click();
    await page.getByRole('button',{name:'更多回答操作'}).click();
    await expect(page.getByRole('menu')).toHaveCSS('background-color','rgb(255, 255, 255)');
    await page.screenshot({animations:'disabled',path:output+'answer-menu.png'});
    await page.getByRole('menuitem',{name:'搜索来源'}).click();
    const sources = page.getByRole('dialog',{name:'搜索来源'});
    await expect(sources).toHaveCSS('background-color','rgb(255, 255, 255)');
    await expect(sources.locator('.study-shot')).toHaveCSS('opacity','1');
    await page.screenshot({animations:'disabled',path:output+'search-sources.png'});
    expect(lookups).toBe(1);
  } finally {server.closeAllConnections();server.close();}
});
