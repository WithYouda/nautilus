"""Check the public continuation endpoint after process death in the isolated Android app.

Run on the ADB server host; this uses a synthetic loopback model and never the
formal app package. Requires the current harnesscheck debug APK.
"""
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import argparse
import json
import threading
from check_app_recovery import Device,PKG
class Model(BaseHTTPRequestHandler):
 def log_message(self,*args):pass
 def do_POST(self):
  body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
  if not body.get('stream'):
   self.send_response(200);self.end_headers();self.wfile.write(b'{"choices":[{"message":{"content":"Recovery fixture"}}]}');return
  self.server.calls+=1
  if not self.server.resume:
   self.server.pending.set();self.server.release.wait(45)
  raw=json.dumps({'choices':[{'delta':{'content':'Android continued answer'},'finish_reason':'stop'}]})
  self.send_response(200);self.send_header('Content-Type','text/event-stream');self.end_headers()
  try:self.wfile.write(('data: '+raw+'\n\ndata: [DONE]\n\n').encode())
  except ConnectionError:pass

def run(d, resume_conversation=None):
 assert 'Nautilus_S5_Check' in d.adb('emu','avd','name')
 with ExitStack() as stack:
  s=stack.enter_context(ThreadingHTTPServer(('127.0.0.1',0),Model));s.calls=0;s.resume=bool(resume_conversation)
  s.pending=threading.Event();s.release=threading.Event()
  threading.Thread(target=s.serve_forever,daemon=True).start();stack.callback(s.shutdown);stack.callback(s.release.set)
  port='18427';d.adb('reverse','tcp:'+port,'tcp:'+str(s.server_port));stack.callback(d.adb,'reverse','--remove','tcp:'+port);stack.callback(d.close)
  launch=('shell','am','start','-S','-W','-n',PKG+'/com.nautilus.homepreview.MainActivity')
  d.adb('shell','pm','grant',PKG,'android.permission.POST_NOTIFICATIONS')
  d.adb(*launch);d.ready()
  if not resume_conversation:
   d.api('PUT','/api/ai/provider',{'display_name':'H4 synthetic','model':'h4-fixture','api_key':'fixture-only','base_url':'http://127.0.0.1:'+port+'/v1','enabled':True,'api_protocol':'openai_compatible','request_timeout_seconds':90})
   cid=d.api('POST','/api/ai/conversations',{'title':'H4 public continuation','context_scope':'independent'})['conversation']['id']
   path='/api/ai/conversations/'+cid
   first=d.api('POST',path+'/messages',{'content':'Continue after process death','client_message_id':'h4-public-continue','search':{'mode':'off'}})['run']
   assert s.pending.wait(25)
   d.adb('shell','am','force-stop',PKG);s.release.set();s.resume=True
  else:
   cid=resume_conversation
   path='/api/ai/conversations/'+cid
   first=d.api('GET',path)['active_run']
   assert first, 'Expected the interrupted synthetic run to await reconciliation'
  before=0 if resume_conversation else 1
  d.adb(*launch);d.ready()
  end=d.api('GET','/api/ai/runs/'+first['id']+'/stream',stream=True)
  assert end['kind']=='interrupted' and s.calls==before
  detail=d.api('GET',path);old=next(m for m in detail['messages'] if m['id']==first['response_message_id']);assert old['can_continue']
  continued=d.api('POST',path+'/messages/'+old['id']+'/continue')['run']
  end=d.api('GET','/api/ai/runs/'+continued['id']+'/stream',stream=True);assert end['status']=='succeeded',end
  detail=d.api('GET',path);answers=[m for m in detail['messages'] if m['role']=='assistant']
  assert len(answers)==2
  prior=next(m for m in answers if m['id']==old['id']);new=next(m for m in answers if m['id']==continued['response_message_id'])
  assert all(prior[k]==old[k] for k in ('content','status','updated_at'))
  assert new['content']=='Android continued answer' and new['parent_message_id']==old['parent_message_id'] and s.calls==before+1
  repeated=d.api('POST',path+'/messages/'+old['id']+'/continue');assert not repeated['created'] and repeated['run']['id']==continued['id'] and s.calls==before+1
  # Foreground restart restores the saved versions without another model call.
  d.adb('shell','am','force-stop',PKG);d.adb(*launch);d.ready()
  detail=d.api('GET',path);assert len([m for m in detail['messages'] if m['role']=='assistant'])==2 and s.calls==before+1
  return {'passed':True,'version':37,'new_answer_version':True,'old_answer_preserved':True,'reopen_requests':0,'continuation_requests':1,'idempotent':True,'second_restart_retains_versions':True,'trial_kind':'synthetic isolated Android package','resumed_same_fixture':bool(resume_conversation)}
if __name__ == '__main__':
 parser=argparse.ArgumentParser(description=__doc__)
 parser.add_argument('--adb',default='adb')
 parser.add_argument('--serial',required=True)
 parser.add_argument('--resume-conversation',help='Continue the same synthetic checkpoint after a host readiness failure')
 args=parser.parse_args()
 print(json.dumps(run(Device(args.adb,args.serial),args.resume_conversation),ensure_ascii=False,indent=2))
