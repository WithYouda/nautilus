import { expect, test } from '@playwright/test';
import { openProviderDirectory } from './provider-helpers';
import { authorize } from './fact-helpers';

test('provider directory, configuration, model selection and QR image round trip', async ({page})=>{
  await page.setViewportSize({width:390,height:844});
  await authorize(page);
  const panel=await openProviderDirectory(page);
  await expect(panel.getByRole('heading',{name:'模型提供方'})).toBeVisible();
  for(const name of ['OpenAI','Anthropic','Google','DeepSeek','通义千问','Kimi','智谱','豆包','MiniMax','xAI'])
    await expect(panel.locator('.provider-row-copy strong').getByText(name,{exact:true})).toHaveCount(1);
  await expect(panel.getByText('随想AI网关')).toHaveCount(0);
  await panel.getByRole('textbox',{name:'搜索提供方'}).fill('DeepSeek');
  await panel.locator('.provider-open').click();
  await expect(panel.getByLabel('API 地址')).toHaveValue('https://api.deepseek.com/v1');
  await panel.getByLabel('名称',{exact:true}).fill('测试连接');
  await panel.getByLabel('API 地址').fill(process.env.NAUTILUS_E2E_MOCK_PROVIDER_URL!);
  await panel.getByLabel('API 密钥',{exact:true}).fill('synthetic-ui-key');
  await panel.getByRole('tab',{name:'模型',exact:true}).click();
  const catalogButton=panel.getByRole('button',{name:'模型列表',exact:true});
  await expect(catalogButton.locator('small')).toHaveText(/^[1-9]\d*$/);
  let reloads=0;
  page.on('request',r=>{if(r.url().endsWith('/api/ai/provider/models'))reloads++});
  await catalogButton.click();
  const catalog=page.getByRole('dialog',{name:'可用模型',exact:true});
  const add=catalog.locator('.pm-card').first().getByRole('button').last();
  await add.click();await add.click();
  await expect(page.getByRole('dialog',{name:'删除模型确认'})).toHaveCount(0);
  await expect(catalog.getByRole('button',{name:/^(完成|保存)$/})).toHaveCount(0);
  await page.mouse.click(45,20);
  await expect(catalog).toHaveCount(0);
  await expect(panel.getByRole('tab',{name:'模型',exact:true})).toHaveAttribute('aria-selected','true');
  await catalogButton.click();
  await expect(catalog).toBeVisible();
  await page.keyboard.press('Escape');
  expect(reloads).toBe(0);
  await panel.getByRole('button',{name:'添加新模型'}).click();
  const manual=page.getByRole('dialog',{name:'添加模型'});
  await manual.getByRole('textbox',{name:'模型 ID'}).fill('mock-success');
  await manual.getByRole('button',{name:'200K',exact:true}).click();
  await manual.getByRole('button',{name:'视频',exact:true}).click();
  await manual.getByRole('button',{name:'添加',exact:true}).click();
  await panel.getByRole('tab',{name:'高级设置'}).click();
  await panel.getByRole('button',{name:'添加自定义请求头'}).click();
  await panel.getByLabel('请求头名称 1').fill('X-Test');
  await panel.getByLabel('请求头值 1').fill('synthetic-header');
  await panel.getByRole('button',{name:'添加模型地址覆盖'}).click();
  await panel.getByLabel('模型 ID 1').fill('mock-success');
  await panel.getByLabel('模型地址 1').fill(process.env.NAUTILUS_E2E_MOCK_PROVIDER_URL!);
  await panel.getByRole('button',{name:'保存配置'}).click();
  await expect(panel.getByText('保存成功',{exact:true})).toBeVisible();
  await expect(panel.getByRole('tab',{name:'高级设置'})).toHaveAttribute('aria-selected','true');
  const probeRequests:string[]=[];
  page.on('request',r=>{if(r.url().includes('/connection-probe/'))probeRequests.push(r.url())});
  await panel.getByRole('button',{name:'连接测试'}).click();
  const probe=page.getByRole('dialog',{name:'连接测试',exact:true});
  await probe.getByRole('combobox',{name:'测试模型'}).click();
  await page.getByRole('option',{name:'mock-success',exact:true}).click();
  expect(probeRequests).toHaveLength(0);
  await probe.getByRole('button',{name:'测试',exact:true}).click();
  await expect(probe.getByRole('button',{name:'测试',exact:true})).toBeEnabled();
  expect(probeRequests).toHaveLength(3);
  await probe.getByRole('button',{name:'关闭',exact:true}).click();
  await panel.getByRole('button',{name:'更多提供方操作'}).click();
  await page.getByRole('button',{name:'分享已保存配置'}).click();
  await page.getByRole('button',{name:'生成含密钥的分享码'}).click();
  const share=page.getByRole('dialog',{name:'分享提供方'});
  const png=await share.locator('svg[role="img"], svg:has(title)').first().screenshot();
  await share.getByRole('button',{name:'收起分享提供方'}).click();
  await panel.getByRole('button',{name:'返回提供方列表'}).click();
  await panel.getByRole('button',{name:'导入提供方'}).click();
  const imp=page.getByRole('dialog',{name:'导入提供方'});
  await imp.locator('input[type=file]').setInputFiles({name:'provider.png',mimeType:'image/png',buffer:png});
  await expect(panel.getByRole('textbox',{name:'名称',exact:true})).toHaveValue('测试连接');
  await expect(panel.getByLabel('API 密钥',{exact:true})).toHaveValue('synthetic-ui-key');
  await panel.getByRole('tab',{name:'高级设置'}).click();
  await expect(panel.getByLabel('请求头值 1')).toHaveValue('synthetic-header');
  await expect(panel.getByLabel('模型地址 1')).toHaveValue(process.env.NAUTILUS_E2E_MOCK_PROVIDER_URL!);
  await panel.getByRole('button',{name:'返回提供方列表'}).click();
  await page.getByRole('button',{name:'放弃修改',exact:true}).click();
  await panel.getByRole('button',{name:'导入提供方'}).click();
  await page.evaluate(async url=>{
    const img=new Image();img.src=url;await img.decode();
    Object.defineProperty(navigator.mediaDevices,'getUserMedia',{configurable:true,value:async()=>{
      const canvas=document.createElement('canvas');canvas.width=img.width;canvas.height=img.height;
      const context=canvas.getContext('2d')!;const stream=canvas.captureStream(10);
      context.drawImage(img,0,0);return stream;
    }});
  },'data:image/png;base64,'+png.toString('base64'));
  await imp.getByRole('button',{name:'扫码',exact:true}).click();
  await expect(panel.getByRole('textbox',{name:'名称',exact:true})).toHaveValue('测试连接');
  expect(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth+1)).toBeTruthy();
});

test('model abilities use catalog facts and exact IDs, and retain individual manual choices', async ({page})=>{
  await authorize(page);
  const model='gpt-6-astra';
  const created=await page.request.post('/api/ai/providers',{data:{
    display_name:'能力检查',model,model_ids:[model,'old-alias'],api_key:'synthetic-key',
    api_protocol:'openai_responses',base_url:process.env.NAUTILUS_E2E_MOCK_PROVIDER_URL,
    connection_settings:{model_options:{'old-alias':{name:'旧配置',type:'chat',inputs:['text'],outputs:['text'],abilities:[]}}}
  }});
  expect(created.ok()).toBeTruthy();
  const profile=(await created.json()).provider;
  let metadata:Record<string,Record<string,boolean>>={};
  await page.route('**/api/ai/provider/models',r=>r.fulfill({json:{models:[model,'old-alias'],reasoning_metadata:metadata,cached:true,ttl_seconds:600}}));
  const directory=await openProviderDirectory(page);
  const enter=async()=>{
    await directory.getByRole('button',{name:'能力检查',exact:true}).click();
    await directory.getByRole('tab',{name:'模型',exact:true}).click();
    await expect(directory.locator('.catalog-count')).toHaveText('2');
  };
  await enter();
  const form=page.getByRole('dialog',{name:'编辑模型',exact:true});
  const flag=(name:string)=>form.getByRole('button',{name,exact:true});
  await directory.getByRole('button',{name:'编辑 '+model,exact:true}).click();
  await expect(flag('工具调用')).toHaveAttribute('aria-pressed','true');
  await expect(flag('推理')).toHaveAttribute('aria-pressed','true');
  await flag('工具调用').click();
  await flag('保存').click();
  await directory.getByRole('button',{name:'保存配置'}).click();
  await expect(directory.getByText('保存成功',{exact:true})).toBeVisible();
  const saved=(await (await page.request.get('/api/ai/providers/'+profile.id+'/connection')).json()).model_options;
  expect(saved[model].ability_overrides).toEqual({tools:false});
  metadata={[model]:{tools_supported:true,thinking_supported:false},'old-alias':{tools_supported:true,thinking_supported:true}};
  await directory.getByRole('button',{name:'返回提供方列表'}).click();
  await enter();
  for(const id of [model,'old-alias']){
    await directory.getByRole('button',{name:'编辑 '+id,exact:true}).click();
    await expect(flag('工具调用')).toHaveAttribute('aria-pressed','false');
    await expect(flag('推理')).toHaveAttribute('aria-pressed','false');
    await flag('取消').click();
  }
  await directory.getByRole('button',{name:'添加新模型'}).click();
  const manual=page.getByRole('dialog',{name:'添加模型',exact:true});
  await manual.getByLabel('模型 ID',{exact:true}).fill('gpt-6-astra-private-alias');
  await expect(manual.getByRole('button',{name:'工具调用'})).toHaveAttribute('data-unknown','true');
  await manual.getByLabel('模型 ID',{exact:true}).fill('gpt-6.1-sol');
  await expect(manual.getByRole('button',{name:'工具调用'})).toHaveAttribute('aria-pressed','true');
});
