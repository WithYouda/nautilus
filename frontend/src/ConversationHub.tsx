import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { useSyncRefresh } from './SyncUpdates';
import { dissolveElement } from './deleteDissolve';
import { PurgeScopeNotice, usePurgeScope } from './SyncPurgeScope';
import HubRows, {itemKey,kindNames,swatch} from './HubRows';
import HubIcon, {type HubIconName} from './HubIcon';
import { readHub,moveHubConversation,fileHubConversation,purgeHubConversation,saveCategory,deleteCategory,saveFilters,orderHub,
  type HubConversation,type HubFilters,type HubData,type Collection,type HubCategory,type HubKind } from './conversation-hub-api';
import './styles/conversation-hub.css';
export type {HubConversation} from './conversation-hub-api';

const defaults:HubFilters={categories:[],types:[],days:0,sort:'recent'};
const sorts={recent:'最近聊天',oldest:'最早聊天',newest:'最近创建',first:'最早创建',manual:'手动排序'};
type Panel='row'|'assign'|'rename'|'categories'|'edit'|'name'|'deleteCategory'|'filters';
type Menu={anchor:HTMLElement;trail:Panel[];item?:HubConversation;category?:HubCategory};
const headings:Record<Panel,string>={row:'对话操作',assign:'调整分类',rename:'修改标题',categories:'管理分类',edit:'编辑分类',name:'分类名称',deleteCategory:'删除分类',filters:'筛选与排序'};
function ordered(items:HubConversation[],sort:HubFilters['sort']){
  return [...items].sort((a,b)=>{
    if(a.pinned!==b.pinned)return Number(b.pinned)-Number(a.pinned);
    const rank=(a.rank??Infinity)-(b.rank??Infinity);
    if(sort==='manual')return rank||Date.parse(b.last_at)-Date.parse(a.last_at);
    const field=sort==='recent'||sort==='oldest'?'last_at':'created_at';
    return (Date.parse(a[field])-Date.parse(b[field]))*(sort==='recent'||sort==='newest'?-1:1)||rank||a.id.localeCompare(b.id);
  });
}
function HubTabs({categories,selected,select,added}:{categories:HubCategory[];selected:string[];select:(id?:string)=>void;added:string}){
  const ref=useRef<HTMLDivElement>(null),drag=useRef<{x:number;left:number}|null>(null),suppress=useRef(false);
  useEffect(()=>{
    const el=ref.current!;
    function wheel(e:WheelEvent){if(e.ctrlKey||e.shiftKey||Math.abs(e.deltaX)>=Math.abs(e.deltaY))return;
      const before=el.scrollLeft;el.scrollLeft+=e.deltaY*(e.deltaMode===1?16:e.deltaMode===2?el.clientWidth:1);if(before!==el.scrollLeft)e.preventDefault();}
    el.addEventListener('wheel',wheel,{passive:false});return()=>el.removeEventListener('wheel',wheel);
  },[]);
  useLayoutEffect(()=>{if(added)ref.current?.querySelector<HTMLElement>('[data-id="'+CSS.escape(added)+'"]')?.scrollIntoView({block:'nearest',inline:'nearest'});},[added]);
  return <div className="hub-tabs" role="group" aria-label="按内容分类" ref={ref}
    onPointerDown={e=>{suppress.current=false;if(e.pointerType==='mouse'&&e.button===0&&e.currentTarget.scrollWidth>e.currentTarget.clientWidth){
      drag.current={x:e.clientX,left:e.currentTarget.scrollLeft};(e.target as HTMLElement).setPointerCapture(e.pointerId);}}}
    onPointerMove={e=>{const d=drag.current;if(!d)return;const dx=e.clientX-d.x;if(Math.abs(dx)>=5||suppress.current){suppress.current=true;e.currentTarget.scrollLeft=d.left-dx;}}}
    onLostPointerCapture={()=>{drag.current=null;}} onClickCapture={e=>{if(suppress.current&&e.detail){suppress.current=false;e.stopPropagation();}}}>
    <button aria-pressed={!selected.length} onClick={()=>select()}>全部</button>
    {categories.map(c=><button key={c.id} data-id={c.id} aria-pressed={selected.includes(c.id)} onClick={()=>select(c.id)}>{c.name}</button>)}
  </div>;
}
function PurgeDialog({item,busy,close,remove,error}:{item:HubConversation;busy:boolean;close:()=>void;remove:(digest?:string)=>void;error:string}){
  const ref=useRef<HTMLDialogElement>(null);
  const kind=item.kind==='coach'?'coach_conversation':item.source==='discussion'?'question_discussion':'ordinary_conversation';
  const scope=usePurgeScope(kind,item.id,true);
  useEffect(()=>{const dialog=ref.current!;dialog.showModal();return()=>dialog.close();},[]);
  return <dialog className="hub-confirm" ref={ref} onCancel={e=>{e.preventDefault();if(!busy)close();}} aria-labelledby="hub-confirm-title"
    onClick={e=>{if(e.target===ref.current&&!busy)close();}}>
    <div><h2 id="hub-confirm-title">永久删除对话？</h2><p>「{item.title}」将被永久删除，无法还原。</p><PurgeScopeNotice value={scope}/>
    {error&&<p role="alert">{error}</p>}<footer><button autoFocus onClick={close} disabled={busy}>取消</button>
      <button className="hub-confirm-danger" disabled={busy||!scope.ready} onClick={()=>remove(scope.scope?.digest)}>永久删除</button></footer></div>
  </dialog>;
}
export default function ConversationHub({onOpen,onNew,busy}:{onOpen:(item:HubConversation)=>void;onNew:()=>void;busy:boolean}){
  const [data,setData]=useState<HubData|null>(null),[epoch,refresh]=useState(0),[error,setError]=useState(''),
    [collection,setCollection]=useState<Collection>('inbox'),[query,setQuery]=useState(''),[menu,setMenu]=useState<Menu|null>(null),
    [notice,setNotice]=useState(''),[text,setText]=useState(''),[sorting,setSorting]=useState(false),[pending,setPending]=useState(false),
    [confirmation,setConfirmation]=useState<HubConversation|null>(null),[undo,setUndo]=useState<HubConversation|null>(null),[added,setAdded]=useState('');
  const page=useRef<HTMLElement>(null),box=useRef<HTMLDivElement>(null),search=useRef<HTMLLabelElement>(null),
    locked=useRef(false),alive=useRef(true),sequence=useRef(0),undoTimer=useRef(0);
  const panel=menu?.trail.at(-1),item=menu?.item,category=menu?.category,filters=data?.filters??defaults,categories=data?.categories??[];
  useEffect(()=>{alive.current=true;return()=>{alive.current=false;clearTimeout(undoTimer.current);};},[]);
  useSyncRefresh(()=>refresh(n=>n+1));
  useEffect(()=>{
    if(locked.current)return;
    const version=++sequence.current;let active=true;
    void readHub().then(result=>{if(active&&sequence.current===version){setData(result);setError('');}}).catch(e=>{if(active&&sequence.current===version)setError(e.message);});
    return()=>{active=false;};
  },[epoch]);
  function closeMenu(){setMenu(null);setError('');menu?.anchor.focus({preventScroll:true});}
  function back(){
    if(locked.current)return true;
    if(confirmation){setConfirmation(null);setError('');return true;}
    if(menu){if(menu.trail.length>1){setMenu({...menu,trail:menu.trail.slice(0,-1)});setError('');}else closeMenu();return true;}
    if(sorting){setSorting(false);return true;}
    if(collection!=='inbox'){switchCollection('inbox');return true;}
    return false;
  }
  useEffect(()=>{
    const native=(e:Event)=>{if(back())e.preventDefault();},key=(e:KeyboardEvent)=>{if(e.key==='Escape'&&!confirmation&&back())e.preventDefault();};
    document.addEventListener('nautilus:study-back',native);document.addEventListener('keydown',key);
    return()=>{document.removeEventListener('nautilus:study-back',native);document.removeEventListener('keydown',key);};
  });
  useLayoutEffect(()=>{
    if(!menu||!box.current)return;
    const el=box.current;
    function position(){
      const bounds=page.current!.getBoundingClientRect(),anchor=menu!.anchor.getBoundingClientRect();
      const toolbar=menu!.trail[0]==='categories'||menu!.trail[0]==='filters';
      const right=toolbar?search.current!.getBoundingClientRect().right:anchor.right;
      const bottom=Math.min(window.innerHeight,bounds.bottom)-12,topBound=Math.max(bounds.top,0)+6;
      el.style.left=Math.max(bounds.left+8,Math.min(right-el.offsetWidth,bounds.right-el.offsetWidth-8))+'px';
      el.style.maxHeight=(toolbar?Math.max(65,bottom-anchor.bottom-5):Math.max(80,bottom-topBound))+'px';
      const below=anchor.bottom+(toolbar?5:3);
      el.style.top=(toolbar||below+el.offsetHeight<=bottom?below:Math.max(topBound,Math.min(bottom-el.offsetHeight,anchor.top-el.offsetHeight-3)))+'px';
    }
    position();window.addEventListener('resize',position);return()=>window.removeEventListener('resize',position);
  },[menu,data,error]);
  async function run(operation:()=>Promise<unknown>,after?:()=>void){
    if(locked.current)return;
    locked.current=true;sequence.current++;setPending(true);setError('');
    try{
      await operation();
      const latest=await readHub();
      if(alive.current){setData(latest);after?.();}
    }catch(e){if(alive.current)setError(e instanceof Error?e.message:'操作未完成，请重试。');}
    finally{locked.current=false;if(alive.current)setPending(false);}
  }
  function switchCollection(next:Collection){
    setCollection(next);setNotice('');setSorting(false);setMenu(null);setError('');if(next!==collection){setQuery('');setUndo(null);page.current?.querySelector('.hub-list')?.scrollTo(0,0);}
  }
  function enter(anchor:HTMLElement,p:Panel,target?:HubConversation){
    setError('');setMenu({anchor,trail:[p],item:target});
  }
  function push(p:Panel,cat?:HubCategory){
    if(!menu)return;
    setError('');setText(p==='rename'?item?.title??'':p==='name'?(cat?.name??''):'');
    setMenu({...menu,category:cat,trail:[...menu.trail,p]});
  }
  function changeFilters(next:HubFilters){void run(()=>saveFilters(next));}
  const all=ordered(data?.items??[],filters.sort);
  const start=new Date();start.setHours(0,0,0,0);start.setDate(start.getDate()-(filters.days||1)+1);
  const selected=filters.categories.filter(id=>categories.some(c=>c.id===id));
  const visible=all.filter(i=>i.collection===collection&&i.title.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase())&&
    (collection!=='inbox'||(!selected.length||selected.includes(i.category_id??''))&&(!filters.types.length||filters.types.includes(i.kind))&&(!filters.days||Date.parse(i.last_at)>=+start)));
  function rowElement(i:HubConversation){return page.current?.querySelector<HTMLElement>('[data-key="'+CSS.escape(itemKey(i))+'"]');}
  function move(i:HubConversation,action:'archive'|'unarchive'|'trash'|'restore'){
    const row=rowElement(i);setMenu(null);
    void run(async()=>{
      await moveHubConversation(i.id,action,i.source);
      if(action==='trash'&&row?.isConnected)await dissolveElement(row);
    },()=>{if(action==='trash'){clearTimeout(undoTimer.current);setUndo(i);undoTimer.current=window.setTimeout(()=>setUndo(null),5500);}
      else if(action==='restore')setUndo(null);});
  }
  function reorder(i:HubConversation,target:HubConversation){
    if(locked.current||i.pinned!==target.pinned)return;
    const rows=all.filter(a=>a.collection==='inbox'),from=rows.indexOf(i),to=rows.indexOf(target);
    rows.splice(from,1);rows.splice(to,0,i);
    const ranks=new Map(rows.map((a,n)=>[itemKey(a),n]));
    const old=data!;
    setData({...old,items:old.items.map(a=>ranks.has(itemKey(a))?{...a,rank:ranks.get(itemKey(a))!}:a)});
    void run(async()=>{try{await orderHub(rows);}catch(e){setData(old);throw e;}});
  }
  function beginSort(){
    if(filters.sort==='manual'){setMenu(null);setSorting(true);return;}
    void run(async()=>{await orderHub(all.filter(i=>i.collection==='inbox'));await saveFilters({...filters,sort:'manual'});},()=>{setMenu(null);setSorting(true);});
  }
  function row(label:string,action:()=>void,icon?:HubIconName,end?:HubIconName,danger=false,extra?:ReactNode){
    return <button type="button" key={label} className={'hub-menu-row'+(danger?' danger':'')} disabled={pending} onClick={action}>
      {icon&&<HubIcon name={icon}/>} {extra}<span>{label}</span>{end&&<HubIcon name={end} className="hub-end"/>}</button>;
  }
  const toggle=<T,>(values:T[],value:T)=>values.includes(value)?values.filter(v=>v!==value):[...values,value];
  function choices(label:string,values:[string,string][],active:(v:string)=>boolean,apply:(v:string)=>void){
    return <div className="hub-choice-group"><p>{label}</p><div>{values.map(([v,name])=><button key={v} disabled={pending} aria-pressed={active(v)} onClick={()=>apply(v)}>{name}</button>)}</div></div>;
  }
  function panelBody(){
    if(panel==='row'&&item){
      if(collection==='trash')return <>{row(item.status==='archived'?'还原到已归档':'还原到学习室',()=>move(item,'restore'),'restore')}{row('永久删除',()=>{setMenu(null);setConfirmation(item);},'trash',undefined,true)}</>;
      if(collection==='archive')return <>{row('移回学习室',()=>move(item,'unarchive'),'restore')}{row('移入垃圾桶',()=>move(item,'trash'),'trash',undefined,true)}</>;
      return <>{row(item.pinned?'取消置顶':'置顶',()=>void run(()=>fileHubConversation(item,'pin',!item.pinned),closeMenu),'pin')}
        {row('调整分类',()=>push('assign'),'category')}{row('调整顺序',beginSort,'reorder')}{row('重命名',()=>push('rename'),'rename')}
        {row('归档',()=>move(item,'archive'),'archive')}{row('移入垃圾桶',()=>move(item,'trash'),'trash',undefined,true)}</>;
    }
    if(panel==='assign'&&item)return <>{categories.map(c=>row(c.name,()=>void run(()=>fileHubConversation(item,'category',item.category_id===c.id?null:c.id),closeMenu),
      undefined,item.category_id===c.id?'check':undefined))}{row('新建分类',()=>push('name'),'plus')}</>;
    if(panel==='categories')return <>{categories.map(c=><div key={c.id} data-category-entry={c.id}>{row(c.name,()=>push('edit',c),undefined,'next',false,<i className="hub-swatch" style={{background:swatch(c.id)}}/>)}</div>)}{row('新建分类',()=>push('name'),'plus')}</>;
    if(panel==='edit'&&category)return <><p>{category.name}</p>{row('重命名',()=>push('name',category),'rename')}{row('删除分类',()=>push('deleteCategory',category),'trash',undefined,true)}</>;
    if(panel==='deleteCategory'&&category)return <><p>删除「{category.name}」？对话会保留。</p>{row('取消',back)}{row('删除分类',()=>{
      const id=category.id;setMenu({...menu!,trail:['categories']});
      void run(async()=>{await deleteCategory(id);const el=box.current?.querySelector<HTMLElement>('[data-category-entry="'+CSS.escape(id)+'"]');if(el)await dissolveElement(el);});
    },'trash',undefined,true)}</>;
    if(panel==='rename'||panel==='name')return <form onSubmit={e=>{
      e.preventDefault();const name=text.trim();if(!name){setError('请输入'+(panel==='name'?'分类名称':'对话标题'));return;}
      if(panel==='rename'&&item)void run(()=>fileHubConversation(item,'rename',name),closeMenu);
      else{let id='';void run(async()=>{id=(await saveCategory(name,category?.id)).id;},()=>{if(!category)setAdded(id);setMenu({...menu!,trail:menu!.trail.slice(0,-1)});});}
    }}><input autoFocus aria-label={panel==='name'?'分类名称':'对话标题'} value={text} maxLength={panel==='name'?80:120} onChange={e=>setText(e.target.value)}/><button disabled={pending} className="hub-menu-row" type="submit"><span>保存</span><HubIcon name="check"/></button></form>;
    if(panel==='filters')return <>
      {choices('对话类型',Object.entries(kindNames),v=>filters.types.includes(v as HubKind),v=>changeFilters({...filters,types:toggle(filters.types,v as HubKind)}))}
      {choices('内容分类',categories.map(c=>[c.id,c.name]),v=>selected.includes(v),v=>changeFilters({...filters,categories:toggle(selected,v)}))}
      {choices('聊天时间',[['0','不限'],['1','今天'],['7','近7天'],['30','近30天']],v=>+v===filters.days,v=>changeFilters({...filters,days:+v}))}
      {choices('排序',Object.entries(sorts),v=>v===filters.sort,v=>{
        const next={...filters,sort:v as HubFilters['sort']};
        if(v==='manual'&&!all.some(i=>i.rank!==null))void run(async()=>{await orderHub(all.filter(i=>i.collection==='inbox'));await saveFilters(next);});
        else changeFilters(next);
      })}{row('恢复默认',()=>void run(()=>saveFilters(defaults),closeMenu))}</>;
  }
  function iconButton(label:string,icon:HubIconName,action:(anchor:HTMLElement)=>void,pressed?:boolean,classname='hub-icon'){
    return <button type="button" className={classname} disabled={busy||pending} aria-label={label} title={label} aria-pressed={pressed}
      onClick={e=>action(e.currentTarget)}><HubIcon name={icon}/></button>;
  }
  return <section className={'study-hub conversation-hub'+(sorting?' is-reordering':'')} data-collection={collection} aria-label="学习室入口" ref={page}>
    <header className="hub-header"><h1><i aria-hidden="true"/>学习室</h1>{collection==='inbox'&&<div className="hub-head-tools">
      {iconButton('筛选与排序','filter',a=>enter(a,'filters'))}{iconButton('新对话','plus',onNew,undefined,'hub-new-btn')}</div>}</header>
    <div className="hub-search-row"><label ref={search} className="hub-search-box"><HubIcon name="search"/>
      <input type="search" aria-label="查找对话" placeholder="查找对话" value={query} onChange={e=>setQuery(e.target.value)}/></label></div>
    <div className="hub-categories"><HubTabs categories={categories} selected={collection==='inbox'?selected:['collection']} added={added}
      select={id=>{if(locked.current)return;switchCollection('inbox');changeFilters({...filters,categories:id?[id]:[]});}}/>
      {iconButton('管理分类','add',a=>enter(a,'categories'))}
      <div className="hub-collections" role="group" aria-label="对话收纳">{iconButton('已归档','archive',()=>switchCollection('archive'),collection==='archive')}
      {iconButton('垃圾桶','trash',()=>switchCollection('trash'),collection==='trash')}</div></div>
    {notice&&<p role="status">{notice}</p>}
    {sorting&&<div className="hub-sortbar"><span>拖动调整顺序</span><button onClick={()=>setSorting(false)}>完成</button></div>}
    {!data&&!error&&<p role="status">正在读取对话…</p>}
    {error&&!menu&&!confirmation&&<p role="alert">{error} <button onClick={()=>refresh(n=>n+1)}>重试</button></p>}
    <HubRows items={visible} categories={categories} sorting={sorting} disabled={busy||pending} open={onOpen} menu={(i,a)=>enter(a,'row',i)} trash={i=>move(i,'trash')} reorder={reorder}/>
    {data&&!visible.length&&<p className="hub-empty">{query?'没有符合条件的对话':collection==='trash'?'垃圾桶是空的':collection==='archive'?'还没有归档的对话':'没有符合条件的对话'}</p>}
    {undo&&<div className="hub-undo"><span role="status">已移入垃圾桶</span><button disabled={pending} onClick={()=>move(undo,'restore')}>撤销</button></div>}
    {menu&&panel&&<div className="hub-overlay" onClick={e=>{if(e.target===e.currentTarget&&!pending)closeMenu();}}>
      <div role="dialog" aria-label={headings[panel]} ref={box} className="hub-menu" data-panel={panel}>
        {panel!=='row'&&<header><button aria-label="返回" onClick={back}><HubIcon name="back"/></button><h2>{headings[panel]}</h2></header>}
        {panelBody()}{error&&<p role="alert">{error}</p>}</div></div>}
    {confirmation&&<PurgeDialog item={confirmation} busy={pending} close={()=>{setConfirmation(null);setError('');}} error={error} remove={digest=>{
      const target=confirmation,el=rowElement(target);void run(async()=>{const result=await purgeHubConversation(target,digest);setConfirmation(null);
        if(result.status==='pending')setNotice('已在本机删除，其他设备将在连接后清除。');if(el?.isConnected)await dissolveElement(el);});
    }}/>}
  </section>;
}
