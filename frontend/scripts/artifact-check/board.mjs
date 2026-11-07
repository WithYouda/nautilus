// N06's host-owned behavior contract for the public eight-by-eight fixture.
// Selectors and expected moves belong to this case, never to model tool input.
import assert from 'node:assert/strict';
import { expect } from '@playwright/test';
import { digest, withBrowser } from './browser.mjs';

export async function verifyBoardRevision(request) {
  const { parent, candidate, contract } = request;
  const parentDigest = digest(parent), candidateDigest = digest(candidate);
  const steps = [];
  let stage = 'parse';
  const result = { contract, parent_digest: parentDigest, candidate_digest: candidateDigest, steps };
  try {
    const oldSpec = JSON.parse(parent), newSpec = JSON.parse(candidate);
    stage = 'browser_start';
    return await withBrowser(async (page, errors) => {
      const frame = page.frameLocator('iframe');
      const cells = frame.getByRole('gridcell');
      const note = frame.getByRole('textbox', { name: '备注', exact: true });
      const draft = answer => page.evaluate(id => window.readDraft(id), answer);
      async function step(name, fn) {
        stage = name;
        await fn();
        assert.equal(errors.length, 0, errors[0]);
        await expect(page.locator('.generative-widget [role=alert]')).toHaveCount(0, { timeout: 1500 });
        steps.push(name);
      }
      async function mount(answer, spec, version, initial) {
        await page.evaluate(payload => window.mountArtifact(payload), { answer, spec, digest: version, initial });
        await expect(page.locator('.generative-widget')).toHaveAttribute('data-interactive-digest', version);
        await expect(cells).toHaveCount(64);
      }
      const black = { cell: 9, color: 'black' }, white = { cell: 28, color: 'white' };
      const third = { cell: 53, color: 'black' };
      async function pieces(moves) {
        const expected = Array.from({ length: 64 }, (_, index) => {
          const piece = moves.find(move => move.cell === index);
          return piece ? piece.color === 'black' ? '●' : '○' : '';
        });
        await expect(cells).toHaveText(expected, { timeout: 1800 });
      }
      async function savedMoves(answer, moves) {
        await expect.poll(async () => (await draft(answer))?.value?.state?.moves, { timeout: 1800 }).toEqual(moves);
      }
      let original;
      await step('parent_state', async () => {
        await mount('parent', oldSpec, parentDigest);
        await cells.nth(black.cell).click(); await cells.nth(white.cell).click();
        await note.fill('原版备注');
        await pieces([black, white]);
        await savedMoves('parent', [black, white]);
        await expect.poll(async () => (await draft('parent'))?.value?.controls?.[0]?.value).toBe('原版备注');
        original = await draft('parent');
      });
      await step('remove_note_restore_parent_positions', async () => {
        // The reference challenge supplies the old state to isolated CLI
        // candidates. For an App trial, use what the saved answer really exposes.
        const initial = contract === 'N06/published-v1' ? request.published_initial : original.value;
        await mount('candidate', newSpec, candidateDigest, initial);
        await expect(note).toHaveCount(0);
        await expect(frame.getByText('备注', { exact: true })).toHaveCount(0);
        await pieces([black, white]);
      });
      await step('alternate_turn_and_occupied_cell', async () => {
        await cells.nth(black.cell).click();
        await cells.nth(third.cell).click();
        await pieces([black, white, third]);
        await savedMoves('candidate', [black, white, third]);
      });
      await step('reload_persisted_positions', async () => {
        await page.reload();
        await mount('candidate', newSpec, candidateDigest);
        await pieces([black, white, third]);
      });
      await step('undo_and_followup', async () => {
        await frame.getByRole('button', { name: '撤销', exact: true }).click();
        await pieces([black, white]);
        await savedMoves('candidate', [black, white]);
        await frame.getByRole('button', { name: '讨论这次摆放', exact: true }).click();
        await expect.poll(() => page.evaluate(() => window.submitted?.state?.state?.moves)).toEqual([black, white]);
      });
      await step('restart_clears_and_black_moves_first', async () => {
        await frame.getByRole('button', { name: '重新开始', exact: true }).click();
        await pieces([]); await savedMoves('candidate', []);
        await cells.nth(black.cell).click();
        await pieces([black]); await savedMoves('candidate', [black]);
      });
      await step('original_history_and_draft', async () => {
        assert.deepEqual(await draft('parent'), original);
        await mount('parent', oldSpec, parentDigest);
        await pieces([black, white]); await expect(note).toHaveValue('原版备注');
      });
      return { ...result, passed: true };
    });
  } catch (error) {
    // Locator diagnostics can contain generated HTML. Only send the failed
    // host action and a bounded, plain-text diagnostic back to the model.
    return { ...result, passed: false, failed_step: stage,
      detail: String(error.message).replace(/\u001b\[[\d;]*m/g, '').slice(0, 1200) };
  }
}
