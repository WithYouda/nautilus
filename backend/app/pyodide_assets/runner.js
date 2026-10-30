// This static page has no application/native bridge, credentials, or user data.
(() => {
  'use strict';
  const protocol = PythonExecutionProtocol;
  let frame = null, serial = 0, active = null;
  const execution = {
    ready: false,
    result: null,
    start(request) {
      if (active !== null || !this.ready) return false;
      this.result = null;
      if (!request || typeof request.code !== 'string' || typeof request.stdin !== 'string'
          || !Number.isSafeInteger(request.max_output_bytes) || request.max_output_bytes <= 0) {
        this.result = protocol.failure('Python 执行请求无效。');
        return false;
      }
      const id = ++serial;
      active = {id, maximum: request.max_output_bytes};
      frame.contentWindow.postMessage({type: 'start', id, code: request.code,
        stdin: request.stdin, max_output_bytes: request.max_output_bytes}, '*');
      return true;
    },
    cancel() {
      active = null;
      this.result = protocol.failure('Python 运行已取消。');
      removeFrame();
    },
    destroy() {
      active = null;
      removeFrame();
    },
  };
  window.execution = execution;

  function removeFrame() {
    execution.ready = false;
    if (frame) {
      // Terminating the root worker also terminates any nested worker it made.
      frame.contentWindow.postMessage({type: 'cancel'}, '*');
      frame.remove();
      frame = null;
    }
  }
  window.addEventListener('message', event => {
    if (!frame || event.source !== frame.contentWindow) return;
    const message = event.data;
    if (!message || typeof message !== 'object') return;
    if (message.type === 'ready' && active === null) {
      execution.ready = true;
      return;
    }
    if (message.type !== 'result' || !active || message.id !== active.id) return;
    execution.result = protocol.checked(message.result, active.maximum);
    active = null;
    removeFrame();
  });
  frame = document.createElement('iframe');
  frame.hidden = true;
  frame.sandbox = 'allow-scripts';
  frame.src = new URL('frame.html', location.href).href;
  document.body.append(frame);
})();
