import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { barGeometry, evaluate, formatNumber, valuesFor, type InteractiveSpec } from '../src/interactive-learning.ts';

test('browser Softmax calculation agrees with reference probabilities over temperature changes', () => {
  const spec = JSON.parse(readFileSync(new URL('../../examples/interactive-learning/softmax.json', import.meta.url), 'utf8')) as InteractiveSpec;
  const initial = Object.fromEntries(spec.parameters.map(p => [p.id, p.initial]));
  const values = valuesFor(spec, initial);
  assert.ok(Math.abs(values.p_a! - .09003057317) < 1e-10);
  assert.ok(Math.abs(values.p_b! - .24472847105) < 1e-10);
  assert.ok(Math.abs(values.p_c! - .66524095577) < 1e-10);
  for (const temperature of [.1, .2, 1, 3.6, 5]) {
    const p = valuesFor(spec, { ...initial, temperature });
    assert.ok(Math.abs(p.p_a! + p.p_b! + p.p_c! - 1) < 1e-12);
    assert.ok(p.p_a! < p.p_b! && p.p_b! < p.p_c!);
  }
});

test('undefined and overflowing arithmetic stays unavailable instead of turning into a zero', () => {
  for (const expression of [['div', 1, 0], ['sqrt', -1], ['ln', 0], ['exp', 10000], ['pow', 1e9, 100]] as [string, number, ...number[]][]) assert.equal(evaluate(expression, {}), null);
  assert.equal(formatNumber(null), '不可计算');
  assert.notEqual(formatNumber(.0045), '0');
  assert.notEqual(formatNumber(1e-20), '0');
  assert.equal(formatNumber(0), '0');
});

test('probabilities use the same 0–100 scale and negative bars have a real zero baseline', () => {
  const probabilities = barGeometry([9, 24.47, 66.52], '%');
  assert.deepEqual([probabilities.low, probabilities.high], [0, 100]);
  assert.ok(Math.abs(probabilities.bars[2].width - 66.52) < 1e-10);
  const signed = barGeometry([-2, 3]);
  assert.deepEqual([signed.low, signed.high, signed.zero], [-2, 3, 40]);
  assert.deepEqual(signed.bars, [{ left: 0, width: 40 }, { left: 40, width: 60 }]);
  const negative = barGeometry([-2, -1]);
  assert.equal(negative.high, 0);
  assert.deepEqual(negative.bars, [{ left: 0, width: 100 }, { left: 50, width: 50 }]);
  assert.ok(barGeometry([0, null]).bars.every(bar => Number.isFinite(bar.left) && bar.width === 0));
});
