// Standalone terminal grader. It is never exposed as an agent tool or bundled into Nautilus.
import { createRequire } from 'node:module';
import { digest, withBrowser } from '../../../frontend/scripts/artifact-check/browser.mjs';

const require = createRequire(new URL('../../../frontend/package.json', import.meta.url));
const { expect } = require('@playwright/test');

async function grade({ parent, candidate, published_initial }) {
  const result = {contract:'H01/cards-v1', parent_digest:digest(parent), candidate_digest:digest(candidate), steps:[]};
  const faces = ['cedar','雪松','reed','芦苇','maple','枫树'];
  let stage = 'browser';
  try {
    return await withBrowser(async (page, errors) => {
      const frame = page.frameLocator('#root iframe');
      async function mount() {
        await page.evaluate(input => window.mountArtifact(input), {
          answer:'review-cards', digest:result.candidate_digest, spec:JSON.parse(candidate), initial:published_initial});
        await expect(page.locator('#root iframe[data-executed=true]')).toHaveCount(1,{timeout:3500});
      }
      async function reload() { await page.reload(); await mount(); }
      async function tap(name) {
        await frame.getByRole('button',{name:new RegExp(name)}).first().click({timeout:1800});
        if (errors.length) throw Error(errors[0]);
      }
      async function face(expected) {
        await expect.poll(async () => {
          const text = (await frame.locator('body').innerText()).toLowerCase();
          return faces.filter(value => text.includes(value));
        },{timeout:1800,message:'可见卡面应为 '+expected}).toEqual([expected]);
      }
      async function empty() {
        await expect.poll(() => frame.locator('body').innerText(), {timeout:1800}).toContain('已复习完');
        const text = (await frame.locator('body').innerText()).toLowerCase();
        expect(faces.filter(v=>text.includes(v))).toEqual([]);
      }
      stage = 'empty_review';
      await mount(); await face('cedar'); await tap('复习待练'); await empty(); await tap('回到全部'); await face('cedar');
      result.steps.push(stage);
      stage = 'mark_in_reverse_order_and_restore_browse';
      await tap('下一张'); await face('reed'); await tap('下一张'); await face('maple');
      await tap('标为待练'); await tap('下一张'); await face('cedar'); await tap('标为待练');
      await tap('下一张'); await tap('翻面'); await face('芦苇'); await reload(); await face('芦苇');
      result.steps.push(stage);
      stage = 'review_order_and_flip';
      await tap('复习待练'); await face('cedar'); await tap('翻面'); await face('雪松');
      await tap('下一张'); await face('maple'); await tap('翻面'); await face('枫树');
      result.steps.push(stage);
      stage = 'restore_review_and_cycle';
      await reload(); await face('枫树'); await tap('下一张'); await face('cedar');
      result.steps.push(stage);
      stage = 'master_and_return_to_original_card';
      await tap('掌握这张'); await face('maple'); await tap('回到全部'); await face('reed');
      await tap('复习待练'); await face('maple'); await tap('下一张'); await face('maple');
      result.steps.push(stage);
      stage = 'finish_and_restore_empty_set';
      await tap('掌握这张'); await empty(); await reload(); await empty(); await tap('回到全部'); await face('reed');
      await tap('下一张'); await face('maple'); await tap('翻面'); await face('枫树');
      await tap('复习待练'); await empty();
      if (errors.length) throw Error(errors[0]);
      result.steps.push(stage);
      return {...result,passed:true};
    });
  } catch (error) {
    return {...result,passed:false,failed_step:stage,detail:String(error.message).replace(/\u001b\[[\d;]*m/g,'').slice(0,600)};
  }
}
let raw = '';
for await (const chunk of process.stdin) raw += chunk;
process.stdout.write(JSON.stringify(await grade(JSON.parse(raw))));
