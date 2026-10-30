// sandbox="allow-scripts" deliberately gives this document an opaque origin.
(() => {
  'use strict';
  const protocol = PythonExecutionProtocol;
  const assetBase = new URL('./', location.href).href;
  let worker = null, active = null, blobURL = null;
  function stop() {
    if (worker) { worker.terminate(); worker = null; }
    if (blobURL) { URL.revokeObjectURL(blobURL); blobURL = null; }
  }
  function finish(result, request) {
    if (active !== request) return;
    const checked = protocol.checked(result, request.max_output_bytes);
    stop();
    active = null;
    parent.postMessage({type: 'result', id: request.id, result: checked}, '*');
  }
  window.addEventListener('message', async event => {
    if (event.source !== parent) return;
    const request = event.data;
    if (!request || typeof request !== 'object') return;
    if (request.type === 'cancel') { active = null; stop(); return; }
    if (request.type !== 'start' || active !== null) return;
    if (!Number.isSafeInteger(request.id) || typeof request.code !== 'string'
        || typeof request.stdin !== 'string' || !Number.isSafeInteger(request.max_output_bytes)
        || request.max_output_bytes <= 0) return;
    active = request;
    try {
      const response = await fetch(new URL('worker.js', assetBase), {credentials: 'omit'});
      if (!response.ok) throw new Error('worker unavailable');
      const source = await response.text();
      if (active !== request) return;
      blobURL = URL.createObjectURL(new Blob([source], {type: 'text/javascript'}));
      worker = new Worker(blobURL);
      worker.onmessage = ({data}) => {
        // No event name, script, URL, or arbitrary object is forwarded to a host.
        if (data && typeof data === 'object' && data.type === 'result') finish(data.result, request);
      };
      worker.onerror = () => finish(protocol.failure('Python 执行器未能完成本次运行。'), request);
      worker.onmessageerror = () => finish(protocol.failure('Python 执行器返回了无效结果。'), request);
      worker.postMessage({code: request.code, stdin: request.stdin,
        max_output_bytes: request.max_output_bytes, assetBase});
    } catch {
      finish(protocol.failure('Python 执行器无法启动。'), request);
    }
  });
  window.addEventListener('pagehide', () => { active = null; stop(); });
  parent.postMessage({type: 'ready'}, '*');
})();
