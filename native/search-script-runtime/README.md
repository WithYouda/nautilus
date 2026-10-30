# Offline QuickJS search runtime

This package builds the official [quickjs-emscripten](https://github.com/justjake/quickjs-emscripten)
browser distribution for the existing Nautilus search-script contract. It uses
`quickjs-emscripten-core` and `@jitl/quickjs-singlefile-browser-release-sync`, both
fixed at **0.32.0** in `package.json` and the npm integrity lock. The variant contains
upstream QuickJS **2025-09-13+f1139494** (see its published README).

From the repository root:

```sh
npm ci --prefix native/search-script-runtime --no-audit --no-fund
npm run build --prefix native/search-script-runtime
```

`tmp/nautilus-search-runtime/quickjs.js` is a browser ES module with the WASM
embedded, requiring no CDN or separate WASM download. `LICENSE.txt` contains the
upstream license notices. The checked-in `runtime-manifest.json` records the public
versions, output sizes and SHA256 digests; the same manifest is copied beside the
build. Generated assets and `node_modules` stay outside Git. Pass an optional
output-directory argument to `node native/search-script-runtime/build-runtime.mjs`.

## Host integration

Serve the bundle at `/search-runtime/quickjs.js` and the checked-in engine at
`/search-engine/engine.js`. A dedicated module Worker imports the engine and calls:

```js
import { executeSearch } from "/search-engine/engine.js";

const result = await executeSearch(request, hostFetch);
```

The optional third argument is an absolute runtime module URL for alternate asset
locations. The bundle exports `getQuickJS()` for the engine. The engine exports
`executeSearch()` and returns the parsed JSON result, or throws an `Error` with a
short failure code. The enclosing host retains responsibility for the result/error
message envelope and cancellation. Register Worker message handlers before any
awaited dynamic import, or use a static import, to retain the first request.

The request is the existing Python worker request:

```js
{
  script: "async function search(query, result_size) { /* ... */ }",
  argument: "query",          // scrape receives the URL array instead
  mode: "search",            // or "scrape"
  result_size: 5,
  timeout: 15,                // seconds of active execution
  max_requests: 5,
  approval_bridge: true       // consumed by the enclosing Python/host policy
}
```

`hostFetch(url, options)` returns a Promise of
`{status: number, ok: boolean, body: string}`. It must delegate to the existing
Python HTTP policy, including approval, URL/DNS/IP validation, checked-IP connection,
headers/method/body limits, redirect rejection, response limit and network timeout.
No browser fetch, DOM, native bridge, file system or module loader is supplied to
the guest. Only primitive strings cross the QuickJS bridge. Within the guest,
`fetch()` returns `status`, `ok`, and async `text()` / `json()` methods; the existing
console methods are no-ops.

Every invocation receives a new QuickJS runtime/context, with 64 MiB guest memory,
256 KiB stack, a host-owned request counter, at most 100,000 pending jobs, a
900,000-byte UTF8 serialized result and a 1,000,000-byte result envelope. The
interrupt handler counts synchronous VM time across all executions and resumed
promise jobs; it excludes time awaiting the provided HTTP/approval host. It is an
active wall-clock budget rather than an OS per-thread CPU accounting facility.
Terminate the containing Worker for cancellation, and cancel pending host HTTP and
approval operations in the enclosing bridge as appropriate.

## Focused engineering evidence

The built module was exercised in a real Chromium 149 module Worker, including
computation and arguments, forbidden host globals and outer-Worker isolation,
parallel async scrape/fetch/json, the request budget, synchronous and promise-loop
interruption, memory exhaustion, and the UTF8 result-size limit. A 180 ms mock HTTP
wait completed under a 50 ms active execution budget. These are runtime engineering
checks; Android WebView integration and real-device behavior are checked by the
enclosing application work.
