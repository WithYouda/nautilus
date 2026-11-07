// The private Android checker serves these assets outside the learning-room WebView.
import { copyFile, mkdir, writeFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import { bundle } from './browser.mjs';

const dest = resolve(process.argv[2], 'artifact-check');
await mkdir(dest, { recursive: true });
for (const [url, [, body]] of Object.entries(await bundle())) {
  await writeFile(resolve(dest, url === '/' ? 'index.html' : url.slice(1)), url === '/' ? body.replace('<main', '<script src="/observer.js"></script><main') : body);
}
await copyFile(new URL('android-observer.js', import.meta.url), resolve(dest, 'observer.js'));
