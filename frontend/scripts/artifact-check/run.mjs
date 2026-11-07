import { verifyBoardRevision } from './board.mjs';

const chunks = [];
let size = 0;
for await (const chunk of process.stdin) {
  size += chunk.length;
  if (size > 1100000) throw Error('Candidate verification input too large');
  chunks.push(chunk);
}
const request = JSON.parse(Buffer.concat(chunks).toString('utf8'));
if (request.contract !== 'N06/board-v1' || typeof request.parent !== 'string' || typeof request.candidate !== 'string') {
  throw Error('Unknown artifact verification request');
}
console.log(JSON.stringify(await verifyBoardRevision(request)));
