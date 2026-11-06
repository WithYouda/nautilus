import type { GenerativeSpec } from './interactive-learning';

export type WidgetControl = { key: string; value: string; checked?: boolean };
export type WidgetState = { state: unknown; controls: WidgetControl[] };
const scriptJSON = (value: unknown) => JSON.stringify(value).replace(/</g, '\\u003c').replace(/\u2028/g, '\\u2028').replace(/\u2029/g, '\\u2029');
const moduleFiles: Record<string, string> = {
  three: 'three', 'three/addons/controls/OrbitControls.js': 'orbit-controls',
  'three/examples/jsm/controls/OrbitControls.js': 'orbit-controls',
  d3: 'd3', 'chart.js': 'chart-js', 'chart.js/auto': 'chart-js', gsap: 'gsap',
};
const sourceCache = new Map<string, Promise<string>>();

export async function frameHead(spec: GenerativeSpec, saved: WidgetState): Promise<string> {
  const code = `${spec.html}\n${spec.jsFunctions}\n${spec.jsExpressions.join('\n')}`;
  const modules: Record<string, string> = {};
  await Promise.all(Object.entries(moduleFiles).filter(([name]) => code.includes(name)).map(async ([name, file]) => {
    let request = sourceCache.get(file);
    if (!request) {
      request = fetch(`/generative-libraries/${file}.js`).then(response => {
        if (!response.ok) throw new Error('可视化组件暂时无法加载');
        return response.text();
      }).catch(error => { sourceCache.delete(file); throw error; });
      sourceCache.set(file, request);
    }
    modules[name] = await request;
  }));
  return `<script>(${FRAME_BRIDGE})(${scriptJSON(saved)},${scriptJSON(modules)})</script>`;
}

// Platform glue only. Rendering, script ordering, morphing and sizing remain
// OpenIntelligentUI/Websandbox code. State lives in Nautilus's existing drafts.
const FRAME_BRIDGE = `function(saved, modules) {
  'use strict';
  const capability=Array.from(crypto.getRandomValues(new Uint32Array(4))).join('-');
  const tellHost=window.parent.postMessage.bind(window.parent);
  tellHost({type:'nautilus-widget-gesture-init',capability},'*');
  function trustedAction(event) {
    if(!event.isTrusted || !(event.target instanceof Element) || !event.target.closest('button,[role=button],input[type=button],input[type=submit]'))return;
    if(event.type==='keydown' && !['Enter',' '].includes(event.key))return;
    tellHost({type:'nautilus-widget-gesture',capability},'*');
  }
  window.addEventListener('pointerdown',trustedAction,true);window.addEventListener('keydown',trustedAction,true);
  for (const name of ['RTCPeerConnection','webkitRTCPeerConnection']) {
    try { Object.defineProperty(window, name, {value:undefined, configurable:false}); } catch (_) {}
  }
  const imports = {};
  for (const name of Object.keys(modules)) imports[name] = URL.createObjectURL(new Blob([modules[name]], {type:'text/javascript'}));
  if (Object.keys(imports).length) {
    const map = document.createElement('script'); map.type = 'importmap';
    map.textContent = JSON.stringify({imports}); document.head.appendChild(map);
  }
  const clone = value => JSON.parse(JSON.stringify(value));
  let state = clone(saved.state), restore = saved.controls || [];
  const restored = new WeakSet();
  const controls = () => Array.from(document.querySelectorAll('input:not([type=file]):not([type=password]),textarea,select'));
  const keyFor = (node, i) => node.id ? 'id:'+node.id : node.name ? 'name:'+node.name+':'+i : 'index:'+i;
  const snapshot = () => ({state, controls:controls().map((node,i) => ({key:keyFor(node,i),value:node.value,checked:node.checked}))});
  const remote = () => window.Websandbox && window.Websandbox.connection && window.Websandbox.connection.remote;
  function persist() {
    const api = remote(); if (!api || !api.saveState) return;
    Promise.resolve(api.saveState(snapshot())).catch(() => {});
  }
  Object.defineProperty(window,'nautilusState',{value:Object.freeze({
    read:()=>clone(state),
    write:value=>{ state=JSON.parse(JSON.stringify(value)); persist(); }
  }),configurable:false});
  const editable = node => node instanceof HTMLElement && (node.matches('textarea,[contenteditable=true],[contenteditable=""]') || node instanceof HTMLInputElement && ['text','number','search','email','url','tel'].includes(node.type));
  function focus() { const api=remote(); if(api && api.inputFocus) Promise.resolve(api.inputFocus({active:editable(document.activeElement)})).catch(()=>{}); }
  document.addEventListener('focusin',focus,true);
  document.addEventListener('focusout',()=>setTimeout(focus,0),true);
  document.addEventListener('pointerdown',event=>{if(!editable(event.target)){const api=remote();if(api&&api.inputFocus)Promise.resolve(api.inputFocus({active:false})).catch(()=>{});}},true);
  document.addEventListener('input',persist,true); document.addEventListener('change',persist,true);
  document.addEventListener('submit',event=>event.preventDefault(),true);
  document.addEventListener('click',event=>{if(event.target instanceof Element && event.target.closest('a'))event.preventDefault();},true);
  function restoreControls() {
    controls().forEach((node,i)=>{
      if(restored.has(node))return;const value=restore.find(item=>item.key===keyFor(node,i));if(!value)return;
      restored.add(node);node.value=value.value;if(typeof value.checked==='boolean')node.checked=value.checked;
      node.dispatchEvent(new Event('input',{bubbles:true})); node.dispatchEvent(new Event('change',{bubbles:true}));
    });
  }
  let timer;
  const observer=new MutationObserver(()=>{clearTimeout(timer);timer=setTimeout(restoreControls,40);});
  observer.observe(document.documentElement,{childList:true,subtree:true});
  window.addEventListener('load',restoreControls);setTimeout(restoreControls,80);
  function failed() {const api=remote();if(api&&api.reportError)Promise.resolve(api.reportError({})).catch(()=>{});}
  window.addEventListener('error',failed);window.addEventListener('unhandledrejection',failed);
}`;

export function validWidgetState(value: unknown): value is WidgetState {
  if (!value || typeof value !== 'object' || !('state' in value) || !('controls' in value) || !Array.isArray(value.controls) || value.controls.length > 100) return false;
  try {
    if (new TextEncoder().encode(JSON.stringify(value)).length > 30000) return false;
    return value.controls.every(c => c && typeof c.key === 'string' && c.key.length <= 300 && typeof c.value === 'string'
      && (c.checked === undefined || typeof c.checked === 'boolean'));
  } catch { return false; }
}
