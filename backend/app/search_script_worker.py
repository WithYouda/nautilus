"""Isolated QuickJS worker. The JS realm only receives the limited fetch bridge."""
from __future__ import annotations

import base64
import hashlib
import json
import math
import resource
import sys

import quickjs

if __package__:
    from .search_script_http import fetch_request_sync as _fetch_request
else:
    # Python -I excludes the script directory from sys.path. Load only this
    # trusted sibling, keeping user paths and environment imports isolated.
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location("search_script_http", Path(__file__).with_name("search_script_http.py"))
    bridge = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bridge)
    _fetch_request = bridge.fetch_request_sync


def _execute(request, authorize=None):
    timeout = float(request["timeout"])
    resource.setrlimit(resource.RLIMIT_CPU, (max(1, math.ceil(timeout)), max(2, math.ceil(timeout) + 1)))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    context = quickjs.Context()
    context.set_memory_limit(64 * 1024 * 1024)
    context.set_max_stack_size(256 * 1024)
    remaining = int(request["max_requests"])

    def fetch_bridge(url, options_json):
        nonlocal remaining
        if remaining <= 0:
            raise ValueError("request_limit")
        remaining -= 1
        try:
            options = json.loads(options_json)
            result = _fetch_request(url, options, timeout=min(10.0, timeout), authorize=authorize)
            return json.dumps(result)
        except (ValueError, TypeError, json.JSONDecodeError) as error:
            raise ValueError("fetch_failed") from error

    context.add_callable("__nautilus_fetch", fetch_bridge)
    context.eval("""
        globalThis.console = {log(){}, info(){}, warn(){}, error(){}, debug(){}};
        globalThis.fetch = async (url, options = {}) => {
          const response = JSON.parse(__nautilus_fetch(String(url), JSON.stringify(options)));
          return {status: response.status, ok: response.ok,
            text: async () => response.body,
            json: async () => JSON.parse(response.body)};
        };
    """)
    context.eval(request["script"])
    argument = json.dumps(request["argument"], ensure_ascii=False)
    if request["mode"] == "search":
        invocation = f"search({argument}, {int(request['result_size'])})"
    else:
        invocation = f"scrape({argument})"
    context.eval("globalThis.__nautilus_state = 0; globalThis.__nautilus_value = '';" )
    context.eval("Promise.resolve(" + invocation + ").then("
                 "v => { __nautilus_value = JSON.stringify(v); __nautilus_state = 1; },"
                 "e => { __nautilus_state = 2; });")
    jobs = 0
    while context.eval("__nautilus_state") == 0:
        jobs += 1
        if jobs > 100000 or not context.execute_pending_job():
            raise ValueError("script_failed")
    if context.eval("__nautilus_state") != 1:
        raise ValueError("script_failed")
    result = context.eval("__nautilus_value")
    if not isinstance(result, str) or len(result.encode("utf-8")) > 900_000:
        raise ValueError("invalid_result")
    return json.loads(result)


def main():
    try:
        raw = sys.stdin.buffer.readline(300_002)
        if len(raw) > 300_000:
            raise ValueError("request_too_large")
        request = json.loads(raw)
        def authorize(outbound):
            frame = {"type": "request", "method": outbound.method, "url": str(outbound.url),
                     "headers": list(outbound.headers.multi_items()),
                     "body": base64.b64encode(outbound.content).decode("ascii"),
                     "sni_hostname": outbound.extensions.get("sni_hostname")}
            encoded = json.dumps(frame, ensure_ascii=False, separators=(",", ":")).encode()
            digest = hashlib.sha256(encoded).hexdigest()
            sys.stdout.buffer.write(encoded + b"\n")
            sys.stdout.buffer.flush()
            answer = json.loads(sys.stdin.buffer.readline(4096))
            if answer != {"allow": digest}:
                raise ValueError("request_denied")

        result = _execute(request, authorize=authorize if request.get("approval_bridge") else None)
        output = json.dumps({"type": "result", "ok": True, "result": result}, ensure_ascii=False, separators=(",", ":"))
        if len(output.encode("utf-8")) > 1_000_000:
            raise ValueError("result_too_large")
    except BaseException:
        output = '{"type":"result","ok":false}'
    sys.stdout.write(output + "\n")


if __name__ == "__main__":
    main()
