import { verifyBoardRevision } from './board.mjs';
import { gradePairUndo } from './pair-undo.mjs';
import { gradeSpeedDistance } from './speed-distance.mjs';
import { gradeNewBoard } from './new-board.mjs';
import { gradeCurve } from './curve-repair.mjs';
import { verifyInteraction } from './interaction.mjs';

const chunks = [];
let size = 0;
for await (const chunk of process.stdin) {
  size += chunk.length;
  if (size > 1100000) throw Error('Candidate verification input too large');
  chunks.push(chunk);
}
const request = JSON.parse(Buffer.concat(chunks).toString('utf8'));
const progress = event => process.stdout.write(JSON.stringify({ type: 'progress', ...event }) + '\n');
let receipt;
if (request.contract === 'interaction/1' && typeof request.candidate === 'string' && Array.isArray(request.checks)) {
  receipt = await verifyInteraction(request, progress);
} else if (typeof request.parent === 'string' && typeof request.candidate === 'string'
    && (request.contract === 'N06/board-v1'
        || (request.contract === 'N06/published-v1' && Object.hasOwn(request, 'published_initial')))) {
  receipt = await verifyBoardRevision(request);
} else if (['N07/undo-pair-v1','N07/undo-behavior-v2','N11/recovered-undo-v1'].includes(request.contract) && typeof request.parent === 'string' && typeof request.candidate === 'string') {
  receipt = await gradePairUndo(request);
} else if (request.contract === 'N05/new-board-v1' && typeof request.candidate === 'string') {
  receipt = await gradeNewBoard(request);
} else if (['N09/speed-distance-v1','N09/speed-distance-v2','N09/speed-distance-v3'].includes(request.contract) && typeof request.candidate === 'string') {
  receipt = await gradeSpeedDistance(request);
} else if (['N08/reproduce-v1','N08/repair-v1','N08/behavior-v2','N08/behavior-v3','N08/behavior-v4'].includes(request.contract)
    && typeof request.parent === 'string' && typeof request.candidate === 'string') {
  receipt = await gradeCurve(request);
} else {
  throw Error('Unknown artifact verification request');
}
process.stdout.write(JSON.stringify({ type: 'result', receipt }) + '\n');
