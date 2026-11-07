"""Exercise real process death and explicit replay on the isolated Android app.

Run on the ADB server host after installing the harnesscheck debug and
instrumentation APKs. Only the synthetic package and a loopback fixture
provider are used. The ordinary Android release has no instrumentation entry.
"""
import argparse
from contextlib import ExitStack
from http.cookiejar import CookieJar
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import shlex
import subprocess
import threading
import time
import urllib.request
from uuid import uuid4

PKG = 'com.nautilus.homepreview.harnesscheck'
FIXTURE = Path(__file__).resolve().parents[3] / 'examples/interactive-learning/generated-input-check.json'
GUEST_PORT = 18425


class Model(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def tool_call(self, call_id, name, args):
        return {'tool_calls':[{'index':0,'id':call_id,'type':'function','function':{
            'name':name,'arguments':json.dumps(args)}}]}

    def window_turn(self, body, user, results):
        if not results:
            return self.tool_call('read-current','artifact_read',{})
        if len(results)==1:
            parent=results[0]
            assert parent['spec']['version']==2 and 'ANDROID_WINDOW_STAMP_2A' in parent['spec']['jsFunctions']
            return self.tool_call('inspect-current','artifact_inspect',{'parent_digest':parent['digest'],
                'checks':[{'op':'text','selector':'.board-lab h3','value':'棋盘探索'}]})
        ref=results[0]['read_full_result']
        assert ref['call_id']=='read-current' and results[1]['passed']
        assert 'ANDROID_WINDOW_STAMP_2A' not in str(results[0])
        if 'crash-after-window' in user:
            self.server.projected_before_death=True
            self.server.pending.set()
            self.server.release.wait(90)
        if len(results)==2:
            return self.tool_call('recall-current','harness_recall',{'step':ref['step'],'call_id':ref['call_id'],
                'match':'ANDROID_WINDOW_STAMP_2A'})
        assert any('ANDROID_WINDOW_STAMP_2A' in item for item in results[2]['excerpts'])
        self.server.excerpt_restored=True
        return {'content':'Read the current board on Android.'}

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if not body.get('stream'):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"choices":[{"message":{"content":"Board"}}]}')
            return
        self.server.requests += 1
        results = [json.loads(m['content']) for m in body['messages'] if m.get('role') == 'tool']
        user = next(m['content'] for m in reversed(body['messages']) if m['role'] == 'user')
        if (self.server.window and len(results)==2 and 'spec' in results[0]
                and results[1].get('passed') and 'crash-after-window' in user):
            self.server.capacity_rejections += 1
            self.send_response(400)
            self.send_header('Content-Type','application/json')
            self.end_headers()
            self.wfile.write(b'{"error":{"code":"context_length_exceeded"}}')
            return
        if self.server.window and (results or any(t['function']['name']=='artifact_read' for t in body.get('tools',[]))):
            delta=self.window_turn(body,user,results)
        elif results:
            assert results[-1]['spec']['version'] == 2
            if 'crash-after-read' in user:
                self.server.pending.set()
                self.server.release.wait(60)
            delta = {'content': 'Read the current board on Android.'}
        elif any(t['function']['name'] == 'artifact_read' for t in body.get('tools', [])):
            delta = {'tool_calls': [{'index': 0, 'id': 'read-current', 'type': 'function',
                                     'function': {'name': 'artifact_read', 'arguments': '{}'}}]}
        else:
            board = FIXTURE.read_text(encoding='utf8').strip()
            if self.server.window:
                spec = json.loads(board)
                spec['jsFunctions'] += '\n/* ' + ' '.join(f'SAMPLE-{i:04d}' for i in range(3600)) + ' ANDROID_WINDOW_STAMP_2A */'
                board = json.dumps(spec,ensure_ascii=False)
            delta = {'content': '初始棋盘\n```open-generative-ui\n' + board + '\n```'}
        finish = 'tool_calls' if 'tool_calls' in delta else 'stop'
        event = json.dumps({'choices': [{'delta': delta, 'finish_reason': finish}]})
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.end_headers()
        try:
            self.wfile.write(('data: ' + event + '\n\ndata: [DONE]\n\n').encode())
        except ConnectionError:
            pass  # The crash step intentionally terminates the requesting app.


class Device:
    def __init__(self, adb, serial):
        self.command = [adb, '-s', serial]
        self.port = None

    def adb(self, *args, timeout=30):
        return subprocess.check_output([*self.command, *args], timeout=timeout).decode().strip()

    def connect(self):
        target = self.adb('shell', 'run-as', PKG, 'cat', 'files/business-workspace/runtime/local-port')
        if self.port is None:
            self.port = self.adb('forward', 'tcp:0', 'tcp:' + target)
        else:
            self.adb('forward', 'tcp:' + self.port, 'tcp:' + target)
        self.http = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(CookieJar()))
        token = self.adb('shell', 'run-as', PKG, 'cat', 'files/business-workspace/runtime/access-token')
        self.api('POST', '/api/auth/authorize', {'access_token': token})

    def ready(self):
        deadline = time.monotonic() + 35
        while time.monotonic() < deadline:
            try:
                self.connect()
                return
            except (OSError, subprocess.SubprocessError):
                time.sleep(.3)
        raise RuntimeError('Isolated app did not start')

    def api(self, method, path, data=None, stream=False):
        body = None if data is None else json.dumps(data).encode()
        req = urllib.request.Request('http://127.0.0.1:' + self.port + path, data=body, method=method,
                                     headers={'Content-Type': 'application/json'})
        with self.http.open(req, timeout=70) as response:
            if response.status == 204:
                return None
            if stream:
                frames = [json.loads(line[6:]) for line in response if line.startswith(b'data: ')]
                return frames[-1]
            return json.load(response)

    def close(self):
        if self.port:
            self.adb('forward', '--remove', 'tcp:' + self.port)


def check(device, window=False):
    with ExitStack() as stack:
        server = stack.enter_context(ThreadingHTTPServer(('127.0.0.1', 0), Model))
        server.window = window
        server.projected_before_death = server.excerpt_restored = False
        server.requests = server.capacity_rejections = 0
        server.pending, server.release = threading.Event(), threading.Event()
        threading.Thread(target=server.serve_forever, daemon=True).start()
        stack.callback(server.shutdown)
        stack.callback(server.release.set)
        device.adb('reverse', '--no-rebind', f'tcp:{GUEST_PORT}', f'tcp:{server.server_port}')
        stack.callback(device.adb, 'reverse', '--remove', f'tcp:{GUEST_PORT}')
        stack.callback(device.close)
        device.adb('shell', 'pm', 'grant', PKG, 'android.permission.POST_NOTIFICATIONS')
        launch = ('shell', 'am', 'start', '-S', '-W', '-n', PKG + '/com.nautilus.homepreview.MainActivity')
        device.adb(*launch)
        device.ready()
        device.api('PUT', '/api/ai/provider', {'display_name': 'Android harness fixture', 'model': 'mobile-fixture',
                   'api_key': 'fixture-only', 'base_url': f'http://127.0.0.1:{GUEST_PORT}/v1', 'enabled': True,
                   'api_protocol': 'openai_compatible', 'request_timeout_seconds': 90})
        cid = device.api('POST', '/api/ai/conversations', {'title': 'Android recovery fixture',
                         'context_scope': 'independent'})['conversation']['id']
        path = '/api/ai/conversations/' + cid + '/messages'
        first = device.api('POST', path, {'content': 'make fixture board', 'client_message_id': str(uuid4())})['run']
        assert device.api('GET', '/api/ai/runs/' + first['id'] + '/stream', stream=True)['status'] == 'succeeded'
        payload = {'content': 'crash-after-window' if window else 'crash-after-read', 'parent_message_id': first['response_message_id'],
                   'client_message_id': str(uuid4())}
        run = device.api('POST', path, payload)['run']
        assert server.pending.wait(25), 'Tool result did not reach the model'
        assert 'libharness_runner' in device.adb('shell', 'ps', '-A', '-o', 'NAME')
        count = server.requests
        device.adb('shell', 'am', 'force-stop', PKG)
        server.release.set()
        device.adb(*launch)
        device.ready()
        repeated = device.api('POST', path, payload)
        assert repeated['created'] is False and repeated['run']['id'] == run['id']
        end = device.api('GET', '/api/ai/runs/' + run['id'] + '/stream', stream=True)
        assert end['kind'] == 'interrupted' and server.requests == count
        sql = 'select state,epoch,core_event_count,writer_token is null from learning_harness_run where id='
        sql += "'" + run['id'] + "'"
        state = device.adb('shell', f'run-as {PKG} sqlite3 files/business-workspace/learning.sqlite3 ' + shlex.quote(sql))
        assert state.startswith('interrupted|') and state.endswith('|1')
        result = device.adb('shell', 'am', 'instrument', '-w', PKG + '.test/com.nautilus.runtime.HarnessRecoveryCheck', timeout=100)
        if 'INSTRUMENTATION_CODE: -1' not in result:
            raise RuntimeError(result)
        proof = json.loads(next(line.split('recovery=', 1)[1] for line in result.splitlines() if 'recovery=' in line))
        assert proof['restored'] and server.requests == count + (2 if window else 1)
        if window:
            assert server.projected_before_death and server.excerpt_restored and server.capacity_rejections == 1
            proof.update(projected_before_death=True,exact_excerpt_after_restart=True,capacity_rejections=server.capacity_rejections)
        return {'checkpoint_after_reopen': state, 'model_requests_on_reopen': 0, 'duplicate_same_run': True, **proof}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--adb', default='adb')
    parser.add_argument('--serial', required=True)
    parser.add_argument('--result-window',action='store_true')
    args = parser.parse_args()
    print(json.dumps(check(Device(args.adb, args.serial),args.result_window), ensure_ascii=False, indent=2))
