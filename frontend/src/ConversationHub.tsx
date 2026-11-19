import { useSyncRefresh } from './SyncUpdates';
import { useEffect, useState } from 'react';
import { learningRequest } from './api';
export type HubConversation = { id: string; title: string; kind: 'coach' | 'task' | 'independent' | 'discussion'; status: 'active' | 'archived'; last_at: string };
const labels = { coach: '老师对话', task: '任务学习', independent: '普通对话', discussion: '题目讨论' };
export default function ConversationHub({ onOpen, onNew, busy }: { onOpen: (item: HubConversation) => void; onNew: () => void; busy: boolean }) {
  const [items,setItems]=useState<HubConversation[]|null>(null),[error,setError]=useState(''),[query,setQuery]=useState(''),[kind,setKind]=useState('all'),[reload,setReload]=useState(0),[archived,setArchived]=useState(false);
  useSyncRefresh(() => setReload(n => n + 1));
  useEffect(()=>{let alive=true;setError('');void learningRequest<{items:HubConversation[]}>('/api/learning/home/conversations',{cache:'no-store'}).then(v=>{if(alive)setItems(v.items);}).catch(e=>{if(alive)setError(e.message);});return()=>{alive=false;};},[reload]);
  const shown=items?.filter(i=>(archived||i.status==='active')&&(kind==='all'||i.kind===kind)&&i.title.toLocaleLowerCase().includes(query.toLocaleLowerCase()));
  return <section className="workspace-page conversation-hub"><header><h1>学习室</h1><button className="scene-link" disabled={busy} onClick={onNew}>新的学习 ＋</button></header><div className="hub-filters"><input type="search" aria-label="查找对话" placeholder="查找对话" value={query} onChange={e=>setQuery(e.target.value)}/><select aria-label="对话类型" value={kind} onChange={e=>setKind(e.target.value)}><option value="all">全部类型</option>{Object.entries(labels).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select><label><input type="checkbox" checked={archived} onChange={e=>setArchived(e.target.checked)}/>含已归档</label></div>{error?<p role="alert">{error} <button onClick={()=>setReload(n=>n+1)}>重试</button></p>:!items?<p role="status">正在读取对话…</p>:!shown?.length?<p>没有符合条件的对话。</p>:<ul className="hub-list">{shown.map(i=><li key={`${i.kind}:${i.id}`}><button disabled={busy} onClick={()=>onOpen(i)}><strong>{i.title}</strong><small>{[i.kind==='independent'?'':labels[i.kind],i.status==='archived'?'已归档':'',new Date(i.last_at).toLocaleDateString()].filter(Boolean).join(' · ')}</small></button></li>)}</ul>}</section>;
}
