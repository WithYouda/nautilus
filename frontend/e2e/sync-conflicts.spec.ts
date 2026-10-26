import { expect, test } from '@playwright/test';
import { authorize } from './fact-helpers';

test('explicit conflict choice refreshes stale heads and preserves the displayed selection contract', async ({ page }) => {
  await authorize(page);
  let revision = 0, resolved = false;
  const submitted: { expected_heads: string[]; selected_head: string }[] = [];
  const a = 'a'.repeat(64), b = 'b'.repeat(64), c = 'c'.repeat(64);
  await page.route('**/api/sync/conflicts', route => route.fulfill({ json: { enabled: true, items: resolved ? [] : [{ kind: 'business_setting', object_id: 'learning-preferences:owner', versions: revision ? 3 : 2, resolvable: true }] } }));
  await page.route('**/api/sync/conflicts/preview?*', route => route.fulfill({ json: {
    kind: 'business_setting', object_id: 'learning-preferences:owner', heads: revision ? [a,b,c] : [a,b], selected: a,
    versions: (revision ? [a,b,c] : [a,b]).map((id, index) => ({ revision_id: id, revision: { origin_device_id: `device${index}`, created_at: '2026-10-26T12:00:00Z' }, body: { id:'learning-preferences:owner', owner_id:'owner', family:'learning-preferences', value: { teacher_display_name: ['老师','林老师','陈老师'][index], teaching_mode: index ? 'socratic' : 'stepwise', conflict_policy:'ask', search:{mode:'off'} } } })),
  } }));
  await page.route('**/api/sync/conflicts/resolve', route => {
    submitted.push(route.request().postDataJSON());
    if (!revision) { revision = 1; return route.fulfill({ status:409, json:{ detail:'sync_conflicts_heads_changed' } }); }
    resolved = true; return route.fulfill({ json: { preview:{} } });
  });
  await page.getByRole('button', { name:'我的', exact:true }).click();
  await page.getByRole('button', { name:/设备同步/ }).click();
  const dialog = page.getByRole('dialog', { name:'设备同步', exact:true });
  await dialog.getByRole('button', { name:/学习设置/ }).click();
  const choice = page.getByRole('dialog', { name:'学习设置', exact:true });
  const confirm = choice.getByRole('button', { name:'使用所选版本', exact:true });
  await expect(confirm).toBeDisabled();
  await expect(choice).toContainText('林老师');
  await expect(choice).toContainText('启发式提问');
  await expect(choice).not.toContainText('teacher_display_name');
  await choice.getByRole('radio').nth(1).check();
  await confirm.click();
  await expect(choice).toContainText('已有新的版本');
  await expect(confirm).toBeDisabled();
  expect(submitted[0]).toMatchObject({ expected_heads:[a,b], selected_head:b });
  await choice.getByRole('button', { name:'重新读取', exact:true }).click();
  await expect(choice.getByRole('radio')).toHaveCount(3);
  await expect(confirm).toBeDisabled();
  await page.setViewportSize({ width:390, height:844 });
  await choice.getByRole('radio').nth(2).check();
  await expect(confirm).toBeInViewport();
  expect(await choice.evaluate(element => element.scrollWidth <= element.clientWidth)).toBeTruthy();
  await page.screenshot({ path:'/tmp/nautilus-s4-conflicts-mobile.png' });
  await confirm.click();
  await expect(dialog).toContainText('已使用所选版本');
  await expect(dialog).toContainText('没有待选择的版本');
  expect(submitted[1]).toMatchObject({ expected_heads:[a,b,c], selected_head:c });
  await dialog.getByRole('button', { name:'完成', exact:true }).click();
  await expect(dialog).not.toBeVisible();
});

test('Core versions show divergent originals and fold shared history on mobile', async ({ page }) => {
  await page.setViewportSize({ width:390, height:844 });
  await authorize(page);
  const heads = ['a'.repeat(64), 'b'.repeat(64)];
  const base = { event:{ event_id:'shared', event_type:'artifact.created', occurred_at:'2026-10-26T10:00:00Z', payload_json:'{}' }, source_device_id:'A', private_content:[{ source_table:'learning_raw_artifact', row:{content:'共同原文'} }], content_cleared:false };
  await page.route('**/api/sync/conflicts', route => route.fulfill({ json:{ enabled:true, items:[{kind:'learning_stream',object_id:'action:sample',versions:2,resolvable:true}] } }));
  await page.route('**/api/sync/conflicts/preview?*', route => route.fulfill({ json:{
    kind:'learning_stream', object_id:'action:sample', heads, selected:heads[0],
    versions:heads.map((id,index) => ({ revision_id:id, revision:{origin_device_id:index ? 'B' : 'A',created_at:'2026-10-26T11:00:00Z'}, body:{history_schema:2,through_version:5}, history:[base,
      { event:{event_id:id,event_type:'artifact.corrected',occurred_at:'2026-10-26T11:00:00Z',payload_json:'{}'},source_device_id:index ? 'B' : 'A',private_content:[{source_table:'learning_raw_artifact',row:{content:index ? '先列出已知条件，再逐步推导结论。' : '从具体例子出发，解释为什么这样计算。'}}],content_cleared:false },
    ] })),
  } }));
  await page.getByRole('button',{name:'我的',exact:true}).click();
  await page.getByRole('button',{name:/设备同步/}).click();
  await page.getByRole('button',{name:/学习记录 1/}).click();
  const dialog=page.getByRole('dialog',{name:'学习记录',exact:true});
  await expect(dialog).toContainText('从具体例子出发');
  await expect(dialog).toContainText('先列出已知条件');
  await expect(dialog.getByText('共同原文').first()).not.toBeVisible();
  await expect(dialog).not.toContainText('through_version');
  await expect(dialog).not.toContainText('artifact.corrected');
  await expect(dialog.getByRole('button',{name:'使用所选版本'})).toBeDisabled();
  expect(await dialog.evaluate(element => element.scrollWidth <= element.clientWidth)).toBeTruthy();
  await page.screenshot({path:'/tmp/nautilus-s4-core-history-mobile.png'});
  await dialog.locator('summary').first().click();
  await expect(dialog.getByText('共同原文').first()).toBeVisible();
});

test('retained conversation versions show titles without archive metadata', async ({ page }) => {
  await page.setViewportSize({width:390,height:844});
  await authorize(page);
  const heads=['a'.repeat(64),'b'.repeat(64)];
  await page.route('**/api/sync/conflicts',route=>route.fulfill({json:{enabled:true,items:[{kind:'conversation',object_id:'chat',versions:2,resolvable:true}]}}));
  await page.route('**/api/sync/conflicts/preview?*',route=>route.fulfill({json:{kind:'conversation',object_id:'chat',heads,selected:heads[0],versions:heads.map((revision_id,index)=>({revision_id,revision:{origin_device_id:String(index),created_at:'2026-10-27T01:00:00Z'},body:{id:'chat',owner_id:'owner',conversation_schema:5,source_kind:'conversation',baseline_fences:['private-fence'],private_dispositions:[{source_table:'conversation',unavailable_fields:['title']}],source_body:{id:'chat',owner_id:'owner',title:index?'正则表达式练习':'正则表达式笔记',title_source:'manual',context_scope:'independent',erased_runs:[{id:'internal-run',snapshot:{source_scope:{purged:true}}}]}}}))}}));
  await page.getByRole('button',{name:'我的',exact:true}).click();
  await page.getByRole('button',{name:/设备同步/}).click();
  await page.getByRole('button',{name:/对话 1/}).click();
  const dialog=page.getByRole('dialog',{name:'对话',exact:true});
  await expect(dialog).toContainText('正则表达式笔记');
  await expect(dialog).toContainText('正则表达式练习');
  await expect(dialog).not.toContainText('source_body');
  await expect(dialog).not.toContainText('private-fence');
  await expect(dialog).not.toContainText('conversation_schema');
  await dialog.getByRole('radio').nth(1).check();
  await expect(dialog.getByRole('button',{name:'使用所选版本'})).toBeEnabled();
  expect(await dialog.evaluate(element=>element.scrollWidth<=element.clientWidth)).toBeTruthy();
  await page.screenshot({path:'/tmp/nautilus-s4-native-title-mobile.png'});
});
