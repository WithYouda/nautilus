// Create a synthetic branch from the public N06 board. This makes one real model task
// using the selected App's existing provider. Run on the host that owns the ADB forward.
const assert = require('node:assert/strict');
const { randomUUID } = require('node:crypto');
const { chromium, expect } = require('../../../frontend/node_modules/@playwright/test');

const [endpoint, sourceConversation, answerId] = process.argv.slice(2);
const parent = '996624d649c25481debf2410f720619466c6dae45955e047fcdedf5779fbfa0e';
const task = '只移除这份棋盘的备注。保留已有棋子、黑白轮次、撤销、重开、刷新和讨论操作。';
if (!/^ws:\/\/127\.0\.0\.1:\d+\/devtools\/browser$/.test(endpoint ?? '') ||
    ![sourceConversation, answerId].every(id => /^[a-zA-Z0-9_-]{1,100}$/.test(id ?? '')))
  throw Error('Expected loopback App WebView, synthetic conversation and source answer IDs');

(async () => {
  const browser = await chromium.connectOverCDP(endpoint, { noDefaults: true });
  const page = browser.contexts()[0].pages().find(p => /^http:\/\/127\.0\.0\.1:\d+\//.test(p.url()));
  const prior = page.url(), sessionKey = 'nautilus.ai.learning-room';
  const saved = await page.evaluate(key => sessionStorage.getItem(key), sessionKey);
  const report = { steps: [] };
  try {
    const branch = await page.evaluate(async ({ conversation, answer, parent, key }) => {
      const path = '/api/ai/conversations/' + conversation;
      const original = await (await fetch(path)).json();
      if (original.messages.find(m => m.id === answer)?.interactive?.[0]?.digest !== parent)
        throw Error('Unexpected source. Select the public N06 board.');
      const res = await fetch(path + '/branches', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message_id: answer, request_key: key }) });
      if (!res.ok) throw Error('Cannot create synthetic branch');
      return res.json();
    }, {conversation: sourceConversation, answer: answerId, parent, key: randomUUID()});
    const id = branch.conversation.id;
    await page.evaluate(({key,id}) => sessionStorage.setItem(key, JSON.stringify({
      open: true, contextScope: 'independent', targetId: null, conversationId: id })), {key: sessionKey, id});
    await page.goto(new URL(prior).origin + '/?view=room');
    const frame = hash => page.locator('[data-interactive-digest="' + hash + '"]').frameLocator('iframe');
    const old = frame(parent), cell = (view, i) => view.getByRole('gridcell').nth(i);
    const touch = await page.context().newCDPSession(page);
    async function tap(node) {
      let rect;
      for (let i=0; i<4 && !rect?.width; i++) {
        try { await node.scrollIntoViewIfNeeded(); rect = await node.boundingBox(); }
        catch (error) { if (!String(error).includes('attached')) throw error; }
      }
      assert.ok(rect?.width && rect.height);
      await touch.send('Input.dispatchTouchEvent', {type:'touchStart',touchPoints:[{
        x:rect.x+rect.width/2, y:rect.y+rect.height/2 }]});
      await touch.send('Input.dispatchTouchEvent', {type:'touchEnd',touchPoints:[]});
    }
    await expect(old.getByRole('gridcell')).toHaveCount(64);
    for (const [i,glyph] of [[11,'●'],[37,'○']]) {
      await expect(cell(old,i)).toHaveText('');
      await tap(cell(old,i)); await expect(cell(old,i)).toHaveText(glyph);
    }
    const marker = '未提交的合成备注-' + randomUUID();
    await old.getByRole('textbox',{name:'备注'}).fill(marker);
    // The learning room intentionally hides its composer while an embedded input has focus.
    await tap(old.getByRole('heading'));
    await expect(page.locator('.embedded-composer-slot').last()).not.toHaveClass(/is-hidden/);
    report.steps.push('native_source_edited_without_discussion');

    const route = '/api/ai/conversations/' + id + '/messages';
    const input = page.locator('#ai-learning-question');
    await tap(input); await touch.send('Input.insertText',{text:task}); await expect(input).toHaveValue(task);
    const received = page.waitForResponse(r => r.request().method() === 'POST' && new URL(r.url()).pathname === route);
    const start = Date.now();
    await input.press('Enter');
    const response = await received;
    const payload = response.request().postDataJSON();
    assert.ok(!payload.interactive_attempt && !JSON.stringify(payload).includes(marker));
    report.steps.push('ordinary_request_sent_without_device_state');
    const {run} = await response.json();
    const detail = await page.evaluate(async ({id,run}) => {
      const timer = setTimeout(() => fetch('/api/ai/runs/'+run+'/cancel', {method:'POST'}), 240000);
      try {
        await (await fetch('/api/ai/runs/'+run+'/stream')).text();
        return await (await fetch('/api/ai/conversations/'+id)).json();
      } finally { clearTimeout(timer); }
    }, {id, run:run.id});
    const answer = detail.messages.find(m => m.id === run.response_message_id), child = answer.interactive?.[0];
    Object.assign(report, {wall_seconds:(Date.now()-start)/1000,status:answer.status,model:run.model,
      usage:answer.generation_trace?.usage,candidate_digest:child?.digest,compatibility:!!child?.local_state_parent});
    assert.ok(!JSON.stringify(detail).includes(marker));
    assert.ok(child?.local_state_parent && !child.initial_state, 'No locally compatible published child');
    const updated = frame(child.digest);
    await expect(updated.getByRole('textbox',{name:'备注'})).toHaveCount(0);
    await expect(cell(updated,11)).toHaveText('●'); await expect(cell(updated,37)).toHaveText('○');
    report.steps.push('compatible_child_inherits_both_local_stones');
    await tap(cell(updated,42)); await expect(cell(updated,42)).toHaveText('●');
    await page.reload(); await expect(cell(updated,42)).toHaveText('●');
    await expect(cell(old,42)).toHaveText('');
    await expect(old.getByRole('textbox',{name:'备注'})).toHaveValue(marker);
    report.steps.push('child_edit_survives_reload_original_draft_retained');
    report.passed = true;
  } catch (error) {
    report.passed = false;
    report.detail = String(error.message).split('\n')[0].slice(0,230);
    process.exitCode = 1;
  } finally {
    console.log(JSON.stringify(report));
    await page.evaluate(({key,value}) => value == null ? sessionStorage.removeItem(key) : sessionStorage.setItem(key,value),
      {key:sessionKey,value:saved});
    await page.goto(prior); await browser.close();
  }
})().catch(error => { console.error(error.message.slice(0,230)); process.exit(1); });
