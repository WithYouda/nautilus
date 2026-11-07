// Independent N06 grader for a saved synthetic branch in the actual Android learning room.
// Run on the ADB-server host with a forwarded official app WebView and Playwright installed.
const assert = require('node:assert/strict');
const { chromium, expect } = require('../../../frontend/node_modules/@playwright/test');

const parent = '996624d649c25481debf2410f720619466c6dae45955e047fcdedf5779fbfa0e';
const [endpoint, conversation, candidate] = process.argv.slice(2);
if (!/^ws:\/\/127\.0\.0\.1:\d+\/devtools\/browser$/.test(endpoint ?? '') ||
    !/^[a-zA-Z0-9_-]{1,100}$/.test(conversation ?? '') || !/^[a-f0-9]{64}$/.test(candidate ?? ''))
  throw Error('Expected a loopback app WebView, synthetic branch ID and published SHA-256');

(async () => {
  const browser = await chromium.connectOverCDP(endpoint, { noDefaults: true, timeout: 8000 });
  const page = browser.contexts()[0].pages().find(p => /^http:\/\/127\.0\.0\.1:\d+\//.test(p.url()));
  assert.ok(page, 'No official local App page');
  const origin = new URL(page.url()).origin;
  const detail = await page.evaluate(async id => (await fetch('/api/ai/conversations/' + id)).json(), conversation);
  const works = detail.messages?.flatMap(m => m.interactive ?? []);
  assert.deepEqual(works?.map(item => item.digest), [parent, candidate], 'Require the intended synthetic branch');
  const sessionKey = 'nautilus.ai.learning-room';
  const previous = await page.evaluate(key => sessionStorage.getItem(key), sessionKey);
  const previousUrl = page.url();
  const steps = [];
  const source = page.locator('[data-interactive-digest="' + parent + '"]').frameLocator('iframe');
  const edited = page.locator('[data-interactive-digest="' + candidate + '"]').frameLocator('iframe');
  const client = await page.context().newCDPSession(page);
  async function tap(locator) {
    await locator.scrollIntoViewIfNeeded({ timeout: 6000 });
    const rect = await locator.boundingBox();
    assert.ok(rect?.width && rect.height, 'Missing touch target');
    const x = rect.x + rect.width/2, y = rect.y + rect.height/2;
    await client.send('Input.dispatchTouchEvent', {type:'touchStart', touchPoints:[{ x, y }]});
    await client.send('Input.dispatchTouchEvent', {type:'touchEnd', touchPoints:[]});
  }
  const pair = [9,28], third = 53;
  async function pieces(frame, moves) {
    const expected = Array(64).fill('');
    moves.forEach((index, turn) => { expected[index] = turn % 2 === 0 ? '●' : '○'; });
    await expect(frame.getByRole('gridcell')).toHaveText(expected, { timeout: 5500 });
  }
  try {
    await page.evaluate(({key, id}) => sessionStorage.setItem(key, JSON.stringify({open:true,
      contextScope:'independent',targetId:null,conversationId:id})), {key:sessionKey,id:conversation});
    await page.goto(origin + '/?view=room');
    await pieces(source, pair);
    await expect(source.getByRole('textbox',{name:'备注'})).toHaveValue('原版备注');
    steps.push('parent_state');
    await pieces(edited, pair);
    await expect(edited.getByRole('textbox',{name:'备注'})).toHaveCount(0);
    await expect(edited.getByText('备注',{exact:true})).toHaveCount(0);
    steps.push('remove_note_restore_parent_positions');
    const cells = edited.getByRole('gridcell');
    await tap(cells.nth(pair[0])); await tap(cells.nth(third));
    await pieces(edited, [...pair,third]); steps.push('alternate_turn_and_occupied_cell');
    await page.reload(); await pieces(edited, [...pair,third]); steps.push('reload_persisted_positions');
    await tap(edited.getByRole('button',{name:'撤销',exact:true})); await pieces(edited, pair);
    // Observe what the real discussion action would submit without adding a second paid model task.
    let submitted;
    const route = async intercepted => {
      const body = intercepted.request().postDataJSON();
      submitted = body.interactive_attempt?.state?.state?.moves;
      await intercepted.fulfill({status:409, contentType:'application/json', body:'{"detail":"Synthetic grading boundary"}'});
    };
    const messagesPath = '**/api/ai/conversations/' + conversation + '/messages';
    await page.route(messagesPath, route);
    try {
      await tap(edited.getByRole('button',{name:'讨论这次摆放',exact:true}));
      await expect.poll(()=>submitted,{ timeout:5000 }).toEqual([{cell:9,color:'black'},{cell:28,color:'white'}]);
    } finally { await page.unroute(messagesPath,route); }
    steps.push('undo_and_followup');
    await tap(edited.getByRole('button',{name:'重新开始',exact:true})); await pieces(edited, []);
    await tap(cells.nth(pair[0])); await pieces(edited,[pair[0]]); steps.push('restart_clears_and_black_moves_first');
    await pieces(source,pair); await expect(source.getByRole('textbox',{name:'备注'})).toHaveValue('原版备注');
    steps.push('original_history_and_draft');
    // Leave the synthetic published board at the original two-stone position.
    await tap(cells.nth(pair[1])); await pieces(edited,pair);
    console.log(JSON.stringify({passed:true,steps,discussion:'captured before model dispatch'}));
  } catch (error) {
    console.log(JSON.stringify({passed:false,steps,detail:String(error.message).slice(0,240)}));
    process.exitCode=1;
  } finally {
    await page.evaluate(({key,value}) => value == null ? sessionStorage.removeItem(key) : sessionStorage.setItem(key,value),
      {key:sessionKey,value:previous});
    await page.goto(previousUrl);
    await client.detach();
    await browser.close();
  }
})().catch(error=>{ console.error(error.message.slice(0,300)); process.exit(1); });
