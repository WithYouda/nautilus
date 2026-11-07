// A fresh browser context per verdict. The parent loads only trusted build
// output. The candidate runs in the production opaque Websandbox iframe.
import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { build } from 'vite';
import { chromium } from '@playwright/test';

const origin = 'https://artifact-check.invalid';
const frontend = fileURLToPath(new URL('../../', import.meta.url));
const entry = fileURLToPath(new URL('host.tsx', import.meta.url));
let assets;
export async function bundle() {
  const output = await build({ root: frontend, configFile: false, logLevel: 'silent',
    define: { 'process.env.NODE_ENV': JSON.stringify('production') },
    build: { write: false, lib: { entry, formats: ['es'] },
      rollupOptions: { output: { inlineDynamicImports: true } } },
  });
  const compiled = (Array.isArray(output) ? output : [output]).flatMap(item => item.output);
  const js = compiled.find(item => item.type === 'chunk' && item.isEntry);
  const css = compiled.find(item => item.type === 'asset' && item.fileName.endsWith('.css'));
  return { '/host.js': ['text/javascript', js.code], '/style.css': ['text/css', css?.source ?? ''],
    '/': ['text/html', '<!doctype html><meta charset="utf-8"><link rel="stylesheet" href="/style.css"><main id="root"></main><script type="module" src="/host.js"></script>'] };
}

export const digest = code => createHash('sha256').update(code).digest('hex');

export async function withBrowser(check, reportLocation = false) {
  assets ??= bundle();
  const files = await assets;
  const browser = await chromium.launch({ chromiumSandbox: true, executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH || undefined });
  try {
    const context = await browser.newContext({ acceptDownloads: false,
      viewport: { width: 390, height: 844 } });
    const page = await context.newPage();
    page.setDefaultTimeout(2500);
    await context.route('**/*', async route => {
      const request = route.request();
      const url = new URL(request.url());
      if (url.origin !== origin || request.frame() !== page.mainFrame() || request.method() !== 'GET') {
        return route.abort('blockedbyclient');
      }
      const local = files[url.pathname];
      if (local) return route.fulfill({ contentType: local[0], body: local[1] });
      // Same local libraries as frameHead. No arbitrary path or external URL.
      if (/^\/generative-libraries\/(three|orbit-controls|d3|chart-js|gsap)\.js$/.test(url.pathname)) {
        return route.fulfill({ contentType: 'text/javascript', body: await readFile(frontend + 'public' + url.pathname) });
      }
      return route.abort('blockedbyclient');
    });
    const errors = [];
    page.on('pageerror', error => errors.push(error.name + ': ' + error.message.slice(0, 240)));
    if (reportLocation) await page.addInitScript({path: fileURLToPath(new URL('android-observer.js', import.meta.url))});
    await page.goto(origin);
    return await check(page, errors);
  } finally {
    await browser.close();
  }
}
