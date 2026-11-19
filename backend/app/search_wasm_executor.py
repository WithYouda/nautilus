"""Offline QuickJS driver. The guest only receives the existing HTTP broker."""
import asyncio
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import urlsplit

from .search_script_http import fetch_request


class SearchAssets:
    def __init__(self, runtime):
        assets = Path(__file__).with_name('search_wasm_assets')
        files = {'/' + name: assets / name for name in ('runner.html', 'runner.js', 'worker.js', 'engine.js')}
        files['/search-runtime/quickjs.js'] = Path(runtime) / 'quickjs.js'
        if not all(path.is_file() for path in files.values()):
            raise RuntimeError('搜索脚本运行库未安装完整。')
        class Static(BaseHTTPRequestHandler):
            def do_GET(self):
                target = files.get(urlsplit(self.path).path)
                if target is None:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header('Content-Type', 'text/html' if target.suffix == '.html' else 'text/javascript')
                self.send_header('Content-Length', str(target.stat().st_size))
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.send_header('Content-Security-Policy', "default-src 'none'; script-src 'self' 'wasm-unsafe-eval'; worker-src 'self'; connect-src 'none'; frame-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'")
                self.end_headers()
                try:
                    with target.open('rb') as source:
                        while chunk := source.read(65536): self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError): pass
            def log_message(self, *args): pass
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Static)
        Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f'http://127.0.0.1:{self.server.server_port}/runner.html'

    def close(self):
        self.server.shutdown()
        self.server.server_close()


async def serve_driver(driver, request, before_request):
    """No wall timer includes human approval time; QuickJS tracks active CPU."""
    calls = 0
    loop = asyncio.get_running_loop()
    deadline = loop.time() + request['timeout'] + 20  # Includes WebView/WASM startup.
    approval_error = None
    async def authorize(outbound):
        nonlocal approval_error
        try:
            await before_request(outbound)
        except BaseException as error:
            approval_error = error
            raise
    while True:
        if loop.time() > deadline:
            raise asyncio.TimeoutError()
        raw = await driver.result()
        if raw is not None:
            if not raw.get('ok'):
                if raw.get('error') == 'script_timeout': raise asyncio.TimeoutError()
                raise ValueError(raw.get('error', 'script_error'))
            return raw['value']
        message = await driver.take()
        if message is not None:
            calls += 1
            if calls > request['max_requests']:
                raise ValueError('too_many_requests')
            try:
                response = await fetch_request(message['url'], message.get('options', {}),
                    timeout=request['timeout'], authorize=authorize if before_request is not None else None)
            except ValueError as error:
                if approval_error is not None: raise approval_error
                await driver.deliver({'id': message['id'], 'error': str(error)})
            else:
                await driver.deliver({'id': message['id'], 'value': response})
            deadline = loop.time() + request['timeout'] + 1
        else:
            await asyncio.sleep(.025)


class AndroidSearchExecutor:
    def __init__(self, runtime):
        self.runtime = runtime
        self.assets = None

    async def run(self, request, *, before_request=None):
        from java import jclass
        if self.assets is None:
            self.assets = SearchAssets(self.runtime)
        native = jclass('com.nautilus.pythonprobe.LocalRuntimeService').searchExecutor()
        class Driver:
            async def result(self):
                raw = native.result()
                return json.loads(str(raw)) if raw is not None else None
            async def take(self):
                raw = native.take()
                return json.loads(str(raw)) if raw is not None else None
            async def deliver(self, value): native.deliver(json.dumps(value))
        try:
            native.begin(self.assets.url, json.dumps(request))
            return await serve_driver(Driver(), request, before_request)
        finally:
            native.close()

    def close(self):
        if self.assets is not None:
            self.assets.close()
            self.assets = None
