// Grade an existing, freshly generated synthetic N05 answer in the actual learning room.
// The device needs an authorized WebView forward for this external test, not for product use.
const assert = require('node:assert/strict');
const { chromium, expect } = require('../../../frontend/node_modules/@playwright/test');
const suite = require('../evaluation/n05-suite.json');

const [endpoint, id, candidate] = process.argv.slice(2);
if (!/^ws:\/\/127\.0\.0\.1:\d+\/devtools\/browser$/.test(endpoint ?? '') ||
    !/^[a-zA-Z0-9_-]{1,100}$/.test(id ?? '') || !/^[0-9a-f]{64}$/.test(candidate ?? ''))
  throw Error('Expected a loopback App WebView, synthetic conversation and published digest');

(async () => {
  const browser = await chromium.connectOverCDP(endpoint, {noDefaults:true});
  const page = browser.contexts()[0].pages().find(p => /^http:\/\/127\.0\.0\.1:\d+\//.test(p.url()));
  const prior = page.url(), key = 'nautilus.ai.learning-room';
  const saved = await page.evaluate(k => sessionStorage.getItem(k), key);
  try {
    const detail = await page.evaluate(async cid => (await fetch('/api/ai/conversations/' + cid)).json(), id);
    assert.equal(detail.messages.length, 2);
    assert.equal(detail.messages[0].content, suite.task);
    assert.equal(detail.messages[1].interactive[0].digest, candidate);
    await page.evaluate(({key,id}) => sessionStorage.setItem(key, JSON.stringify({
      open:true,contextScope:'independent',targetId:null,conversationId:id})), {key,id});
    await page.goto(new URL(prior).origin + '/?view=room');
    const widget = page.locator('[data-interactive-digest="' + candidate + '"]');
    const iframe = widget.locator('iframe');
    const { exerciseNewBoard } = await import('../../../frontend/scripts/artifact-check/new-board-actions.mjs');
    const client = await page.context().newCDPSession(page);
    const result = await exerciseNewBoard({page,iframe,frame:widget.frameLocator('iframe'),
      mount:()=>expect(iframe).toHaveAttribute('data-executed','true'),reload:()=>page.reload(),
      healthy:()=>expect(widget.getByRole('alert')).toHaveCount(0),
      touch:async(x,y)=>{
        await client.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[{x,y}]});
        await client.send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
      }});
    console.log(JSON.stringify(result));
    if (!result.passed) process.exitCode = 1;
    await client.detach();
  } finally {
    await page.evaluate(({key,saved}) => saved == null ? sessionStorage.removeItem(key) : sessionStorage.setItem(key,saved), {key,saved});
    await page.goto(prior);
    await browser.close();
  }
})().catch(error=>{console.error(error.message.slice(0,300));process.exit(1);});
