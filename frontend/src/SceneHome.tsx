import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { ArrowRight, X } from 'lucide-react';
import { getCoach, type CoachView } from './background-coach-api';
import BackgroundCoach from './BackgroundCoach';
import HomeStatistics from './HomeStatistics';
import LearningMarkdown from './LearningMarkdown';
import { deviceZone, getStatistics, homeOverview, localDate, type HomeItem, type HomeOverview, type ResumeEntry, type Statistics } from './home-api';
import type { UserPreferences } from './preferences';
import { getPreferences } from './preferences';

import { createSceneMotion, type ScenePanel as Panel } from './scene-motion';
export default function SceneHome({ onResume, onPlans, onReview, onCoach, onNew, opening }: {
  onResume: (entry: ResumeEntry) => void; onPlans: (id?: string) => void; onReview: (id: string) => void; onCoach: () => void; onNew: () => void; opening: boolean;
}) {
  const [panel,setPanel] = useState<Panel | null>(null), [zone,setZone] = useState(deviceZone), [overview,setOverview] = useState<HomeOverview | null>(null), [stats,setStats] = useState<Statistics | null>(null), [coach,setCoach] = useState<CoachView | null>(null);
  const [name,setName] = useState('老师'), [errors,setErrors] = useState<Record<string,string>>({}), [reload,setReload] = useState(0);
  const rootRef=useRef<HTMLElement>(null),canvasRef=useRef<HTMLCanvasElement>(null),motion=useRef<ReturnType<typeof createSceneMotion>|null>(null);
  const panelRef = useRef<HTMLElement>(null), trigger = useRef<HTMLElement | null>(null);
  useEffect(()=>{
    let alive = true;
    setOverview(null);setStats(null);setCoach(null);setErrors({});
    const failed = (key:string,cause:unknown) => {if(alive)setErrors(old=>({...old,[key]:cause instanceof Error?cause.message:'读取失败，请重试。'}));};
    void homeOverview(zone).then(v=>{if(alive)setOverview(v);}).catch(e=>failed('overview',e));
    void getStatistics('week',localDate(zone),zone).then(v=>{if(alive)setStats(v);}).catch(e=>failed('stats',e));
    void getCoach('global').then(v=>{if(alive)setCoach(v);}).catch(e=>failed('coach',e));
    void getPreferences().then(v=>{if(alive)setName(v.teacher_display_name||'老师');}).catch(e=>failed('name',e));
    return ()=>{alive=false;};
  },[zone,reload]);
  useEffect(()=>{
    const refresh = ()=>setReload(n=>n+1), preference = (e:Event)=>setName((e as CustomEvent<UserPreferences>).detail.teacher_display_name||'老师');
    window.addEventListener('focus',refresh);window.addEventListener('nautilus:clock-changed',refresh);window.addEventListener('nautilus:preferences-changed',preference);
    return ()=>{window.removeEventListener('focus',refresh);window.removeEventListener('nautilus:clock-changed',refresh);window.removeEventListener('nautilus:preferences-changed',preference);};
  },[]);
  useLayoutEffect(()=>{motion.current=createSceneMotion(rootRef.current!,canvasRef.current!);return()=>{motion.current?.destroy();motion.current=null;};},[]);
  useLayoutEffect(()=>{if(panel&&panelRef.current)void motion.current?.open(panel,panelRef.current);},[panel]);
  useLayoutEffect(()=>{motion.current?.refresh();},[overview,stats,coach,name]);
  useEffect(()=>{const escape=(event:KeyboardEvent)=>{if(event.key==='Escape'&&panel)close();};window.addEventListener('keydown',escape);return()=>window.removeEventListener('keydown',escape);},[panel]);
  function open(value:Panel){ if(panel)return;trigger.current=document.activeElement as HTMLElement;setPanel(value); }
  function close(){motion.current?.close(()=>{setPanel(null);requestAnimationFrame(()=>trigger.current?.focus());});}
  const latest = overview?.resume;
  const pending = overview?.items.filter(i=>i.status!=='completed') ?? [], completed = overview?.items.filter(i=>i.status==='completed') ?? [];
  const failure = (key:string) => errors[key] ? <p className="scene-error" role="alert">{errors[key]} <button onClick={()=>setReload(n=>n+1)}>重试</button></p> : null;
  function item(row:HomeItem){
    const same = row.kind==='task' && latest?.brief?.action_id===row.action_id;
    return <li key={row.id}><div><strong>{row.title}</strong><small>{row.plan_title}{row.plan_title?' · ':''}{new Intl.DateTimeFormat('zh-CN',{timeZone:zone,month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'}).format(new Date(row.due_at))}{row.estimate_min!==null?` · 预计${row.estimate_min}${row.estimate_max!==row.estimate_min?`–${row.estimate_max}`:''}分钟`:''}</small></div><button disabled={opening} onClick={()=>same&&latest?onResume(latest):row.kind==='review'?onReview(row.id):onPlans(row.plan_id??undefined)}>{row.status==='completed'?'回看':same?'继续学习':row.kind==='review'?'查看回访':'查看安排'} <ArrowRight size={14}/></button></li>;
  }
  return <section ref={rootRef} className={`scene-home${panel?' is-expanded':''}`} data-panel={panel??'home'} aria-label="学习首页">
    <canvas ref={canvasRef} className="scene-artwork" aria-hidden="true"/>
    <div className="scene-node-hits" aria-hidden={!!panel}>{(['records','today','resume','teacher'] as Panel[]).map((p,i)=><button key={p} data-motion-node={p} aria-label={['展开学习记录','展开今日学习','展开继续学习','展开老师'][i]} tabIndex={panel?-1:0} onClick={()=>open(p)}/>)}</div>
    <div className="scene-modules" aria-hidden={!!panel} inert={!!panel}>
      <article className="scene-module"><button className="scene-title" onClick={()=>open('records')}><span>学习记录</span></button><p>{stats?<>本周学习 <em>{stats.days}</em> 天</>:errors.stats?'记录暂不可读':'正在读取记录…'}</p><button className="scene-link" onClick={()=>open('records')}>查看记录 <ArrowRight/></button></article>
      <article className="scene-module"><button className="scene-title" onClick={()=>open('today')}><span>今日学习</span></button><p>{overview?<>待学 {pending.length} 项 · 完成 {completed.length} 项</>:errors.overview?'安排暂不可读':'正在读取安排…'}</p><p className="scene-summary">{pending[0]?.title??(overview?'今天还没有安排':'')}</p><button className="scene-link" onClick={()=>open('today')}>看安排 <ArrowRight/></button></article>
      <article className="scene-module"><button className="scene-title" onClick={()=>open('resume')}><span>继续学习</span></button><p className="scene-summary">{latest?.title??(overview?'从一个问题开始':'正在寻找上次学习…')}</p>{latest?.brief?.plan_title&&<small>{latest.brief.plan_title}</small>}<button className="scene-link" disabled={opening||(!overview&&!errors.overview)} onClick={()=>latest?onResume(latest):errors.overview?open('resume'):onNew()}>{latest?'继续学习':errors.overview?'查看详情':'开始学习'} <ArrowRight/></button></article>
      <article className="scene-module"><button className="scene-title scene-title--teacher" onClick={()=>open('teacher')}><span>{name}</span></button><p className="scene-summary">{coach?.candidates[0]?.title??(coach?'聊聊你的学习':errors.coach?'建议暂不可读':'正在读取建议…')}</p><button className="scene-link" onClick={()=>open('teacher')}>{coach?.candidates.length?'查看建议':'找老师聊聊'} <ArrowRight/></button></article>
    </div>{panel && <section ref={panelRef} tabIndex={-1} className={`scene-detail scene-detail--${panel}`} aria-label={{records:'学习记录',today:'今日学习',resume:'继续学习',teacher:name}[panel]}>
      <header><h2>{{records:'学习记录',today:'今日学习',resume:'继续学习',teacher:name}[panel]}</h2><button className="scene-close" onClick={close} aria-label="返回首页"><X size={22}/></button></header>
      {panel==='records'&&<><HomeStatistics initial={stats} timezone={zone} onTimezone={setZone}/></>}
      {panel==='today'&&<><div className="today-reading">{failure('overview')}{!overview&&!errors.overview?<p role="status">正在读取安排…</p>:overview&&<><p className="detail-summary">待学 {pending.length} 项 · 完成 {completed.length} 项</p>{pending.length?<ul className="home-task-list">{pending.map(item)}</ul>:<p>今天没有待学安排。可以继续上次的学习，或在计划里安排下一步。</p>}{completed.length>0&&<details><summary>已完成 · {completed.length} 项</summary><ul className="home-task-list">{completed.map(item)}</ul></details>}{overview.overdue.length>0&&<details><summary>此前未完成 · {overview.overdue.length} 项</summary><ul className="home-task-list">{overview.overdue.map(item)}</ul></details>}<button className="scene-link" onClick={()=>onPlans()}>查看计划 <ArrowRight/></button></>}</div></>}
      {panel==='resume'&&<>{failure('overview')}{!overview&&!errors.overview?<p role="status">正在读取上次学习…</p>:latest?<div className="resume-reading"><h3>{latest.title}</h3>{latest.brief?.plan_title&&<p className="detail-summary">{latest.brief.plan_title}</p>}{latest.preview?<div className="resume-preview"><LearningMarkdown>{latest.preview.content}</LearningMarkdown></div>:<p>这段对话还没有已保存的老师回复。</p>}<button className="scene-link" onClick={()=>onResume(latest)} disabled={opening}>继续提问 <ArrowRight/></button></div>:overview&&<><p>还没有可继续的学习对话。</p><button className="scene-link" onClick={onNew}>开始学习 <ArrowRight/></button></>}</>}
      {panel==='teacher'&&<><div className="teacher-reading">{failure('name')}<button className="scene-link" disabled={opening} onClick={onCoach}>和{name}聊聊 <ArrowRight/></button><BackgroundCoach autoCheck={false} heading="学习建议" /></div></>}
    </section>}
  </section>;
}
