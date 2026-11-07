// Complete the remaining N07 touch checks on an already-published synthetic
// board. Run after the new board's two-hand/one-hand undo checks, without a model.
const assert = require('node:assert/strict');
const {chromium, expect} = require('../../../frontend/node_modules/@playwright/test');
const [endpoint,conversation,version] = process.argv.slice(2);
if (!/^ws:\/\/127\.0\.0\.1:\d+\/devtools\/browser$/.test(endpoint ?? '') ||
    !/^[a-zA-Z0-9_-]{1,100}$/.test(conversation ?? '') || !/^[0-9a-f]{64}$/.test(version ?? ''))
  throw Error('Expected a loopback WebView, synthetic conversation and published digest');
const source = '996624d649c25481debf2410f720619466c6dae45955e047fcdedf5779fbfa0e';
(async () => {
  const browser=await chromium.connectOverCDP(endpoint,{noDefaults:true});
  const page=browser.contexts()[0].pages().find(p=>/^http:\/\/127\.0\.0\.1:\d+\//.test(p.url()));
  const prior=page.url(), key='nautilus.ai.learning-room';
  const previous=await page.evaluate(k=>sessionStorage.getItem(k),key);
  const report={steps:[]};
  try {
    const messages=await page.evaluate(async id=>(await (await fetch('/api/ai/conversations/'+id)).json()).messages,conversation);
    assert.deepEqual(messages.filter(m=>m.role==='assistant').map(m=>m.interactive?.[0]?.digest),[source,version]);
    await page.evaluate(({key,conversation})=>sessionStorage.setItem(key,JSON.stringify({
      open:true,contextScope:'independent',targetId:null,conversationId:conversation})),{key,conversation});
    await page.goto(new URL(prior).origin+'/?view=room');
    const client=await page.context().newCDPSession(page);
    async function show(digest) {
      const widget=page.locator('[data-interactive-digest="'+digest+'"]');
      await expect(widget.locator('iframe')).toHaveAttribute('data-executed','true');
      await widget.evaluate(el=>el.scrollIntoView({block:'center',behavior:'instant'}));
      return widget.frameLocator('iframe');
    }
    async function touch(target) {
      await target.evaluate(el=>el.scrollIntoView({block:'center',behavior:'instant'}));
      const r=await target.boundingBox(); assert.ok(r?.width);
      const x=r.x+r.width/2, y=r.y+r.height/2;
      const size=await page.evaluate(()=>[innerWidth,innerHeight]);
      assert.ok(x>0 && x<size[0] && y>0 && y<size[1], '触摸目标超出了屏幕');
      await client.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[{x,y}]});
      await client.send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
    }
    const child=await show(version), childCells=child.getByRole('gridcell');
    await expect(childCells).toHaveText(Array(64).fill(''));
    await touch(childCells.nth(22)); await expect(childCells.nth(22)).toHaveText('●');
    await touch(child.getByRole('button',{name:'重新开始',exact:true}));
    await expect(childCells).toHaveText(Array(64).fill(''));
    await expect(child.getByRole('textbox',{name:'备注'})).toHaveValue('新版手记');
    report.steps.push('child_reset_preserves_new_note_and_black_first');
    const old=await show(source), cells=old.getByRole('gridcell');
    const oldNote=old.getByRole('textbox',{name:'备注'});
    await expect(oldNote).toHaveValue(/^未提交的合成备注-/);
    await expect(cells.nth(11)).toHaveText('●'); await expect(cells.nth(37)).toHaveText('○');
    await touch(old.getByRole('button',{name:'撤销',exact:true}));
    await expect(cells.nth(11)).toHaveText('●'); await expect(cells.nth(37)).toHaveText('');
    const reopened=await show(version);
    await expect(reopened.getByRole('gridcell')).toHaveText(Array(64).fill(''));
    await expect(reopened.getByRole('textbox',{name:'备注'})).toHaveValue('新版手记');
    report.steps.push('original_undo_one_and_private_drafts_independent');
    await client.detach(); report.passed=true;
  } catch(error) {
    report.passed=false; report.error=String(error.message).slice(0,350); process.exitCode=1;
  } finally {
    console.log(JSON.stringify(report));
    await page.evaluate(({key,previous})=>previous==null?sessionStorage.removeItem(key):sessionStorage.setItem(key,previous),{key,previous});
    await page.goto(prior);await browser.close();
  }
})().catch(error=>{console.error(error.message.slice(0,300));process.exit(1);});
