import {useEffect,useState} from 'react';
import {ArrowLeft,ChevronRight,Image,Link} from 'lucide-react';
import ComposerDrawer from './ComposerDrawer';
import SearchSelect from './SearchSelect';
import {getBalanceSettings,getHostedTools,queryBalance,saveHostedTools,setBalanceSettings,type HostedTools,type BalanceSettings} from './api';

export function HostedToolSettings({onClose,onSaved}:{onClose:()=>void;onSaved?:(v:HostedTools)=>void}){
  const [prefs,setPrefs]=useState<HostedTools|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState('');
  useEffect(()=>{let live=true;getHostedTools().then(v=>{if(live)setPrefs(v)}).catch(e=>{if(live)setError(e.message)});return()=>{live=false}},[]);
  async function update(v:HostedTools){setBusy(true);setError('');try{const saved=await saveHostedTools(v);setPrefs(saved);onSaved?.(saved)}catch(e){setError((e as Error).message)}finally{setBusy(false)}}
  return <ComposerDrawer open title="统一内置工具" onClose={onClose} className="pm-form" layerClassName="provider-sheet-layer"><header><button aria-label="返回" onClick={onClose}><ArrowLeft/></button><h2>内置工具</h2></header>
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

export function BalancePage({provider,official,onClose}:{provider?:string;official:boolean;onClose:()=>void}){
  const [settings,setSettings]=useState<BalanceSettings|null>(null),[dirty,setDirty]=useState(false),[busy,setBusy]=useState(false),[amount,setAmount]=useState(''),[error,setError]=useState('');
  useEffect(()=>{if(!provider||official)return;let live=true;getBalanceSettings(provider).then(v=>{if(live)setSettings(v)}).catch(e=>{if(live)setError(e.message)});return()=>{live=false}},[provider,official]);
  function change(patch:Partial<BalanceSettings>){if(settings){setSettings({...settings,...patch});setDirty(true);setAmount('');setError('')}}
  async function run(query:boolean){if(!provider||!settings)return;setBusy(true);setError('');try{
    if(dirty){await setBalanceSettings(provider,settings);setDirty(false)}
    if(query){const r=await queryBalance(provider);setAmount([r.amount,r.currency].filter(Boolean).join(' '))}
  }catch(e){setError((e as Error).message)}finally{setBusy(false)}}
  return <ComposerDrawer open title="账户余额" onClose={onClose} className="pm-form" layerClassName="provider-sheet-layer"><header><button aria-label="返回提供方" onClick={onClose}><ArrowLeft/></button><h2>账户余额</h2></header>
    <div className="pm-scroll">{official?<p><a href="https://platform.openai.com/settings/organization/billing/overview" target="_blank" rel="noopener noreferrer">打开 OpenAI 官方账单 ↗</a></p>:!provider?<p>保存提供方配置后可查询余额。</p>:settings&&<fieldset className="provider-fields" disabled={busy}>
    {amount&&<strong role="status">{amount}</strong>}<button className="pm-wide" disabled={!settings.url} onClick={()=>void run(true)}>{busy?'处理中…':'查询余额'}</button>
    <details open={!settings.url||undefined}><summary>余额查询配置</summary><label>请求方法<SearchSelect label="请求方法" value={settings.method} options={['GET','POST'].map(value=>({value,label:value}))} onChange={v=>change({method:v as BalanceSettings['method']})}/></label>
    <label>查询地址<input value={settings.url} onChange={e=>change({url:e.target.value})}/></label><label>请求头<textarea value={settings.header} onChange={e=>change({header:e.target.value})}/></label>
    {settings.method==='POST'&&<label>请求体<textarea value={settings.body} onChange={e=>change({body:e.target.value})}/></label>}
    <label>余额字段<input value={settings.path} onChange={e=>change({path:e.target.value})}/></label><button className="pm-wide" disabled={!dirty} onClick={()=>void run(false)}>保存配置</button></details></fieldset>}{error&&<p role="alert">{error}</p>}</div></ComposerDrawer>;
}
