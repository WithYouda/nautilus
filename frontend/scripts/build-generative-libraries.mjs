// Package the libraries offered by OpenIntelligentUI for offline Android/Web use.
import { build } from 'esbuild';
import { mkdir, writeFile, copyFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const root = fileURLToPath(new URL('../', import.meta.url));
const output = path.join(root, 'public/generative-libraries');
await mkdir(output, { recursive: true });
const entries = {
  three: 'three',
  'orbit-controls': 'three/examples/jsm/controls/OrbitControls.js',
  d3: 'd3',
  'chart-js': 'chart.js/auto',
  gsap: 'gsap',
};
await Promise.all(Object.entries(entries).map(async ([name, entry]) => {
  const result = await build({ absWorkingDir: root, entryPoints: [entry], bundle: true,
    format: 'esm', platform: 'browser', target: 'es2022', minify: true, legalComments: 'inline', write: false });
  await writeFile(path.join(output, `${name}.js`), result.outputFiles[0].contents);
}));
const licenses = path.join(root, 'public/licenses');
await mkdir(licenses, { recursive: true });
for (const [source, name] of Object.entries({
  '@jetbrains/websandbox/LICENSE.txt': 'Websandbox.txt', 'd3/LICENSE': 'D3.txt',
  'three/LICENSE': 'Three.txt', 'chart.js/LICENSE.md': 'ChartJS.txt', 'zod/LICENSE': 'Zod.txt',
})) await copyFile(path.join(root, 'node_modules', source), path.join(licenses, name));
await writeFile(path.join(licenses, 'GSAP.txt'), 'GSAP 3.13.0, Copyright 2008-2025 GreenSock.\nDistributed with its source license notices.\nhttps://gsap.com/standard-license/\n');
console.log(`Packaged ${Object.keys(entries).length} local visualization modules.`);
