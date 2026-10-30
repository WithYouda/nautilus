// Trusted mailbox. Guest JavaScript is evaluated only by QuickJS in the Worker.
(() => {
  let worker = null, pending = [];
  window.execution = {
    ready: true, result: null,
    start(request) {
      if (worker) return;
      worker = new Worker('/worker.js', {type: 'module'});
      worker.onmessage = ({data}) => {
        if (data.type === 'fetch') pending.push(data);
        else if (data.type === 'result') execution.result = data.value;
      };
      worker.onerror = () => { execution.result = {ok:false,error:'script_error'}; };
      worker.postMessage({type:'start',request});
    },
    take() { return pending.shift() ?? null; },
    deliver(reply) { worker?.postMessage({type:'reply',...reply}); },
    destroy() { worker?.terminate(); worker = null; pending = []; }
  };
})();
