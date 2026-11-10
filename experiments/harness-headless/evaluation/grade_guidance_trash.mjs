// Independent terminal grading; never supplied to the model or its tools.
import { createRequire } from 'node:module';
import { digest, withBrowser } from '../../../frontend/scripts/artifact-check/browser.mjs';

const require = createRequire(new URL('../../../frontend/package.json', import.meta.url));
const { expect } = require('@playwright/test');
const titles = ['阅读第2章', '复习分数', '整理笔记'];

async function grade({ parent, candidate, published_initial }) {
  const result = {contract:'G01/trash-v1', parent_digest:digest(parent), candidate_digest:digest(candidate), steps:[]};
  let stage = 'browser';
  try {
    return await withBrowser(async (page, errors) => {
      const frame = page.frameLocator('#root iframe');
      async function mount() {
        await page.evaluate(input => window.mountArtifact(input), {
          answer:'trash-list', digest:result.candidate_digest, spec:JSON.parse(candidate), initial:published_initial});
        await expect(page.locator('#root iframe[data-executed=true]')).toHaveCount(1,{timeout:3500});
      }
      async function reload() { await page.reload(); await mount(); }
      const actionName = name => new RegExp('^[\\s←→↩↪]*'+name+'[\\s←→↩↪]*$');
      const row = title => frame.getByRole('listitem').filter({hasText:title});
      async function tap(name, title) {
        await (title ? row(title) : frame).getByRole('button',{name:actionName(name)}).click();
        if (errors.length) throw Error(errors[0]);
      }
      async function visibleItems(expected) {
        await expect.poll(async () => {
          const rows = await frame.getByRole('listitem').allInnerTexts();
          return rows.flatMap(text => titles.filter(title => text.includes(title)));
        }).toEqual(expected);
        // A hidden duplicate list must not be rendered as another visible page.
        await expect.poll(async () => {
          const text = await frame.locator('body').innerText();
          return titles.filter(title => text.includes(title));
        }).toEqual(titles.filter(title => expected.includes(title)));
      }
      async function empty(view) {
        await visibleItems([]);
        await expect(frame.getByText(view+'为空',{exact:true})).toBeVisible();
      }
      async function done(title, value) {
        await expect(row(title).getByRole('checkbox')).toBeChecked({checked:value});
      }
      stage='original_and_empty_trash';
      await mount(); await visibleItems(titles);
      await done(titles[0],false); await done(titles[1],true); await done(titles[2],false);
      await tap('回收站'); await empty('回收站'); await reload(); await empty('回收站');
      await tap('清单'); await visibleItems(titles); result.steps.push(stage);

      stage='remove_and_preserve_list';
      await row(titles[0]).getByRole('checkbox').check();
      await tap('删除',titles[2]); await tap('删除',titles[0]);
      await visibleItems([titles[1]]); await reload(); await visibleItems([titles[1]]);
      await done(titles[1],true); result.steps.push(stage);

      stage='trash_order_and_reload';
      await tap('回收站'); await visibleItems([titles[0],titles[2]]);
      await reload(); await visibleItems([titles[0],titles[2]]); result.steps.push(stage);

      stage='restore_position_and_completion';
      await tap('恢复',titles[0]); await visibleItems([titles[2]]);
      await tap('清单'); await visibleItems([titles[0],titles[1]]);
      await done(titles[0],true); await done(titles[1],true);
      await reload(); await visibleItems([titles[0],titles[1]]); await done(titles[0],true);
      result.steps.push(stage);

      stage='clear_only_trash';
      await tap('回收站'); await tap('清空回收站'); await empty('回收站');
      await reload(); await empty('回收站'); await tap('清单');
      await visibleItems([titles[0],titles[1]]); await done(titles[0],true); await done(titles[1],true);
      result.steps.push(stage);

      stage='empty_list_and_restore_in_original_order';
      await tap('删除',titles[0]); await tap('删除',titles[1]); await empty('清单');
      await reload(); await empty('清单'); await tap('回收站'); await visibleItems([titles[0],titles[1]]);
      await tap('恢复',titles[1]); await tap('恢复',titles[0]); await empty('回收站');
      await tap('清单'); await visibleItems([titles[0],titles[1]]);
      await done(titles[0],true); await done(titles[1],true);
      if (errors.length) throw Error(errors[0]);
      result.steps.push(stage);
      return {...result,passed:true};
    });
  } catch (error) {
    return {...result,passed:false,failed_step:stage,detail:String(error.message).replace(/\u001b\[[\d;]*m/g,'').slice(0,600)};
  }
}
let raw='';
for await (const chunk of process.stdin) raw+=chunk;
process.stdout.write(JSON.stringify(await grade(JSON.parse(raw))));
