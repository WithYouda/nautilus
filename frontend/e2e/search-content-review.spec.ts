import { expect, test } from '@playwright/test';
import { authorize } from './fact-helpers';

test('an inherited external service searches directly and can be switched off in the composer', async ({ page }) => {
  test.setTimeout(90000);
  const errors: string[]=[]; page.on('pageerror', e=>errors.push(e.message));
  const mock=process.env.NAUTILUS_E2E_MOCK_PROVIDER_URL!;
  const origin=mock.replace(/\/v1$/,'');
  await authorize(page);
  expect((await page.request.post(origin+'/__mock__/reset')).ok()).toBeTruthy();
  expect((await page.request.put('/api/ai/provider',{data:{display_name:'外发核对验证',base_url:mock,model:'mock-search-tools',api_key:'synthetic-review-key',enabled:true,request_timeout_seconds:15}})).ok()).toBeTruthy();
  const settings=await (await page.request.get('/api/search/settings')).json();
  expect((await page.request.put('/api/search/settings',{data:{revision:settings.revision,
    services:[{id:'review-search',kind:'searxng',name:'合成搜索服务',options:{url:origin,engines:'',language:''},secret_updates:{}}],
    selected_service_id:'review-search',result_size:5,timeout_seconds:15,max_requests:2}})).ok()).toBeTruthy();
  const prefs = await (await page.request.get('/api/preferences')).json();
  expect((await page.request.put('/api/preferences',{data:{...prefs,search:{mode:'external',service_id:'review-search'}}})).ok()).toBeTruthy();
  const { conversation } = await (await page.request.post('/api/ai/conversations',{data:{context_scope:'independent',title:'继承联网方式'}})).json();
  await page.reload();
  await page.getByRole('navigation',{name:'主导航'}).getByRole('button',{name:'学习室',exact:true}).click();
  await page.locator('.hub-list button').filter({hasText:conversation.title}).first().click();
  const stopSearch = page.getByRole('button',{name:'关闭外部搜索',exact:true});
  await expect(stopSearch).toBeEnabled();
  await page.getByLabel('输入学习问题',{exact:true}).fill('请检索合成测试资料');
  await page.getByRole('button',{name:'发送问题',exact:true}).click();
  await expect.poll(async()=>((await (await page.request.get(origin+'/__mock__/stats')).json()).requests['outbound-search']??0)).toBe(1);
  await expect(stopSearch).toBeEnabled({timeout:20000});
  await expect(page.locator('.outbound-approval')).toHaveCount(0);
  await stopSearch.click();
  await expect(stopSearch).toHaveCount(0);
  expect((await (await page.request.get('/api/conversation-state/conversation/'+conversation.id)).json()).search_override.mode).toBe('off');
  expect(errors).toEqual([]);
});
