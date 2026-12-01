import FunctionModelSettings, {noSelection,type MediaModels} from './FunctionModelSettings';
import {loadFunctionModels,type FunctionModels} from './FunctionModelChoices';
import {imageModel} from './study-tools-api';
import {StudyToolsPanel} from './StudyToolSettings';
import StudyRoomAppearance from './StudyRoomAppearance';
import { deviceTimeZone } from './device-timezone';
import { PythonSettings } from "./PythonCode";
import PersonaSettings from './PersonaSettings';
import { memo, useCallback, useEffect, useId, useLayoutEffect, useRef, useState, useSyncExternalStore, type CSSProperties, type FormEvent, type ReactNode } from 'react';
import { listAiProviders, getAdaptiveLearning, getMaterialOcrSettings, saveMaterialOcrSettings, getObsidianConnection, type Identity, type AiProvider, type TeachingMethod } from './api';
import ComposerDrawer from './ComposerDrawer';
import SearchSelect,{InlineChoicesContext} from './SearchSelect';
import SyncConflicts from './SyncConflicts';
import {getDeviceSync} from './device-sync-api';
import { getCoachSettings } from './background-coach-api';
import { getCoachReminderSettings } from './coach-conversation-api';
import { getPersonas } from './persona-api';
import { getPython } from './python-api';
import { getDiagnosticStatus } from './diagnostics';
import { listProfiles, renameProfile, createProfile, switchProfile, enterProfile, type ProfileDirectory, type LocalProfile } from './profiles-api';
import { createHoloCardPhysics } from './holo-card-physics';
import { CardFinish, ProjectionFilters } from './SceneHome';
import { getTheme, subscribeTheme, getTransitionMode, setTransitionMode, toggleThemeWithTransition, type TransitionMode } from './theme-engine';
import { getLiquidAudioPrefs, setLiquidAudioPrefs, playLiquidTestSound } from './liquid-audio';
import InitialImport from './InitialImport';
import {isAndroidClient,isLocalAndroid,openServiceConnection} from './native-client';
import {ArrowLeftRight, Check, Layers, Moon, Pencil, Plus, Sun, Volume2, ArrowLeft, BookOpen, Boxes, Brain, CalendarClock, ChartColumn, ChevronRight, Code, Compass, Database, FileText, Globe, Image, MessagesSquare, Network, SlidersHorizontal, Sparkles, UserRound} from 'lucide-react';
import SearchControls from './SearchControls';
import { defaultOverrides, getPreferences, savePreferences, type ConflictPolicy, type UserPreferences } from './preferences';
import './styles/settings.css';
import { DiagnosticSettings } from './Diagnostics';
import ObsidianSettings from './ObsidianSettings';
import ImageModelSettings from './ImageModelSettings';
import AdaptiveLearningSettings from './AdaptiveLearningSettings';
import BackgroundCoachSettings from './BackgroundCoachSettings';
import CoachReminderSettings from './CoachReminderSettings';
import GenerativeSettings, { generativeDraft, getGenerativeSettings, saveGenerativeSettings, type GenerativeSettingsDraft, type GenerativeSettingsValue } from './GenerativeSettings';

const groups = [
  {title:'外观与学习',items:[['appearance','显示外观',Sun],['roomTheme','主题',Layers],
    ['general','学习方式',BookOpen],['persona','老师人格',UserRound],['adaptive','自适应偏好',Brain],
    ['display','回答显示',MessagesSquare],['materials','资料与回答',FileText],['statistics','学习统计',ChartColumn]]},
  {title:'模型与工具',items:[
    ['provider','AI 提供方',Boxes],['models','默认模型和提示词',Network],['tools','学习室工具',Boxes],['search','联网搜索',Globe],['images','图片与 OCR',Image],
    ['generative','交互演示',Sparkles],['python','Python 运行',Code],['obsidian','Obsidian 知识库',BookOpen]]},
  {title:'提醒与数据',items:[['reminders','学习提醒',CalendarClock],['coach','自动复盘',Compass],['sync','设备与同步',Database],['diagnostics','诊断',SlidersHorizontal]]}
] as const;
export type SettingsSection = 'index' | (typeof groups)[number]['items'][number][0];
const prefSections:SettingsSection[]=['general','statistics','materials','display','search','models'];
const initial: UserPreferences = { teaching_mode: 'stepwise', conflict_policy: 'ask', search: { mode: 'off' } };

const transitionLabels = {
  t1: '光源棱镜扩散波', t2: '16 密刃斜切翻幕', t4: '斜轴双扉折闸', t5: '液体倾泻',
} as const;

function Appearance() {
  const theme = useSyncExternalStore(subscribeTheme, getTheme);
  const [mode, setMode] = useState(getTransitionMode);
  const [expanded, setExpanded] = useState(false);
  const [audio, setAudio] = useState(getLiquidAudioPrefs);
  const ThemeIcon = theme === 'day' ? Sun : Moon;
  function audioChange(patch: Partial<typeof audio>) {
    setLiquidAudioPrefs(patch);
    setAudio(getLiquidAudioPrefs());
  }
  return <>
    <button type="button" className="sp-row" data-page="appearance" aria-label="显示外观" onClick={e => toggleThemeWithTransition({ originEl: e.currentTarget })}>
      <ThemeIcon size={17}/><span>显示外观</span><em className="settings-theme-value"><ThemeIcon size={14}/>{theme === 'day' ? '白天模式' : '黑夜模式'}</em>
    </button>
    <button type="button" className="sp-row" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
      <Layers size={17}/><span>昼夜切换动画</span><em>{transitionLabels[mode]}</em><ChevronRight size={15}/>
    </button>
    {expanded && <div className="appearance-options">
      <div role="group" aria-label="选择昼夜切换动画">
        {(Object.keys(transitionLabels) as TransitionMode[]).map(key =>
          <button type="button" key={key} aria-pressed={mode === key} onClick={() => { setTransitionMode(key); setMode(key); }}>
            {transitionLabels[key]}{mode === key && <Check size={15}/>}
          </button>)}
      </div>
      {mode === 't5' && <div className="settings-audio">
        <label><Volume2 size={16}/>液体音效<input type="checkbox" role="switch" aria-label="液体切换音效" checked={audio.enabled} onChange={e => audioChange({enabled: e.target.checked})}/></label>
        <label>音量<input aria-label="液体音效音量" type="range" min="0" max="100" value={Math.round(audio.volume * 100)} onChange={e => audioChange({volume: Number(e.target.value) / 100})}/>
          <output>{Math.round(audio.volume * 100)}%</output></label>
        <button type="button" onClick={playLiquidTestSound}>试听</button>
      </div>}
    </div>}
  </>;
}

const PROFILE_WING_POLY = '0,0 212,0 226,15 376,15 355,238 0,238';

const ProfileProjection = memo(function ProfileProjection() {
  const gid = useId();
  return (
    <div className="holo-proj-stage" data-proj-stage="e3" aria-hidden="true">
      <svg className="holo-proj-svg" data-proj-svg viewBox="0 0 380 238" preserveAspectRatio="none">
        <defs>
          <ProjectionFilters gid={gid} bounds={[
            ['card-spill', 246, 212, 342, 248], ['cone-soft', 246, 212, 344, 236],
            ['ray-left', 246, 212, 264, 236], ['ray-right', 322, 212, 344, 236],
          ]} />
          <linearGradient id={`pp-cone-g-${gid}`} x1="0" y1="1" x2="0" y2="0">
            <stop className="cone-stop-base" offset="0%" stopColor="#38b8f5" stopOpacity="0.58" />
            <stop className="cone-stop-mid" offset="32%" stopColor="#ff4c32" stopOpacity="0.34" />
            <stop offset="74%" stopColor="#ff4c32" stopOpacity="0.14" />
            <stop offset="100%" stopColor="#ff4c32" stopOpacity="0.02" />
          </linearGradient>
          <linearGradient id={`pp-core-g-${gid}`} x1="0" y1="1" x2="0" y2="0">
            <stop className="cone-stop-base" offset="0%" stopColor="#64d4ff" stopOpacity="0.64" />
            <stop className="cone-stop-mid" offset="44%" stopColor="#ff563c" stopOpacity="0.36" />
            <stop offset="100%" stopColor="#ff563c" stopOpacity="0.06" />
          </linearGradient>
          <radialGradient id={`pp-spill-g-${gid}`} cx="50%" cy="50%" r="50%">
            <stop className="spill-stop-0" offset="0%" stopColor="#4cc8ff" stopOpacity="0.38" />
            <stop offset="46%" stopColor="#ff4d34" stopOpacity="0.22" />
            <stop offset="100%" stopColor="#ff4d34" stopOpacity="0" />
          </radialGradient>
          <clipPath id={`pp-cone-clip-${gid}`}>
            <polygon data-role="cone-clip-poly" points="264,236 322,236 344,212 246,212" />
          </clipPath>
        </defs>
        <ellipse data-role="card-spill" cx="294" cy="230" rx="48" ry="18" fill={`url(#pp-spill-g-${gid})`} filter={`url(#${gid}-card-spill)`} />
        <g className="proj-beam-group" data-role="beam-group">
          <g className="proj-cone-live">
            <polygon data-role="cone-soft" points="264,236 322,236 344,212 246,212" fill={`url(#pp-cone-g-${gid})`} filter={`url(#${gid}-cone-soft)`} />
            <polygon data-role="cone-core" points="264,236 322,236 344,212 246,212" fill={`url(#pp-core-g-${gid})`} />
            <line data-role="ray-tl" x1="264" y1="236" x2="256" y2="178" stroke="rgba(255,112,88,0.36)" strokeWidth="0.95" />
            <line data-role="ray-tr" x1="322" y1="236" x2="354" y2="178" stroke="rgba(110,224,255,0.40)" strokeWidth="0.95" />
            <line data-role="ray-s1" x1="278" y1="236" x2="270" y2="212" stroke="rgba(255,112,88,0.40)" strokeWidth="0.95" />
            <line data-role="ray-s2" x1="293" y1="236" x2="295" y2="212" stroke="rgba(110,224,255,0.52)" strokeWidth="0.95" />
            <line data-role="ray-s3" x1="308" y1="236" x2="320" y2="212" stroke="rgba(255,112,88,0.40)" strokeWidth="0.95" />
            <line data-role="ray-left" x1="264" y1="236" x2="246" y2="212" stroke="rgba(255,96,70,0.90)" strokeWidth="1.3" filter={`url(#${gid}-ray-left)`} />
            <line data-role="ray-right" x1="322" y1="236" x2="344" y2="212" stroke="rgba(104,222,255,0.92)" strokeWidth="1.3" filter={`url(#${gid}-ray-right)`} />
            <g clipPath={`url(#pp-cone-clip-${gid})`}>
              <line className="proj-wave-1" data-role="wave-1" x1="238" y1="234" x2="356" y2="234" stroke="rgba(130,232,255,0.86)" strokeWidth="1.4" />
              <line className="proj-wave-2" data-role="wave-2" x1="238" y1="234" x2="356" y2="234" stroke="rgba(255,126,104,0.78)" strokeWidth="1.2" />
              <line className="proj-wave-3" data-role="wave-3" x1="238" y1="234" x2="356" y2="234" stroke="rgba(255,255,255,0.72)" strokeWidth="0.95" />
              <circle className="proj-photon-1" data-role="photon-1" cx="293" cy="234" r="1.35" fill="#ffffff" />
              <circle className="proj-photon-2" data-role="photon-2" cx="310" cy="234" r="1.2" fill="#82e2ff" />
              <circle className="proj-photon-3" data-role="photon-3" cx="276" cy="234" r="1.15" fill="#ff9480" />
            </g>
          </g>
        </g>
        <g className="proj-emitter-group">
          <line data-role="e3-groove" x1="262" y1="236" x2="324" y2="236" stroke="#151b22" strokeWidth="3.6" strokeLinecap="butt" />
          <line className="proj-lens-flare" data-role="emitter-lens-l" x1="264" y1="235.6" x2="293" y2="235.6" stroke="#ff5e44" strokeWidth="1.85" filter={`url(#${gid}-lens)`} />
          <line className="proj-lens-flare" data-role="emitter-lens-r" x1="293" y1="235.6" x2="322" y2="235.6" stroke="#62daff" strokeWidth="1.85" filter={`url(#${gid}-lens)`} />
          <line className="proj-lens-flare" data-role="e3-core" x1="274" y1="235.6" x2="312" y2="235.6" stroke="#ffffff" strokeWidth="0.95" />
        </g>
      </svg>
    </div>
  );
});

const ProfileFrame = memo(function ProfileFrame() {
  return <>
    <div className="thick-stack" aria-hidden="true">
      {['shadow-umbra', 'thick-layer thick-l3', 'thick-layer thick-l2', 'thick-layer thick-l1'].map(layer => (
        <svg key={layer} className={layer} viewBox="0 0 380 238" preserveAspectRatio="none">
          <polygon points={PROFILE_WING_POLY} />
        </svg>
      ))}
    </div>
    <svg className="profile-frame prof-rest-svg" width="380" height="86" viewBox="0 0 380 86" preserveAspectRatio="none" aria-hidden="true">
      <rect fill="var(--sc-rest-bg)" x="1" y="2" width="378" height="83"/>
      <polygon fill="var(--sc-rest-tab)" points="0,3 10.5,3 10.5,38 0,49"/>
      <polyline stroke="var(--sc-rest-line)" points="0.6,49 0.6,85.2 379.4,85.2" fill="none" strokeWidth="1.1" vectorEffect="non-scaling-stroke"/>
      <polygon fill="var(--sc-r5-under)" points="282,12 380,12 380,78 264,78"/>
      <polygon fill="var(--sc-r5-plate)" stroke="var(--sc-r5-plate-line)" points="272,18 352,18 358,24 374,24 374,84.6 254,84.6" vectorEffect="non-scaling-stroke"/>
      <rect fill="var(--red-bright)" x="364" y="15" width="10" height="3.2"/>
      <line stroke="var(--sc-r5-rule)" x1="262" y1="78" x2="366" y2="78"/>
    </svg>
    <svg className="profile-frame prof-exp-svg" width="380" height="238" viewBox="0 0 380 238" preserveAspectRatio="none" aria-hidden="true">
      <polygon className="profile-wing" points={PROFILE_WING_POLY}/>
      <g className="profile-ribs">
        <polygon points="292,58 310,58 286,238 268,238"/>
        <polygon points="322,58 370,58 348,238 300,238"/>
      </g>
      <polygon className="profile-wing-outline" points={PROFILE_WING_POLY}/>
      <polyline className="profile-top-line" points="0,0.6 212,0.6 226,15.4 375.5,15.4" fill="none"/>
      <g className="profile-hatches">
        {Array.from({length: 9}, (_, i) => (
          <line
            key={i}
            x1={296 + i * 7}
            y1="36"
            x2={302.8 + i * 7}
            y2="22"
            strokeWidth="1.2"
            style={{ '--h-delay': Math.round(310 * (0.38 + (i / 8) * 0.34)) + 'ms' } as CSSProperties}
          />
        ))}
      </g>
    </svg>
    <CardFinish records={false} />
  </>;
});

function duration(minutes: number) {
  return minutes >= 60 ? `${Math.floor(minutes / 60)} 小时 ${minutes % 60} 分` : `${minutes} 分钟`;
}

const Dossier = memo(function Dossier({profile}: {profile: LocalProfile}) {
  const d = profile.dossier;
  const rows = [
    ['启航日期', d.started_date ? `${d.started_date} · 已相伴 ${d.days_since_start} 天` : '尚未记录'],
    ['累计学习', `${duration(d.total_minutes)} · 共 ${d.active_days} 天`],
    ['专注次数', `${d.session_count} 次计时 · 日均 ${d.daily_avg_minutes} 分钟`],
    ['最常学习', d.top_topic || '尚未记录'],
  ];
  let delay = 80;
  return <dl aria-label="学习档案" className="profile-dossier">{rows.map(([label, value], row) => {
    const count = Array.from(value).length;
    const start = delay;
    delay += count * 11 + 18;
    return <div key={label}><dt><i>0{row+1}</i>{label}</dt>
      <dd aria-label={value} style={{'--chars': count, '--row-delay': start + 'ms'} as CSSProperties}
        onAnimationEnd={row === rows.length - 1 ? e => {
          e.currentTarget.closest('.settings-profile')?.classList.remove('anim-run');
        } : undefined}>
        {row < 3 ? value.split(/([0-9.]+)/).map((part, i) =>
          i % 2 ? <span key={i} className="dossier-number">{part}</span> : part) : value}
      </dd></div>;
  })}</dl>;
});

function ProfileCard({identity, active, onExpandedChange}: {identity: Identity | null; active: boolean; onExpandedChange: (expanded: boolean) => void}) {
  const [expanded, setExpanded] = useState(false);
  const [directory, setDirectory] = useState<ProfileDirectory | null>(null);
  const [modal, setModal] = useState(false);
  const [edit, setEdit] = useState<'create' | LocalProfile | null>(null);
  const [name, setName] = useState('');
  const [switchNow, setSwitchNow] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [readError, setReadError] = useState('');
  const [read, setRead] = useState(0);
  const sensor = useRef<HTMLDivElement>(null);
  const frame = useRef<HTMLElement>(null);
  const origin = useRef(28);
  const current = directory?.profiles.find(p => p.id === directory.active_profile_id);

  useLayoutEffect(() => {
    if (!active) setExpanded(false);
  }, [active]);
  useEffect(() => {
    let live = true;
    setReadError('');
    listProfiles().then(value => { if (live) setDirectory(value); })
      .catch(e => { if (live) setReadError(e.message); });
    return () => { live = false; };
  }, [read]);
  useLayoutEffect(() => {
    if (!expanded || !sensor.current || !frame.current) return;
    const el = frame.current;
    onExpandedChange(true);
    el.classList.add('optics-run');
    const stop = createHoloCardPhysics(sensor.current, el, origin.current);
    const timer = window.setTimeout(() => el.classList.remove('optics-run'), 620);
    return () => {
      clearTimeout(timer);
      el.classList.remove('optics-run');
      onExpandedChange(false);
      stop();
    };
  }, [expanded, onExpandedChange]);
  // The four row clocks can outlast the optical boot, including on a late profile read.
  useLayoutEffect(() => {
    const el = frame.current;
    if (!expanded || !current || !el || matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    el.classList.add('anim-run');
    return () => el.classList.remove('anim-run');
  }, [expanded, current?.id]);
  function startEdit(target: typeof edit) {
    setEdit(target); setName(target && target !== 'create' ? target.name : ''); setSwitchNow(true); setError('');
  }
  function open(target: typeof edit = null) { startEdit(target); setModal(true); }
  function close() { if (!busy) setModal(false); }
  async function apply(action: () => Promise<void>) {
    if (busy) return;
    setBusy(true); setError('');
    try { await action(); }
    catch (cause) {
      setError(cause instanceof Error ? cause.message : '操作失败，请重试。');
      // A failed handoff can still have created the requested workspace.
      if (edit === 'create') setRead(n => n + 1);
    }
    finally { setBusy(false); }
  }
  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!edit || !name.trim()) return;
    await apply(async () => {
      if (edit === 'create') {
        const result = await createProfile(name.trim(), switchNow);
        setDirectory(old => old && ({...old, profiles: [...old.profiles, {...result.profile, is_active: false}]}));
        startEdit(null);
        enterProfile(result);
      } else {
        const updated = await renameProfile(edit.id, name.trim());
        setDirectory(old => old && ({...old, profiles: old.profiles.map(p => p.id === updated.id ? updated : p)}));
        startEdit(null);
      }
    });
  }
  const retry = <p role="alert">{readError} <button type="button" onClick={() => setRead(n => n+1)}>重试</button></p>;
  const toggleProfile = (clientX?: number) => {
    if (typeof clientX === 'number' && sensor.current) {
      const rect = sensor.current.getBoundingClientRect();
      if (rect.width > 0) origin.current = ((clientX - rect.left) / rect.width) * 100;
    }
    setExpanded(v => !v);
  };
  const holoCorners = '12,0.8 115.2,0.8 103,35.2 0.8,35.2';
  return <>
    <div ref={sensor} className={'profile-slot' + (expanded ? ' is-active' : '')}>
      <div className="set-expanded-hit-pad" aria-hidden="true" />
      <article
        data-phys="profile"
        onClick={e => {
          if (e.target instanceof Element && !e.target.closest('button')) toggleProfile(e.clientX);
        }}
        className={'settings-profile' + (expanded ? ' is-selected' : '')}
        ref={frame}
      >
        <ProfileFrame />
        {expanded && <ProfileProjection />}
        <div className="profile-inner">
          <div className="profile-head">
            <div className="prof-head-left">
              <span className="prof-red-slash" aria-hidden="true" />
              <div className="profile-identity profile-content-wake">
                <div className="profile-name-row">
                  <button
                    className="profile-dossier-trigger"
                    type="button"
                    aria-expanded={expanded}
                    aria-label="学习档案"
                    onClick={e => toggleProfile(e.clientX)}
                  >
                    <strong>{current?.name || identity?.display_name || '学习档案'}</strong>
                  </button>
                  {current && <button className="profile-rename" type="button" aria-label="修改用户名" onClick={() => open(current)}><Pencil size={14}/></button>}
                </div>
                <small className="profile-sub-label">NAUTILUS PROFILE</small>
              </div>
            </div>
            <button
              className="profile-switch"
              type="button"
              tabIndex={expanded ? -1 : 0}
              aria-hidden={expanded || undefined}
              aria-label="切换用户"
              onClick={() => open()}
            >
              <ArrowLeftRight size={15}/>切换
            </button>
          </div>
          <div className="profile-expand" inert={!expanded} aria-hidden={!expanded}>
            <div className="profile-expand-clip">
              <div className="prof-rule" aria-hidden="true" />
              <div className="prof-dossier-wrap">
                {current && <Dossier profile={current}/>}
                {expanded && <div className="profile-holo-footer">
                  <div className="exp-cta-portal">
                    <div className="holo-boot-wrap">
                      <div className="holo-parallax-wrap">
                        <div className="holo-unit">
                          {(['cyan', 'red'] as const).map(color => (
                            <div key={color} aria-hidden="true" className={`holo-ghost holo-ghost-${color}`}>
                              <span className="holo-ghost-txt"><ArrowLeftRight size={14}/>切换用户</span>
                            </div>
                          ))}
                          <button
                            className="exp-cta profile-exp-cta"
                            type="button"
                            tabIndex={expanded ? 0 : -1}
                            aria-label="切换用户"
                            onClick={() => open()}
                          >
                            <span className="holo-plasma-bg" />
                            <span className="exp-cta-txt"><ArrowLeftRight size={14}/>切换用户</span>
                            <span className="holo-optical-sweep" />
                            <span className="holo-scan-veil" />
                          </button>
                          <svg className="holo-laser-rim" viewBox="0 0 116 36" preserveAspectRatio="none" aria-hidden="true">
                            <polygon className="rim-glow" points={holoCorners} />
                            <polygon className="rim-core" points={holoCorners} />
                          </svg>
                        </div>
                      </div>
                    </div>
                  </div>
                </div>}
              </div>
            </div>
          </div>
        </div>
      </article>
    </div>
    <button
      type="button"
      className={'profile-scrim' + (expanded ? ' is-open' : '')}
      tabIndex={expanded ? 0 : -1}
      aria-hidden={!expanded}
      aria-label="收起学习档案"
      onClick={() => setExpanded(false)}
    />
    {readError && !modal && retry}
    {modal && <ComposerDrawer open centered onClose={close} title="切换用户" className="profile-dialog sp-surface" layerClassName="provider-sheet-layer sp-surface">
      <h2>切换用户 <small>/ USER PROFILE</small></h2>
      <fieldset disabled={busy}><div className="profile-list">{directory?.profiles.map(p =>
        <div key={p.id} className={p.is_active ? 'is-current' : ''}>
          <button type="button" disabled={p.is_active} aria-label={'切换到'+p.name} onClick={() => void apply(async () => enterProfile(await switchProfile(p.id)))}>
            <span><strong>{p.name}</strong><small>{duration(p.dossier.total_minutes)} · {p.dossier.session_count} 次计时</small></span><em>{p.is_active ? '当前' : '切换'}</em>
          </button><button type="button" aria-label={'修改'+p.name+'的名字'} onClick={() => startEdit(p)}><Pencil size={15}/></button>
        </div>)}</div>
        {readError && retry}
        {edit ? <form onSubmit={submit}>
          <input autoFocus aria-label={edit === 'create' ? '新用户名' : '用户名'} maxLength={24} value={name} placeholder="输入用户名" onChange={e => setName(e.target.value)}/>
          {edit === 'create' && <label><input type="checkbox" checked={switchNow} onChange={e => setSwitchNow(e.target.checked)}/>创建后切换</label>}
          <footer><button type="button" onClick={() => startEdit(null)}>返回</button><button className="profile-submit" disabled={!name.trim()}>{edit === 'create' ? switchNow ? '创建并切换' : '创建' : '保存'}</button></footer>
        </form> : <footer><button type="button" onClick={close}>取消</button><button type="button" className="profile-create" disabled={!directory} onClick={() => startEdit('create')}><Plus size={16}/>创建新用户</button></footer>}
        {error && <p role="alert">{error}</p>}
      </fieldset>
    </ComposerDrawer>}
  </>;
}

function PreferenceSection({title, number='01', children}: {title: string; number?: string; children: ReactNode}) {
  return <section className="sp-sec"><h3 className="sp-sec-head"><span><b>{number}</b> // {title}</span></h3>
    <div className="sp-card is-pad">{children}</div></section>;
}

export default function Settings({ identity, onLogout, open, section, provider, onClose, onOpenSearchSettings, onOpenProviderSettings }: {
  identity: Identity | null; onLogout: () => Promise<void>; open: boolean; section: SettingsSection; provider: AiProvider | null; onClose: () => void;
  onOpenSearchSettings: () => void; onOpenProviderSettings: () => void;
}) {
  const [models,setModels] = useState<FunctionModels>([]);
  const [media,setMedia] = useState<MediaModels>({image:noSelection,ocr:noSelection});
  const [savedMedia,setSavedMedia] = useState(media);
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
  const [summary, setSummary] = useState<Partial<Record<SettingsSection, string>>>({});
  useEffect(() => {
    if (!open || page !== 'index') return;
    let live = true;
    const show = (values: Partial<Record<SettingsSection, string>>) => {
      if (live) setSummary(current => ({...current, ...values}));
    };
    // Each summary can arrive independently, including on devices without sync.
    const ocr = getMaterialOcrSettings();
    void Promise.allSettled([
      getPreferences().then(p => show({
        general: { stepwise:'分步讲解', socratic:'提问引导', feynman:'费曼复述', practice_first:'练习优先', project:'项目实践', adaptive:'个人自适应' }[p.teaching_mode],
        materials: {ask:'冲突时询问', balanced:'综合判断', materials:'以资料为准'}[p.conflict_policy],
        display: p.show_answer_metrics ? '显示生成信息' : '简洁模式', statistics: p.statistics_timezone || '跟随设备',
        search: {off:'已关闭', external:'外部服务', native:'模型内置'}[p.search.mode],
      })),
      listAiProviders().then(v => show({provider: `${(v.find(p => p.is_default && p.enabled) || v.find(p => p.enabled))?.display_name || '未启用'} · ${v.length} 家`})),
      getPersonas().then(v => show({persona: v.profiles.find(p => p.id === v.active_id)?.versions.at(-1)?.name || '未启用'})),
      getAdaptiveLearning().then(v => show({adaptive: v.drafts.length ? v.drafts.length+' 条待确认' : v.rules.filter(r => r.enabled).length+' 条生效'})),
      Promise.all([getPreferences(),imageModel(),ocr]).then(([p,img,recognition])=>{
        const n = [p.title_model,p.suggestion_model,img.provider_model_id,recognition.provider_model_id].filter(Boolean).length;
        const count = Object.values(p.prompts ?? {}).filter(Boolean).length;
        show({models:[n && n+' 项模型',count && count+' 项提示词'].filter(Boolean).join(' · ') || '使用默认设置'});
      }),
      ocr.then(v => show({images: v.provider_model_id ? '已设 OCR' : '未设置'})),
      getGenerativeSettings().then(v => show({generative: v.mode === 'model' ? '当前对话模型' : 'Jev 决策服务'})),
      getPython().then(v => show({python: v.enabled ? '已开启' : '已关闭'})),
      getObsidianConnection().then(v => show({obsidian: v.connection?.enabled ? '已连接' : '已断开'})),
      getCoachReminderSettings().then(v => show({reminders: v.enabled ? v.study_times[0]?.time || '已开启' : '已暂停'})),
      getCoachSettings().then(v => show({coach: v.enabled ? '已开启' : '已关闭'})),
      getDeviceSync().then(v => show({sync: v.bound ? (v.peers?.length || 0)+' 台已配对' : '未配对'})),
      getDiagnosticStatus().then(v => show({diagnostics: v.enabled ? '记录中' : '已关闭'})),
    ]);
    return () => { live = false; };
  }, [open, page]);
  const [reload,setReload]=useState(0),[closing,setClosing]=useState(false),[discard,setDiscard]=useState(false);
  const directory=useRef<HTMLDivElement>(null), lastItem=useRef<SettingsSection|null>(null),scroll=useRef(0);
  const onProfileExpanded = useCallback((expanded: boolean) => {
    directory.current?.classList.toggle('has-profile-expanded', expanded);
  }, []);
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
        const [value,extras]=await Promise.all([getPreferences(),page==='models'
          ? Promise.all([loadFunctionModels(),imageModel(),getMaterialOcrSettings()]) : null]);
        if(live){setDraft(value);setBaseline(value);
          if (extras) {const [rows,image,ocr]=extras;setModels(rows);setMedia({image,ocr});setSavedMedia({image,ocr});}
        }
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
  const imageDirty = page==='models' && media.image.provider_model_id !== savedMedia.image.provider_model_id;
  const ocrDirty = page==='models' && media.ocr.provider_model_id !== savedMedia.ocr.provider_model_id;
  const dirty = imageDirty || ocrDirty || (usesPrefs && preferencesDirty) || (page==='generative' && generativeDirty);
  function close(){if(!saving){if(dirty||uncommitted)setDiscard(true);else leave();}}
  function leave(){
    setDiscard(false);setUncommitted(false);
    if(page==='index'||section!=='index')setClosing(true);else {setDraft(baseline);setGenerative(generativeDraft(generativeBaseline));setPage('index');}
  }
  const save = async (event: FormEvent) => {
    event.preventDefault(); setSaving(true); setError('');
    try {
      if (usesPrefs && preferencesDirty) {
        // Another screen or device can save unrelated preferences while this page is open.
        const changes=Object.fromEntries(Object.entries(draft).filter(([key,value])=>JSON.stringify(value)!==JSON.stringify(baseline[key as keyof UserPreferences])));
        const latest = await getPreferences();
        if (changes.prompts) {
          const edits = Object.entries(draft.prompts ?? {}).filter(([k,v])=>v !== baseline.prompts?.[k as keyof typeof draft.prompts]);
          changes.prompts = {...defaultOverrides,...latest.prompts,...Object.fromEntries(edits)};
        }
        const value=await savePreferences({...latest,...changes});setDraft(value);setBaseline(value);
      }
      if (imageDirty) {
        const image=await imageModel(media.image);setSavedMedia(old=>({...old,image}));
      }
      if (ocrDirty) {
        const ocr=await saveMaterialOcrSettings(media.ocr);setSavedMedia(old=>({...old,ocr}));
        window.dispatchEvent(new Event('nautilus:image-settings-changed'));
      }
      if (page==='generative' && generativeDirty) { const value = await saveGenerativeSettings(generative); setGenerativeBaseline(value); setGenerative(generativeDraft(value)); }
    }
    catch (cause) { setError(cause instanceof Error ? cause.message : '保存失败。'); }
    finally { setSaving(false); }
  };
  return <InlineChoicesContext.Provider value><ComposerDrawer open={open&&!closing} onClose={close} title={title} className="app-settings-page sp-surface" layerClassName="app-settings-layer sp-surface">
      {page!=='roomTheme'&&<header className="settings-route-head"><button type="button" aria-label={page==='index'?'返回首页':'返回上一级设置'} onClick={close}><ArrowLeft/></button><i aria-hidden="true"/><h2 tabIndex={-1} ref={heading}>{title}</h2>{page==='index'&&<small>/ SETTINGS</small>}</header>}
      {page==='roomTheme'?<StudyRoomAppearance onBack={close} model={provider?.model}/>:page==='index'?<div ref={directory} className="settings-directory"><ProfileCard identity={identity} active={open && !closing} onExpandedChange={onProfileExpanded}/>
        <div className="settings-directory-content">{groups.map((group,index)=><section key={group.title}><h3><b>0{index+1}</b> // {group.title}</h3>
        <div className="sp-card">{group.items.map(([key,label,Icon])=>key==='appearance'?<Appearance key={key}/>:<button className="sp-row" aria-label={label} type="button" key={key} data-page={key} onClick={()=>{scroll.current=directory.current?.scrollTop??0;lastItem.current=key;if(key==='provider')onOpenProviderSettings();else setPage(key)}}>
          <Icon size={17}/><span>{label}</span>{summary[key]&&<em>{summary[key]}</em>}<ChevronRight size={15}/></button>)}</div></section>)}
        {!isLocalAndroid && identity && <button type="button" className="settings-logout" onClick={()=>void onLogout().catch(()=>setError('退出失败，请重试。'))}>退出登录</button>}</div>{error&&<p role="alert">{error}</p>}</div>:
        <div key={page} className={'settings-detail unified-settings-body'+(usesPrefs?' settings-pref-page':'')}>
        {(loading||readingPage!==page)&&usesForm?<p role="status">正在读取…</p>:(!loaded && error)?<p role="alert">{error} <button onClick={()=>setReload(n=>n+1)}>重试</button></p>:<>
          {page==='appearance'&&<div className="appearance-page sp-card"><Appearance/></div>}
          {page==='statistics'&&<PreferenceSection title="统计时区">
            <label className="field"><span>统计时区</span><SearchSelect label="统计时区" value={draft.statistics_timezone == null ? 'device' : 'custom'} onChange={value=>setDraft(current=>({...current,statistics_timezone:value==='device'?null:deviceTimeZone()}))} options={[{"value": "device", "label": "跟随当前设备"}, {"value": "custom", "label": "指定时区"}]}/></label>
            {draft.statistics_timezone != null && <label className="field"><span>指定时区</span><input list="statistics-timezones" value={draft.statistics_timezone} onChange={event=>setDraft(current=>({...current,statistics_timezone:event.target.value}))}/><datalist id="statistics-timezones">{['Asia/Shanghai','Asia/Tokyo','Europe/London','America/New_York','Australia/Lord_Howe','UTC'].map(zone=><option key={zone} value={zone}/>)}</datalist></label>}
            <details><summary>统计说明</summary><p>仅统计主动计时时长，暂停不计入。切换时区不影响原始记录。</p></details>
          </PreferenceSection>}
          {page==='general'&&<PreferenceSection title="老师称呼与教法">
            <label className="field"><span>老师展示名</span><input maxLength={40} value={draft.teacher_display_name ?? "老师"} onChange={event => setDraft(current => ({ ...current, teacher_display_name: event.target.value }))} placeholder="老师" /></label>

            <label className="field"><span>默认学习方式</span><SearchSelect label="默认学习方式" value={draft.teaching_mode} onChange={value => setDraft(current => ({ ...current, teaching_mode: value as TeachingMethod }))} options={[{"value": "stepwise", "label": "分步讲解"}, {"value": "socratic", "label": "提问引导"}, {"value": "feynman", "label": "费曼复述"}, {"value": "practice_first", "label": "练习优先"}, {"value": "project", "label": "项目实践"}, {"value": "adaptive", "label": "个人自适应"}]}/></label>
            {draft.teaching_mode === 'feynman' && <p>先自己复述，再查漏补缺。</p>}
            {draft.teaching_mode === 'practice_first' && <p>先做题，再按反馈讲解。</p>}
            {draft.teaching_mode === 'project' && <p>围绕小作品边做边改。</p>}
            {draft.teaching_mode === 'adaptive' && <p>按已确认偏好自动调整教法。</p>}

          </PreferenceSection>}
          {page==='display'&&<>
            <PreferenceSection title="回答底部信息"><label className="answer-metrics-setting">在每条回答底部显示生成信息<input type="checkbox" checked={Boolean(draft.show_answer_metrics)} onChange={event => setDraft(current => ({ ...current, show_answer_metrics: event.target.checked }))}/></label></PreferenceSection>
            <PreferenceSection title="预览" number="02"><p>设矩阵 A 具有 n 个线性无关的特征向量，则可构造可逆矩阵 P，使 P⁻¹AP 为对角矩阵。</p>
              {draft.show_answer_metrics && <small>deepseek-reasoner · 思考强度：高 · 4.2s · 618 tokens</small>}</PreferenceSection>
          </>}
          {page==='persona'&&<PersonaSettings onDirtyChange={setUncommitted}/>}
          {page==='python'&&<PythonSettings />}
          {page==='reminders'&&<CoachReminderSettings onDirtyChange={setUncommitted}/>}
          {page==='coach'&&<BackgroundCoachSettings onDirtyChange={setUncommitted}/>}
          {page==='materials'&&<PreferenceSection title="资料与回答">
            <label className="field"><span>资料冲突默认方式</span><SearchSelect label="资料冲突默认方式" value={draft.conflict_policy} onChange={value => setDraft(current => ({ ...current, conflict_policy: value as ConflictPolicy }))} options={[{"value": "ask", "label": "询问我（推荐）"}, {"value": "balanced", "label": "由 AI 综合判断"}, {"value": "materials", "label": "以所选资料为准"}]}/></label>
          </PreferenceSection>}
          {page==='search'&&<section className="sp-card is-pad">
            <div className="unified-search-choice"><span>默认模式</span><SearchControls value={draft.search} onChange={search => setDraft(current => ({ ...current, search }))} providerKind={provider?.api_protocol} provider={provider} modelId={provider?.default_model?.model_id || provider?.model} modelDisplayName={provider?.default_model?.display_name} onOpenSettings={onOpenSearchSettings} /></div>
            <button className="button button--quiet" type="button" onClick={onOpenSearchSettings}>管理搜索服务与高级设置</button>
          </section>}
          {page==='models'&&<FunctionModelSettings models={models} draft={draft} change={setDraft} media={media} setMedia={setMedia} disabled={saving}/>}
          {page==='generative'&&<GenerativeSettings value={generative} disabled={saving} onChange={setGenerative} />}

          {page==='diagnostics'&&<section id="diagnostic-settings"><DiagnosticSettings expanded onOpen={() => { onClose();window.dispatchEvent(new Event('nautilus:open-diagnostics')); }} /></section>}
          {page==='images'&&<ImageModelSettings />}{page==='tools'&&<StudyToolsPanel/>}
          {page==='obsidian'&&<ObsidianSettings />}
          {page==='adaptive'&&<AdaptiveLearningSettings/>}
          {page==='sync'&&<div className="settings-device-actions"><SyncConflicts/>{isLocalAndroid&&<InitialImport/>}{isAndroidClient&&!isLocalAndroid&&<button onClick={openServiceConnection}>连接服务</button>}</div>}
          {usesForm&&error&&<p className="form-error" role="alert">{error}</p>}
        </>}</div>}
        {usesForm&&dirty&&<footer className="settings-save"><button disabled={saving} onClick={e=>void save(e)}>{saving?'保存中…':'保存修改'}</button></footer>}
      {discard&&<ComposerDrawer open centered title="放弃未保存的修改？" onClose={()=>setDiscard(false)} className="settings-discard sp-surface" layerClassName="provider-sheet-layer sp-surface">
        <h2>放弃未保存的修改？</h2><div><button onClick={()=>setDiscard(false)}>继续编辑</button><button onClick={leave}>放弃修改</button></div>
      </ComposerDrawer>}
    </ComposerDrawer></InlineChoicesContext.Provider>;
}
