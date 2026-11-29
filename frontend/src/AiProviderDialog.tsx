import { useEffect, useRef, useState } from 'react';
import { ArrowLeft, ArrowDown, ArrowUp, Check, ChevronRight, GripVertical, ListOrdered, Wrench, Plus, ScanLine, Search } from 'lucide-react';
import { listAiProviders, type AiProvider } from './api';
import ComposerDrawer from './ComposerDrawer';
import { HostedToolSettings } from "./ProviderExtras";
import ProviderEditor from './ProviderEditor';
import ProviderImportPanel from './ProviderImportPanel';
import { presetFor, providerPresets, type ProviderPreset } from './providerPresets';
import type { ProviderImport } from './providerTransfer';
import './styles/provider-settings.css';

export type EditorTarget = { key: string; profile?: AiProvider; preset?: ProviderPreset; imported?: ProviderImport };
type Row = EditorTarget & { title: string };

export function ProviderMark({ preset, name }: { preset?: ProviderPreset; name: string }) {
  return <span className="provider-mark" aria-hidden="true">{preset?.icon
    ? <img src={`/model-icons/${preset.icon}.svg`} alt="" /> : preset?.initials || name.slice(0,1).toUpperCase() || '+'}</span>;
}

const customTypes = [providerPresets[0],providerPresets[2],providerPresets[1]];
const orderKey = 'nautilus.provider-settings.order';
function savedOrder(): string[] {
  try { const value: unknown = JSON.parse(localStorage.getItem(orderKey) || '[]');return Array.isArray(value) ? value.filter(v=>typeof v==='string') : []; } catch { return []; }
}

export default function AiProviderDialog({ open, provider, onClose, onChanged }: {
  open: boolean; provider: AiProvider | null; onClose: () => void; onChanged: (profile: AiProvider | null) => void;
}) {
  return open ? <ProviderPages fallback={provider} onClose={onClose} onChanged={onChanged}/> : null;
}

function ProviderPages({fallback,onClose,onChanged}:{fallback:AiProvider|null;onClose:()=>void;onChanged:(p:AiProvider|null)=>void}) {
  const [toolsOpen,setToolsOpen]=useState(false);
  const [profiles,setProfiles]=useState<AiProvider[]>(fallback?[fallback]:[]);
  const [loading,setLoading]=useState(true),[error,setError]=useState('');
  const [target,setTarget]=useState<EditorTarget|null>(null);
  const [sheet,setSheet]=useState<'add'|'import'|null>(null);
  const [query,setQuery]=useState(''),[sorting,setSorting]=useState(false),[order,setOrder]=useState(savedOrder);
  const dragged=useRef<string|null>(null);
  const back=useRef<(()=>void)|null>(null);
  const [reload,setReload]=useState(0);
  useEffect(()=>{
    let active=true;setLoading(true);setError('');
    listAiProviders().then(items=>{if(active)setProfiles(items);}).catch(e=>{if(active)setError(e.message);}).finally(()=>{if(active)setLoading(false);});
    return ()=>{active=false;};
  },[reload]);
  function changed(items:AiProvider[]) {
    setProfiles(items);onChanged(items.find(p=>p.is_default) ?? items.find(p=>p.enabled) ?? null);
    window.dispatchEvent(new Event('nautilus:model-settings-changed'));
  }
  const rows:Row[]=profiles.map(profile=>({key:profile.id,title:profile.display_name,profile,preset:presetFor(profile)}));
  for(const preset of providerPresets) if(!rows.some(r=>r.preset===preset)) rows.push({key:'preset:'+preset.name,title:preset.name,preset});
  const rank=(id:string)=>{const n=order.indexOf(id);return n===-1?Infinity:n;};
  rows.sort((a,b)=>rank(a.key)-rank(b.key));
  const filtered=rows.filter(r=>r.title.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()));
  function move(from:string,to:string) {
    if(from===to)return;
    const keys=rows.map(r=>r.key), dest=keys.indexOf(to);
    if(dest<0||!keys.includes(from))return;
    keys.splice(keys.indexOf(from),1);keys.splice(dest,0,from);setOrder(keys);
    try{localStorage.setItem(orderKey,JSON.stringify(keys));}catch{setError('排序未能保存到本机');}
  }
  const exit=()=>{if(target)back.current?.();else if(sorting)setSorting(false);else onClose();};
  return <><ComposerDrawer open onClose={exit} title="AI 提供方设置" className="provider-page sp-surface" layerClassName="provider-page-layer sp-surface">
    <div className="provider-list-page" hidden={!!target}>
      <header className="provider-head"><button type="button" aria-label="关闭 AI 提供方设置" onClick={onClose}><ArrowLeft/></button><i className="provider-title-slash" aria-hidden="true"/><h2>模型提供方</h2>
        <button type="button" aria-label="统一内置工具" onClick={()=>setToolsOpen(true)}><Wrench/></button>
        <button type="button" aria-label={sorting?'完成排序':'排序提供方'} onClick={()=>{setQuery('');setSorting(!sorting);}}>{sorting?<Check/>:<ListOrdered/>}</button>
        <button type="button" aria-label="导入提供方" disabled={loading} onClick={()=>setSheet('import')}><ScanLine/></button>
        <button type="button" aria-label="添加提供方" disabled={loading} onClick={()=>setSheet('add')}><Plus/></button></header>
      <div className="provider-scroll"><label className="provider-filter"><Search size={18}/><input aria-label="搜索提供方" value={query} placeholder="搜索提供方" onChange={e=>setQuery(e.target.value)} disabled={sorting}/></label>
        {error && <p role="alert">{error} <button onClick={()=>setReload(v=>v+1)}>重新读取</button></p>}
        <div className="provider-list">{filtered.map((row,index)=><div className="provider-row" key={row.key} data-order-key={row.key}>
          <button type="button" className="provider-open" disabled={loading||sorting||!!error} onClick={()=>setTarget(row)}>
            <ProviderMark preset={row.preset} name={row.title}/><span className="provider-row-copy"><strong>{row.title}</strong></span></button>
          {sorting&&<div className="provider-reorder"><button aria-label={`上移${row.title}`} disabled={!index} onClick={()=>move(row.key,filtered[index-1].key)}><ArrowUp size={16}/></button>
            <button aria-label={`下移${row.title}`} disabled={index===filtered.length-1} onClick={()=>move(row.key,filtered[index+1].key)}><ArrowDown size={16}/></button>
            <button aria-label={`拖动${row.title}`} className="provider-grip" onPointerDown={e=>{dragged.current=row.key;e.currentTarget.setPointerCapture(e.pointerId);}}
              onPointerMove={e=>{if(dragged.current!==row.key)return;const to=document.elementFromPoint(e.clientX,e.clientY)?.closest<HTMLElement>('[data-order-key]')?.dataset.orderKey;if(to)move(row.key,to);}}
              onPointerUp={()=>{dragged.current=null;}} onPointerCancel={()=>{dragged.current=null;}}><GripVertical size={18}/></button></div>}
        </div>)}</div>{!filtered.length&&<p>没有匹配的提供方</p>}
      </div></div>
    {target&&<ProviderEditor key={target.key} target={target} first={!profiles.length} back={back} onBack={()=>setTarget(null)}
      onSaved={p=>{setQuery('');changed([p,...profiles.filter(v=>v.id!==p.id).map(v=>p.is_default?{...v,is_default:false}:v)]);setTarget({...target,profile:p,imported:undefined});}}
      onDeleted={()=>{changed(profiles.filter(p=>p.id!==target.profile?.id));setTarget(null);}}/>}
  </ComposerDrawer>
  {toolsOpen&&<HostedToolSettings onClose={()=>setToolsOpen(false)}/>}
  <ComposerDrawer open={sheet!==null} onClose={()=>setSheet(null)} title={sheet==='import'?'导入提供方':'添加提供方'} className="provider-sheet sp-surface" layerClassName="provider-sheet-layer sp-surface">
    <h2>{sheet==='import'?'导入提供方':'添加提供方'}</h2>
    {sheet==='import'?<ProviderImportPanel onRead={imported=>{setSheet(null);setQuery('');setTarget({key:'import',imported});}}/>:
      <div className="provider-type-list">{customTypes.map(p=><button key={p.name} onClick={()=>{setSheet(null);setQuery('');setTarget({key:'new',preset:{...p,name:'',protocol:p.name==='OpenAI'?'openai_compatible':p.protocol}});}}><ProviderMark preset={p} name={p.name}/><strong>{p.name}</strong><ChevronRight size={17}/></button>)}</div>}
  </ComposerDrawer></>;
}
