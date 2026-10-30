// This document has an opaque origin. Its worker inherits its network CSP.
const checks = {nativeBridgeAbsent: typeof NautilusDrafts === 'undefined' && typeof NautilusSession === 'undefined'};
try { void parent.document; checks.parentDocumentBlocked = false; } catch { checks.parentDocumentBlocked = true; }
try { void localStorage.length; checks.storageBlocked = false; } catch { checks.storageBlocked = true; }
let worker = null;
let activeId = 0;
const send = message => parent.postMessage(message, '*');
window.addEventListener('message', async event => {
  if (event.source !== parent) return;
  const request = event.data;
  if (request.kind === 'cancel') {
    if (worker) { worker.terminate(); worker = null; }
    send({type:'cancelled',id:activeId});
    activeId = 0;
    return;
  }
  if (!['science','isolation','loop','ping'].includes(request.kind)) return;
  if (worker) worker.terminate();
  activeId = request.id;
  const source = await (await fetch(request.assetOrigin + '/worker.mjs')).text();
  if (activeId !== request.id) return;
  const url = URL.createObjectURL(new Blob([source], {type:'text/javascript'}));
  worker = new Worker(url);
  worker.onmessage = event => {
    URL.revokeObjectURL(url);
    const value = {...event.data,id:request.id};
    if (value.png) parent.postMessage(value,'*',[value.png]); else send(value);
  };
  worker.onerror = error => send({type:'error',id:request.id,error:error.message || 'Worker failed to load'});
  worker.postMessage(request);
});
send({type:'frame-ready',checks});
