"""Local-only proof server; serves synthetic checks and pinned static runtime files."""
import functools
import json
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

_servers = []
_state = {'private_requests': 0}


def start(root, bind='127.0.0.1'):
    root = Path(root).resolve()

    class Assets(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(root), **kwargs)

        def end_headers(self):
            origin = f'http://127.0.0.1:{self.server.server_port}'
            self.send_header('Access-Control-Allow-Origin', '*')
            self.send_header('Cross-Origin-Resource-Policy', 'cross-origin')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Security-Policy',
                "default-src 'none'; script-src 'unsafe-inline' 'unsafe-eval' 'wasm-unsafe-eval' blob: " + origin +
                "; connect-src " + origin + "; worker-src blob:; img-src data: blob:; "
                "style-src 'unsafe-inline'; frame-src 'none'; base-uri 'none'; form-action 'none'")
            super().end_headers()

        def log_message(self, *args):
            pass

    assets = ThreadingHTTPServer((bind, 0), Assets)

    class Parent(SimpleHTTPRequestHandler):
        def do_GET(self):
            if self.path == '/private':
                _state['private_requests'] += 1
                raw = json.dumps({'synthetic_secret': 'parent-only'}).encode()
            elif self.path == '/state':
                raw = json.dumps(_state).encode()
            elif self.path == '/' or self.path.startswith('/?'):
                raw = (root / 'index.html').read_bytes().replace(
                    b'__ASSET_ORIGIN__', f'http://127.0.0.1:{assets.server_port}'.encode())
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8' if self.path.startswith('/?') or self.path == '/' else 'application/json')
            self.send_header('Content-Length', str(len(raw)))
            self.send_header('Set-Cookie', 'proof_private=synthetic; HttpOnly; SameSite=Lax; Path=/')
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *args):
            pass

    parent = ThreadingHTTPServer((bind, 0), Parent)
    for server in (assets, parent):
        Thread(target=server.serve_forever, daemon=True).start()
        _servers.append(server)
    return f'http://127.0.0.1:{parent.server_port}/'


if __name__ == '__main__':
    import argparse
    import time
    parser = argparse.ArgumentParser()
    parser.add_argument('root')
    parser.add_argument('--bind', default='0.0.0.0')
    args = parser.parse_args()
    print(start(args.root, args.bind), flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        for server in _servers:
            server.shutdown()
