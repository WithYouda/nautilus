"""No paid model or task data: probe native DSH tool listing, dispatch and result delivery on loopback."""
import asyncio,json,os,time,tempfile
from pathlib import Path
from types import SimpleNamespace
from aiohttp import web
from pilot import command, execute, PRODUCTS
from native_events import NativeEvents
from public_terminal_agent import SandboxTerminal

async def main():
    calls, wires, streamed = [], [], []
    async def provider(request):
        body=await request.json()
        trace={'tool_offered':'terminal' in [x.get('name') for x in body.get('tools',[])],
               'protocol_path':request.path,'model':body.get('model')}
        last=body['messages'][-1]['content']
        traces=[x for x in last if isinstance(x,dict) and x.get('type')=='tool_result'] if isinstance(last,list) else []
        trace['result_seen']=bool(traces)
        if traces:
            trace['error']=traces[0].get('is_error',False)
            trace['content']=str(traces[0].get('content'))[:190]
        wires.append(trace)
        use=len(wires)==1
        initial={'type':'tool_use','id':'probe-call','name':'terminal','input':{}} if use else {'type':'text','text':''}
        delta={'type':'input_json_delta','partial_json':'{"command":"pwd"}'} if use else {'type':'text_delta','text':'done'}
        events=[('message_start',{'message':{'id':'probe','type':'message','role':'assistant','model':'deepseek-flash','content':[],
                              'usage':{'input_tokens':30,'output_tokens':0}}}),
                ('content_block_start',{'index':0,'content_block':initial}),
                ('content_block_delta',{'index':0,'delta':delta}),
                ('content_block_stop',{'index':0}),
                ('message_delta',{'delta':{'stop_reason':'tool_use' if use else 'end_turn','stop_sequence':None},'usage':{'output_tokens':5}}),
                ('message_stop',{})]
        data=''.join('event: '+kind+'\ndata: '+json.dumps(dict(type=kind,**value))+'\n\n' for kind,value in events)
        return web.Response(text=data,content_type='text/event-stream')
    app=web.Application();app.router.add_post('/{path:.*}',provider)
    runner=web.AppRunner(app);await runner.setup();site=web.TCPSite(runner,'127.0.0.1',0);await site.start()
    port=site._server.sockets[0].getsockname()[1]
    async def handle(reader,writer):
        msg=json.loads(await reader.readline());calls.append(msg)
        writer.write(json.dumps({'result':'probe-ok'}).encode()+b'\n');await writer.drain();writer.close()
    class Events(NativeEvents):
        def accept(self,e,elapsed):
            if e.get('type') in ('tool_result','tool_call'):
                streamed.append({k:e[k] for k in ('name','toolName','status','type') if k in e})
            super().accept(e,elapsed)
    try:
        with tempfile.TemporaryDirectory(prefix='nautilus-dsh-admission-') as tmp:
            root=Path(tmp);path=root/'terminal.sock'
            os.environ['DEEPSEEK_API_KEY']='local-fixture'
            cli,env,prompt=command('deepseek-harness',PRODUCTS['deepseek-harness'],SimpleNamespace(mcp_python='unused',desktop_trial=None),
                                   root,'Use the terminal to run pwd.',path,'P01',None)
            env.update(DEEPSEEK_BASE_URL=f'http://127.0.0.1:{port}',NAUTILUS_EVAL_SCHEMAS=json.dumps([SandboxTerminal.schema]),
                       NO_PROXY='127.0.0.1,localhost',no_proxy='127.0.0.1,localhost')
            server=await asyncio.start_unix_server(handle,path=path)
            async with server:
                e=Events('deepseek-harness'); start=time.monotonic();code,diag=await execute(cli,env,prompt,root,e,start+35,start)
            print(json.dumps({'code':code,'wires':wires,'socket_calls':calls,'events':streamed,'error':e.error[:100]},ensure_ascii=False))
    finally:
        await runner.cleanup()
if __name__ == '__main__':
    asyncio.run(main())
