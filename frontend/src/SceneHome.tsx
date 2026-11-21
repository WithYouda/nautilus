import { useSyncRefresh } from './SyncUpdates';
import { initialBoot, markStartupStage, markVisualReady } from './boot';
import { lazy, Suspense, useEffect, useLayoutEffect, useRef, useState, type CSSProperties } from 'react';
import { ArrowRight, X } from 'lucide-react';
import { getCoach, type CoachView } from './background-coach-api';



import { deviceZone, getStatistics, homeOverview, localDate, type HomeItem, type HomeOverview, type ResumeEntry, type Statistics } from './home-api';
import type { UserPreferences } from './preferences';
import { getPreferences } from './preferences';

import { createSceneMotion, type ScenePanel as Panel } from './scene-motion';
const HomeStatistics=lazy(()=>import('./HomeStatistics'));
const LearningMarkdown=lazy(()=>import('./LearningMarkdown'));
const BackgroundCoach=lazy(()=>import('./BackgroundCoach'));
// Closed C1 contour without a speech tail; preserve the approved text metrics.
function SceneTitle({label, onClick}: {label:string; onClick:()=>void}) {
  const letters=Array.from(label),shown=letters.length>5?letters.slice(0,4).join('')+'…':label;
  const width=Math.max(108,108+(Array.from(shown).length-2)*33),tail=width-174;
  return <button className="scene-title" aria-label={label} title={label} onClick={onClick} style={{'--title-width':width} as CSSProperties}>
    <svg viewBox={`0 0 ${width} 60`} aria-hidden="true">
      <g transform="scale(1 .82)">
        <path fill="#FFFFFF" stroke="#FFFFFF" strokeWidth="6" d={`M0 61 L17 8 L${174+tail} 0 L${157+tail} 58 L8 72 L9 63Z`}/>
        <path fill="#D73520" d={`M0 51 L17 8 L${174+tail} 0 L${158+tail} 59 L${154+tail} 50 L${167+tail} 8 L20 17Z`}/>
        <path fill="#161B1F" d={`M0 60 L11 55 L10 63 L${154+tail} 50 L${167+tail} 25 L${158+tail} 59 L8 72 L9 63 L0 64Z`}/>
      </g>
      <text className="scene-heading-label" transform="translate(14 40) skewX(-10)" fontSize="30" fontWeight="700" letterSpacing="-.6">{shown}</text>
    </svg>
  </button>;
}
export default function SceneHome({ nativeSection, active=true, onHomeRead, onResume, onPlans, onReview, onCoach, onNew, opening }: {
  nativeSection?:{name:Panel|'resume-action'}|null; active?:boolean; onHomeRead:(ready:boolean)=>void; onResume: (entry: ResumeEntry) => void; onPlans: (id?: string) => void; onReview: (id: string) => void; onCoach: () => void; onNew: () => void; opening: boolean;
}) {
  const boot = (() => {
    if (!initialBoot?.overview || !initialBoot?.stats) return null;
    const currentDeviceZone = deviceZone();
    if (initialBoot.device_zone && initialBoot.device_zone !== currentDeviceZone) return null;
    const statsZone = initialBoot.stats_zone || initialBoot.preferences?.statistics_timezone || currentDeviceZone;
    if (initialBoot.anchor && initialBoot.anchor !== localDate(statsZone)) return null;
    return {
      zone: statsZone,
      name: initialBoot.preferences?.teacher_display_name || '老师',
      overview: initialBoot.overview,
      stats: initialBoot.stats,
      coach: initialBoot.coach ?? null,
    };
  })();
  const [panel,setPanel] = useState<Panel | null>(null), [zone,setZone] = useState(boot?.zone ?? deviceZone), [overview,setOverview] = useState<HomeOverview | null>(boot?.overview ?? null), [stats,setStats] = useState<Statistics | null>(boot?.stats ?? null), [coach,setCoach] = useState<CoachView | null>(boot?.coach ?? null);
  const [name,setName] = useState(boot?.name ?? '老师'), [errors,setErrors] = useState<Record<string,string>>({}), [reload,setReload] = useState(0);
  const [artworkReady,setArtworkReady] = useState(false);
  const usedInitialBoot = useRef(Boolean(boot));
  const [todayHistory,setTodayHistory] = useState({completed:false,overdue:false});
  const todayScrollRef=useRef<HTMLDivElement>(null);
  const rootRef=useRef<HTMLElement>(null),canvasRef=useRef<HTMLCanvasElement>(null),motion=useRef<ReturnType<typeof createSceneMotion>|null>(null);
  const panelRef = useRef<HTMLElement>(null), trigger = useRef<HTMLElement | null>(null);
  useSyncRefresh(() => setReload(n => n + 1));
  useEffect(()=>{
    let alive = true;
    if(!active)return;
    if(reload===0&&usedInitialBoot.current){
      usedInitialBoot.current=false;
      onHomeRead(true);
      markStartupStage('home-data-ready');
      if(!coach){
        void getCoach('global').then(v=>{if(alive)setCoach(v)}).catch(e=>{if(alive)setErrors(old=>({...old,coach:e instanceof Error?e.message:'读取失败，请重试。'}))});
      }
      return ()=>{alive=false;};
    }
    setErrors({});
    const failed = (key:string,cause:unknown) => {if(alive)setErrors(old=>({...old,[key]:cause instanceof Error?cause.message:'读取失败，请重试。'}));};
    const homeRead=homeOverview(deviceZone()).then(v=>{if(alive)setOverview(v);}).catch(e=>failed('overview',e));
    const statsRead=getStatistics('week',localDate(zone),zone).then(v=>{if(alive)setStats(v);}).catch(e=>failed('stats',e));
    void Promise.all([homeRead,statsRead]).then(()=>{
      if(!alive)return;
      onHomeRead(true);
      markStartupStage(reload===0?'home-data-ready':'home-refresh-ready');
      return getCoach('global').then(v=>{if(alive)setCoach(v)}).catch(e=>failed('coach',e));
    });
    void getPreferences().then(v=>{if(alive){setName(v.teacher_display_name||'老师');setZone(v.statistics_timezone||deviceZone());}}).catch(e=>failed('name',e));
    return ()=>{alive=false;};
  },[active,zone,reload]);
  useEffect(()=>{
    const dataSettled = Boolean((overview || errors.overview) && (stats || errors.stats));
    if(active && dataSettled && artworkReady){
      markVisualReady('home-visual-ready');
    }
  },[active,overview,stats,errors.overview,errors.stats,artworkReady]);
  useEffect(()=>{
    const refresh = ()=>setReload(n=>n+1), preference = (e:Event)=>{const value=(e as CustomEvent<UserPreferences>).detail;setName(value.teacher_display_name||'老师');setZone(value.statistics_timezone||deviceZone());};
    window.addEventListener('focus',refresh);window.addEventListener('nautilus:clock-changed',refresh);window.addEventListener('nautilus:preferences-changed',preference);
    return ()=>{window.removeEventListener('focus',refresh);window.removeEventListener('nautilus:clock-changed',refresh);window.removeEventListener('nautilus:preferences-changed',preference);};
  },[]);
  useLayoutEffect(()=>{motion.current=createSceneMotion(rootRef.current!,canvasRef.current!,()=>setArtworkReady(true));return()=>{motion.current?.destroy();motion.current=null;};},[]);
  useLayoutEffect(()=>{if(!active){motion.current?.reset();setPanel(null)}else motion.current?.refresh()},[active]);
  useLayoutEffect(()=>{if(panel&&active&&panelRef.current)void motion.current?.open(panel,panelRef.current);},[panel]);
  useLayoutEffect(()=>{motion.current?.refresh();},[overview,stats,coach,name]);
  useEffect(()=>{
    if(!active||!panel)return;
    const escape=(event:KeyboardEvent)=>{if(event.key==='Escape')close()};
    window.addEventListener('keydown',escape);window.addEventListener('nautilus:home-root',close);
    return()=>{window.removeEventListener('keydown',escape);window.removeEventListener('nautilus:home-root',close)};
  },[active,panel]);
  useEffect(()=>{
    const erased=()=>{setOverview(null);setCoach(null);setStats(null);setReload(n=>n+1)};
    window.addEventListener('nautilus:content-erased',erased);
    return()=>window.removeEventListener('nautilus:content-erased',erased);
  },[]);
  function open(value:Panel){ if(panel)return;trigger.current=document.activeElement as HTMLElement;if(value==='today')setTodayHistory({completed:false,overdue:false});setPanel(value); }
  function close(){motion.current?.close(()=>{setPanel(null);requestAnimationFrame(()=>trigger.current?.focus());});}
  const handledSection=useRef<typeof nativeSection>(null);
  useEffect(()=>{
    if(!active||!nativeSection||handledSection.current===nativeSection)return;
    if(nativeSection.name==='resume-action'&&!overview&&!errors.overview)return;
    handledSection.current=nativeSection;
    if(nativeSection.name==='resume-action'){
      if(overview?.resume)onResume(overview.resume);else if(errors.overview)open('resume');else onNew();
    }else open(nativeSection.name);
  },[nativeSection,active,overview,errors.overview]);
  const latest = overview?.resume;
  const pending = overview?.items.filter(i=>i.status!=='completed') ?? [], completed = overview?.items.filter(i=>i.status==='completed') ?? [];
  const historyOpen=(completed.length>0&&todayHistory.completed)||((overview?.overdue.length??0)>0&&todayHistory.overdue);
  useLayoutEffect(()=>{if(panel==='today'&&todayScrollRef.current)todayScrollRef.current.scrollTop=0;},[panel,historyOpen]);
  const failure = (key:string) => errors[key] ? <p className="scene-error" role="alert">{errors[key]} <button onClick={()=>setReload(n=>n+1)}>重试</button></p> : null;
  function item(row:HomeItem){
    const same = row.kind==='task' && latest?.brief?.action_id===row.action_id;
    return <li key={row.id}><div><strong>{row.title}</strong><small>{row.plan_title}{row.plan_title?' · ':''}{new Intl.DateTimeFormat('zh-CN',{timeZone:zone,month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'}).format(new Date(row.due_at))}{row.estimate_min!==null?` · 预计${row.estimate_min}${row.estimate_max!==row.estimate_min?`–${row.estimate_max}`:''}分钟`:''}</small></div><button disabled={opening} onClick={()=>same&&latest?onResume(latest):row.kind==='review'?onReview(row.id):onPlans(row.plan_id??undefined)}>{row.status==='completed'?'回看':same?'继续学习':row.kind==='review'?'查看回访':'查看安排'} <ArrowRight size={14}/></button></li>;
  }
  return <section ref={rootRef} className={`scene-home${panel?' is-expanded':''}`} data-panel={panel??'home'} data-home-ready={overview&&stats?'true':'false'} aria-label="学习首页">
    <canvas ref={canvasRef} className="scene-artwork" aria-hidden="true"/>
    <div className="scene-node-hits" aria-hidden={!!panel}>{(['records','today','resume','teacher'] as Panel[]).map((p,i)=><button key={p} data-motion-node={p} aria-label={['展开学习记录','展开今日学习','展开继续学习','展开老师'][i]} tabIndex={panel?-1:0} onClick={()=>open(p)}/>)}</div>
    <div className="scene-modules" aria-hidden={!!panel} inert={!!panel}>
      <article className="scene-module"><SceneTitle label="学习记录" onClick={()=>open('records')}/><p>{stats?<>本周学习 <em>{stats.days}</em> 天</>:errors.stats?'记录暂不可读':'正在读取记录…'}</p><button className="scene-link" onClick={()=>open('records')}>查看记录 <ArrowRight/></button></article>
      <article className="scene-module"><SceneTitle label="今日学习" onClick={()=>open('today')}/><p>{overview?<>待学 {pending.length} 项 · 完成 {completed.length} 项</>:errors.overview?'安排暂不可读':'正在读取安排…'}</p><p className="scene-summary">{pending[0]?.title??(overview?'今天还没有安排':'')}</p><button className="scene-link" onClick={()=>open('today')}>看安排 <ArrowRight/></button></article>
      <article className="scene-module"><SceneTitle label="继续学习" onClick={()=>open('resume')}/><p className="scene-summary">{latest?.title??(overview?'从一个问题开始':'正在寻找上次学习…')}</p>{latest?.brief?.plan_title&&<small>{latest.brief.plan_title}</small>}<button className="scene-link" disabled={opening||(!overview&&!errors.overview)} onClick={()=>latest?onResume(latest):errors.overview?open('resume'):onNew()}>{latest?'继续学习':errors.overview?'查看详情':'开始学习'} <ArrowRight/></button></article>
      <article className="scene-module"><SceneTitle label={name} onClick={()=>open('teacher')}/><p className="scene-summary">{coach?.candidates[0]?.title??(coach?'聊聊你的学习':errors.coach?'建议暂不可读':'正在读取建议…')}</p><button className="scene-link" onClick={()=>open('teacher')}>{coach?.candidates.length?'查看建议':'找老师聊聊'} <ArrowRight/></button></article>
    </div>{panel && <section ref={panelRef} tabIndex={-1} className={`scene-detail scene-detail--${panel}`} aria-label={{records:'学习记录',today:'今日学习',resume:'继续学习',teacher:name}[panel]}>
      <header><h2>{{records:'学习记录',today:'今日学习',resume:'继续学习',teacher:name}[panel]}</h2><button className="scene-close" onClick={close} aria-label="返回首页"><X size={22}/></button></header>
      {panel==='records'&&<><Suspense fallback={null}><HomeStatistics initial={stats} timezone={zone}/></Suspense></>}
      {panel==='today'&&<div className="today-reading">
        <div ref={todayScrollRef} className="today-content-scroll">
          {failure('overview')}
          {!overview&&!errors.overview?<p role="status">正在读取安排…</p>:overview&&<>
            <p className="detail-summary">待学 {pending.length} 项 · 完成 {completed.length} 项</p>
            {!historyOpen&&(pending.length?<ul className="home-task-list">{pending.map(item)}</ul>:<p>今天没有待学安排。可以继续上次的学习，或在计划里安排下一步。</p>)}
            {completed.length>0&&<details open={todayHistory.completed} onToggle={event=>{const opened=event.currentTarget.open;setTodayHistory(current=>({...current,completed:opened}));}}><summary>已完成 · {completed.length} 项</summary><ul className="home-task-list">{completed.map(item)}</ul></details>}
            {overview.overdue.length>0&&<details open={todayHistory.overdue} onToggle={event=>{const opened=event.currentTarget.open;setTodayHistory(current=>({...current,overdue:opened}));}}><summary>此前未完成 · {overview.overdue.length} 项</summary><ul className="home-task-list">{overview.overdue.map(item)}</ul></details>}
          </>}
        </div>
        {overview&&<div className="today-primary-actions"><button className="scene-link" onClick={()=>onPlans()}>查看计划 <ArrowRight/></button></div>}
      </div>}

      {panel==='resume'&&<>{failure('overview')}{!overview&&!errors.overview?<p role="status">正在读取上次学习…</p>:latest?<div className="resume-reading"><h3>{latest.title}</h3>{latest.brief?.plan_title&&<p className="detail-summary">{latest.brief.plan_title}</p>}{latest.preview?<div className="resume-preview"><Suspense fallback={null}><LearningMarkdown>{latest.preview.content}</LearningMarkdown></Suspense></div>:<p>这段对话还没有已保存的老师回复。</p>}<button className="scene-link" onClick={()=>onResume(latest)} disabled={opening}>继续提问 <ArrowRight/></button></div>:overview&&<><p>还没有可继续的学习对话。</p><button className="scene-link" onClick={onNew}>开始学习 <ArrowRight/></button></>}</>}
      {panel==='teacher'&&<div className="teacher-reading">
        <div className="teacher-suggestions">{failure('name')}<Suspense fallback={null}><BackgroundCoach autoCheck={false} heading="学习建议" showHeaderActions={false} refreshOnReturn /></Suspense></div>
        <div className="teacher-primary-actions"><button className="scene-link" disabled={opening} onClick={onCoach}>和{name}聊聊 <ArrowRight/></button></div>
      </div>}
    </section>}
  </section>;
}
