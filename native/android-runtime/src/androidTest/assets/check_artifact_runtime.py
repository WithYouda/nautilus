"""Device-only assertions through the same private binding as ordinary App generation."""
import asyncio
import hashlib
import json
from app.android_artifact_checker import AndroidArtifactChecker

async def run():
    host = AndroidArtifactChecker(context)
    spec = json.loads(fixture)
    async def grade(value, steps, initial=None):
        code = json.dumps(value, ensure_ascii=False)
        digest = hashlib.sha256(code.encode()).hexdigest()
        result = await host.check(dict(contract='interaction/1', candidate=code, checks=steps, initial=initial,
                                  parent_digest=digest, parent_spec=value), digest, digest)
        return {key: value for key, value in result.items() if key not in ('parent_digest','candidate_digest','contract')}
    def text(value):
        return dict(op='text',selector='#cell',value=value)
    false_claim = await grade(spec,[text('BLACK')])
    touched = await grade(spec,[text('EMPTY'),dict(op='click',selector='#cell'),text('BLACK'),dict(op='reload'),text('BLACK')])
    entry = dict(spec, html='<div style="height:1200px"></div><textarea id="note"></textarea>', jsFunctions='', jsExpressions=[])
    filled = await grade(entry,[dict(op='fill',selector='#note',value='手机 입력'),dict(op='reload'),
                                dict(op='value',selector='#note',value='手机 입력')])
    forged = dict(entry, jsFunctions="function fake(){window.Websandbox.connection.remote.saveState({state:null,controls:[{key:'id:note',value:'pretend'}]});}", jsExpressions=["fake()"])
    fake_value = await grade(forged,[dict(op='value',selector='#note',value='pretend')])
    # Cancel once the private process actually exists. A new successful verdict
    # must come from the next binding, not from the canceled operation.
    manager = context.getSystemService("activity")
    process_name = str(context.getPackageName()) + ":artifactcheck"
    def verifier_pid():
        processes = manager.getRunningAppProcesses()
        if processes is not None:
            for index in range(processes.size()):
                process = processes.get(index)
                if str(process.processName) == process_name:
                    return process.pid
        return None
    async def wait_pid(condition):
        async with asyncio.timeout(8):
            while not condition():
                await asyncio.sleep(.05)
    await wait_pid(lambda: verifier_pid() is None)
    pending = asyncio.create_task(grade(spec, [text('never')]))
    await wait_pid(verifier_pid)
    old_pid = verifier_pid()
    await asyncio.sleep(.25)
    pending.cancel()
    try:
        await pending
        raise AssertionError('Canceled verification returned a verdict')
    except asyncio.CancelledError:
        pass
    await wait_pid(lambda: verifier_pid() != old_pid)
    next_check = await grade(spec, [text('EMPTY')])
    return dict(false_claim=false_claim,touched=touched,filled=filled,fake_value=fake_value,
                canceled_process_gone=True,next_check_passed=next_check['passed'])

async def network():
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    reached = []
    class Endpoint(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_GET(self):
            reached.append(True)
            self.send_response(200)
            self.end_headers()
    with ThreadingHTTPServer(('127.0.0.1', 0), Endpoint) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f'http://127.0.0.1:{server.server_port}/untrusted'
            spec = dict(version=2, initialHeight=160, css='', html='<output id="out">pending</output>',
                        jsFunctions="""async function probe(url) {
                          let escapes = false;
                          try { escapes = !!window.parent.document; } catch {}
                          new Image().src = url;
                          try { await fetch(url); escapes = true; } catch {}
                          document.querySelector('#out').textContent = escapes ? 'open' : 'isolated';
                        }""", jsExpressions=['probe(' + json.dumps(url) + ')'])
            code = json.dumps(spec)
            digest = hashlib.sha256(code.encode()).hexdigest()
            verdict = await AndroidArtifactChecker(context).check(dict(contract='interaction/1', candidate=code,
                checks=[dict(op='text',selector='#out',value='isolated')], initial=None,
                parent_digest=digest, parent_spec=spec), digest, digest)
            return dict(passed=verdict['passed'] and not reached, requests_received=len(reached), verdict=verdict['passed'])
        finally:
            server.shutdown()
            thread.join()

async def repair():
    host = AndroidArtifactChecker(context)
    source = str(fixture).strip()
    parent = hashlib.sha256(source.encode()).hexdigest()
    checks = [{'op':'click','selector':'#next'}, {'op':'text','selector':'#position','value':'x = 1，y = 1'},
              {'op':'reload'}, {'op':'click','selector':'#next'}, {'op':'text','selector':'#position','value':'x = 2，y = 4'}]
    async def verify(code, original):
        return await host.check(dict(contract='interaction/1', candidate=code, checks=checks,
            parent_spec=json.loads(source), parent_digest=parent, initial=None, inspect_original=original, locate_source=original),
            parent, hashlib.sha256(code.encode()).hexdigest())
    broken = await verify(source, True)
    fixed = await verify(source.replace('saved ? saved.visited : []', 'saved?.visited ?? []'), False)
    reproduced = broken.get('failed_step') in ('4.click','5.text') and all(w in broken.get('detail','') for w in ('TypeError','push'))
    location = broken.get('source_location') or {}
    located = (location.get('field'), location.get('line'), location.get('column')) == ('jsFunctions',16,61)
    return {'passed':not broken['passed'] and reproduced and located and fixed['passed'],'original':broken,'reference_fix':fixed}

async def ranges():
    host = AndroidArtifactChecker(context)
    spec = dict(json.loads(fixture), css='#ruler{width:200px;height:16px}#bar{height:12px;background:#258}',
                html='<input type="range" min="0" max="4" step="1" id="v"><div id="ruler"><div id="bar"></div></div><output id="events"></output>',
                jsFunctions="""function start(){
                  const v=document.querySelector('#v'), bar=document.querySelector('#bar'), o=document.querySelector('#events');
                  let last=window.nautilusState.read()?.v ?? 2;
                  v.value=last; bar.style.width=last*25+'%';
                  v.oninput=()=>{ last=Number(v.value); bar.style.width=last*25+'%'; window.nautilusState.write({v:last}); };
                  v.onchange=()=>{ o.textContent=last+'/'+v.value; };
                }""", jsExpressions=['start()'])
    steps = [{'op':'fill','selector':'#v','value':'4'}, {'op':'text','selector':'#events','value':'4/4'},
             {'op':'horizontal_span','selector':'#bar','relative_to':'#ruler','start':0,'end':1},
             {'op':'fill','selector':'#v','value':'1'}, {'op':'text','selector':'#events','value':'1/1'},
             {'op':'horizontal_span','selector':'#bar','relative_to':'#ruler','start':0,'end':.25}]
    async def verify(source):
        code = json.dumps(source,ensure_ascii=False)
        h = hashlib.sha256(code.encode()).hexdigest()
        return await host.check(dict(contract='interaction/1',candidate=code,checks=steps,parent_digest=None,
            parent_spec=None,initial=None),None,h)
    correct = await verify(spec)
    # The work cannot obtain a passing receipt by reporting its own bounds.
    spoof = dict(spec, css=spec['css']+'#bar{transform:translateX(40px)}',
                 jsFunctions=spec['jsFunctions']+";Element.prototype.getBoundingClientRect=()=>({x:0,width:200,height:12})")
    wrong = await verify(spoof)
    return {'passed':correct['passed'] and not wrong['passed'] and wrong.get('failed_step')=='3.horizontal_span'
            and '横向起止比例' in wrong.get('detail',''),'correct':correct,'shifted':wrong}

async def noarchive():
    from android_artifact_view import check
    class WithoutArchive:
        def snapshot(self):
            raise OSError("archive unavailable in this test")
        def __getattr__(self, name):
            return getattr(test_view, name)
    def grade(steps):
        request = dict(contract='interaction/1', candidate=str(fixture), parent_digest=None,
                       parent_spec=None, initial=None, checks=steps)
        return json.loads(check(WithoutArchive(), json.dumps(request)))
    initial = {'op': 'text', 'selector': '#cell', 'value': 'EMPTY'}
    black = {**initial, 'value': 'BLACK'}
    wrong = grade([black])
    good = grade([initial, {'op':'click', 'selector':'#cell'}, black, {'op':'reload'}, black])
    return {'passed': good['passed'] and not wrong['passed'] and wrong['failed_step']=='1.text',
            'moves':good, 'wrong':wrong}

cases = {'noarchive':noarchive, 'network':network, 'repair':repair, 'archive':run, 'range':ranges}
report = json.dumps(asyncio.run(cases[str(check_name)]()),ensure_ascii=False)
