import { isDeepStrictEqual } from 'node:util';

// The parent and candidate see only synthetic input in isolated frames.
// A compatible state must change an observable target on both renderings.
export async function probeCompatibility({ page, frame, parent, candidate, checks, mount, initial }) {
  if (initial != null || ![parent, candidate].every(s => s && (s.jsFunctions + s.jsExpressions.join('')).includes('nautilusState'))) return null;
  const selectorList = [...new Set([...checks.filter(s => s.op === 'click').map(s => s.selector), '[role=gridcell]', '[aria-pressed]'])].slice(0, 5);
  const read = () => frame.locator('body').evaluate(() => window.nautilusState.read());
  const marker = node => node.evaluate(el => JSON.stringify([el.textContent?.trim(), el.getAttribute('aria-label'),
    el.getAttribute('aria-pressed'), el.getAttribute('aria-selected'), el.className?.toString(),
    el.getAttribute('style'), el.querySelector('img')?.getAttribute('alt'), el.querySelector('svg')?.innerHTML]));
  try {
    await mount('probe-parent', parent, undefined, null);
    for (const selector of selectorList) {
      const target = frame.locator('css=' + selector).first();
      if (!await target.isVisible() || !await target.isEnabled()) continue;
      const before = await marker(target), original = await read();
      await target.click({ timeout: 700 });
      const after = await marker(target), sample = await read();
      if (sample == null || before === after || JSON.stringify(original) === JSON.stringify(sample)) continue;
      await mount('probe-empty', candidate, undefined, null);
      if (await marker(target) !== before) return null;
      await target.click({ timeout: 700 });
      const written = await read();
      if (written == null || await marker(target) !== after) return null;
      const shape = await page.evaluate(v => window.describeState(v), written);
      if (!shape) return null;
      const inherited = await page.evaluate(({ sample, shape }) => window.compatibleState(sample, shape), { sample, shape });
      if (!isDeepStrictEqual(inherited, written)) return null;
      await mount('probe-seeded', candidate, undefined, { state: inherited, controls: [] });
      if (await marker(target) !== after || !isDeepStrictEqual(await read(), inherited)) return null;
      return shape;
    }
  } catch { /* An incompatible or unobservable parent leaves its draft in place. */ }
  return null;
}
