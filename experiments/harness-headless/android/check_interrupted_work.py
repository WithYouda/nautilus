"""N11 on the named test AVD, using a temporary synthetic conversation/provider only.

Run on the ADB server host. For --live the official DeepSeek credential arrives
on stdin, is used only by the loopback relay, and never enters the device.
"""
import argparse
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import hashlib
import json
from pathlib import Path
import secrets
import shlex
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from uuid import uuid4

from check_app_recovery import PKG,Device,FIXTURE

PORT=18426
HERE=Path(__file__).resolve().parents[1]
CASE=json.loads((HERE/'evaluation/n11-suite.json').read_text(encoding='utf8'))
WORK='files/business-workspace/runtime/'
INSTRUMENT=PKG+'.test/com.nautilus.runtime.HarnessRecoveryCheck'


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args):return None


class Relay(BaseHTTPRequestHandler):
    def log_message(self,*args):pass

    def do_POST(self):
        if self.path!='/v1/chat/completions' or self.headers.get('Authorization')!='Bearer '+self.server.token:
            self.send_error(403);return
        raw=self.rfile.read(int(self.headers['Content-Length']))
        body=json.loads(raw)
        if body.get('model')!=self.server.model:self.send_error(403);return
        if not body.get('stream'):
            self.send_response(200);self.end_headers()
            self.wfile.write(b'{"choices":[{"message":{"content":"Board"}}]}');return
        last=next((m['content'] for m in reversed(body['messages']) if m['role']=='user'),'')
        if last=='N11 synthetic source':
            delta={'content':'原棋盘\n```open-generative-ui\n'+FIXTURE.read_text(encoding='utf8').strip()+'\n```'}
        else:
            if not any(m.get('content')==CASE['task'] for m in body['messages'] if m['role']=='user'):
                self.send_error(403);return
            outputs=[m for m in body['messages'] if m['role']=='tool']
            ref=self.server.receipt
            recovered=any(ref and ('"receipt":"'+ref+'"') in str(m['content']) and '"passed":true' in str(m['content']) for m in outputs)
            self.server.trace.append({'phase':self.server.phase,'matched_receipt':recovered,
                'offered':[item['function']['name'] for item in body.get('tools',[])],
                'checkpoint_visible':'本轮已持久化并通过当前权限核对的作品进度' in str(last)})
            if self.server.key:
                req=urllib.request.Request('https://api.deepseek.com/v1/chat/completions',data=raw,
                    headers={'Authorization':'Bearer '+self.server.key,'Content-Type':'application/json'})
                try:
                    with urllib.request.build_opener(NoRedirect()).open(req,timeout=120) as response:
                        self.send_response(response.status);self.send_header('Content-Type','text/event-stream');self.end_headers()
                        for line in response:self.wfile.write(line);self.wfile.flush()
                except urllib.error.HTTPError as e:
                    self.send_error(e.code)
                return
            # Deterministic native recovery check without a real provider.
            by_id={m['tool_call_id']:m['content'] for m in outputs}
            if 'read' not in by_id:delta=self.tool('read','artifact_read',{})
            elif 'edit' not in by_id:
                parent=json.loads(by_id['read'])
                delta=self.tool('edit','artifact_edit',{'base_digest':parent['digest'],'edits':[{
                    'field':'jsFunctions','old_string':'moves.pop();','new_string':'moves.splice(-2,2);'}]})
            elif 'verify' not in by_id:
                delta=self.tool('verify','artifact_verify',{'candidate_digest':json.loads(by_id['edit'])['candidate_digest'],
                    'checks':[{'op':'click','selector':'#board button:nth-child(1)'},{'op':'text','selector':'#board button:nth-child(1)','value':'●'}]})
            elif 'commit' not in by_id:
                verdict=json.loads(by_id['verify'])
                selection = {'choice':verdict['choice']} if 'choice' in verdict else {
                    k:verdict[k] for k in ('candidate_digest','receipt')}
                delta=self.tool('commit','artifact_commit',selection)
            else:delta={'content':'棋盘已改为一次退两手。'}
        event=json.dumps({'choices':[{'delta':delta,'finish_reason':'tool_calls' if 'tool_calls' in delta else 'stop'}]})
        self.send_response(200);self.send_header('Content-Type','text/event-stream');self.end_headers()
        self.wfile.write(('data: '+event+'\n\ndata: [DONE]\n\n').encode())

    @staticmethod
    def tool(id_,name,args):
        return {'tool_calls':[{'index':0,'id':id_,'type':'function','function':{'name':name,'arguments':json.dumps(args)}}]}


def read_file(device,name):
    r=subprocess.run([*device.command,'shell','run-as',PKG,'cat',WORK+name],capture_output=True,timeout=10)
    return r.stdout.decode().strip() if not r.returncode else ''


def wait_file(device,name,deadline,proc):
    while time.monotonic()<deadline:
        value=read_file(device,name)
        if value:return value
        if proc.poll() is not None:raise RuntimeError('arming instrumentation exited')
        time.sleep(.35)
    raise TimeoutError(name)


def run(device,args,report):
    if 'Nautilus_S5_Check' not in device.adb('emu','avd','name'):raise ValueError('unexpected emulator')
    with ExitStack() as stack:
        server=stack.enter_context(ThreadingHTTPServer(('127.0.0.1',0),Relay))
        server.key=sys.stdin.readline().strip() if args.live else None
        if args.live and not server.key:raise RuntimeError('missing provider credential')
        server.model='deepseek-flash' if args.live else 'mobile-fixture'
        server.token=secrets.token_urlsafe(32);server.phase='before';server.trace=[];server.receipt=None
        report.update(model=server.model,provider_requests=server.trace)
        threading.Thread(target=server.serve_forever,daemon=True).start();stack.callback(server.shutdown)
        device.adb('reverse','--no-rebind',f'tcp:{PORT}',f'tcp:{server.server_port}')
        stack.callback(device.adb,'reverse','--remove',f'tcp:{PORT}');stack.callback(device.close)
        device.adb('shell','am','force-stop',PKG)
        device.adb('shell','run-as',PKG,'rm','-f',WORK+'n11-armed',WORK+'n11-cut.json',WORK+'n11-candidate.json')
        arm=subprocess.Popen([*device.command,'shell','am','instrument','-w','-e','check','n11-arm',INSTRUMENT],
                             stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        def stop_arm():
            if arm.poll() is None:
                device.adb('shell','am','force-stop',PKG);arm.wait(timeout=15)
        stack.callback(stop_arm)
        wait_file(device,'n11-armed',time.monotonic()+60,arm);device.ready()
        prior=device.api('GET','/api/ai/provider')['provider']
        profile=device.api('POST','/api/ai/providers',{'display_name':'N11 synthetic','model':server.model,
            'api_protocol':'openai_compatible','base_url':f'http://127.0.0.1:{PORT}/v1','api_key':server.token,
            'enabled':True,'is_default':True,'request_timeout_seconds':110})['provider']
        def cleanup():
            device.adb('shell','am','start','-W','-n',PKG+'/com.nautilus.homepreview.MainActivity');device.ready()
            if prior:device.api('POST','/api/ai/providers/'+prior['id']+'/default',{})
            device.api('DELETE','/api/ai/providers/'+profile['id'])
        stack.callback(cleanup)
        cid=device.api('POST','/api/ai/conversations',{'title':'N11 synthetic','context_scope':'independent'})['conversation']['id']
        route='/api/ai/conversations/'+cid+'/messages'
        source=device.api('POST',route,{'content':'N11 synthetic source','client_message_id':str(uuid4())})['run']
        assert device.api('GET','/api/ai/runs/'+source['id']+'/stream',stream=True)['status']=='succeeded'
        payload={'content':CASE['task'],'client_message_id':'n11-cut-'+str(uuid4()),'parent_message_id':source['response_message_id']}
        start=time.monotonic();active=device.api('POST',route,payload)['run'];end=time.monotonic()+CASE['first_wall_seconds']
        while time.monotonic()<end:
            value=read_file(device,'n11-cut.json')
            if value:break
            sql="SELECT status FROM ai_run WHERE id='"+active['id']+"'"
            status=device.adb('shell','run-as '+PKG+' sqlite3 files/business-workspace/nautilus.sqlite3 '+shlex.quote(sql))
            if status in ('failed','succeeded','canceled'):raise RuntimeError('no_boundary:'+status)
            time.sleep(.5)
        else:raise TimeoutError('first phase')
        edge=json.loads(value);assert edge['run']==active['id']
        report['before_wall_seconds']=round(time.monotonic()-start,3)
        server.receipt=edge['receipt'];server.phase='reopen';count=len(server.trace)
        stop_arm();device.adb('shell','am','start','-W','-n',PKG+'/com.nautilus.homepreview.MainActivity');device.ready()
        duplicate=device.api('POST',route,payload)
        assert duplicate['created'] is False and duplicate['run']['id']==active['id']
        assert device.api('GET','/api/ai/runs/'+active['id']+'/stream',stream=True)['kind']=='interrupted'
        assert len(server.trace)==count
        report.update(reopen_requests=0,duplicate_same_run=True)
        before=device.api('GET','/api/ai/conversations/'+cid)['messages']
        server.phase='continued';start=time.monotonic()
        instrument=device.adb('shell','am','instrument','-w','-e','check','n11-resume',INSTRUMENT,timeout=210)
        if 'INSTRUMENTATION_CODE: -1' not in instrument:raise RuntimeError(instrument[-800:])
        result=json.loads(next(l.split('recovery=',1)[1] for l in instrument.splitlines() if 'recovery=' in l))
        device.adb('shell','am','start','-W','-n',PKG+'/com.nautilus.homepreview.MainActivity');device.ready()
        report.update(result,resume_and_mobile_grade_seconds=round(time.monotonic()-start,3))
        assert before==device.api('GET','/api/ai/conversations/'+cid)['messages']
        code=read_file(device,'n11-candidate.json')
        assert hashlib.sha256(code.encode()).hexdigest()==result['candidate_digest']
        args.artifacts.mkdir(parents=True,exist_ok=True);(args.artifacts/(result['candidate_digest']+'.json')).write_text(code,encoding='utf8')
        report.update(original_messages_preserved=True,work_saved=True)
        assert result['browser_passed'] and result['selection_writes']==1


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__);cli.add_argument('--adb',default='adb');cli.add_argument('--serial',required=True)
    cli.add_argument('--live',action='store_true');cli.add_argument('--artifacts',type=Path,required=True);args=cli.parse_args()
    report={'case_id':'N11','device':'Nautilus_S5_Check','live':args.live,'passed':False}
    try:
        run(Device(args.adb,args.serial),args,report);report['passed']=True
    except Exception as e:report.update(error=str(e)[:400])
    print(json.dumps(report,ensure_ascii=False,indent=2))
    raise SystemExit(0 if report['passed'] else 1)
