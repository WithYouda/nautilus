import './styles/settings-subpages.css';
import {InlineChoices} from './SearchSelect';
import { Play } from 'lucide-react';
import { CopyMessageButton } from './LearningRoomLayout';
import { createContext, useContext, useEffect, useRef, useState } from 'react';
import DialogPortal from './DialogPortal';
import { coachKey } from './background-coach-api';
import {getPython,configurePython,getPythonRuns,runPython,cancelPython,type PythonConfig,type PythonOrigin,type PythonRun} from './python-api';
import './PythonCode.css';
export const PythonContext=createContext<PythonOrigin|null>(null);
const active=(r:PythonRun)=>['queued','running'].includes(r.status);
const statusName:Record<string,string>={queued:'等待运行',running:'正在运行',succeeded:'运行完成',failed:'运行失败',timed_out:'运行超时',canceled:'已取消',interrupted:'运行已中断'};
const reasons:Record<string,string>={execution_failed:'运行环境未能返回结果，请重试。',resource_limit:'本次运行超过可用资源，请调整代码或内存预算。',timeout:'已达到本次等待时间，可调整后重试。',disabled:'Python 代码已停用。',source_unavailable:'原回答已不可查看。',restarted:'服务重启中断了这次运行。',service_stopped:'服务停止中断了这次运行。'};

export function PythonSettings(){
 const [value,setValue]=useState<PythonConfig|null>(null),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 useEffect(()=>{void getPython().then(setValue).catch(e=>setError(e.message));},[]);
 const save=async(next:PythonConfig)=>{setBusy(true);setError('');try{setValue(await configurePython(next));}catch(e){setError((e as Error).message);}finally{setBusy(false);}};
 return <section className="python-settings sp-surface sp-subpage sp-stack">
   <div className="sp-sec"><div className="sp-sec-head"><span><b>01</b> // Python 代码</span></div>
     <div className="sp-card"><label className="sp-row">
       <span className="sp-row-main"><span className="sp-row-title is-strong">允许运行 Python 代码</span><span className="sp-row-sub">支持 NumPy、pandas、Matplotlib</span></span>
       <input className="sp-switch" aria-label="允许运行 Python 代码" type="checkbox" checked={value?.enabled ?? false} disabled={!value || busy} onChange={e => value && void save({...value, enabled:e.target.checked})} />
     </label></div>
   </div>
   {value && !value.available && <p role="status">运行环境尚未就绪。</p>}
   {value && <details className="sp-card sp-fold" open><summary>运行预算</summary>
     <div className="python-settings-fields">
       <label className="field"><span>等待时间（秒） · 1–300</span><input aria-label="Python等待时间（秒）" type="number" min={1} max={300} value={value.timeout_seconds} onChange={e=>setValue({...value,timeout_seconds:Number(e.target.value)})}/></label>
       {value.memory_limit !== false && <label className="field"><span>内存</span><InlineChoices label="内存" value={value.memory_mb} onChange={chosen => setValue({...value, memory_mb:Number(chosen) as PythonConfig['memory_mb']})}>
         {[128,256,512,1024].map(m => <option key={m} value={m}>{m} MB</option>)}</InlineChoices></label>}
       <p className="sp-hint">离线独立运行，不读取本机资料。</p>
       <button type="button" className="button button--quiet" disabled={busy || value.timeout_seconds < 1 || value.timeout_seconds > 300} onClick={() => void save(value)}>保存运行预算</button>
     </div>
   </details>}
   {error && <p role="alert">{error}</p>}
 </section>;
}

export function PythonCode({code}:{code:string}){
 const origin=useContext(PythonContext),[open,setOpen]=useState(false);
 return <div className="python-block"><div className="python-block-head"><span>Python</span>{origin&&<button type="button" className="icon-button" aria-label="运行代码" title="运行代码" onClick={()=>setOpen(true)}><Play size={18}/></button>}<CopyMessageButton content={code} label="复制代码" /></div><pre><code className="language-python">{code}</code></pre>{open&&origin&&<PythonDialog origin={origin} initial={code} close={()=>setOpen(false)}/>}</div>;
}

function PythonDialog({origin,initial,close}:{origin:PythonOrigin;initial:string;close:()=>void}){
 const [code,setCode]=useState(initial),[stdin,setStdin]=useState(''),[config,setConfig]=useState<PythonConfig|null>(null),[runs,setRuns]=useState<PythonRun[]>([]),[selected,setSelected]=useState<string|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState(''),[copied,setCopied]=useState(false);
 const panel=useRef<HTMLElement>(null),key=useRef(coachKey()),pending=useRef(false);
 const current=runs.find(r=>r.id===selected)??runs.at(-1),running=runs.find(active);
 useEffect(()=>{
  let gone=false;let timer:number|undefined;const previous=document.activeElement as HTMLElement|null;
  panel.current?.focus();
  const refresh=async()=>{try{const [settings,history]=await Promise.all([getPython(),getPythonRuns(origin)]);if(gone)return;setConfig(settings);setRuns(history);timer=window.setTimeout(refresh,history.some(active)?700:3000);}catch(e){if(!gone){setRuns([]);setSelected(null);setError((e as Error).message);}}};
  void refresh();
  const keyboard=(e:KeyboardEvent)=>{if(e.key==='Escape'){e.stopPropagation();close();}if(e.key==='Tab'&&panel.current){const items=Array.from(panel.current.querySelectorAll<HTMLElement>('button:not(:disabled),textarea,input,select,[tabindex="0"]'));const first=items[0],last=items.at(-1);if(e.shiftKey&&document.activeElement===first){e.preventDefault();last?.focus();}else if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first?.focus();}}};
  document.addEventListener('keydown',keyboard);
  return()=>{gone=true;window.clearTimeout(timer);document.removeEventListener('keydown',keyboard);previous?.focus();};
 },[origin.kind,origin.id,origin.answer_id]);
 const start=async()=>{if(!config||pending.current)return;pending.current=true;setBusy(true);setError('');try{if(!config.enabled)setConfig(await configurePython({...config,enabled:true}));const result=await runPython(origin,code,stdin,key.current);setRuns(old=>old.some(x=>x.id===result.id)?old:[...old,result]);setSelected(result.id);key.current=coachKey();}catch(e){setError((e as Error).message);}finally{pending.current=false;setBusy(false);}};
 const copy=async()=>{if(!current)return;const text='请帮我分析这次 Python 运行。\n\n```python\n'+current.code+'\n```\n\n运行状态：'+statusName[current.status]+'\n标准输出：\n'+(current.result?.stdout??'')+'\n错误输出：\n'+(current.result?.stderr??'');try{try{if(!navigator.clipboard?.writeText)throw new Error('unavailable');await navigator.clipboard.writeText(text);}catch{const input=document.createElement('textarea');input.value=text;input.style.cssText='position:fixed;left:-9999px';document.body.appendChild(input);try{input.select();if(!document.execCommand('copy'))throw new Error('copy failed');}finally{input.remove();panel.current?.focus();}}setCopied(true);}catch{setError('复制未完成，请手动选择结果复制。');}};
 return <DialogPortal><div className="python-backdrop" onMouseDown={e=>{if(e.target===e.currentTarget)close();}}><section ref={panel} tabIndex={-1} role="dialog" aria-modal="true" aria-label="运行 Python 代码" className="python-dialog"><header><h2>运行 Python 代码</h2><button type="button" className="icon-button" aria-label="关闭代码运行" onClick={close}>×</button></header><div className="python-workspace"><div className="python-editor"><label htmlFor="python-source">代码</label><textarea id="python-source" spellCheck={false} value={code} onChange={e=>{setCode(e.target.value);key.current=coachKey();}}/><details><summary>输入数据</summary><textarea aria-label="Python标准输入" placeholder="代码使用 input() 时，在这里填写输入内容。" value={stdin} onChange={e=>{setStdin(e.target.value);key.current=coachKey();}}/></details><div className="python-actions"><button className="button button--dark" type="button" disabled={!code.trim()||!config?.available||Boolean(running)||busy} onClick={()=>void start()}>{busy?'正在提交…':config?.enabled?'运行':'启用并运行'}</button>{running&&<button className="button button--quiet" type="button" onClick={async()=>{try{const r=await cancelPython(origin,running.id);setRuns(old=>old.map(x=>x.id===r.id?r:x));}catch(e){setError((e as Error).message);}}}>取消运行</button>}<small>{config?.timeout_seconds??30} 秒{config?.memory_limit!==false&&` · ${config?.memory_mb??512} MB`}</small></div>{config&&!config.available&&<p role="status">运行环境尚未就绪。</p>}<p className="form-hint">独立运行，不联网或读取本机文件。关闭窗口后仍可回来查看。</p></div><div className="python-output" aria-live="polite"><div className="python-output-head"><strong>{current?statusName[current.status]:'运行结果'}</strong>{runs.length>0&&<select aria-label="选择代码运行记录" value={current?.id??''} onChange={e=>{setSelected(e.target.value);setCopied(false);}}>{runs.map((r,i)=><option key={r.id} value={r.id}>第 {i+1} 次 · {statusName[r.status]}</option>)}</select>}</div>{!current&&<p className="form-hint">输出、错误和图表会显示在这里。</p>}{current?.reason&&reasons[current.reason]&&<p role="status">{reasons[current.reason]}</p>}{current?.result&&<><pre aria-label="Python输出">{current.result.stdout||'（没有文本输出）'}</pre>{current.result.stderr&&<pre className="python-error" aria-label="Python错误">{current.result.stderr}</pre>}{current.result.figures.map((png,i)=><img key={i} src={'data:image/png;base64,'+png} alt={`运行生成的图表 ${i+1}`}/>)}<button type="button" className="text-button" onClick={()=>void copy()}>{copied?'已复制，可粘贴到对话中':'复制代码与结果'}</button></>}{current&&<details><summary>这次运行的代码与环境</summary><pre>{current.code}</pre>{current.stdin&&<pre>{current.stdin}</pre>}<p className="form-hint">{current.environment.libraries.join(' · ')}</p><button type="button" className="text-button" onClick={()=>{setCode(current.code);setStdin(current.stdin);key.current=coachKey();}}>载入这次代码</button></details>}</div></div>{error&&<p role="alert" className="python-error">{error}</p>}</section></div></DialogPortal>;
}
