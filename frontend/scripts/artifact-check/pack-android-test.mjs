// Package the existing trusted renderer only into the instrumentation APK.
import { mkdir, writeFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import { bundle } from './browser.mjs';

const dest = resolve(process.argv[2], 'artifact-check');
await mkdir(dest, { recursive: true });
for (const [url, [, body]] of Object.entries(await bundle())) {
  await writeFile(resolve(dest, url === '/' ? 'index.html' : url.slice(1)), body);
}
