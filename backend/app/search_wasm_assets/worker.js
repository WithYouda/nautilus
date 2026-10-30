import {executeSearch} from './engine.js';
let started = false, nextId = 0;
const pending = new Map();
self.onmessage = async ({data}) => {
  if (data.type === 'reply') {
    const item = pending.get(data.id);
    if (item) { pending.delete(data.id); data.error ? item.reject(new Error(data.error)) : item.resolve(data.value); }
    return;
  }
  if (data.type !== 'start' || started) return;
  started = true;
  try {
    const value = await executeSearch(data.request, (url,options) => new Promise((resolve,reject) => {
      const id = ++nextId; pending.set(id,{resolve,reject});
      self.postMessage({type:'fetch',id,url,options});
    }));
    self.postMessage({type:'result',value:{ok:true,value}});
  } catch (error) { self.postMessage({type:'result',value:{ok:false,error:error.message || 'script_error'}}); }
};
