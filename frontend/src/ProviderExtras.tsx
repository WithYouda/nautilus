import {useEffect,useState} from 'react';
import {ArrowLeft,ChevronRight,Image,Link} from 'lucide-react';
import ComposerDrawer from './ComposerDrawer';
import SearchSelect from './SearchSelect';
import {getHostedTools,saveHostedTools,type HostedTools} from './api';

export function HostedToolSettings({onClose,onSaved}:{onClose:()=>void;onSaved?:(v:HostedTools)=>void}){
  const [prefs,setPrefs]=useState<HostedTools|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState('');
  useEffect(()=>{let live=true;getHostedTools().then(v=>{if(live)setPrefs(v)}).catch(e=>{if(live)setError(e.message)});return()=>{live=false}},[]);
  async function update(v:HostedTools){setBusy(true);setError('');try{const saved=await saveHostedTools(v);setPrefs(saved);onSaved?.(saved)}catch(e){setError((e as Error).message)}finally{setBusy(false)}}
  return <ComposerDrawer open title="统一内置工具" onClose={onClose} className="pm-form sp-surface" layerClassName="provider-sheet-layer sp-surface"><header><button aria-label="返回" onClick={onClose}><ArrowLeft/></button><h2>内置工具</h2></header>
    <div className="pm-scroll">{prefs&&<fieldset className="provider-fields" disabled={busy}>
    <label className="provider-switch-row">图像生成<input type="checkbox" role="switch" checked={prefs.image_generation} onChange={e=>void update({...prefs,image_generation:e.target.checked})}/></label>
    {prefs.image_generation&&<label>图像模型<SearchSelect label="图像模型" value={prefs.image_model} options={['gpt-image-2.5-sunburst','gpt-image-2.5-flare'].map(value=>({value,label:value}))} onChange={v=>void update({...prefs,image_model:v})}/></label>}
    <label className="provider-switch-row">读取网页<input type="checkbox" role="switch" checked={prefs.url_context} onChange={e=>void update({...prefs,url_context:e.target.checked})}/></label></fieldset>}{error&&<p role="alert">{error}</p>}</div></ComposerDrawer>;
}
export function ModelToolStatus({id,protocol}:{id:string;protocol:string}) {
  const [manage,setManage]=useState(false),[prefs,setPrefs]=useState<HostedTools|null>(null),[error,setError]=useState('');
  useEffect(()=>{let live=true;getHostedTools().then(v=>{if(live)setPrefs(v)}).catch(e=>{if(live)setError(e.message)});return()=>{live=false}},[]);
  const image=protocol==='openai_responses'&&/^gpt-(?:6(?:[.][0-9]+)?-(?:astra|sol|terra|luna)|5[.][2456])(?:-|$)/i.test(id);
  return <section>{image&&<p className="pm-section"><Image/>图像生成 <span>{prefs?(prefs.image_generation?'已开启':'未开启'):'…'}</span></p>}
    {protocol==='google'&&<p className="pm-section"><Link/>读取网页 <span>{prefs?(prefs.url_context?'已开启':'未开启'):'…'}</span></p>}
    {!image&&protocol!=='google'&&<p>当前模型暂无可用的内置工具</p>}{error&&<p role="alert">{error}</p>}
    <button className="provider-setting-link pm-wide" onClick={()=>setManage(true)}>管理内置工具<ChevronRight size={16}/></button>
    {manage&&<HostedToolSettings onClose={()=>setManage(false)} onSaved={setPrefs}/>}</section>;
}
