import { useEffect, useMemo, useRef, useState, type RefObject } from 'react';
import { ArrowLeft, Check, ChevronRight, CirclePlus, Copy, Download, Eye, EyeOff, FlaskConical, KeyRound, MoreHorizontal, Package, Plus, Search, Settings2, Share2, SlidersHorizontal, Save, Cable, RefreshCw, Star, Trash2 } from 'lucide-react';
import { QRCodeSVG } from 'qrcode.react';
import { getModelAbilitySpecs, type AbilitySpecs, type AbilityFlags, actionableProviderError, createAiProvider, deleteAiProvider, discoverAiProviderModels, getProviderConnection, shareProvider, testAiProvider, testAiProviderProfile, updateAiProvider, type AiProvider, type AiApiProtocol, type ProviderConnection, type ModelOptions, type BalanceSettings, setBalanceSettings } from './api';
import ProviderBalance from "./ProviderBalance";
import { useProbePreferences, type QuotaCache } from './ProbeModelPicker';
import ConnectionTestDialog from "./ConnectionTestDialog";
import ProviderModelForm, { ModelCardContent, modelProperties, resolveAbilities } from './ProviderModelForm';
import ComposerDrawer from './ComposerDrawer';
import ReasoningSettings, { useProviderReasoningDraft } from './ReasoningSettings';
import SearchSelect from './SearchSelect';
import { protocolNames } from './providerPresets';
import { encodeProvider } from './providerTransfer';
import type { EditorTarget } from './AiProviderDialog';

type Pair = { id: number; name: string; value: string | null; original?: string };
type Sheet = 'models' | 'removeModel' | 'menu' | 'share' | 'discard' | 'delete' | null;
type Tab = '配置' | '模型' | '高级设置';
let rowId=0;
function pairs(values: Record<string,string|null>): Pair[] {return Object.entries(values).map(([name,value])=>({id:++rowId,name,value,original:name}));}
function asConnection(headers:Pair[],urls:Pair[]):ProviderConnection {
  function fields(rows:Pair[],header:boolean) {
    const entries:Array<[string,string|null]> = [];
    const seen=new Set<string>();
    for(const row of rows){
      if(!row.name.trim() && !row.value)continue;
      const name=header?row.name.trim().toLowerCase():row.name.trim();
      if(!name || (!header && !row.value?.trim()) || (row.value===null && row.original?.toLowerCase()!==name))
        throw Error(header?'请补全请求头名称和值':'请补全模型 ID 和覆盖地址');
      if(seen.has(name))throw Error(header?'请求头名称重复':'模型 ID 重复');
      seen.add(name);entries.push([name,row.value]);
    }
    return Object.fromEntries(entries);
  }
  return {headers:fields(headers,true),model_urls:fields(urls,false) as Record<string,string>};
}
function PairFields({title,headers,rows,change}:{title:string;headers:boolean;rows:Pair[];change:(v:Pair[])=>void}) {
  const update=(id:number,patch:Partial<Pair>)=>change(rows.map(v=>v.id===id?{...v,...patch}:v));
  return <section className="provider-group"><div className="provider-section-title"><h3>{title}</h3>
    <button type="button" aria-label={`添加${title}`} onClick={()=>change([...rows,{id:++rowId,name:'',value:''}])}><Plus size={18}/></button></div>
    {rows.map((row,i)=><div className="provider-pair" key={row.id}><input aria-label={`${headers?'请求头名称':'模型 ID'} ${i+1}`} placeholder={headers?'请求头名称':'模型 ID'} value={row.name} autoCapitalize="none" spellCheck={false} onChange={e=>update(row.id,{name:e.target.value})}/>
      <input aria-label={`${headers?'请求头值':'模型地址'} ${i+1}`} type={headers?'password':'url'} autoComplete="off" spellCheck={false} placeholder={row.value===null?'已保存':headers?'值':'https://…'} value={row.value??''} onChange={e=>update(row.id,{value:e.target.value})}/>
      <button type="button" aria-label={`移除${title} ${i+1}`} onClick={()=>change(rows.filter(v=>v.id!==row.id))}><Trash2 size={16}/></button></div>)}
  </section>;
}
const tabs:Tab[]=['配置','模型','高级设置'];
const tabIcons=[SlidersHorizontal,Package,Settings2];
export default function ProviderEditor({target,first,back,onBack,onSaved,onDeleted}:{target:EditorTarget;first:boolean;back:RefObject<(()=>void)|null>;onBack:()=>void;onSaved:(p:AiProvider)=>void;onDeleted:()=>void}) {
  const {profile,preset,imported}=target;
  const pickerLayout = useProbePreferences(profile?.id);
  const quotaCache: QuotaCache = useRef(null);
  const [balanceDraft,setBalanceDraft]=useState<BalanceSettings|null>(null);
  const [balanceRevision,setBalanceRevision]=useState(0);
  const [name,setName]=useState(profile?.display_name??imported?.name??preset?.name??'');
  const [url,setUrl]=useState(profile?.base_url??imported?.url??preset?.url??'');
  const [protocol,setProtocol]=useState<AiApiProtocol>(profile?.api_protocol??imported?.protocol??preset?.protocol??'openai_compatible');
  const [key,setKey]=useState(imported?.key??''),[reveal,setReveal]=useState(false);
  const [model,setModel]=useState(profile?.model??imported?.model??'');
  const [models,setModels]=useState<string[]>(()=>Array.from(new Set([...(imported?.models ?? []),...(profile?.models??[]).filter(m=>m.enabled).map(m=>m.model_id),profile?.model??imported?.model??''].filter(Boolean))));
  const [enabled,setEnabled]=useState(profile?.enabled??true),[isDefault,setDefault]=useState(profile?.is_default??first);
  const [timeout,setTimeoutValue]=useState(String(profile?.request_timeout_seconds??imported?.timeout??600));
  const [headers,setHeaders]=useState(()=>pairs(imported?.connection.headers??{})),[urls,setUrls]=useState(()=>pairs(imported?.connection.model_urls??{}));
  const [loaded,setLoaded]=useState(!profile),[loadTry,setLoadTry]=useState(0);
  const [dirty,setDirty]=useState(!!imported),[tab,setTab]=useState<Tab>('配置'),[sheet,setSheet]=useState<Sheet>(null);
  const [busy,setBusy]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState('');
  const [options,setOptions]=useState<Record<string,ModelOptions>>({});
  const [editing,setEditing]=useState<string|null>(null),[removing,setRemoving]=useState<string[]>([]);
  const [found,setFound]=useState<string[]>([]),[filter,setFilter]=useState('');
  const records=profile?.models ?? [];
  const [specs,setSpecs]=useState<AbilitySpecs>({});
  const [metadata,setMetadata]=useState<Record<string,Record<string,unknown>>>({});
  useEffect(()=>{let live=true;getModelAbilitySpecs().then(data=>{if(live)setSpecs(data)}).catch(()=>{if(live)setError('本机模型规格读取失败，请重新打开提供方设置')});return()=>{live=false}},[]);
  function abilityFacts(id:string,route:ModelOptions['route']):AbilityFlags {
    const spec=specs[id];
    const flags:AbilityFlags={};
    if(spec?.protocols?.includes(route?.protocol??protocol)){
      flags.reasoning=spec.reasoning;
      flags.tools=spec.tools;
    }
    if(route && (route.protocol!==protocol || route.url!==url || route.key!==''))return flags;
    const record=records.find(r=>r.model_id===id);
    if(!Object.hasOwn(options,id)&&typeof record?.capabilities.supports_reasoning==='boolean')flags.reasoning=record.capabilities.supports_reasoning;
    const facts=metadata[id];
    if(typeof facts?.tools_supported==='boolean')flags.tools=facts.tools_supported;
    if(typeof facts?.thinking_supported==='boolean')flags.reasoning=facts.thinking_supported;
    else if(Array.isArray(facts?.effort_levels)&&facts.effort_levels.some(v=>v!=='none'))flags.reasoning=true;
    else if(Array.isArray(facts?.thinking_modes)&&facts.thinking_modes.length)flags.reasoning=true;
    return flags;
  }
  function properties(id:string){
    const saved=Object.hasOwn(options,id)?options[id]:undefined;
    const base=saved??modelProperties(id,records.find(r=>r.model_id===id));
    const overrides=saved && !saved.ability_overrides
      ? {tools:saved.abilities.includes('tools'),reasoning:saved.abilities.includes('reasoning')}
      : base.ability_overrides??{};
    const facts=abilityFacts(id,base.route);
    return {...base,ability_overrides:overrides,abilities:resolveAbilities(facts,overrides)};
  }
  const shown=found.filter(id=>filter.toLowerCase().trim().split(/\s+/).every(term=>id.toLowerCase().includes(term)));
  function removeModels(ids:string[]){setRemoving(ids);setSheet('removeModel')}
  function closeModelConfirmation(){setSheet(null)}
  const [catalogLoaded,setCatalogLoaded]=useState(false);
  const [code,setCode]=useState(''),[codeText,setCodeText]=useState(false);
  const swipeStart=useRef<{x:number;y:number}|null>(null);
  const nativeShare=(window as Window & { NautilusProviderShare?:{send:(code:string)=>void} }).NautilusProviderShare;
  const alive=useRef(true);
  useEffect(()=>{alive.current=true;return()=>{alive.current=false;};},[]);
  useEffect(()=>{
    if(!profile)return;let active=true;setLoaded(false);setError('');
    getProviderConnection(profile.id).then(settings=>{if(active){setOptions(settings.model_options??{});setHeaders(pairs(settings.headers));setUrls(pairs(settings.model_urls));setLoaded(true);}})
      .catch(e=>{if(active)setError(e.message);});return()=>{active=false;};
  },[profile,loadTry]);
  const reasoningTarget=useMemo(()=>({...(profile?{provider_id:profile.id}:{}),model:model.trim(),base_url:url.trim(),api_protocol:protocol,...(key.trim()?{api_key:key.trim()}:{})}),[profile,model,url,protocol,key]);
  const reasoning=useProviderReasoningDraft(reasoningTarget,!!model && !!url);
  function touch(){setDirty(true);setNotice('');setError('');}
  function closeSheet(){if(busy)return;setSheet(null);setCode('');setCodeText(false);}
  useEffect(()=>{back.current=()=>{if(!busy){if(dirty||balanceDraft)setSheet('discard');else onBack();}};return()=>{back.current=null;};},[dirty,balanceDraft,busy,back,onBack]);
  function selectTab(next:Tab){setTab(next);setNotice('');}
  function chooseModels(values:string[]) {touch();setModels(values);if(!values.includes(model))setModel(values[0]??'');}
  function runtime() {
    if(!url.trim())throw Error('请填写 API 地址');
    if(!key.trim()&&!profile?.has_api_key)throw Error('请填写 API 密钥');
    const seconds=Number(timeout);
    if(!Number.isInteger(seconds)||seconds<5||seconds>600)throw Error('总等待时间应在 5 至 600 秒之间');
    return {base_url:url.trim(),api_protocol:protocol,...(key.trim()?{api_key:key.trim()}:{}),request_timeout_seconds:seconds,connection_settings:{...asConnection(headers,urls),model_options:options}};
  }
  async function run(action:()=>Promise<void>){if(busy)return;setError('');setNotice('');setBusy(true);try{await action();}catch(e){if(alive.current)setError(e instanceof Error?e.message:'操作失败');}finally{if(alive.current)setBusy(false);}}
  const [testOpen,setTestOpen]=useState(false),[toast,setToast]=useState('');
  const [fetching,setFetching]=useState(false),[catalogError,setCatalogError]=useState('');
  const binding=JSON.stringify([profile?.id,url.trim(),protocol,key,headers.map(h=>[h.name,h.value])]);
  const requestBinding=useRef<string|null>(null),generation=useRef(0);
  useEffect(()=>{
    generation.current++;requestBinding.current=null;setCatalogLoaded(false);setFound([]);setMetadata({});setFetching(false);setCatalogError('');
  },[binding]);
  async function loadCatalog(force=false){
    if(!force&&requestBinding.current===binding)return;
    requestBinding.current=binding;
    const epoch=++generation.current;setFetching(true);setCatalogError('');
    try{
      const result=await discoverAiProviderModels({...runtime(),...(profile?{provider_id:profile.id}:{}),force_refresh:force,prefer_saved:true});
      if(alive.current&&epoch===generation.current){setFound(result.models);setMetadata(result.reasoning_metadata??{});setCatalogLoaded(true)}
    }catch(e){if(alive.current&&epoch===generation.current)setCatalogError((e as Error).message)}
    finally{if(alive.current&&epoch===generation.current)setFetching(false)}
  }
  useEffect(()=>{
    if(tab==='模型'&&loaded&&url.trim()&&(key.trim()||profile?.has_api_key))void loadCatalog();
  },[tab,loaded,binding]);
  function openCatalog(){setFilter('');setSheet('models');void loadCatalog()}
  useEffect(()=>{
    if(!toast)return;
    const timer=window.setTimeout(()=>setToast(''),2200);
    return ()=>window.clearTimeout(timer);
  },[toast]);
  const save=()=>run(async()=>{
    if(profile && balanceDraft && !dirty){
      await setBalanceSettings(profile.id,balanceDraft);
      setBalanceDraft(null);setBalanceRevision(n=>n+1);quotaCache.current=null;setToast('保存成功');
      window.dispatchEvent(new Event('nautilus:model-settings-changed'));
      return;
    }
    if(!name.trim()){setTab('配置');throw Error('请填写提供方名称');}
    if(!model){setTab('模型');throw Error('请先获取或手动添加模型');}
    if(reasoning.blocked){setTab('高级设置');throw Error(reasoning.error||reasoning.issue||(reasoning.loading?'正在读取思考设置':'请选择默认思考强度'));}
    const data={...runtime(),...(balanceDraft?{balance_settings:balanceDraft}:{}),model,model_ids:models,display_name:name.trim(),enabled,is_default:isDefault,reasoning_settings:reasoning.settings};
    const result=profile?await updateAiProvider(profile.id,data):await createAiProvider(data);
    if(alive.current){quotaCache.current=null;setBalanceDraft(null);setDirty(false);setKey('');setReveal(false);onSaved(result.provider);setToast('保存成功');}
  });
  const share=()=>run(async()=>{
    if(!profile)return;
    const result=await shareProvider(profile.id);if(alive.current)setCode(encodeProvider(result));
  });
  const title=name||'新提供方';
  return <div className="provider-editor">
    {toast&&<div role="status" className="provider-toast"><Check size={15}/>{toast}</div>}
    <header className="provider-head"><button aria-label="返回提供方列表" onClick={()=>back.current?.()} disabled={busy}><ArrowLeft/></button><h2>{title}</h2>
      {profile&&<button aria-label="更多提供方操作" onClick={()=>setSheet('menu')} disabled={busy}><MoreHorizontal/></button>}</header>
    <div className="provider-tabs" role="tablist" aria-label="提供方设置页">{tabs.map((t,i)=>{const Icon=tabIcons[i];return <button key={t} role="tab" aria-selected={tab===t} onClick={()=>selectTab(t)}><Icon size={17}/>{t}</button>;})}</div>
    <div className="provider-scroll" role="tabpanel" aria-label={tab}
      onTouchStart={e=>{const t=e.touches[0];swipeStart.current=e.touches.length===1 && !(e.target as Element).closest('input,textarea,button,select,[role="combobox"]')?{x:t.clientX,y:t.clientY}:null;}}
      onTouchCancel={()=>{swipeStart.current=null;}} onTouchEnd={e=>{
        const start=swipeStart.current;swipeStart.current=null;if(!start)return;
        const dx=e.changedTouches[0].clientX-start.x, dy=e.changedTouches[0].clientY-start.y;
        if(Math.abs(dx)>65 && Math.abs(dx)>2*Math.abs(dy))selectTab(tabs[Math.min(2,Math.max(0,tabs.indexOf(tab)+(dx<0?1:-1)))]);
      }}>
    <fieldset disabled={busy||!loaded} className="provider-fields">
      {tab==='配置'&&<><section className="provider-group">
        <label className="field">名称<input value={name} maxLength={80} onChange={e=>{touch();setName(e.target.value);}} placeholder="提供方名称"/></label>
        <label className="field">接口协议<SearchSelect label="接口协议" value={protocol} options={Object.entries(protocolNames).map(([value,label])=>({value,label}))} onChange={v=>{touch();setProtocol(v as AiApiProtocol);}}/></label>
        <label className="field">API 地址<input type="url" autoCapitalize="none" spellCheck={false} value={url} onChange={e=>{touch();setUrl(e.target.value);setBalanceDraft(null);}} placeholder="https://…"/></label>
        <label className="field">API 密钥<span className="provider-secret"><KeyRound size={16}/><input type={reveal?'text':'password'} aria-label="API 密钥" autoComplete="off" spellCheck={false} value={key} onChange={e=>{touch();setKey(e.target.value);}} placeholder={profile?.has_api_key?`已保存 ${profile.api_key_masked}`:'输入密钥'}/><button type="button" aria-label={reveal?'隐藏输入的密钥':'显示输入的密钥'} onClick={()=>setReveal(!reveal)}>{reveal?<EyeOff size={17}/>:<Eye size={17}/>}</button></span></label>
      </section><section className="provider-group">
        <label className="provider-switch-row">启用提供方<input type="checkbox" role="switch" checked={enabled} onChange={e=>{touch();setEnabled(e.target.checked);}}/></label>
        <label className="provider-switch-row">默认提供方<input type="checkbox" role="switch" checked={isDefault} onChange={e=>{touch();setDefault(e.target.checked);}}/></label>
        <label className="field">默认模型{models.length?<SearchSelect label="默认模型" value={model} options={models.map(id=>({value:id,label:properties(id).name}))} onChange={v=>{touch();setModel(v)}}/>:<button type="button" onClick={()=>selectTab('模型')}>选择模型</button>}</label>
        <ProviderBalance key={(profile?.id??'new')+url.trim()} provider={profile?.base_url===url.trim()?profile.id:undefined}
          baseUrl={url.trim()} official={/^https:\/\/api\.openai\.com(?:\/|$)/i.test(url)} savedConnection={profile?.base_url===url.trim()&&!key.trim()}
          revision={String(balanceRevision)+(profile?.updated_at??'')} draft={balanceDraft}
          onChange={v=>{setBalanceDraft(v);setNotice('');setError('')}}/>
        {urls.some(row=>row.name===model && row.value && row.value!==url) && <button type="button" className="provider-setting-link" onClick={()=>selectTab('高级设置')}>模型连接地址<span>{urls.find(row=>row.name===model)?.value}<ChevronRight size={16}/></span></button>}</section></>}
      {tab==='模型'&&<div className="pm-list">{models.map(id=><div className="pm-card" key={id}>
        <button type="button" aria-label={'编辑 '+id} onClick={()=>setEditing(id)}><ModelCardContent id={id} options={properties(id)} brand={preset?.icon}/></button>
        <button type="button" aria-label={'删除 '+id} onClick={()=>removeModels([id])}><Trash2 size={17}/></button></div>)}</div>}
      {tab==='高级设置'&&<><PairFields title="自定义请求头" headers rows={headers} change={v=>{touch();setHeaders(v);}}/>
        <PairFields title="模型地址覆盖" headers={false} rows={urls} change={v=>{touch();setUrls(v);}}/>

        <section className="provider-group"><label className="field">总等待时间（秒）<input type="number" min={5} max={600} value={timeout} onChange={e=>{touch();setTimeoutValue(e.target.value);}}/></label></section>
        {model&&<div className="provider-group"><ReasoningSettings draft={{...reasoning,changeDefault:v=>{touch();reasoning.changeDefault(v);},changeProfile:v=>{touch();reasoning.changeProfile(v);}}} disabled={busy}/></div>}</>}
    </fieldset></div>

    {editing!==null&&<ProviderModelForm profile={profile} modelOptions={options} recordId={records.find(record=>record.model_id===editing)?.id} id={editing} existing={!!editing} initial={properties(editing)} facts={abilityFacts} url={url} protocol={protocol} ids={models}
      onClose={()=>setEditing(null)} onSave={(id,opts)=>{touch();setOptions(old=>({...old,[id]:opts}));if(!models.includes(id))chooseModels([...models,id]);setEditing(null);}}/>}
    <div className="provider-foot">
      {error&&!sheet&&<p className="form-error" role="alert">{error}{!loaded&&<button onClick={()=>setLoadTry(n=>n+1)}>重试</button>}</p>}
      {notice&&!sheet&&<p role="status">{notice}</p>}
      <div className={tab==='模型'?'pm-tools':'provider-floating-actions'}>
        {tab==='模型'?<>
          <button aria-label="模型列表" disabled={busy||!loaded} onClick={openCatalog}><Package/>{catalogLoaded&&<small className="catalog-count">{found.length}</small>}</button>
          <button className="pm-primary" aria-label="添加新模型" disabled={busy||!loaded} onClick={()=>setEditing('')}><Plus/></button>
        </>:<button aria-label="连接测试" onClick={()=>setTestOpen(true)} disabled={busy||!loaded}><Cable size={20}/></button>}
        {(tab!=='模型'||dirty||balanceDraft)&&<button className="provider-primary" aria-label="保存配置" onClick={()=>void save()} disabled={busy||!loaded||(tab==='高级设置' && reasoning.blocked && !!model)}><Save size={17}/>{busy?'保存中…':'保存'}</button>}
      </div>
    </div>
    {testOpen&&<ConnectionTestDialog providerIcon={preset?.icon} providerName={title} layout={pickerLayout}
      quotaProvider={profile?.base_url===url.trim() && !key.trim() && !/^https:\/\/api\.openai\.com(?:\/|$)/i.test(url) ? profile.id : undefined}
      quotaCache={quotaCache} choices={models.flatMap(id=>{
        const {type,name,inputs,outputs,abilities,route}=properties(id);
        return type==='chat'?[{id,type,name,inputs,outputs,abilities,hasRoute:!!route}]:[];
      })} initial={model} runtime={()=>({...runtime(),provider_id:profile?.id})}
      onProvider={()=>{setTestOpen(false);selectTab('配置')}} onClose={()=>setTestOpen(false)}/>}
    {sheet&&<ComposerDrawer open centered={['removeModel','delete','discard'].includes(sheet)} title={sheet==='models'?'可用模型':sheet==='removeModel'?'删除模型确认':sheet==='share'?'分享提供方':sheet==='discard'?'放弃修改':sheet==='delete'?'移除提供方':'提供方操作'} onClose={closeSheet} className={'provider-sheet sp-surface '+(sheet==='models'?'provider-catalog-sheet':['removeModel','delete','discard'].includes(sheet)?'provider-alert':'')} layerClassName="provider-sheet-layer sp-surface">
      {sheet==='models'&&<><div className="catalog-heading"><button type="button" className="catalog-back" aria-label="返回模型列表" onClick={closeSheet}><ArrowLeft size={20}/></button><h2>可用模型</h2><button aria-label="刷新模型列表" disabled={fetching} onClick={()=>void loadCatalog(true)}><RefreshCw size={17}/></button>
        <button disabled={busy||!shown.length} onClick={()=>{const add=shown.filter(m=>!models.includes(m));if(add.length)chooseModels([...models,...add]);else chooseModels(models.filter(id=>!shown.includes(id)))}}>{shown.some(id=>!models.includes(id))?'全选':'取消选择'}</button></div>
        <div className="provider-pick-list pm-catalog">{shown.map(id=><div className="pm-card" key={id}>
          <button aria-label={'配置 '+id} onClick={()=>{setSheet(null);setEditing(id)}}><ModelCardContent id={id} options={properties(id)} brand={preset?.icon}/></button>
          <button aria-label={(models.includes(id)?'移除 ':'添加 ')+id} onClick={()=>models.includes(id)?chooseModels(models.filter(m=>m!==id)):chooseModels([...models,id])}>{models.includes(id)?<Check/>:<Plus/>}</button></div>)}
          {catalogError&&<p role="alert">{catalogError}</p>}{fetching?<p role="status">正在读取模型列表…</p>:!shown.length&&!catalogError&&<p>没有匹配的模型</p>}</div>
        <label className="provider-filter"><Search size={17}/><input aria-label="搜索模型" value={filter} placeholder="筛选模型" onChange={e=>setFilter(e.target.value)}/></label>
        </>}
      {sheet==='removeModel'&&<><h2>删除模型？</h2><p>{removing.map(id=>properties(id).name).join('、')}</p><div className="provider-model-actions"><button onClick={closeModelConfirmation}>取消</button><button onClick={()=>{chooseModels(models.filter(id=>!removing.includes(id)));setOptions(old=>Object.fromEntries(Object.entries(old).filter(([id])=>!removing.includes(id))));closeModelConfirmation()}}>删除</button></div></>}
      {sheet==='menu'&&<div className="provider-menu"><button onClick={()=>{setError('');setSheet('share');}}><Share2/>分享已保存配置</button><button disabled={profile?.is_default} onClick={()=>setSheet('delete')}><Trash2/>移除提供方</button></div>}
      {sheet==='discard'&&<><h2>放弃未保存的修改？</h2><div className="provider-model-actions"><button onClick={closeSheet}>继续编辑</button><button onClick={onBack}>放弃修改</button></div></>}
      {sheet==='delete'&&<><h2>移除「{profile?.display_name}」？</h2><div className="provider-model-actions"><button disabled={busy} onClick={closeSheet}>取消</button><button disabled={busy} onClick={()=>void run(async()=>{if(profile){await deleteAiProvider(profile.id);if(alive.current)onDeleted();}})}>移除</button></div></>}
      {sheet==='share'&&<div className="provider-transfer"><h2>分享提供方</h2><p>分享码包含 API 密钥和已保存的请求头。</p>
        {!code?<button className="provider-primary" disabled={busy} onClick={()=>void share()}>生成含密钥的分享码</button>:<>
          {code.length<=2300?<QRCodeSVG value={code} level="L" marginSize={4} size={256} title="提供方配置二维码"/>:<p>配置较长，请使用文本分享码。</p>}
          <div className="provider-model-actions"><button onClick={async()=>{try{await navigator.clipboard.writeText(code);setNotice('已复制');}catch{setCodeText(true);}}}><Copy size={16}/>复制分享码</button>
          {(nativeShare||typeof navigator.share==='function')&&<button onClick={async()=>{try{if(nativeShare)nativeShare.send(code);else await navigator.share({text:code});}catch(e){if((e as Error).name!=='AbortError')setCodeText(true);}}}><Share2 size={16}/>分享</button>}</div>
          {codeText&&<textarea aria-label="提供方分享码" readOnly value={code} onFocus={e=>e.target.select()}/>}
          {notice&&<p role="status"><Check size={15}/>{notice}</p>}</>}
      </div>}
      {error&&sheet&&<p className="form-error" role="alert">{error}</p>}
    </ComposerDrawer>}
  </div>;
}
