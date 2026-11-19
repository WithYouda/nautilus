import { deviceTimeZone } from './device-timezone';
import { PythonSettings } from "./PythonCode";
import PersonaSettings from './PersonaSettings';
import { useEffect, useLayoutEffect, useRef, useState, type FormEvent } from 'react';
import { listAiProviders, type AiProvider, type TeachingMethod } from './api';
import ComposerDrawer from './ComposerDrawer';
import SearchSelect,{InlineChoicesContext} from './SearchSelect';
import SyncConflicts from './SyncConflicts';
import {getDeviceSync} from './device-sync-api';
import {getConflicts} from './sync-conflicts-api';
import InitialImport from './InitialImport';
import {isAndroidClient,isLocalAndroid,openServiceConnection} from './native-client';
import {ArrowLeft, BookOpen, Boxes, Brain, CalendarClock, ChartColumn, ChevronRight, Code, Compass, Database, FileText, Globe, Image, MessagesSquare, Network, NotebookPen, SlidersHorizontal, Sparkles, UserRound} from 'lucide-react';
import SearchControls from './SearchControls';
import { getPreferences, savePreferences, type ConflictPolicy, type UserPreferences } from './preferences';
import './styles/settings.css';
import { DiagnosticSettings } from './Diagnostics';
import ObsidianSettings from './ObsidianSettings';
import ImageModelSettings from './ImageModelSettings';
import TeachingRecordSettings from './TeachingRecordSettings';
import AdaptiveLearningSettings from './AdaptiveLearningSettings';
import BackgroundCoachSettings from './BackgroundCoachSettings';
import CoachReminderSettings from './CoachReminderSettings';
import GenerativeSettings, { generativeDraft, getGenerativeSettings, saveGenerativeSettings, type GenerativeSettingsDraft, type GenerativeSettingsValue } from './GenerativeSettings';

const groups = [
  {title:'学习与对话',items:[
    ['general','学习方式',BookOpen],['persona','老师人格',UserRound],['adaptive','自适应偏好',Brain],['teaching','教学记录',NotebookPen],
    ['display','回答显示',MessagesSquare],['materials','资料与回答',FileText],['statistics','学习统计',ChartColumn]]},
  {title:'模型与工具',items:[
    ['provider','AI 提供方',Boxes],['models','功能模型',Network],['search','联网搜索',Globe],['images','图片与 OCR',Image],
    ['generative','交互演示',Sparkles],['python','Python 运行',Code],['obsidian','Obsidian 知识库',BookOpen]]},
  {title:'提醒与复盘',items:[['reminders','学习提醒',CalendarClock],['coach','自动复盘',Compass]]},
  {title:'数据与设备',items:[['sync','设备与同步',Database],['diagnostics','诊断',SlidersHorizontal]]}
] as const;
export type SettingsSection = 'index' | (typeof groups)[number]['items'][number][0];
const prefSections:SettingsSection[]=['general','statistics','materials','display','search','models'];
const initial: UserPreferences = { teaching_mode: 'stepwise', conflict_policy: 'ask', search: { mode: 'off' } };

export default function Settings({ open, section, provider, onClose, onOpenSearchSettings, onOpenProviderSettings }: {
  open: boolean; section: SettingsSection; provider: AiProvider | null; onClose: () => void;
  onOpenSearchSettings: () => void; onOpenProviderSettings: () => void;
}) {
  const [providers, setProviders] = useState<AiProvider[]>([]);
  const [draft, setDraft] = useState<UserPreferences>(initial);
  const [baseline, setBaseline] = useState<UserPreferences>(initial);
  const [readingPage,setReadingPage]=useState<SettingsSection|null>(null);
  const [loading, setLoading] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [generativeBaseline, setGenerativeBaseline] = useState<GenerativeSettingsValue>({ mode: 'model', key_configured: false, revision: 0 });
  const [generative, setGenerative] = useState<GenerativeSettingsDraft>(() => generativeDraft(generativeBaseline));
  const [page,setPage]=useState(section);
  const [uncommitted,setUncommitted]=useState(false);
  const [syncAvailable,setSyncAvailable]=useState(isAndroidClient);
  useEffect(()=>{
    if(isAndroidClient||section!=='index')return;
    let live=true;
    Promise.all([getDeviceSync(),getConflicts()]).then(([device,content])=>{
      if(live)setSyncAvailable(device.available||content.enabled);
    }).catch(()=>{if(live)setSyncAvailable(true)});
    return()=>{live=false};
  },[section]);
  const [reload,setReload]=useState(0),[closing,setClosing]=useState(false),[discard,setDiscard]=useState(false);
  const directory=useRef<HTMLDivElement>(null), lastItem=useRef<SettingsSection|null>(null),scroll=useRef(0);
  const heading=useRef<HTMLHeadingElement>(null);
  useLayoutEffect(()=>{
    if(page==='index'&&directory.current){
      directory.current.scrollTop=scroll.current;
      if(lastItem.current)directory.current.querySelector<HTMLElement>(`[data-page="${lastItem.current}"]`)?.focus({preventScroll:true});
    }else heading.current?.focus({preventScroll:true});
  },[page]);
  useEffect(()=>{if(closing){const timer=setTimeout(onClose,matchMedia('(prefers-reduced-motion: reduce)').matches?0:220);return ()=>clearTimeout(timer)}},[closing,onClose]);
  const item=groups.flatMap(group=>[...group.items] as (readonly [SettingsSection,string,typeof BookOpen])[]).find(row=>row[0]===page);
  const title=item?.[1]??'设置';
  const usesPrefs=prefSections.includes(page), usesForm=usesPrefs||page==='generative';
  useEffect(()=>{
    let live=true;
    setReadingPage(page);setLoaded(false);setLoading(true);setError('');
    async function read(){
      if(usesPrefs){
        const [value,models]=await Promise.all([getPreferences(),page==='models'?listAiProviders():Promise.resolve([])]);
        if(live){setDraft(value);setBaseline(value);setProviders(models);}
      }else if(page==='generative'){
        const value=await getGenerativeSettings();
        if(live){setGenerativeBaseline(value);setGenerative(generativeDraft(value));}
      }
    }
    read().then(()=>{if(live)setLoaded(true)}).catch(e=>{if(live)setError(e.message)}).finally(()=>{if(live)setLoading(false)});
    return()=>{live=false};
  },[page,usesPrefs,reload]);
  const preferencesDirty = JSON.stringify(draft) !== JSON.stringify(baseline);
  const generativeDirty = generative.mode !== generativeBaseline.mode || Boolean(generative.api_key.trim()) || generative.clear_api_key;
  const dirty = (usesPrefs && preferencesDirty) || (page==='generative' && generativeDirty);
  function close(){if(!saving){if(dirty||uncommitted)setDiscard(true);else leave();}}
  function leave(){
    setDiscard(false);
    if(page==='index'||section!=='index')setClosing(true);else {setDraft(baseline);setGenerative(generativeDraft(generativeBaseline));setPage('index');}
  }
  const save = async (event: FormEvent) => {
    event.preventDefault(); setSaving(true); setError('');
    try {
      if (usesPrefs && preferencesDirty) {
        // Another screen or device can save unrelated preferences while this page is open.
        const changes=Object.fromEntries(Object.entries(draft).filter(([key,value])=>JSON.stringify(value)!==JSON.stringify(baseline[key as keyof UserPreferences])));
        const value=await savePreferences({...await getPreferences(),...changes});setDraft(value);setBaseline(value);
      }
      if (page==='generative' && generativeDirty) { const value = await saveGenerativeSettings(generative); setGenerativeBaseline(value); setGenerative(generativeDraft(value)); }
    }
    catch (cause) { setError(cause instanceof Error ? cause.message : '保存失败。'); }
    finally { setSaving(false); }
  };
  return <InlineChoicesContext.Provider value><ComposerDrawer open={open&&!closing} onClose={close} title={title} className="app-settings-page" layerClassName="app-settings-layer">
      <header className="settings-route-head"><button type="button" aria-label={page==='index'?'返回我的':'返回上一级设置'} onClick={close}><ArrowLeft/></button><h2 tabIndex={-1} ref={heading}>{title}</h2></header>
      {page==='index'?<div ref={directory} className="settings-directory">{groups.map(group=><section key={group.title}><h3>{group.title}</h3>
        <div>{group.items.filter(([key])=>key!=='sync'||syncAvailable).map(([key,label,Icon])=><button type="button" key={key} data-page={key} onClick={()=>{scroll.current=directory.current?.scrollTop??0;lastItem.current=key;if(key==='provider')onOpenProviderSettings();else setPage(key)}}>
          <Icon size={19}/><span>{label}</span><ChevronRight size={15}/></button>)}</div></section>)}</div>:
        <div key={page} className="settings-detail unified-settings-body">
        {(loading||readingPage!==page)&&usesForm?<p role="status">正在读取…</p>:(!loaded && error)?<p role="alert">{error} <button onClick={()=>setReload(n=>n+1)}>重试</button></p>:<>
          {page==='statistics'&&<section id="statistics-settings"><h3>学习记录</h3>
            <label className="field"><span>统计时区</span><SearchSelect label="统计时区" value={draft.statistics_timezone == null ? 'device' : 'custom'} onChange={value=>setDraft(current=>({...current,statistics_timezone:value==='device'?null:deviceTimeZone()}))} options={[{"value": "device", "label": "跟随当前设备"}, {"value": "custom", "label": "指定时区"}]}/></label>
            {draft.statistics_timezone != null && <label className="field"><span>指定时区</span><input list="statistics-timezones" value={draft.statistics_timezone} onChange={event=>setDraft(current=>({...current,statistics_timezone:event.target.value}))}/><datalist id="statistics-timezones">{['Asia/Shanghai','Asia/Tokyo','Europe/London','America/New_York','Australia/Lord_Howe','UTC'].map(zone=><option key={zone} value={zone}/>)}</datalist></label>}
            <details><summary>统计说明</summary><p>时长来自主动开始、暂停和结束的计时。暂停不计入，重叠区间只计算一次；结束后进入历史统计。</p><p>有有效计时时长的日期计为学习一天。跨日按查看时区划分；夏令时重复时段合并，明细保留时区偏移。修改查看时区不改原始记录。</p><p>日视图每根刻度为1小时；周视图每天6个4小时时段，共42根；月视图按日，年视图按月。过去没有有效计时区间的记录保留，但不补算时长。</p></details>
          </section>}
          {page==='general'&&<section><h3>学习偏好</h3>
            <label className="field"><span>老师展示名</span><input maxLength={40} value={draft.teacher_display_name ?? "老师"} onChange={event => setDraft(current => ({ ...current, teacher_display_name: event.target.value }))} placeholder="老师" /></label>
            <small className="form-hint">留空恢复为“老师”。</small>
            <label className="field"><span>默认学习方式</span><SearchSelect label="默认学习方式" value={draft.teaching_mode} onChange={value => setDraft(current => ({ ...current, teaching_mode: value as TeachingMethod }))} options={[{"value": "stepwise", "label": "分步讲解"}, {"value": "socratic", "label": "提问引导"}, {"value": "feynman", "label": "费曼复述"}, {"value": "practice_first", "label": "练习优先"}, {"value": "project", "label": "项目实践"}, {"value": "adaptive", "label": "个人自适应"}]}/></label>
            {draft.teaching_mode === 'feynman' && <p>先用自己的话解释，再根据反馈补充。</p>}
            {draft.teaching_mode === 'practice_first' && <p>先做一道题，根据反馈补充；点“下一题”才继续。</p>}
            {draft.teaching_mode === 'project' && <p>围绕一个小作品实践，根据反馈修改；点“下一步”才继续。</p>}
            {draft.teaching_mode === 'adaptive' && <p>按当前任务和已确认偏好选择教法，新的偏好建议会在这里等待确认。</p>}
            <small className="form-hint">用于之后未单独调整的对话请求；已保存的回答保持原样。</small>
          </section>}
          {page==='display'&&<section><h3>对话显示</h3><label className="answer-metrics-setting"><input type="checkbox" checked={Boolean(draft.show_answer_metrics)} onChange={event => setDraft(current => ({ ...current, show_answer_metrics: event.target.checked }))}/>在每条回答底部显示生成信息</label></section>}
          {page==='persona'&&<PersonaSettings onDirtyChange={setUncommitted}/>}
          {page==='python'&&<PythonSettings />}
          {page==='reminders'&&<CoachReminderSettings onDirtyChange={setUncommitted}/>}
          {page==='coach'&&<BackgroundCoachSettings onDirtyChange={setUncommitted}/>}
          {page==='materials'&&<section><h3>资料与回答</h3><p>新上传且读取成功的资料会成为当前对话可参考来源。遇到影响答案的实质冲突时，默认怎样处理？</p>
            <label className="field"><span>资料冲突默认方式</span><SearchSelect label="资料冲突默认方式" value={draft.conflict_policy} onChange={value => setDraft(current => ({ ...current, conflict_policy: value as ConflictPolicy }))} options={[{"value": "ask", "label": "询问我（推荐）"}, {"value": "balanced", "label": "由 AI 综合判断"}, {"value": "materials", "label": "以所选资料为准"}]}/></label><small className="form-hint">对话中的选择可覆盖此默认值。资料优先表示本次学习口径，并不代表资料一定正确。</small>
          </section>}
          {page==='search'&&<section><h3>联网搜索</h3><p>上传或选用资料不会自动关闭联网。这里设置未单独调整的对话所用默认模式；对话中仍可单独调整。</p>
            <div className="unified-search-choice"><span>默认模式</span><SearchControls value={draft.search} onChange={search => setDraft(current => ({ ...current, search }))} providerKind={provider?.api_protocol} provider={provider} modelId={provider?.default_model?.model_id || provider?.model} modelDisplayName={provider?.default_model?.display_name} onOpenSettings={onOpenSearchSettings} /></div>
            <button className="button button--quiet" type="button" onClick={onOpenSearchSettings}>管理搜索服务与高级设置</button>
          </section>}
          {page==='models'&&<section id="auxiliary-model-settings"><h3>功能模型</h3>
            {(['suggestion_model', 'title_model'] as const).map(key => {
              const selected = draft[key];
              const value = selected ? `${selected.provider_profile_id}:${selected.provider_model_id}` : '';
              const exists = providers.some(p => p.models?.some(m => `${p.id}:${m.id}` === value));
              return <label className="field" key={key}><span>{key === 'suggestion_model' ? '建议生成模型' : '标题生成模型'}</span>
                <SearchSelect label={key==='suggestion_model'?'建议生成模型':'标题生成模型'} value={value} options={[
                  {value:'',label:'跟随当前对话模型'},
                  ...(value&&!exists?[{value,label:'原模型已不可用',disabled:true}]:[]),
                  ...providers.flatMap(p=>(p.models??[]).map(m=>({value:p.id+':'+m.id,label:p.display_name+' · '+(m.display_name||m.model_id),disabled:!p.enabled||!p.has_api_key||!m.enabled||m.discovery_status==='unavailable'})))
                ]} onChange={next=>{const [provider_profile_id,provider_model_id]=next.split(':');setDraft(current=>({...current,[key]:next?{provider_profile_id,provider_model_id}:null}))}}/>

              </label>;
            })}
          </section>}
          {page==='generative'&&<GenerativeSettings value={generative} disabled={saving} onChange={setGenerative} />}

          {page==='diagnostics'&&<section id="diagnostic-settings"><DiagnosticSettings expanded onOpen={() => { onClose();window.dispatchEvent(new Event('nautilus:open-diagnostics')); }} /></section>}
          {page==='images'&&<ImageModelSettings />}
          {page==='obsidian'&&<ObsidianSettings />}
          {page==='adaptive'&&<AdaptiveLearningSettings/>}
          {page==='teaching'&&<TeachingRecordSettings provider={provider}/>}
          {page==='sync'&&<div className="settings-device-actions"><SyncConflicts/>{isLocalAndroid&&<InitialImport/>}{isAndroidClient&&!isLocalAndroid&&<button onClick={openServiceConnection}>连接服务</button>}</div>}
          {usesForm&&error&&<p className="form-error" role="alert">{error}</p>}
        </>}</div>}
        {usesForm&&dirty&&<footer className="settings-save"><button disabled={saving} onClick={e=>void save(e)}>{saving?'保存中…':'保存修改'}</button></footer>}
      {discard&&<ComposerDrawer open centered title="放弃未保存的修改？" onClose={()=>setDiscard(false)} className="settings-discard" layerClassName="provider-sheet-layer">
        <h2>放弃未保存的修改？</h2><div><button onClick={()=>setDiscard(false)}>继续编辑</button><button onClick={leave}>放弃修改</button></div>
      </ComposerDrawer>}
    </ComposerDrawer></InlineChoicesContext.Provider>;
}
