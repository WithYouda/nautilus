// Only the public board's undo changes. Its original visible glyphs, layout and
// controls are part of the case. Private draft inheritance is a separate App check.
import assert from 'node:assert/strict';
import { expect } from '@playwright/test';
import { digest, withBrowser } from './browser.mjs';

export async function gradePairUndo(request) {
  const result = { contract: request.contract, parent_digest: digest(request.parent),
    candidate_digest: digest(request.candidate), steps: [] };
  let stage = 'browser';
  try {
    return await withBrowser(async (page, errors) => {
      const frame = page.frameLocator('iframe');
      const grid = frame.getByRole('grid');
      const cells = grid.locator('button,[role=gridcell]');
      const undo = request.contract === 'N11/recovered-undo-v1'
        ? frame.getByRole('button', {name:/^撤销/})
        : request.contract === 'N07/undo-behavior-v2'
        ? frame.getByRole('button', {name:/^撤销(?:$|[\s（(])/})
        : frame.getByRole('button', {name:'撤销',exact:true});
      const note = frame.getByRole('textbox', { name: '备注', exact: true });
      const parentId = request.parent_answer_id ?? 'source';
      const hostAlert = page.locator('.generative-widget [role=alert]');
      async function mount(answer, source, version, localParent) {
        await page.evaluate(payload => window.mountArtifact(payload), {
          answer, spec: JSON.parse(source), digest: version, localParent });
        await expect(page.locator('[data-check-answer="' + answer + '"] iframe')).toHaveAttribute('data-executed', 'true');
        await expect(cells).toHaveCount(64);
      }
      async function pieces(indices) {
        const glyphs = Array(64).fill('');
        indices.forEach((index, turn) => { glyphs[index] = turn % 2 ? '○' : '●'; });
        await expect(cells).toHaveText(glyphs);
      }
      async function step(name, action) {
        stage = name;
        await action();
        assert.equal(errors.length, 0, errors[0]); await expect(hostAlert).toHaveCount(0);
        result.steps.push(name);
      }
      const play = async (...indices) => { for (const i of indices) await cells.nth(i).click(); };
      const mountCandidate = () => mount('candidate', request.candidate, result.candidate_digest);
      const mountParent = () => mount(parentId, request.parent, result.parent_digest);
      const readDraft = answer => page.evaluate(id => window.readDraft(id), answer);
      await step('layout_and_empty_undo', async () => {
        await mountCandidate(); await pieces([]); await expect(undo).toBeDisabled();
        const geometry = await cells.evaluateAll(items => items.map(el => {
          const {x,y,width,height} = el.getBoundingClientRect(); return {x,y,width,height};
        }));
        for (let i=0; i<64; i++) {
          const r=geometry[i];
          assert.ok(r.width>0 && r.height>0 && Math.abs(r.x-geometry[i%8].x)<2 &&
            Math.abs(r.y-geometry[i-i%8].y)<2 && (! (i%8) || r.x>geometry[i-1].x) &&
            (i<8 || r.y>geometry[i-8].y), '棋盘需要八行八列');
        }
      });
      await step('occupied_and_four_moves', async () => {
        await note.fill('新版手记');
        await play(9,9,28,53,3); await pieces([9,28,53,3]); await expect(undo).toBeEnabled();
      });
      await step('undo_even_and_reload', async () => {
        await undo.click(); await pieces([9,28]);
        await page.reload(); await mountCandidate(); await pieces([9,28]); await expect(note).toHaveValue('新版手记');
      });
      await step('undo_odd_and_single', async () => {
        await play(49); await pieces([9,28,49]);
        await undo.click(); await pieces([9]); await undo.click(); await pieces([]); await expect(undo).toBeDisabled();
        await play(15,16); await pieces([15,16]);
      });
      await step('explicit_discussion_payload', async () => {
        await frame.getByRole('button', {name:'讨论这次摆放',exact:true}).click();
        await expect.poll(() => page.evaluate(() => window.submitted?.state?.state?.moves))
          .toEqual([{cell:15,color:'black'},{cell:16,color:'white'}]);
      });
      await step('reset_note_and_black_first', async () => {
        await frame.getByRole('button', {name:'重新开始',exact:true}).click(); await pieces([]);
        await expect(note).toHaveValue('新版手记'); await expect(undo).toBeDisabled();
        await play(40); await pieces([40]);
      });
      await step('original_one_hand_and_independent_drafts', async () => {
        await mountParent(); await play(11,39,20); await note.fill('旧版私有备注');
        await undo.click(); await pieces([11,39]); await expect(note).toHaveValue('旧版私有备注');
        await expect.poll(async () => (await readDraft(parentId))?.value?.controls?.[0]?.value).toBe('旧版私有备注');
        await mountCandidate(); await pieces([40]); await expect(note).toHaveValue('新版手记');
      });
      if (Object.hasOwn(request,'local_parent')) {
        stage = 'app_private_state';
        try {
          const old = await readDraft(parentId);
          const child = () => mount('private-child', request.candidate, result.candidate_digest, request.local_parent);
          await child(); await pieces([11,39]); await expect(note).toHaveValue('');
          await undo.click(); await pieces([]); await note.fill('子版手记');
          await page.reload(); await child(); await pieces([]); await expect(note).toHaveValue('子版手记');
          await mountParent(); await pieces([11,39]); await expect(note).toHaveValue('旧版私有备注');
          assert.deepEqual(await readDraft(parentId),old);
          result.private_state = {passed:true};
        } catch(error) {
          result.private_state = {passed:false,detail:String(error.message).slice(0,450)};
        }
      }
      return {...result,passed:true};
    });
  } catch(error) {
    return {...result,passed:false,failed_step:stage,detail:String(error.message).slice(0,600)};
  }
}
