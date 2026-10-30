// User scripts run only inside QuickJS; this module stays in the containing Worker.
const MEMORY_BYTES = 64 * 1024 * 1024;
const STACK_BYTES = 256 * 1024;
const MAX_JOBS = 100_000;
const MAX_RESULT_BYTES = 900_000;
const MAX_RESPONSE_BYTES = 1024 * 1024;
const encoder = new TextEncoder();

const BOOTSTRAP = `(() => {
  const send = globalThis.__nautilus_fetch;
  delete globalThis.__nautilus_fetch;
  const parse = JSON.parse, stringify = JSON.stringify, toString = String;
  globalThis.console = {log(){}, info(){}, warn(){}, error(){}, debug(){}};
  globalThis.fetch = async (url, options = {}) => {
    const response = parse(await send(toString(url), stringify(options)));
    return {status: response.status, ok: response.ok,
      text: async () => response.body,
      json: async () => parse(response.body)};
  };
  const apply = Reflect.apply, resolve = Promise.resolve.bind(Promise);
  const then = Promise.prototype.then;
  return value => apply(then, resolve(value), [value => stringify(value)]);
})()`;

/**
 * Execute the existing search(query, result_size) / scrape(urls) contract.
 * hostFetch is the only host capability and must perform the Python HTTP policy
 * checks and approval before returning {status, ok, body}. Cancellation terminates
 * the containing Worker; no guest operation receives browser or native objects.
 */
export async function executeSearch(
  request,
  hostFetch,
  runtimeURL = new URL("/search-runtime/quickjs.js", import.meta.url).href,
) {
  if (!request || typeof request.script !== "string" ||
      !["search", "scrape"].includes(request.mode) ||
      !Number.isFinite(request.timeout) || request.timeout <= 0 ||
      !Number.isSafeInteger(request.max_requests) || request.max_requests < 0 ||
      typeof hostFetch !== "function") {
    throw new Error("invalid_request");
  }
  if (encoder.encode(JSON.stringify(request)).length > 300_000) {
    throw new Error("request_too_large");
  }
  const argument = JSON.stringify(request.argument);
  if (argument === undefined || (request.mode === "search" &&
      !Number.isSafeInteger(request.result_size))) {
    throw new Error("invalid_request");
  }

  const { getQuickJS } = await import(runtimeURL);
  const QuickJS = await getQuickJS();
  const runtime = QuickJS.newRuntime();
  runtime.setMemoryLimit(MEMORY_BYTES);
  runtime.setMaxStackSize(STACK_BYTES);
  const vm = runtime.newContext();
  const pending = new Set();
  let remaining = request.max_requests;
  let active = true;
  let activeMillis = 0;
  let started = null;
  let interrupted = false;
  let finalize;
  let resultPromise;
  const budgetMillis = request.timeout * 1000;

  // Count only synchronous VM work. Awaiting approval/network does not spend the
  // CPU budget. The host clock cannot be replaced by code in the guest realm.
  const expired = () => activeMillis +
    (started === null ? 0 : performance.now() - started) >= budgetMillis;
  runtime.setInterruptHandler(() => {
    interrupted ||= expired();
    return interrupted;
  });
  function runVM(operation) {
    if (expired()) {
      interrupted = true;
      throw new Error("script_timeout");
    }
    started = performance.now();
    try {
      return operation();
    } finally {
      activeMillis += performance.now() - started;
      started = null;
    }
  }
  function unwrap(result) {
    if (result.error) {
      result.error.dispose();
      throw new Error(interrupted ? "script_timeout" : "script_failed");
    }
    return result.value;
  }

  try {
    const fetchBridge = vm.newFunction("fetch", (urlHandle, optionsHandle) => {
      if (remaining <= 0) throw new Error("request_limit");
      remaining -= 1;
      const url = vm.getString(urlHandle);
      const options = JSON.parse(vm.getString(optionsHandle));
      const deferred = vm.newPromise();
      const entry = { deferred, promise: null };
      // Host work begins after the synchronous VM call has returned. Completion
      // queues plain host data; it never calls a disposed or currently active VM.
      entry.promise = Promise.resolve().then(() => {
        if (!active) throw new Error("script_finished");
        return hostFetch(url, options);
      }).then(response => {
        if (!response || !Number.isInteger(response.status) ||
            typeof response.ok !== "boolean" || typeof response.body !== "string" ||
            encoder.encode(response.body).length > MAX_RESPONSE_BYTES) {
          throw new Error("fetch_failed");
        }
        return { entry, ok: true, value: JSON.stringify({
          status: response.status, ok: response.ok, body: response.body,
        }) };
      }).catch(() => ({ entry, ok: false, value: "fetch_failed" }));
      pending.add(entry);
      return deferred.handle.dup();
    });
    vm.setProp(vm.global, "__nautilus_fetch", fetchBridge);
    fetchBridge.dispose();
    finalize = unwrap(runVM(() => vm.evalCode(BOOTSTRAP, "bridge.js", { type: "global" })));
    unwrap(runVM(() => vm.evalCode(request.script, "search.js", { type: "global" }))).dispose();
    const invocation = request.mode === "search"
      ? `search(${argument}, ${request.result_size})`
      : `scrape(${argument})`;
    const value = unwrap(runVM(() => vm.evalCode(invocation, "invoke.js", { type: "global" })));
    try {
      resultPromise = unwrap(runVM(() => vm.callFunction(finalize, vm.undefined, value)));
    } finally {
      value.dispose();
    }

    let jobs = 0;
    while (true) {
      const state = runVM(() => vm.getPromiseState(resultPromise));
      if (state.type === "fulfilled") {
        try {
          if (vm.typeof(state.value) !== "string") throw new Error("invalid_result");
          const serialized = runVM(() => vm.getString(state.value));
          if (encoder.encode(serialized).length > MAX_RESULT_BYTES) {
            throw new Error("invalid_result");
          }
          const result = JSON.parse(serialized);
          if (encoder.encode(JSON.stringify({ type: "result", ok: true, result })).length > 1_000_000) {
            throw new Error("result_too_large");
          }
          if (expired()) throw new Error("script_timeout");
          return result;
        } finally {
          state.value.dispose();
        }
      }
      if (state.type === "rejected") {
        state.error.dispose();
        throw new Error(interrupted ? "script_timeout" : "script_failed");
      }
      if (jobs >= MAX_JOBS) throw new Error("script_failed");
      const completed = unwrap(runVM(() => runtime.executePendingJobs(Math.min(128, MAX_JOBS - jobs))));
      jobs += completed;
      if (completed > 0) continue;
      if (pending.size === 0) throw new Error("script_failed");

      const completion = await Promise.race(Array.from(pending, entry => entry.promise));
      const { deferred } = completion.entry;
      // Keep the entry tracked until settlement finishes so timeout/error cleanup
      // also releases its promise and callbacks.
      runVM(() => {
        const value = completion.ok ? vm.newString(completion.value) : vm.newError(completion.value);
        try {
          if (completion.ok) deferred.resolve(value);
          else deferred.reject(value);
        } finally {
          value.dispose();
        }
      });
      deferred.dispose();
      pending.delete(completion.entry);
    }
  } finally {
    active = false;
    runtime.removeInterruptHandler();
    for (const { deferred } of pending) deferred.dispose();
    resultPromise?.dispose();
    finalize?.dispose();
    vm.dispose();
    runtime.dispose();
  }
}
