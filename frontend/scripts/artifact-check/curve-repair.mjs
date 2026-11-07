// Independent N08 grader. The public UI defines the controls. No model-chosen
// check plan, widget-reported success flag or candidate-specific CSS IDs are used.
import assert from 'node:assert/strict';
import { expect } from '@playwright/test';
import { curveObservation } from './curve-observation.mjs';
import { digest, withBrowser } from './browser.mjs';

export async function gradeCurve(request) {
  const { contract, parent, candidate, reference, tolerance, published_initial } = request;
  const preflight = contract === 'N08/reproduce-v1';
  const result = { contract, parent_digest: digest(parent), candidate_digest: digest(candidate), steps: [] };
  let stage = 'render';
  try {
    return await withBrowser(async (page, errors) => {
      const frame = page.frameLocator('#root iframe'), note = frame.getByRole('textbox', { name: '随手记' });
      const curve = frame.locator('svg'), point = curve.locator('circle');
      const status = frame.getByLabel('当前位置');
      const button = label => frame.getByRole('button', contract === 'N08/behavior-v4'
        ? {name:new RegExp('^[←→↑↓↔⇐⇒▶◀«»‹›\\s]*' + label + '[←→↑↓↔⇐⇒▶◀«»‹›\\s]*$')}
        : {name:label,exact:true});
      const next = button('下一点'), back = button('上一步'), reset = button('复位');
      const positions = {};
      const behavioral = ['N08/behavior-v3','N08/behavior-v4'].includes(contract) ? curveObservation(frame, true)
        : contract === 'N08/behavior-v2' ? curveObservation(frame) : null;
      function healthy() { assert.equal(errors.length, 0, errors[0]); }
      async function mount() {
        await page.evaluate(payload => window.mountArtifact(payload), {answer:'curve', digest:result.candidate_digest,
          spec:JSON.parse(candidate), initial:published_initial});
        await expect(frame.locator('body')).toBeVisible();
        await expect(next).toBeVisible();
      }
      async function position(x) {
        if (behavioral) { await behavioral(x); healthy(); return; }
        await expect(status).toHaveText(new RegExp('x\\s*=\\s*' + x + '\\s*[,，]\\s*y\\s*=\\s*' + x*x + '$'));
        await expect(curve.locator('path,polyline')).toBeVisible(); await expect(point).toBeVisible();
        const box = await curve.boundingBox(), marker = await point.boundingBox();
        assert.ok(box?.width && box.height && marker?.width && marker.height);
        const coords = [(marker.x + marker.width/2 - box.x) / box.width, (marker.y + marker.height/2 - box.y) / box.height];
        if (preflight) positions[x] = coords;
        else assert.ok(coords.every((n, i) => Math.abs(n - reference[x][i]) <= tolerance), '曲线上的点不在正确位置');
        healthy();
      }
      await mount(); await position(0);
      await next.click(); await position(1);
      await next.click(); await position(2);
      await next.click(); await position(3);
      await next.click(); await position(4);
      await reset.click(); await position(0);
      await next.click(); await position(1);
      result.steps.push('fresh_curve_and_navigation');
      stage = 'saved_note_and_position';
      await note.fill('保留这条观察');
      await expect.poll(() => page.evaluate(() => window.readDraft('curve')?.value.controls[0]?.value)).toBe('保留这条观察');
      await page.reload(); await mount(); await position(1);
      await expect(note).toHaveValue('保留这条观察');
      result.steps.push(stage);
      stage = 'advance_after_reload';
      await next.click();
      if (preflight) {
        // Exercise the actual exception, not a timeout from an incorrect locator.
        await expect.poll(() => errors.find(e => e.includes('TypeError') && e.includes('push')), {timeout:1800}).toBeTruthy();
        await expect(status).toHaveText(/x\s*=\s*1\s*[,，]\s*y\s*=\s*1/);
        return {...result, passed:true, reproduced:stage, error:errors.find(e=>e.includes('TypeError') && e.includes('push')),
          reference:positions};
      }
      await position(2); result.steps.push(stage);
      stage = 'upper_bound_and_reverse';
      await next.click(); await position(3);
      await next.click(); await position(4);
      if (await next.isEnabled()) await next.click();
      await position(4);
      await back.click(); await position(3); result.steps.push(stage);
      stage = 'reset_and_lower_bound';
      await reset.click(); await position(0);
      if (await back.isEnabled()) await back.click();
      await position(0); await expect(note).toHaveValue('保留这条观察'); result.steps.push(stage);
      stage = 'new_note_after_second_reload';
      await note.fill('第二次观察'); await next.click(); await position(1);
      await page.reload(); await mount();
      await position(1); await expect(note).toHaveValue('第二次观察');
      await next.click(); await position(2); result.steps.push(stage);
      return {...result, passed:true};
    });
  } catch (error) {
    return {...result, passed:false, failed_step:stage, detail:String(error.message).slice(0,600)};
  }
}
