import { useState } from 'react';
import { ArrowDownToLine, ArrowLeft, ArrowUpFromLine, AudioLines, Brain, Check, FileBox, Image, Layers, MessageCircle, Pencil, Plus, SlidersHorizontal, Trash2, Type, Video, Wrench } from 'lucide-react';
import type { AbilityFlags, AiApiProtocol, AiProvider, AiProviderModel, ModelOptions } from './api';
import ComposerDrawer from './ComposerDrawer';
import TeachingRecordSettings from './TeachingRecordSettings';
import {ModelToolStatus} from './ProviderExtras';
import SearchSelect from './SearchSelect';
import { modelBrand } from './modelBrand';
import { protocolNames } from './providerPresets';
import './styles/provider-model-form.css';

const symbols = {chat:MessageCircle,embedding:Layers,image:Image,text:Type,video:Video,audio:AudioLines,tools:Wrench,reasoning:Brain};
type Attribute = keyof typeof symbols;
const names:Record<Attribute,string> = {chat:'对话',embedding:'嵌入',image:'图片',text:'文本',video:'视频',audio:'音频',tools:'工具调用',reasoning:'推理'};
function SymbolIcon({value}:{value:string}) {const Icon=symbols[value as Attribute] || FileBox;return <Icon size={18} aria-hidden="true"/>}
export function resolveAbilities(facts:AbilityFlags, overrides:AbilityFlags) {
  return (['tools','reasoning'] as const).filter(key=>overrides[key]??facts[key]??false);
}
export function modelProperties(id:string, record?:AiProviderModel):ModelOptions {
  const caps=record?.capabilities;
  return {name:record?.display_name || id,type:/^(gpt-image|dall-e)/i.test(id)?'image':/embedding/i.test(id)?'embedding':'chat',
    inputs:caps?.input_modalities ?? ['text'],outputs:caps?.output_modalities ?? [/^(gpt-image|dall-e)/i.test(id)?'image':'text'],
    abilities:[],context:caps?.max_context_tokens??(record?null:128000),route:null,headers:{},body:{}};
}
export function ModelAttributeTags({options,hasRoute}:{
  options: Pick<ModelOptions,'type'|'inputs'|'outputs'|'abilities'>; hasRoute:boolean;
}) {
  return <span className="pm-tags">
    <span className="pm-type" aria-label={names[options.type]}><SymbolIcon value={options.type}/></span>
    {([['inputs',ArrowDownToLine],['outputs',ArrowUpFromLine]] as const).map(([key,Direction])=>options[key].length>0&&<span className={'pm-'+key} key={key} aria-label={(key==='inputs'?'输入':'输出')+options[key].map(v=>names[v as Attribute]).join('、')}><Direction/>{options[key].map(v=><SymbolIcon key={v} value={v}/>)}</span>)}
    {options.abilities.map(v=><span className="pm-abilities" aria-label={names[v as Attribute]} key={v}><SymbolIcon value={v}/></span>)}{hasRoute&&<span aria-label="提供商重写"><SlidersHorizontal/></span>}
  </span>;
}
export function ModelCardContent({id,options,brand}:{id:string;options:ModelOptions;brand?:string}) {
  const logo=modelBrand(id) || brand;
  return <><span className="pm-brand">{logo?<img alt="" src={'/model-icons/'+logo+'.svg'}/>:<FileBox/>}</span><span className="pm-copy"><strong>{options.name || id}</strong><ModelAttributeTags options={options} hasRoute={!!options.route}/></span></>;
}

type DraftPair={name:string;value:string|null};
const headerChoices=['User-Agent','HTTP-Referer','X-Title','Referer','Origin','Accept-Language','anthropic-beta','OpenAI-Organization','OpenAI-Project'];
function Pairs({kind,rows,onChange}:{kind:'Headers'|'Body';rows:DraftPair[];onChange:(v:DraftPair[])=>void}) {
  const [menu,setMenu]=useState<number|null>(null);
  function patch(index:number,changes:Partial<DraftPair>){onChange(rows.map((row,i)=>i===index?{...row,...changes}:row))}
  return <section><div className="pm-section"><h3>自定义 {kind}</h3><button aria-label={'添加 '+kind} onClick={()=>onChange([...rows,{name:'',value:kind==='Body'?'""':''}])}><Plus/></button></div>
    {rows.map((row,i)=><div className="pm-pair" key={i}><div><label>{kind==='Body'?'键':'名称'}<input value={row.name} onChange={e=>patch(i,{name:e.target.value})}/></label>
    {kind==='Headers'&&<><button onClick={()=>setMenu(menu===i?null:i)}>常用请求头</button>{menu===i&&<div className="pm-header-options">{headerChoices.map(v=><button key={v} onClick={()=>{patch(i,{name:v});setMenu(null)}}>{v}</button>)}</div>}</>}
    <label>{kind==='Body'?'值（JSON）':'值'}{kind==='Body'?<textarea rows={3} value={row.value??''} onChange={e=>patch(i,{value:e.target.value})}/>:<input type="password" autoComplete="off" placeholder={row.value===null?'已保存':''} value={row.value??''} onChange={e=>patch(i,{value:e.target.value})}/>}</label></div>
    <button aria-label={'删除 '+kind} onClick={()=>onChange(rows.filter((_,j)=>j!==i))}><Trash2/></button></div>)}</section>;
}
type Props={modelOptions?:Record<string,ModelOptions>;profile?:AiProvider;recordId?:string;facts:(id:string,route:ModelOptions['route'])=>AbilityFlags;id:string;existing:boolean;initial:ModelOptions;url:string;protocol:AiApiProtocol;onClose:()=>void;onSave:(id:string,opts:ModelOptions)=>void;ids:string[]};
export default function ProviderModelForm(props:Props) {
  const [id,setId]=useState(props.id),[opt,setOpt]=useState(props.initial),[tab,setTab]=useState(0),[error,setError]=useState('');
  const facts=props.facts(id.trim(),opt.route);
  const overrides=opt.ability_overrides??{};
  const abilities=resolveAbilities(facts,overrides);
  const presets=[128000,200000,1000000];
  const [custom,setCustom]=useState(opt.context!==null&&!presets.includes(opt.context)),[length,setLength]=useState(String(opt.context??''));
  const [route,setRoute]=useState<ModelOptions['route']>(null);
  const [headers,setHeaders]=useState<DraftPair[]>(Object.entries(opt.headers).map(([name,value])=>({name,value})));
  const [body,setBody]=useState<DraftPair[]>(Object.entries(opt.body).map(([name,v])=>({name,value:JSON.stringify(v,null,2)})));
  function change<K extends keyof ModelOptions>(key:K,v:ModelOptions[K]) {setOpt(old=>({...old,[key]:v}));setError('')}
  function choices(label:string,key:'type'|'inputs'|'outputs'|'abilities',values:Attribute[]){
    const selected=key==='abilities'?abilities:opt[key];
    function toggle(value:Attribute){
      if(key==='abilities'){
        const ability=value as keyof AbilityFlags;
        change('ability_overrides',{...overrides,[ability]:!abilities.includes(ability)});
      }else if(key==='type'){
        change('type',value as ModelOptions['type']);
        if (value !== 'chat' && tab===2) setTab(0);
      }else{
        const old=opt[key];
        change(key,old.includes(value)?old.filter(item=>item!==value):[...old,value]);
      }
    }
    return <section><h3>{label}</h3><div className={'pm-choices pm-'+key}>{values.map(value=>{
      const ability=value as keyof AbilityFlags;
      const unknown=key==='abilities' && (overrides[ability]??facts[ability])===undefined;
      const name=value==='image'&&key==='type'?'图像':names[value];
      return <button key={value} aria-label={name} aria-pressed={Array.isArray(selected)?selected.includes(value):selected===value}
        data-unknown={unknown||undefined} title={unknown?name+' · 待确认':name} onClick={()=>toggle(value)}><SymbolIcon value={value}/></button>;
    })}</div></section>;
  }
  function save(){
    const trimmed=id.trim();
    if(!trimmed||!opt.name.trim()||(!props.existing&&props.ids.includes(trimmed))){setError('请填写唯一的模型 ID 和显示名称');return}
    if(custom && (!/^\d+$/.test(length)||Number(length)<1||Number(length)>2147483647)){setError('请输入有效的上下文长度');return}
    try {
      const collect=(rows:DraftPair[],isBody:boolean)=>Object.fromEntries(rows.map(({name,value},i)=>{
        const k=name.trim();if(!k||rows.slice(0,i).some(r=>r.name.trim().toLowerCase()===k.toLowerCase()))throw Error('请检查重复或空白的字段名');
        return [k,isBody?JSON.parse(value??''):value];
      }));
      props.onSave(trimmed,{...opt,abilities,ability_overrides:overrides,name:opt.name.trim(),context:custom?Number(length):opt.context,headers:collect(headers,false),body:collect(body,true)});
    }catch(e){setError(e instanceof SyntaxError?'请检查 Body 的 JSON 值':(e as Error).message)}
  }
  return <ComposerDrawer open onClose={props.onClose} title={props.existing?'编辑模型':'添加模型'} className="pm-form sp-surface" layerClassName="provider-sheet-layer sp-surface">
    <header><button aria-label="返回模型列表" onClick={props.onClose}><ArrowLeft/></button><h2>{props.existing?'编辑模型':'添加模型'}</h2></header>
    <nav>{(opt.type==='chat'?['基本设置','高级设置','内置工具']:['基本设置','高级设置']).map((t,i)=><button key={t} aria-pressed={tab===i} onClick={()=>setTab(i)}>{t}</button>)}</nav>
    <div className="pm-scroll">{tab===0?<><label>模型 ID<input readOnly={props.existing} maxLength={120} value={id} onChange={e=>{if(!opt.name||opt.name===id)change('name',e.target.value);setId(e.target.value)}}/></label>
    <label>显示名称<input value={opt.name} maxLength={120} onChange={e=>change('name',e.target.value)}/></label>
    {choices('模型类型','type',['chat','embedding','image'])}{choices('输入模态','inputs',['text','image','video','audio'])}{choices('输出模态','outputs',['text','image'])}
    {opt.type==='chat'&&<>{choices('能力','abilities',['tools','reasoning'])}<section><h3>上下文长度</h3><div className="pm-presets">{presets.map((v,i)=><button key={v} aria-pressed={!custom&&opt.context===v} onClick={()=>{setCustom(false);setLength(String(v));change('context',v)}}>{['128K','200K','1M'][i]}</button>)}<button aria-pressed={custom} onClick={()=>setCustom(true)}>自定义</button></div>
    {custom&&<label>自定义长度（tokens）<input type="number" min="1" value={length} onChange={e=>setLength(e.target.value)}/></label>}</section><TeachingRecordSettings provider={props.profile??null} fixedModel={props.recordId??''}/></>}</>:tab===1?<><section><h3>提供商重写</h3><p>为当前模型单独设置连接地址、密钥和接口类型。</p>
    {opt.route?<div className="pm-section"><span>{protocolNames[opt.route.protocol]}</span><button aria-label="编辑重写配置" onClick={()=>setRoute({...opt.route!})}><Pencil/></button><button aria-label="移除重写配置" onClick={()=>change('route',null)}><Trash2/></button></div>:<button className="pm-wide" onClick={()=>setRoute({url:props.url,protocol:props.protocol,key:''})}>添加重写配置</button>}</section>
    <Pairs kind="Headers" rows={headers} onChange={setHeaders}/><Pairs kind="Body" rows={body} onChange={setBody}/></>:<ModelToolStatus profile={props.profile} options={props.modelOptions} model={props.recordId}/>}</div>
    <footer>{error&&<p role="alert">{error}</p>}<button onClick={props.onClose}>取消</button><button className="pm-primary" onClick={save}>{props.existing?'保存':'添加'}</button></footer>
    {route&&<ComposerDrawer open onClose={()=>setRoute(null)} title="配置提供商重写" className="provider-sheet sp-surface pm-route" layerClassName="provider-sheet-layer sp-surface"><h2>配置提供商重写</h2>
    <label>接口类型<SearchSelect label="接口类型" value={route.protocol} options={Object.entries(protocolNames).map(([value,label])=>({value,label}))} onChange={v=>setRoute({...route,protocol:v as AiApiProtocol})}/></label>
    <label>API 地址<input type="url" value={route.url} onChange={e=>setRoute({...route,url:e.target.value})}/></label><label>API 密钥<input type="password" autoComplete="off" value={route.key??''} placeholder={route.key===null?'已保存':'沿用提供方密钥'} onChange={e=>setRoute({...route,key:e.target.value})}/></label>
    <button className="provider-primary" disabled={!route.url.trim()} onClick={()=>{change('route',route);setRoute(null)}}><Check/>保存</button></ComposerDrawer>}
  </ComposerDrawer>;
}
