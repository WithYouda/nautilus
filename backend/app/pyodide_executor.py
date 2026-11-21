"""Static offline runtime and platform drivers; no business routes or credentials."""
import asyncio
import json
import importlib.util
import mimetypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import urlsplit

from .content_resources import available_memory, ensure_capacity

LIBRARIES = ['Python 3.14.2', 'NumPy 2.4.6', 'pandas 3.0.2', 'Matplotlib 3.10.8']


class PyodideAssets:
    def __init__(self, runtime):
        self.runtime = Path(runtime)
        self.server = None

    def start(self):
        assets = Path(__file__).with_name('pyodide_assets')
        files = {('/' + p.name): p for p in assets.iterdir() if p.suffix in ('.html', '.js', '.py')}
        manifest = json.loads((assets / 'runtime-manifest.json').read_text())
        files.update({('/runtime/' + item['file']): self.runtime / item['file'] for item in manifest['files']})
        if not all(path.is_file() for path in files.values()):
            raise RuntimeError('Python运行库未安装完整。')
        class Static(BaseHTTPRequestHandler):
            def do_GET(self):
                path = urlsplit(self.path).path
                target = files.get(path)
                if target is None:
                    self.send_error(404)
                    return
                origin = f'http://127.0.0.1:{self.server.server_port}'
                frame = "frame-src 'self';" if path == '/runner.html' else "frame-src 'none';"
                self.send_response(200)
                self.send_header('Content-Type', ({'.js':'text/javascript', '.mjs':'text/javascript', '.wasm':'application/wasm'}.get(target.suffix) or mimetypes.guess_type(target.name)[0] or 'application/octet-stream'))
                self.send_header('Content-Length', str(target.stat().st_size))
                self.send_header('Access-Control-Allow-Origin', '*')
                self.send_header('Cross-Origin-Resource-Policy', 'cross-origin')
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.send_header('Content-Security-Policy',
                    "default-src 'none'; script-src 'unsafe-eval' 'wasm-unsafe-eval' blob: " + origin +
                    "; connect-src " + origin + "; worker-src blob:; img-src 'none'; " + frame +
                    " object-src 'none'; base-uri 'none'; form-action 'none';")
                self.end_headers()
                try:
                    with target.open('rb') as source:
                        while chunk := source.read(65536): self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    pass
            def log_message(self, *args): pass
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Static)
        Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f'http://127.0.0.1:{self.server.server_port}/runner.html'
        return self.url

    def close(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None


def payload(code, stdin):
    available = available_memory()
    if available is None or available <= 0:
        raise RuntimeError('无法读取本机可用内存。')
    ensure_capacity(len(code.encode()) + len(stdin.encode()))
    return dict(code=code, stdin=stdin, max_output_bytes=available // 8)


class AndroidPyodideExecutor:
    def __init__(self, runtime, prepare=None):
        self.assets = PyodideAssets(runtime)
        self._prepare = prepare

    def _runner_url(self):
        if self.assets.server is None:
            if self._prepare is not None:
                self._prepare()
            self.assets.start()
        return self.assets.url

    async def info(self):
        self._runner_url()
        return dict(available=True, libraries=LIBRARIES, image='pyodide-314.0.7', memory_limit=False)

    async def run(self, code, stdin):
        from java import jclass
        driver = jclass('com.nautilus.pythonprobe.LocalRuntimeService').pythonExecutor()
        try:
            driver.begin(self._runner_url(), json.dumps(payload(code, stdin)))
            while True:
                raw = driver.result()
                if raw is not None:
                    ensure_capacity(len(raw.encode()))
                    return json.loads(raw)
                await asyncio.sleep(.1)
        finally:
            driver.close()

    def close(self):
        self.assets.close()


class BrowserPyodideExecutor:
    """Desktop browser host for the same assets. Browser installed by its host."""
    def __init__(self, runtime, executable):
        self.assets = PyodideAssets(runtime)
        self.url = self.assets.start()
        self.executable = executable

    async def info(self):
        return dict(available=Path(self.executable).is_file() and importlib.util.find_spec('playwright') is not None, libraries=LIBRARIES,
                    image='pyodide-314.0.7', memory_limit=False)

    async def run(self, code, stdin):
        from playwright.async_api import async_playwright
        async with async_playwright() as play:
            browser = await play.chromium.launch(executable_path=self.executable, headless=True)
            try:
                page = await browser.new_page()
                await page.goto(self.url)
                await page.wait_for_function('window.execution?.ready')
                await page.evaluate('p=>execution.start(p)', payload(code, stdin))
                await page.wait_for_function('execution.result !== null', timeout=0)
                raw = await page.evaluate('JSON.stringify(execution.result)')
                ensure_capacity(len(raw.encode()))
                return json.loads(raw)
            finally:
                await browser.close()

    def close(self):
        self.assets.close()
