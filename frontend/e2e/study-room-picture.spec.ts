import {expect, test} from '@playwright/test';
import {createServer} from 'node:http';
import type {AddressInfo} from 'node:net';
import {authorize} from './fact-helpers';

test('a marked answer picture downloads, saves in the personal library and returns to the original draft', async ({page})=>{
  test.setTimeout(75000);
  const provider=createServer(async(req,res)=>{
    let input='';for await(const part of req)input+=part;
    const body=JSON.parse(input||'{}');
    if(!body.stream){res.writeHead(200,{'Content-Type':'application/json'});res.end(JSON.stringify({choices:[{message:{role:'assistant',content:'单摆练习'},finish_reason:'stop'}]}));return;}
    const answer='以下是单摆图。\n\n![单摆示意图](https://picture.example.test/pendulum.png)';
    res.writeHead(200,{'Content-Type':'text/event-stream'});res.end('data: '+JSON.stringify({choices:[{delta:{content:answer},finish_reason:'stop'}]})+'\n\ndata: [DONE]\n\n');
  });
  await new Promise<void>(resolve=>provider.listen(0,'127.0.0.1',resolve));
  try{
    await page.setViewportSize({width:393,height:873});await authorize(page);
    const png=await page.evaluate(()=>{const c=document.createElement('canvas');c.width=240;c.height=160;const g=c.getContext('2d')!;g.fillStyle='white';g.fillRect(0,0,240,160);return c.toDataURL().split(',')[1];});
    await page.route('https://picture.example.test/pendulum.png',r=>r.fulfill({contentType:'image/png',headers:{'access-control-allow-origin':'*'},body:Buffer.from(png,'base64')}));
    const created=await page.request.post('/api/ai/providers',{data:{display_name:'图片课堂',is_default:true,model:'study-picture',base_url:'http://127.0.0.1:'+(provider.address() as AddressInfo).port+'/v1',api_protocol:'openai_compatible',api_key:'fixture',enabled:true}});
    expect(created.ok()).toBeTruthy();
    await page.reload();await page.getByRole('navigation',{name:'主导航'}).getByRole('button',{name:'学习室',exact:true}).click();await page.getByRole('button',{name:'新对话',exact:true}).click();
    const draft=page.getByRole('textbox',{name:'输入学习问题',exact:true});await draft.fill('请画一张单摆图');await draft.press('Enter');
    const thumbnail=page.getByRole('button',{name:'查看图片：单摆示意图',exact:true});await expect(thumbnail).toBeVisible({timeout:15000});
    await draft.fill('解释红线标出的部分');await thumbnail.click({button:'right'});
    await page.getByRole('button',{name:'保存到资料区',exact:true}).click();await page.getByRole('button',{name:'当前对话资料',exact:true}).click();
    await expect(page.getByRole('button',{name:'当前对话资料',exact:true})).toBeHidden();
    await thumbnail.click();const viewer=page.getByRole('dialog',{name:'查看图片'});
    await viewer.getByRole('button',{name:'编辑图片'}).click();const board=viewer.locator('.study-picture-board');const rect=(await board.boundingBox())!;
    await page.mouse.move(rect.x+rect.width*.35,rect.y+rect.height*.35);await page.mouse.down();await page.mouse.move(rect.x+rect.width*.65,rect.y+rect.height*.6,{steps:6});await page.mouse.up();
    await expect(viewer.getByRole('button',{name:/撤销/})).toBeEnabled();
    const downloadPromise=page.waitForEvent('download');await viewer.getByRole('button',{name:'下载图片'}).click();const download=await downloadPromise;expect(download.suggestedFilename()).toContain('标注');
    const file=await download.createReadStream();const chunks:Buffer[]=[];for await(const c of file!)chunks.push(c);const marked=Buffer.concat(chunks);
    await viewer.getByRole('button',{name:'保存到资料区',exact:true}).click();const receipt=page.waitForResponse(r=>r.url().includes('/save-image?destination=library'));await page.getByRole('button',{name:'个人资料库',exact:true}).click();
    const response=await receipt;expect(response.ok()).toBeTruthy();const version=await response.json();const saved=await page.request.get('/api/materials/library/versions/'+version.id+'/image');expect(await saved.body()).toEqual(marked);
    await viewer.getByRole('button',{name:'放入输入框'}).click();await expect(viewer).toBeHidden();await expect(draft).toHaveValue('解释红线标出的部分');await expect(page.getByRole('button',{name:/^查看附件：单摆示意图（标注）/})).toBeVisible();
  }finally{provider.closeAllConnections();provider.close();}
});

test('tool settings select an actual image model, scope hosted image grants and enable a learning skill',async({page})=>{
  await page.setViewportSize({width:393,height:873});await authorize(page);
  const added=await page.request.post('/api/ai/providers',{data:{display_name:'画室',is_default:true,model:'text-a',model_ids:['text-a','picture-b'],base_url:'https://classroom.example.test/v1',api_protocol:'openai_responses',api_key:'fixture',enabled:true}});
  expect(added.ok()).toBeTruthy();const {provider}=await added.json(), first=provider.models.find((m:{model_id:string})=>m.model_id==='text-a'), second=provider.models.find((m:{model_id:string})=>m.model_id==='picture-b');
  await page.reload();await page.getByRole('button',{name:'打开设置',exact:true}).click();await page.getByRole('button',{name:/学习室工具/}).click();
  const panel=page.getByRole('region',{name:'学习室工具',exact:true});
  await panel.getByRole('combobox',{name:'图像模型',exact:true}).click();
  await page.getByRole('option',{name:/画室.*picture-b/}).click();
  await expect.poll(async()=>(await (await page.request.get('/api/ai/image-generation-model')).json()).provider_model_id).toBe(second.id);
  const hosted=panel.getByRole('switch',{name:'提供方内置生图'});await hosted.click();await expect(hosted).toBeChecked();
  const get=(id:string)=>page.request.get('/api/ai/hosted-tools',{params:{provider_profile_id:provider.id,provider_model_id:id}}).then(r=>r.json());
  await expect.poll(async()=>(await get(first.id)).image_generation).toBe(true);
  expect((await get(second.id)).image_generation).toBe(false);
  await panel.getByText('技能（Skill）',{exact:true}).click();await panel.getByLabel('技能名称').fill('复习步骤');await panel.getByLabel('技能说明').fill('先回忆原理，再做一道练习。');await panel.getByRole('button',{name:'添加并启用'}).click();
  await expect.poll(async()=>(await (await page.request.get('/api/study-tools')).json()).skills.some((s:{name:string;enabled:boolean})=>s.name==='复习步骤'&&!!s.enabled)).toBe(true);
});
