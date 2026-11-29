import { useEffect, useRef, type PointerEvent } from 'react';
import type { HubConversation, HubCategory } from './conversation-hub-api';
import HubIcon from './HubIcon';

export const kindNames = {independent:'普通学习',task:'任务学习',plan:'规划对话',coach:'老师对话',discussion:'题目讨论'};
export const itemKey = (item:HubConversation) => item.source+':'+item.id;
export function swatch(id:string) {
  const colors=['var(--hub-blue)','var(--hub-red)','#668cab','#8d5768'];
  const defaults:Record<string,number>={math:0,calculus:0,ai:1,code:2,plan:3,algebra:2,physics:1};
  return colors[defaults[id]??(parseInt(id.slice(0,8),16)%colors.length)];
}
const reduced = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;
type Props = {items:HubConversation[]; categories:HubCategory[]; sorting:boolean; disabled:boolean;
  open:(item:HubConversation)=>void; menu:(item:HubConversation,anchor:HTMLElement)=>void;
  trash:(item:HubConversation)=>void; reorder:(item:HubConversation,target:HubConversation)=>void};
type Gesture = {id:number; x:number; y:number; from:number; timer:number; row:HTMLLIElement; item:HubConversation;
  mode:'tap'|'hold'|'swipe'|'drag'; reveal:number; start:number; at:number; group:HTMLLIElement[]; tops:number[];
  scroll:number; currentY:number; frame:number};
function timeLabel(value:string) {
  const date=new Date(value);
  return date.toDateString()===new Date().toDateString()?date.toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit',hour12:false}):date.toLocaleDateString('zh-CN',{month:'numeric',day:'numeric'});
}
export default function HubRows({items,categories,sorting,disabled,open,menu,trash,reorder}:Props) {
  const list=useRef<HTMLUListElement>(null), gesture=useRef<Gesture|null>(null), revealed=useRef<HTMLLIElement|null>(null), suppress=useRef(false);
  function closeSwipe() {
    const row=revealed.current;
    if(row){row.classList.remove('is-swiping','is-revealed','is-armed');row.style.removeProperty('--reveal');const trash=row.querySelector<HTMLButtonElement>('.hub-swipe-trash');if(trash){trash.tabIndex=-1;trash.setAttribute('aria-hidden','true');}}
    revealed.current=null;
  }
  useEffect(()=>{
    const outside=(e:globalThis.PointerEvent)=>{if(revealed.current&&!revealed.current.contains(e.target as Node))closeSwipe();};
    document.addEventListener('pointerdown',outside,true);
    return ()=>{document.removeEventListener('pointerdown',outside,true);const g=gesture.current;if(g){clearTimeout(g.timer);cancelAnimationFrame(g.frame);}};
  },[]);
  useEffect(()=>{
    closeSwipe();
    if(sorting&&!reduced()) list.current?.querySelectorAll('[data-open-chat]').forEach(row=>row.animate(
      [{transform:'none'},{transform:'translateX(-2px) rotate(-.55deg)'},{transform:'translateX(2px) rotate(.55deg)'},{transform:'translateX(-1px) rotate(-.25deg)'},{transform:'none'}],
      {duration:330,easing:'ease-in-out'}));
  },[sorting]);
  function down(e:PointerEvent<HTMLLIElement>,item:HubConversation) {
    if(!e.isPrimary||e.button!==0||disabled||(e.target as HTMLElement).closest('.hub-swipe-trash,.hub-row-more'))return;
    const row=e.currentTarget,anchor=row.querySelector<HTMLElement>('[data-open-chat]')!;
    const g:Gesture={id:e.pointerId,x:e.clientX,y:e.clientY,from:row===revealed.current?64:0,timer:0,row,item,
      mode:sorting?'drag':'tap',reveal:0,start:0,at:0,group:[],tops:[],scroll:list.current!.scrollTop,currentY:e.clientY,frame:0};
    if(revealed.current!==row)closeSwipe();
    gesture.current=g;suppress.current=false;
    // Keep the native click on the row button, including taps on its text.
    anchor.setPointerCapture(e.pointerId);
    if(sorting){
      g.group=Array.from(list.current!.querySelectorAll<HTMLLIElement>('li')).filter(n=>n.classList.contains('is-pinned')===item.pinned);
      g.tops=g.group.map(n=>n.getBoundingClientRect().top);
      g.start=g.at=g.group.indexOf(row);
      row.classList.add('is-dragging');list.current!.classList.add('is-shifting');
    }else g.timer=window.setTimeout(()=>{g.mode='hold';suppress.current=true;closeSwipe();menu(item,anchor);},430);
  }
  function paint(g:Gesture) {
    const ul=list.current!;
    const shift=g.currentY-g.y+ul.scrollTop-g.scroll, height=g.row.offsetHeight;
    const center=g.tops[g.start]+height/2+shift;
    let at=g.start;
    g.tops.forEach((top,i)=>{if(i<g.start&&center<top+g.group[i].offsetHeight/2)at=Math.min(at,i);
      if(i>g.start&&center>top+g.group[i].offsetHeight/2)at=Math.max(at,i);});
    g.at=at;
    g.group.forEach((row,i)=>row.style.transform='translateY('+(i===g.start?shift:i>g.start&&i<=at?-height:i<g.start&&i>=at?height:0)+'px)');
    const box=ul.getBoundingClientRect(),speed=g.currentY<box.top+35?-6:g.currentY>box.bottom-75?6:0;
    if(speed&&!g.frame)g.frame=requestAnimationFrame(()=>{g.frame=0;if(gesture.current!==g)return;const before=ul.scrollTop;ul.scrollTop+=speed;if(before!==ul.scrollTop)paint(g);});
  }
  function move(e:PointerEvent) {
    const g=gesture.current;if(!g||g.id!==e.pointerId)return;
    if(g.mode==='drag'){g.currentY=e.clientY;paint(g);return;}
    if(g.mode==='hold')return;
    const dx=e.clientX-g.x,dy=e.clientY-g.y;
    if(g.mode==='tap'){
      if(Math.max(Math.abs(dx),Math.abs(dy))<7)return;
      clearTimeout(g.timer);suppress.current=true;
      if(Math.abs(dx)<Math.abs(dy)*1.2||(dx>0&&!g.from)||g.item.collection==='trash'){gesture.current=null;return;}
      g.mode='swipe';revealed.current=g.row;g.row.classList.add('is-swiping');
    }
    g.reveal=Math.min(g.row.clientWidth,Math.max(0,g.from-dx));
    g.row.style.setProperty('--reveal',g.reveal+'px');g.row.classList.toggle('is-armed',g.reveal>=g.row.clientWidth*.56);
  }
  function finish(cancel:boolean) {
    const g=gesture.current;if(!g)return;
    clearTimeout(g.timer);cancelAnimationFrame(g.frame);gesture.current=null;
    if(g.mode==='tap')return;
    suppress.current=true;
    if(g.mode==='drag'){
      const before=g.group.map(n=>n.getBoundingClientRect().top);
      list.current?.classList.remove('is-shifting');g.row.classList.remove('is-dragging');
      g.group.forEach(n=>n.style.removeProperty('transform'));
      const target=items.find(i=>itemKey(i)===g.group[g.at].dataset.key);
      if(!cancel&&target&&g.at!==g.start)reorder(g.item,target);
      if(!reduced())requestAnimationFrame(()=>g.group.forEach((n,i)=>{const diff=before[i]-n.getBoundingClientRect().top;if(diff)n.animate(
        [{transform:'translateY('+diff+'px)'},{transform:'none'}],{duration:320,easing:'cubic-bezier(.22,1.48,.36,1)'});}));
    }else if(g.mode==='swipe'){
      if(!cancel&&g.reveal>=g.row.clientWidth*.56){closeSwipe();trash(g.item);}
      else if(!cancel&&g.reveal>=28){g.row.classList.remove('is-swiping','is-armed');g.row.classList.add('is-revealed');g.row.style.setProperty('--reveal','64px');const trash=g.row.querySelector<HTMLButtonElement>('.hub-swipe-trash');if(trash){trash.tabIndex=0;trash.setAttribute('aria-hidden','false');}}
      else closeSwipe();
    }
  }
  return <ul className="hub-list" ref={list} onPointerMove={move} onPointerUp={()=>finish(false)} onPointerCancel={()=>finish(true)}>
    {items.map(item=>{
      const cat=categories.find(c=>c.id===item.category_id),key=itemKey(item);
      return <li className={'hub-item'+(item.pinned?' is-pinned':'')} key={key} data-key={key} onPointerDown={e=>down(e,item)}
        onContextMenu={e=>{e.preventDefault();if(disabled)return;finish(true);closeSwipe();menu(item,e.currentTarget.querySelector('[data-open-chat]')!);}}
        onKeyDown={e=>{
          if(e.key==='ContextMenu'||e.key==='F10'&&e.shiftKey){e.preventDefault();menu(item,e.currentTarget.querySelector('[data-open-chat]')!);}
          if(sorting&&['ArrowUp','ArrowDown'].includes(e.key)){
            const same=items.filter(i=>i.pinned===item.pinned),next=same[same.indexOf(item)+(e.key==='ArrowUp'?-1:1)];
            e.preventDefault();if(next)reorder(item,next);
          }
        }}>
        <button type="button" className="hub-swipe-trash" aria-hidden="true" aria-label="移入垃圾桶" tabIndex={-1} disabled={disabled} onClick={()=>{closeSwipe();trash(item);}}><HubIcon name="trash"/></button>
        <button type="button" data-open-chat="" disabled={disabled} aria-label={(item.pinned?'已置顶，':'')+item.title} aria-haspopup="dialog" onClick={e=>{
          if(e.detail&&suppress.current){suppress.current=false;return;} if(revealed.current){closeSwipe();return;}
          if(!sorting){if(item.collection==='trash')menu(item,e.currentTarget);else open(item);}
        }}><span className="hub-row-head"><HubIcon name="pin" className="hub-pin"/><strong>{item.title}</strong><time>{timeLabel(item.last_at)}</time></span>
          <small className="hub-row-tags">{cat&&<i style={{background:swatch(cat.id)}}/>}{[item.kind==='independent'?'':kindNames[item.kind],cat?.name].filter(Boolean).join(' · ')}</small>
        </button>
        {sorting&&<button type="button" className="hub-grip" aria-label="移动位置"><HubIcon name="grip"/></button>}
        {item.collection!=='inbox'&&<button type="button" className="hub-row-more" aria-label="对话操作" onClick={e=>menu(item,e.currentTarget)}><HubIcon name="more"/></button>}
      </li>;
    })}
  </ul>;
}
