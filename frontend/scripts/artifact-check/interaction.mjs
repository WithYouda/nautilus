// Candidate code runs only in the production frame. Tool arguments can name
// ordinary user actions and assertions; they never execute code in the grader.
import assert from 'node:assert/strict';
import { expect } from '@playwright/test';
import { probeCompatibility } from './compatibility.mjs';
import { horizontalSpan } from './horizontal-span.mjs';
import { digest, withBrowser } from './browser.mjs';

export async function verifyInteraction(request, onProgress = () => {}) {
  const { candidate, initial, checks } = request;
  const result = { contract: 'interaction/1', parent_digest: request.parent_digest,
    candidate_digest: digest(candidate), steps: [] };
  const locate = request.inspect_original === true && request.locate_source === true;
  let stage = 'browser';
  try {
    const spec = JSON.parse(candidate);
    return await withBrowser(async (page, errors) => {
      const frame = page.frameLocator('iframe');
      const readState = () => frame.locator('body').evaluate(() => window.nautilusState.read());
      async function healthy() {
        if (locate && errors.length) {
          // The browser error and the frame's native ErrorEvent travel independently.
          await page.waitForFunction(() => window.checkerRuntimeError?.(), null, {timeout: 350}).catch(() => {});
          const location = await page.evaluate(message => window.checkerRuntimeLocation?.(message), errors[0]);
          if (location) result.source_location = location;
        }
        assert.equal(errors.length, 0, errors[0]);
        await expect(page.locator('.generative-widget [role=alert]')).toHaveCount(0, { timeout: 1200 });
      }
      async function mount(answer = 'candidate', content = spec, version = result.candidate_digest, seed = initial) {
        await page.evaluate(payload => window.mountArtifact(payload), {
          answer, spec: content, digest: version, initial: seed, locateSource: locate && answer === 'candidate' });
        await expect(page.locator('[data-check-answer="' + answer + '"] iframe[data-executed=true]')).toHaveCount(1, { timeout: 3500 });
        await healthy();
      }
      if (checks.length && checks.every(check => !['text', 'value', 'visible', 'state', 'horizontal_span'].includes(check.op))) {
        stage = 'parent_removal_target';
        await mount('parent', request.parent_spec, request.parent_digest);
        const targets = checks.filter(check => check.op === 'absent');
        let found = false;
        for (const target of targets) {
          if (await frame.locator('css=' + target.selector).count()) found = true;
        }
        assert.ok(found, '移除检查需命中原作品的元素，或补充一个肯定断言');
      }
      stage = 'render';
      await mount();
      const visibleContent = await frame.locator('body').evaluate(body =>
        (body.getBoundingClientRect().height > 0 && body.innerText.trim().length > 0) ||
          Array.from(body.querySelectorAll('button,input,textarea,select,canvas,svg,img'))
            .some(node => node.getBoundingClientRect().width > 0 && node.getBoundingClientRect().height > 0));
      assert.ok(visibleContent, '候选没有可见内容或控件');
      if (initial) assert.deepEqual(await readState(), initial.state, '初次载入未恢复已提交的作品状态');
      result.steps.push('render');
      async function reload() {
        const readControls = () => frame.locator('body').evaluate(body => Array.from(
          body.querySelectorAll('input:not([type=file]):not([type=password]),textarea,select'),
          node => [node.id, node.name, node.value, node.checked ?? null]));
        const before = await readState(), controls = await readControls();
        await page.reload();
        await mount();
        await expect.poll(readState, { timeout: 1800 }).toEqual(before);
        await expect.poll(readControls, { timeout: 1800 }).toEqual(controls);
      }
      for (const [i, check] of checks.entries()) {
        stage = String(i + 1) + '.' + check.op;
        onProgress({ index: i + 1, status: 'running' });
        try {
          if (check.op === 'reload') await reload();
          else if (check.op === 'state') {
            await expect.poll(readState, { timeout: 1800 }).toEqual(JSON.parse(check.value));
          } else {
            const node = frame.locator('css=' + check.selector);
            const options = { timeout: 1800 };
            if (check.op === 'click') await node.click(options);
            else if (check.op === 'fill') await node.fill(check.value, options);
            else if (check.op === 'horizontal_span') {
              const reference = frame.locator('css=' + check.relative_to);
              let actual;
              try {
                await expect.poll(async () => {
                  const [a,b] = await Promise.all([node.boundingBox(options),reference.boundingBox(options)]);
                  actual = horizontalSpan(a,b,check.start,check.end);
                  return actual.passed;
                },options).toBe(true);
              } catch(error) { throw Error(actual?.detail ?? error.message); }
            }
            else if (check.op === 'visible') await expect(node).toBeVisible(options);
            else if (check.op === 'absent') await expect(node).toHaveCount(0, options);
            else if (check.op === 'text') await expect(node).toHaveText(check.value, options);
            else if (check.op === 'value') await expect(node).toHaveValue(check.value, options);
            else throw Error('不支持的作品检查动作');
          }
          await healthy();
          result.steps.push(stage);
          onProgress({ index: i + 1, status: 'succeeded' });
        } catch (error) {
          onProgress({ index: i + 1, status: 'failed', feedback: String(error.message).replace(/\u001b\[[\d;]*m/g, '').slice(0, 600) });
          throw error;
        }
      }
      stage = 'reload_state';
      await reload();
      result.steps.push(stage);
      const shape = request.inspect_original ? null : await probeCompatibility({ page, frame, parent: request.parent_spec, candidate: spec, checks, mount, initial });
      return { ...result, passed: true, ...(shape ? { local_state_shape: shape } : {}) };
    }, locate);
  } catch (error) {
    return { ...result, passed: false, failed_step: stage,
      detail: stage === 'browser' ? '桌面作品检查器无法启动' : String(error.message).replace(/\u001b\[[\d;]*m/g, '').slice(0, 800) };
  }
}
