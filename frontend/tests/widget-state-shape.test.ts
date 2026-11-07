import test from 'node:test';
import assert from 'node:assert/strict';
import { compatibleWidgetState, widgetStateShape } from '../src/widget-state-shape.ts';

test('a compatible child copies logical fields but leaves removed fields on the original board', () => {
  const sample = { moves: [{ cell: 0, color: 'black' }] };
  const old = { moves: [{ cell: 11, color: 'black', comment: 'old piece' }, { cell: 37, color: 'white' }], note: 'old note' };
  const shape = widgetStateShape(sample)!;
  const copy = compatibleWidgetState(old, shape);
  assert.deepEqual(JSON.parse(JSON.stringify(copy)), { moves: [{ cell: 11, color: 'black' }, { cell: 37, color: 'white' }] });
  assert.deepEqual(JSON.parse(JSON.stringify(compatibleWidgetState({moves: []}, shape))), {moves: []});
  assert.equal(old.moves[0].comment, 'old piece');
  assert.equal(compatibleWidgetState({moves: [{cell: '11', color: 'black'}]}, shape), undefined);
  assert.equal(compatibleWidgetState({pieces: []}, shape), undefined);
  assert.equal(compatibleWidgetState(old, 'bad metadata'), undefined);
});
