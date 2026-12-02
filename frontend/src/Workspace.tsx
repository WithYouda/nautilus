import { StudyRoomThemeProvider } from './studyRoomTheme';
import './styles/study-room-motion.css';
import { useInteractiveDraftMaintenance } from "./interactive-drafts";
import { isAndroidClient } from './native-client';
import { readDraftStorage } from './device-drafts';
import { initialBoot, markVisualReady } from './boot';
import { AnswerMetricsProvider } from './AnswerInfo';
import { SyncUpdates } from './SyncUpdates';
import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import { getAiProvider, getReturnReview, chooseReturnReview, getLearningRoom, type Health, type Identity, type AiProvider, type AiContextScope, type LearningRoomBrief } from './api';



import type { SettingsSection } from './Settings';








import { coachHref } from './background-coach-api';
import { COACH_SESSION_KEY, coachKey, getCoachConversation, openCoachConversation } from './coach-conversation-api';
import CoachReminderHost from './CoachReminderHost';
import Diagnostics from './Diagnostics';
import SceneHome from './SceneHome';
import type { HubConversation } from './ConversationHub';

import { resolveResume, type ResumeEntry } from './home-api';
import { useForegroundBalances } from "./ProviderBalance";
import StudyClock, { StudyClockProvider } from './StudyClock';
import { getPreferences, type UserPreferences } from './preferences';
import './styles/scene-home.css';

const AiLearningRoom = lazy(()=>import('./AiLearningRoom'));

const AiProviderDialog = lazy(()=>import('./AiProviderDialog'));

const SearchSettings = lazy(()=>import('./SearchSettings'));

const Settings = lazy(()=>import('./Settings'));



const FactWorkspace = lazy(()=>import('./FactWorkspace'));

const LearningPlans = lazy(()=>import('./LearningPlans'));

const LearningLibrary = lazy(()=>import('./LearningLibrary'));

const ConversationHub = lazy(()=>import('./ConversationHub'));

const DelayedHomePanel = lazy(()=>import('./DelayedFollowUp').then(m=>({default:m.DelayedHomePanel})));

const CoachSourceBar = lazy(()=>import('./BackgroundCoach').then(m=>({default:m.CoachSourceBar})));

type View = 'home' | 'plans' | 'room' | 'records' | 'my';
type RoomEntry = { coach?: boolean; scope: AiContextScope; targetId: string | null; conversationId?: string; anchor?: LearningRoomBrief['path_anchor']; newConversation?: boolean; initialDraft?: string; learningBrief?: LearningRoomBrief };
const navigation = [
  {id:'home',label:'首页',icon:<svg width="20" height="20" viewBox="0 0 24 24" aria-hidden="true"><path d="M3 10.5 12 3l9 7.5"/><path d="M5.5 9.5V20h13V9.5"/><path d="M10 20v-5.5h4V20"/></svg>},
  {id:'plans',label:'计划',icon:<svg width="20" height="20" viewBox="0 0 24 24" aria-hidden="true"><rect x="3.5" y="4.5" width="17" height="16" rx="2"/><path d="M8 2.8v3.4M16 2.8v3.4M3.5 9.5h17"/><path d="M8.5 14h2.5M13 14h2.5M8.5 17.2h2.5"/></svg>},
  {id:'room',label:'学习室',icon:<svg width="20" height="20" viewBox="0 0 24 24" aria-hidden="true"><path d="M4.5 5.5A2.5 2.5 0 0 1 7 3h12.5v16H7a2.5 2.5 0 0 0-2.5 2.5V5.5Z"/><path d="M4.5 19A2.5 2.5 0 0 1 7 16.5h12.5"/><path d="M9.5 7.5h6M9.5 11h4.5"/></svg>},
  {id:'records',label:'学习库',icon:<svg width="20" height="20" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 4v16M9.5 4v16M14 4v16M18 4.5l2.5 15"/></svg>}
] as const;
const ROOM_KEY='nautilus.ai.learning-room';
function restoredView(): View {
  const q=new URLSearchParams(window.location.search);
  if(q.has('record')||q.has('discussion'))return 'records';
  const v=q.get('view');return v==='plans'||v==='records'||v==='room'||v==='my'?v:'home';
}
function restoredRoom(): RoomEntry | null {
  try {
    for(const key of [COACH_SESSION_KEY,ROOM_KEY]){
      const saved=JSON.parse(sessionStorage.getItem(key)??'null');
      if(saved?.open && (key===COACH_SESSION_KEY||saved.contextScope==='independent'))return { coach:key===COACH_SESSION_KEY,scope:saved.contextScope,targetId:saved.targetId??null,conversationId:saved.conversationId??undefined,initialDraft:saved.initialDraft??undefined,learningBrief:saved.learningBrief??undefined };
    }
  } catch { /* Server history remains available. */ }
  return null;
}
function closeStoredRoom(){try{for(const key of [ROOM_KEY,COACH_SESSION_KEY]){const raw=sessionStorage.getItem(key);if(raw)sessionStorage.setItem(key,JSON.stringify({...JSON.parse(raw),open:false}));}}catch{/* Navigation works without browser storage. */}}

export default function Workspace(props: { health: Health | null; identity: Identity | null; onLogout: () => Promise<void> }) {
  return <StudyRoomThemeProvider key={props.identity?.id} owner={props.identity?.id??'device'}><SyncUpdates><AnswerMetricsProvider><StudyClockProvider><WorkspaceContent {...props}/></StudyClockProvider></AnswerMetricsProvider></SyncUpdates></StudyRoomThemeProvider>;
}
function WorkspaceContent({ identity, onLogout }: { health: Health | null; identity: Identity | null; onLogout: () => Promise<void> }) {
  const interactiveDraftError = useInteractiveDraftMaintenance(identity?.id ?? null);
  const [view,setView]=useState<View>(restoredView),[room,setRoom]=useState<RoomEntry|null>(restoredRoom),[pageKey,setPageKey]=useState(0);
  const [provider,setProvider]=useState<AiProvider|null>(null),[providerOpen,setProviderOpen]=useState(false),[searchOpen,setSearchOpen]=useState(false),[settingsOpen,setSettingsOpen]=useState(false),[settingsSection,setSettingsSection]=useState<SettingsSection>('general');
  const [opening,setOpening]=useState(false),[error,setError]=useState(''),[teacher,setTeacher]=useState(initialBoot?.preferences?.teacher_display_name||'老师'),[creation,setCreation]=useState<{planId?:string}|null>(null);
  const epoch=useRef(0), lock=useRef(false), coachRequest=useRef<string|null>(null);
  useEffect(()=>{
    if(view!=='my')return;
    closeStoredRoom();setRoom(null);setView('home');openSettings('index');
    const url=new URL(location.href);url.searchParams.set('view','home');history.replaceState(history.state,'',url);
  },[view]);
  const active=room?'room':view;
  const params=new URLSearchParams(window.location.search);
  const legacyHome=!!creation||['follow_up','permission_action','evidence_action','review_claim','review_revisit','coach_candidate','workspace'].some(k=>params.has(k));
  const showHome=!room && view==='home' && !legacyHome;
  const [visitedHome,setVisitedHome]=useState(showHome);
  useEffect(()=>{if(showHome)setVisitedHome(true)},[showHome]);
  const [homeRead,setHomeRead]=useState(false);
  const [auxReady,setAuxReady]=useState(!showHome);
  useEffect(()=>{if(homeRead||!showHome)setAuxReady(true)},[homeRead,showHome]);
  useEffect(()=>{
    if(!auxReady)return;
    const warm=()=>{
      void import('./LearningPlans');
      void import('./ConversationHub');
      void import('./LearningLibrary');
      void import('./Settings');
      void import('./AiLearningRoom');
      void import('./AiProviderDialog');
    };
    const w=window as Window & {requestIdleCallback?:(cb:()=>void,opts?:{timeout:number})=>number;cancelIdleCallback?:(id:number)=>void};
    if(w.requestIdleCallback){const id=w.requestIdleCallback(warm,{timeout:600});return()=>w.cancelIdleCallback?.(id);}
    const id=window.setTimeout(warm,150);return()=>window.clearTimeout(id);
  },[auxReady]);
  useForegroundBalances(auxReady);
  const needsProvider=!!room||settingsOpen||providerOpen||searchOpen;
  useEffect(()=>{if(!showHome && view!=='my')markVisualReady('app-visual-ready');},[showHome]);
  useEffect(()=>{if(!needsProvider)return;let live=true;getAiProvider().then(v=>{if(live)setProvider(v.provider)}).catch(e=>{if(live)setError(e.message)});return()=>{live=false}},[needsProvider]);
  useEffect(()=>{if(initialBoot?.preferences)return;void getPreferences().then(v=>setTeacher(v.teacher_display_name||'老师')).catch(e=>setError(e.message));},[]);
  useEffect(()=>{
    const preference=(e:Event)=>setTeacher((e as CustomEvent<UserPreferences>).detail.teacher_display_name||'老师');
    const settings=(section:SettingsSection)=>()=>{setSettingsSection(section);setSettingsOpen(true);};
    const openIndex=settings('index');
    window.addEventListener('nautilus:open-settings',openIndex);
    const search=()=>setSearchOpen(true),coach=settings('coach'),reminders=settings('reminders');
    window.addEventListener('nautilus:preferences-changed',preference);window.addEventListener('nautilus:open-search-settings',search);window.addEventListener('nautilus:open-coach-settings',coach);window.addEventListener('nautilus:open-coach-reminder-settings',reminders);
    const pop=(event?:Event)=>{
      const handled=event as (PopStateEvent & {nautilusBranchHandled?:boolean;nautilusStudyRoomHandled?:boolean})|undefined;
      if(event && (document.documentElement.hasAttribute('data-branch-history') || document.documentElement.hasAttribute('data-study-room-history') ||
        event.defaultPrevented || handled?.nautilusBranchHandled || handled?.nautilusStudyRoomHandled))return;
      epoch.current++;closeStoredRoom();setRoom(null);setView(restoredView());setCreation(null);setPageKey(k=>k+1);};
    const navigate=(e:Event)=>{const href=coachHref((e as CustomEvent<{href?:string}>).detail?.href);if(href){history.pushState({},'',href);pop();}};
    window.addEventListener('popstate',pop);window.addEventListener('nautilus:coach-navigate',navigate);
    return()=>{window.removeEventListener('nautilus:open-settings',openIndex);window.removeEventListener('nautilus:preferences-changed',preference);window.removeEventListener('nautilus:open-search-settings',search);window.removeEventListener('nautilus:open-coach-settings',coach);window.removeEventListener('nautilus:open-coach-reminder-settings',reminders);window.removeEventListener('popstate',pop);window.removeEventListener('nautilus:coach-navigate',navigate);};
  },[]);
  useEffect(()=>{const open=()=>void openCoach();window.addEventListener('nautilus:open-coach-room',open);return()=>window.removeEventListener('nautilus:open-coach-room',open);});
  function choose(next:View,extra:Record<string,string>={}){
    if(!room && next===view && !creation && !Object.keys(extra).length && !legacyHome && params.size<=1){
      if(next==='home')window.dispatchEvent(new Event('nautilus:home-root'));
      return;
    }
    epoch.current++;closeStoredRoom();setRoom(null);setView(next);setCreation(null);setPageKey(k=>k+1);setError('');
    const url=new URL(location.href);url.search=new URLSearchParams({view:next,...extra}).toString();history.pushState({},'',url);
  }
  useEffect(() => {
    const openWeb = (event: Event) => {
      const entry = (event as CustomEvent<RoomEntry>).detail;
      if (entry) openRoom(entry, true);
    };
    const refresh = () => {
      if (view === 'room' && !room) setPageKey(k => k + 1);
      window.dispatchEvent(new Event('focus'));
    };
    window.addEventListener('nautilus:open-web-room', openWeb);
    window.addEventListener('nautilus:sync-refresh', refresh);
    return () => {
      window.removeEventListener('nautilus:open-web-room', openWeb);
      window.removeEventListener('nautilus:sync-refresh', refresh);
    };
  }, [view, room]);
  function openRoom(entry:RoomEntry, forceWeb = false){
    const native = (window as Window & { NautilusNativeRoom?: {available: boolean; open(json: string): void} }).NautilusNativeRoom;
    if (!forceWeb && !entry.coach && !entry.learningBrief &&
        (entry.scope === 'independent' || Boolean(entry.conversationId)) && native?.available) {
      try {
        // First native visit can precede the Web composer's migration of a legacy draft.
        const parts = entry.conversationId && !entry.newConversation
          ? [identity?.id, 'conversation', entry.conversationId]
          : [identity?.id, 'entry', false, entry.scope, entry.targetId, null];
        const key = 'nautilus.device-draft:' + JSON.stringify(parts);
        const existing = identity && readDraftStorage(key);
        if (!existing || window.NautilusDrafts?.read(key) != null) {
          epoch.current++;
          native.open(JSON.stringify({ conversationId: entry.conversationId ?? null, scope: entry.scope,
            targetId: entry.targetId ?? null, newConversation: Boolean(entry.newConversation), initialDraft: entry.initialDraft ?? null }));
          return;
        }
      } catch { /* Keep the Web room available if the device bridge is unavailable. */ }
    }
    epoch.current++;closeStoredRoom();
    try{const key=entry.coach?COACH_SESSION_KEY:ROOM_KEY;const previous=JSON.parse(sessionStorage.getItem(key)??'{}');const same=previous.contextScope===entry.scope&&previous.targetId===entry.targetId&&previous.learningBrief?.delegation_id===entry.learningBrief?.delegation_id;
      sessionStorage.setItem(key,JSON.stringify({...previous,contextScope:entry.scope,targetId:entry.targetId,taskId:entry.scope==='task'?entry.targetId:null,conversationId:entry.conversationId??(!entry.newConversation&&same?previous.conversationId:null),runId:entry.conversationId===previous.conversationId?previous.runId:null,learningBrief:entry.learningBrief,initialDraft:entry.initialDraft,open:true,pending:undefined,draftConfig:null}));
    }catch{/* Server history remains available. */}
    setRoom(entry);setPageKey(k=>k+1);
  }
  async function openCoach(initialDraft?:string,id?:string){
    if(lock.current)return;lock.current=true;setOpening(true);setError('');const current=++epoch.current;coachRequest.current??=coachKey();
    try{const detail=id?await getCoachConversation(id):await openCoachConversation(coachRequest.current);if(epoch.current!==current)return;coachRequest.current=null;openRoom({coach:true,scope:'global',targetId:null,conversationId:detail.conversation.id,initialDraft});}
    catch(e){if(epoch.current===current)setError(e instanceof Error?e.message:'无法打开老师对话。');}finally{lock.current=false;setOpening(false);}
  }
  async function resume(entry:Pick<ResumeEntry,'conversation_id'>){
    if(lock.current)return;lock.current=true;setOpening(true);setError('');const current=++epoch.current;
    try{const value=await resolveResume(entry.conversation_id);if(epoch.current!==current)return;
      if(value.brief&&!value.brief.history_only){const review=await getReturnReview();if(!review)throw new Error('任务状态已变化，请从计划中重新选择。');if(epoch.current!==current)return;const choice=await chooseReturnReview(review.id,'choose_other',`${review.id}:home:${value.conversation_id}`,value.brief.delegation_id);if(!choice.session_id)throw new Error('暂时无法继续这项任务，请从计划中查看。');const state=await getLearningRoom(choice.session_id);if(epoch.current!==current)return;value.brief={...state.brief,path_anchor:value.anchor,continuity_review_id:review.id};}
      openRoom({scope:value.scope,targetId:value.target_id,conversationId:value.conversation_id,anchor:value.anchor,learningBrief:value.brief??undefined});}
    catch(e){if(epoch.current===current)setError(e instanceof Error?e.message:'无法恢复原学习。');}finally{lock.current=false;setOpening(false);}
  }
  function openConversation(item:HubConversation){if(item.kind==='coach')void openCoach(undefined,item.id);else if(item.kind==='discussion')choose('records',{discussion:item.id});else void resume({conversation_id:item.id});}
  function learning(initialDraft:string,learningBrief?:LearningRoomBrief){openRoom({scope:'independent',targetId:null,initialDraft,learningBrief});}
  const newLearning=()=>openRoom({scope:'independent',targetId:null,newConversation:true});
  const [nativeSection,setNativeSection]=useState<{name:'today'|'resume'|'teacher'|'records'|'resume-action'}|null>(null);
  useEffect(()=>{
    const navigate=(ev:Event)=>{
      const target=(ev as CustomEvent<string>).detail;
      if(target==='coach'){ev.preventDefault();void openCoach();}
      else if(target==='plans'||target==='room'||target==='my'||target==='library'){
        ev.preventDefault();choose(target==='library'?'records':target);
      }else if(target==='today'||target==='resume'||target==='teacher'||target==='records-panel'||target==='resume-action'){
        ev.preventDefault();choose('home');setNativeSection({name:target==='records-panel'?'records':target});
      }
    };
    window.addEventListener('nautilus:home-destination',navigate);
    return ()=>window.removeEventListener('nautilus:home-destination',navigate);
  });
  function openSettings(section:SettingsSection){setSettingsSection(section);setSettingsOpen(true);}
  return <main className={`formal-workspace${isAndroidClient?' is-android':''}${room?' has-room':''}`}>
    {error&&<div className="workspace-alert" role="alert">{error}<button onClick={()=>setError('')}>关闭提示</button></div>}
    {room?.coach&&<header className="formal-room-header"><span>{teacher}</span><StudyClock compact allowStart/></header>}
    {!room&&view!=='home'&&view!=='my'&&view!=='room'&&<StudyClock compact/>}
    <div className="formal-content">
      {(showHome||visitedHome)&&<div className="home-surface" hidden={!showHome}><SceneHome onOpenSettings={()=>openSettings('index')} onRecords={()=>choose('records')} nativeSection={nativeSection} active={showHome} onHomeRead={setHomeRead} opening={opening} onResume={e=>void resume(e)} onPlans={id=>choose('plans',id?{plan:id,plan_view:'commitments'}:{})} onReview={id=>choose('home',{follow_up:id})} onCoach={()=>void openCoach()} onNew={newLearning}/></div>}
      <Suspense fallback={<div className="workspace-route-loading" role="status" aria-label="正在打开"/>}>
      {room?<AiLearningRoom draftOwnerId={identity?.id ?? null} key={pageKey} sceneClock={!room.coach && <StudyClock popover/>} task={null} teacherName={teacher} coachMode={room.coach} initialConversationId={room.conversationId} initialAnchor={room.anchor} newConversation={room.newConversation} contextScope={room.scope} targetId={room.targetId} initialDraft={room.initialDraft} learningBrief={room.learningBrief} provider={provider} onBack={()=>{epoch.current++;closeStoredRoom();setRoom(null);setPageKey(k=>k+1);}} onProviderOpen={()=>setProviderOpen(true)}/>
      :view==='home'?(legacyHome?<><button className="legacy-back" onClick={()=>choose('home')}>← 返回首页</button><CoachSourceBar key={`source-${pageKey}`}/><DelayedHomePanel key={`delayed-${pageKey}`}/><FactWorkspace key={pageKey} creation={creation} onOpenPlans={id=>choose('plans',id?{plan:id}:{})} onOpenRecord={(id,verification)=>choose('records',{record:id,...(verification?{verification}:{})})} onOpenLearningRoom={learning} onOpenCoach={draft=>void openCoach(draft)} coachOpening={opening}/></>:null)
      :view==='plans'?<LearningPlans key={pageKey} onCreate={planId=>{choose('home');setCreation({planId});}} onOpenRecord={id=>choose('records',{record:id})} onLearning={brief=>learning('',brief)}/>
      :view==='room'?<ConversationHub key={pageKey} onOpen={openConversation} onNew={newLearning} busy={opening}/>
      :view==='records'?<LearningLibrary key={pageKey} onClose={()=>choose('home')} onLearning={brief=>learning('',brief)}/>
      :null}
      </Suspense>
    </div>
    {!room&&<nav className="formal-navigation" aria-label="主导航"><div className="dock-frame"><div className="dock-c">{navigation.map(({id,label,icon})=><button key={id} aria-label={label} aria-current={active===id?'page':undefined} onClick={()=>choose(id)}>{icon}<span className="nav-label">{label}</span></button>)}</div></div></nav>}
    <Suspense fallback={null}>{settingsOpen&&<Settings {...{identity,onLogout}} open={settingsOpen} section={settingsSection} provider={provider} onClose={()=>setSettingsOpen(false)} onOpenSearchSettings={()=>setSearchOpen(true)} onOpenProviderSettings={()=>setProviderOpen(true)}/>}</Suspense>
    <Suspense fallback={null}>{searchOpen&&<SearchSettings open={searchOpen} onClose={()=>setSearchOpen(false)}/>}</Suspense><Suspense fallback={null}>{providerOpen&&<AiProviderDialog open={providerOpen} provider={provider} onClose={()=>setProviderOpen(false)} onChanged={p=>{setProvider(p);window.dispatchEvent(new Event('nautilus:model-settings-changed'));}}/>}</Suspense>
    {interactiveDraftError && <p role="alert" className="form-error">{interactiveDraftError}</p>}
    {auxReady&&<><CoachReminderHost/><Diagnostics key={identity?.id??'local'}/></>}
  </main>;
}
