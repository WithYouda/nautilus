import { verifyBoardRevision } from './board.mjs';
import { verifyInteraction } from './interaction.mjs';

const chunks = [];
let size = 0;
for await (const chunk of process.stdin) {
  size += chunk.length;
  if (size > 1100000) throw Error('Candidate verification input too large');
  chunks.push(chunk);
}
const request = JSON.parse(Buffer.concat(chunks).toString('utf8'));
if (request.contract === 'interaction/1' && typeof request.candidate === 'string' && Array.isArray(request.checks)) {
  console.log(JSON.stringify(await verifyInteraction(request)));
} else if (typeof request.parent === 'string' && typeof request.candidate === 'string'
    && (request.contract === 'N06/board-v1'
        || (request.contract === 'N06/published-v1' && Object.hasOwn(request, 'published_initial')))) {
  console.log(JSON.stringify(await verifyBoardRevision(request)));
} else {
  throw Error('Unknown artifact verification request');
}
