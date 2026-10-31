import { isAndroidClient, isLocalAndroid, openServiceConnection } from './native-client';
import { AnswerMetricsProvider } from './AnswerInfo';
import { SyncUpdates } from './SyncUpdates';
import { useEffect, useRef, useState } from 'react';
import { BookOpen, CalendarDays, Home, Library, UserRound, Maximize2, Minimize2 } from 'lucide-react';
import { getAiProvider, getReturnReview, chooseReturnReview, getLearningRoom, type Health, type Identity, type AiProvider, type AiContextScope, type LearningRoomBrief } from './api';
import AiLearningRoom from './AiLearningRoom';
import AiProviderDialog from './AiProviderDialog';
import SearchSettings from './SearchSettings';
import Settings, { type SettingsSection } from './Settings';
import SyncConflicts from './SyncConflicts';
import InitialImport from './InitialImport';
import FactWorkspace from './FactWorkspace';
import LearningPlans from './LearningPlans';
import LearningLibrary from './LearningLibrary';
import { DelayedHomePanel } from './DelayedFollowUp';
import { CoachSourceBar } from './BackgroundCoach';
import { coachHref } from './background-coach-api';
import { COACH_SESSION_KEY, coachKey, getCoachConversation, openCoachConversation } from './coach-conversation-api';
import CoachReminderHost from './CoachReminderHost';
import Diagnostics from './Diagnostics';
import SceneHome from './SceneHome';
import ConversationHub, { type HubConversation } from './ConversationHub';
import { resolveResume, type ResumeEntry } from './home-api';
import StudyClock, { StudyClockProvider } from './StudyClock';
import { getPreferences, type UserPreferences } from './preferences';
import './styles/scene-home.css';

type View = 'home' | 'plans' | 'room' | 'records' | 'my';
type RoomEntry = { coach?: boolean; scope: AiContextScope; targetId: string | null; conversationId?: string; anchor?: LearningRoomBrief['path_anchor']; newConversation?: boolean; initialDraft?: string; learningBrief?: LearningRoomBrief };
const navigation = [{ id:'home',label:'首页',icon:Home },{ id:'plans',label:'计划',icon:CalendarDays },{ id:'room',label:'学习室',icon:BookOpen },{ id:'records',label:'学习库',icon:Library },{ id:'my',label:'我的',icon:UserRound }] as const;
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
  return <SyncUpdates><AnswerMetricsProvider><StudyClockProvider><WorkspaceContent {...props}/></StudyClockProvider></AnswerMetricsProvider></SyncUpdates>;
}
function WorkspaceContent({ identity, onLogout }: { health: Health | null; identity: Identity | null; onLogout: () => Promise<void> }) {
  const [view,setView]=useState<View>(restoredView),[room,setRoom]=useState<RoomEntry|null>(restoredRoom),[pageKey,setPageKey]=useState(0),[immersive,setImmersive]=useState(false);
  const [provider,setProvider]=useState<AiProvider|null>(null),[providerOpen,setProviderOpen]=useState(false),[searchOpen,setSearchOpen]=useState(false),[settingsOpen,setSettingsOpen]=useState(false),[settingsSection,setSettingsSection]=useState<SettingsSection>('general');
  const [opening,setOpening]=useState(false),[error,setError]=useState(''),[teacher,setTeacher]=useState('老师'),[creation,setCreation]=useState<{planId?:string}|null>(null);
  const epoch=useRef(0), lock=useRef(false), coachRequest=useRef<string|null>(null);
  const active=room?'room':view;
  const params=new URLSearchParams(window.location.search);
  const legacyHome=!!creation||['follow_up','permission_action','evidence_action','review_claim','review_revisit','coach_candidate','workspace'].some(k=>params.has(k));
  useEffect(()=>{void getAiProvider().then(v=>setProvider(v.provider)).catch(e=>setError(e.message));void getPreferences().then(v=>setTeacher(v.teacher_display_name||'老师')).catch(e=>setError(e.message));},[]);
  useEffect(()=>{
    const preference=(e:Event)=>setTeacher((e as CustomEvent<UserPreferences>).detail.teacher_display_name||'老师');
    const settings=(section:SettingsSection)=>()=>{setSettingsSection(section);setSettingsOpen(true);};
    const search=settings('search'),coach=settings('coach'),reminders=settings('reminders');
    window.addEventListener('nautilus:preferences-changed',preference);window.addEventListener('nautilus:open-search-settings',search);window.addEventListener('nautilus:open-coach-settings',coach);window.addEventListener('nautilus:open-coach-reminder-settings',reminders);
    const pop=()=>{epoch.current++;closeStoredRoom();setRoom(null);setImmersive(false);setView(restoredView());setCreation(null);setPageKey(k=>k+1);};
    const navigate=(e:Event)=>{const href=coachHref((e as CustomEvent<{href?:string}>).detail?.href);if(href){history.pushState({},'',href);pop();}};
    window.addEventListener('popstate',pop);window.addEventListener('nautilus:coach-navigate',navigate);
    return()=>{window.removeEventListener('nautilus:preferences-changed',preference);window.removeEventListener('nautilus:open-search-settings',search);window.removeEventListener('nautilus:open-coach-settings',coach);window.removeEventListener('nautilus:open-coach-reminder-settings',reminders);window.removeEventListener('popstate',pop);window.removeEventListener('nautilus:coach-navigate',navigate);};
  },[]);
  useEffect(()=>{const open=()=>void openCoach();window.addEventListener('nautilus:open-coach-room',open);return()=>window.removeEventListener('nautilus:open-coach-room',open);});
  function choose(next:View,extra:Record<string,string>={}){
    epoch.current++;closeStoredRoom();setRoom(null);setView(next);setCreation(null);setImmersive(false);setPageKey(k=>k+1);setError('');
    const url=new URL(location.href);url.search=new URLSearchParams({view:next,...extra}).toString();history.pushState({},'',url);
  }
  function openRoom(entry:RoomEntry){
    epoch.current++;closeStoredRoom();setImmersive(false);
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
  function openSettings(section:SettingsSection){setSettingsSection(section);setSettingsOpen(true);}
  return <main className={`formal-workspace${isAndroidClient?' is-android':''}${room?' has-room':''}${immersive?' is-immersive':''}`}>
    {error&&<div className="workspace-alert" role="alert">{error}<button onClick={()=>setError('')}>关闭提示</button></div>}
    {room?.coach&&<header className="formal-room-header"><span>{room.coach?teacher:'学习室'}</span><StudyClock compact allowStart/><button aria-label={immersive?'退出沉浸':'进入沉浸'} onClick={()=>setImmersive(!immersive)}>{immersive?<Minimize2 size={18}/>:<Maximize2 size={18}/>}</button></header>}
    {!room&&view!=='home'&&<StudyClock compact allowStart={view==='room'}/>}
    <div className="formal-content">
      {room?<AiLearningRoom draftOwnerId={identity?.id ?? null} key={pageKey} sceneControls={!room.coach && <><StudyClock compact allowStart/><button className="room-immersive" aria-label={immersive?'退出沉浸':'进入沉浸'} onClick={event=>{setImmersive(!immersive);event.currentTarget.closest('details.room-more')?.removeAttribute('open');}}>{immersive?<Minimize2 size={20}/>:<Maximize2 size={20}/>}<span>{immersive?'退出沉浸':'进入沉浸'}</span></button></>} task={null} teacherName={teacher} coachMode={room.coach} initialConversationId={room.conversationId} initialAnchor={room.anchor} newConversation={room.newConversation} contextScope={room.scope} targetId={room.targetId} initialDraft={room.initialDraft} learningBrief={room.learningBrief} provider={provider} onBack={()=>{epoch.current++;closeStoredRoom();setRoom(null);setImmersive(false);setPageKey(k=>k+1);}} onProviderOpen={()=>setProviderOpen(true)}/>
      :view==='home'?(legacyHome?<><button className="legacy-back" onClick={()=>choose('home')}>← 返回首页</button><CoachSourceBar key={`source-${pageKey}`}/><DelayedHomePanel key={`delayed-${pageKey}`}/><FactWorkspace key={pageKey} creation={creation} onOpenPlans={id=>choose('plans',id?{plan:id}:{})} onOpenRecord={(id,verification)=>choose('records',{record:id,...(verification?{verification}:{})})} onOpenLearningRoom={learning} onOpenCoach={draft=>void openCoach(draft)} coachOpening={opening}/></>:<><SceneHome key={pageKey} opening={opening} onResume={e=>void resume(e)} onPlans={id=>choose('plans',id?{plan:id,plan_view:'commitments'}:{})} onReview={id=>choose('home',{follow_up:id})} onCoach={()=>void openCoach()} onNew={newLearning}/></>)
      :view==='plans'?<LearningPlans key={pageKey} onCreate={planId=>{choose('home');setCreation({planId});}} onOpenRecord={id=>choose('records',{record:id})} onLearning={brief=>learning('',brief)}/>
      :view==='room'?<ConversationHub key={pageKey} onOpen={openConversation} onNew={newLearning} busy={opening}/>
      :view==='records'?<LearningLibrary key={pageKey} onClose={()=>choose('home')} onLearning={brief=>learning('',brief)}/>
      :<section className="workspace-page my-page"><h1>我的</h1><p>{identity?.display_name??'学习者'}</p><div className="my-entries"><SyncConflicts/>{isLocalAndroid && <InitialImport/>}{isAndroidClient && !isLocalAndroid && <button onClick={openServiceConnection}><strong>连接服务</strong><span>{window.location.origin}</span></button>}<button onClick={()=>openSettings('general')}><strong>学习偏好与人格</strong><span>老师展示名、学习方式、回答偏好</span></button><button onClick={()=>openSettings('statistics')}><strong>学习记录设置</strong><span>统计时区与说明</span></button><button onClick={()=>openSettings('reminders')}><strong>提醒与复盘</strong><span>学习提醒、自动复盘与建议</span></button><button onClick={()=>openSettings('provider')}><strong>模型与工具</strong><span>AI模型、联网搜索、知识库与代码运行</span></button><button onClick={()=>openSettings('diagnostics')}><strong>诊断</strong><span>查看运行问题与记录</span></button></div><button className="text-button" onClick={()=>void onLogout()}>退出会话</button></section>}
    </div>
    {!room&&!immersive&&<nav className="formal-navigation" aria-label="主导航">{navigation.map(({id,label,icon:Icon})=><button key={id} aria-current={active===id?'page':undefined} onClick={()=>choose(id)}><Icon size={23}/><span>{label}</span></button>)}</nav>}
    <Settings open={settingsOpen} section={settingsSection} provider={provider} onClose={()=>setSettingsOpen(false)} onOpenSearchSettings={()=>setSearchOpen(true)} onOpenProviderSettings={()=>setProviderOpen(true)}/>
    <SearchSettings open={searchOpen} onClose={()=>setSearchOpen(false)}/><AiProviderDialog open={providerOpen} provider={provider} onClose={()=>setProviderOpen(false)} onChanged={p=>{setProvider(p);window.dispatchEvent(new Event('nautilus:model-settings-changed'));}}/>
    <CoachReminderHost/><Diagnostics key={identity?.id??'local'}/>
  </main>;
}
