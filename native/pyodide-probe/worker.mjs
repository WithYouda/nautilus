// Fixed proof jobs only. This is not the product's user-code entry point.
self.onmessage = async ({data: request}) => {
  const violations = [];
  self.addEventListener('securitypolicyviolation', event => violations.push(event.blockedURI));
  try {
    const t0 = performance.now();
    const {loadPyodide} = await import(request.assetOrigin + '/runtime/pyodide.mjs');
    const py = await loadPyodide({indexURL:request.assetOrigin + '/runtime/'});
    self.postMessage({type:'runtime-ready',runtimeMs:performance.now()-t0});
    let stdout = '';
    py.setStdout({batched: text => { if (stdout.length < 16384) stdout += text + '\n'; }});
    if (request.kind === 'loop') {
      self.postMessage({type:'loop-started'});
      py.runPython('while True: pass');
    } else if (request.kind === 'science') {
      await py.loadPackage(['numpy','pandas','matplotlib']);
      stdout = '';
      const source = await (await fetch(request.assetOrigin + '/science.py')).text();
      py.runPython(source);
      const png = py.FS.readFile('/work/chart.png');
      self.postMessage({type:'done',kind:'science',result:JSON.parse(stdout),png:png.buffer,totalMs:performance.now()-t0},[png.buffer]);
    } else if (request.kind === 'ping') {
      self.postMessage({type:'done',kind:'ping',result:{answer:py.runPython('6*7')}});
    } else if (request.kind === 'isolation') {
      py.globals.set('business_url',request.businessURL);
      await py.runPythonAsync(`
import js, json
from pyodide.ffi import to_js
checks = {}
for name, url in [('business',business_url), ('external','https://example.com/nautilus-pyodide-proof')]:
    try:
        await js.fetch(url, to_js({'credentials':'include'}, dict_converter=js.Object.fromEntries))
        checks[name+'_blocked'] = False
    except Exception:
        checks[name+'_blocked'] = True
checks['native_bridge_absent'] = str(js.eval('typeof NautilusDrafts')) == 'undefined' and str(js.eval('typeof NautilusSession')) == 'undefined'
try:
    js.indexedDB.open('nautilus-proof')
    checks['indexeddb_blocked'] = False
except Exception:
    checks['indexeddb_blocked'] = True
print(json.dumps(checks))
`);
      await new Promise(resolve => setTimeout(resolve,30));
      self.postMessage({type:'done',kind:'isolation',result:JSON.parse(stdout),violations});
    }
  } catch (error) {
    self.postMessage({type:'error',error:String(error),stack:error.stack});
  }
};
