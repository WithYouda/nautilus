// This ordinary dedicated Worker is the only place that runs learning code.
'use strict';
self.onmessage = async ({data: request}) => {
  self.onmessage = null;
  const send = self.postMessage.bind(self);
  try {
    const runtime = new URL('runtime/', request.assetBase).href;
    const {loadPyodide} = await import(runtime + 'pyodide.mjs');
    const py = await loadPyodide({indexURL: runtime});
    await py.loadPackage(['numpy', 'pandas', 'matplotlib']);
    const response = await fetch(new URL('execute.py', request.assetBase), {credentials: 'omit'});
    if (!response.ok) throw new Error('wrapper unavailable');
    const wrapper = await response.text();
    const globals = py.toPy({_request_json: JSON.stringify({code: request.code,
      stdin: request.stdin, max_output_bytes: request.max_output_bytes})});
    let result;
    try {
      const encoded = py.runPython(wrapper + '\n_execute_json(_request_json)', {globals});
      result = JSON.parse(encoded);
    } finally {
      globals.destroy();
    }
    send({type: 'result', result});
  } catch {
    send({type: 'result', result: {exit_code: 1, stdout: '',
      stderr: 'Python 执行器未能完成本次运行。', figures: []}});
  }
};
