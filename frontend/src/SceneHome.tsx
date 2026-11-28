import {
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  useSyncExternalStore,
  type CSSProperties,
  type ReactNode,
} from 'react';
import { ArrowRight } from 'lucide-react';
import { useSyncRefresh } from './SyncUpdates';
import { initialBoot, markStartupStage, markVisualReady } from './boot';
import { getCoach, type CoachView } from './background-coach-api';
import {
  deviceZone,
  getStatistics,
  homeOverview,
  localDate,
  type HomeOverview,
  type ResumeEntry,
  type Statistics,
} from './home-api';
import { getPreferences, type UserPreferences } from './preferences';
import HomeStatistics from './HomeStatistics';
import { getTheme, subscribeTheme, toggleThemeWithTransition } from './theme-engine';
import { createHoloCardPhysics } from './holo-card-physics';

type Panel = 'records' | 'today' | 'resume' | 'teacher';
const WING_POLY = '0,0 198,0 212,15 372,15 339,185 0,185';

type ProjectionFilterBounds = [role: string, left: number, top: number, right: number, bottom: number];

export function ProjectionFilters({ gid, bounds }: { gid: string; bounds: ProjectionFilterBounds[] }) {
  const mergeGlow = <feMerge><feMergeNode in="b" /><feMergeNode in="SourceGraphic" /></feMerge>;
  return <>
    {bounds.map(([role, left, top, right, bottom]) => {
      const ray = role.startsWith('ray-');
      // Three standard deviations, plus the stroke radius and a subpixel margin.
      const pad = ray ? 7.5 : 10.5;
      return <filter key={role} id={`${gid}-${role}`} data-role={`filter-${role}`} filterUnits="userSpaceOnUse"
        x={left - pad} y={top - pad} width={right - left + 2 * pad} height={bottom - top + 2 * pad}>
        <feGaussianBlur stdDeviation={ray ? 2 : 3.2} result="b" />
        {ray && mergeGlow}
      </filter>;
    })}
    {/* Horizontal emitter lines have a zero-height object box in the original artwork. */}
    <filter id={`${gid}-lens`} x="-50%" y="-50%" width="200%" height="200%">
      <feGaussianBlur stdDeviation="2" result="b" />{mergeGlow}
    </filter>
  </>;
}

function Projection() {
  const gid = useId();
  return (
    <div className="holo-proj-stage" data-proj-stage="e3" aria-hidden="true">
      <svg className="holo-proj-svg" data-proj-svg viewBox="0 0 380 186" preserveAspectRatio="none">
        <defs>
          <ProjectionFilters gid={gid} bounds={[
            ['card-spill', 267, 160, 363, 196], ['cone-soft', 258, 162, 359, 184],
            ['ray-left', 258, 162, 276, 184], ['ray-right', 335, 162, 359, 184],
          ]} />
          <linearGradient id={`p3-cone-g-${gid}`} x1="0" y1="1" x2="0" y2="0">
            <stop className="cone-stop-base" offset="0%" stopColor="#38b8f5" stopOpacity="0.58" />
            <stop className="cone-stop-mid" offset="32%" stopColor="#ff4c32" stopOpacity="0.34" />
            <stop offset="74%" stopColor="#ff4c32" stopOpacity="0.14" />
            <stop offset="100%" stopColor="#ff4c32" stopOpacity="0.02" />
          </linearGradient>
          <linearGradient id={`p3-core-g-${gid}`} x1="0" y1="1" x2="0" y2="0">
            <stop className="cone-stop-base" offset="0%" stopColor="#64d4ff" stopOpacity="0.64" />
            <stop className="cone-stop-mid" offset="44%" stopColor="#ff563c" stopOpacity="0.36" />
            <stop offset="100%" stopColor="#ff563c" stopOpacity="0.06" />
          </linearGradient>
          <radialGradient id={`p3-spill-g-${gid}`} cx="50%" cy="50%" r="50%">
            <stop className="spill-stop-0" offset="0%" stopColor="#4cc8ff" stopOpacity="0.38" />
            <stop offset="46%" stopColor="#ff4d34" stopOpacity="0.22" />
            <stop offset="100%" stopColor="#ff4d34" stopOpacity="0" />
          </radialGradient>
          <clipPath id={`p3-cone-clip-${gid}`}>
            <polygon data-role="cone-clip-poly" points="282,184 335,184 359,162 258,162" />
          </clipPath>
        </defs>
        <ellipse
          data-role="card-spill"
          cx="315"
          cy="178"
          rx="48"
          ry="18"
          fill={`url(#p3-spill-g-${gid})`}
          filter={`url(#${gid}-card-spill)`}
        />
        <g className="proj-beam-group" data-role="beam-group">
          <g className="proj-cone-live">
            <polygon
              data-role="cone-soft"
              points="282,184 335,184 359,162 258,162"
              fill={`url(#p3-cone-g-${gid})`}
              filter={`url(#${gid}-cone-soft)`}
            />
            <polygon
              data-role="cone-core"
              points="282,184 335,184 359,162 258,162"
              fill={`url(#p3-core-g-${gid})`}
            />
            <line
              data-role="ray-tl"
              x1="276"
              y1="184"
              x2="271"
              y2="126"
              stroke="rgba(255,112,88,0.36)"
              strokeWidth="0.95"
            />
            <line
              data-role="ray-tr"
              x1="335"
              y1="184"
              x2="372"
              y2="126"
              stroke="rgba(110,224,255,0.40)"
              strokeWidth="0.95"
            />
            <line
              data-role="ray-s1"
              x1="290"
              y1="184"
              x2="283"
              y2="162"
              stroke="rgba(255,112,88,0.40)"
              strokeWidth="0.95"
            />
            <line
              data-role="ray-s2"
              x1="306"
              y1="184"
              x2="309"
              y2="162"
              stroke="rgba(110,224,255,0.52)"
              strokeWidth="0.95"
            />
            <line
              data-role="ray-s3"
              x1="322"
              y1="184"
              x2="334"
              y2="162"
              stroke="rgba(255,112,88,0.40)"
              strokeWidth="0.95"
            />
            <line
              data-role="ray-left"
              x1="276"
              y1="184"
              x2="258"
              y2="162"
              stroke="rgba(255,96,70,0.90)"
              strokeWidth="1.3"
              filter={`url(#${gid}-ray-left)`}
            />
            <line
              data-role="ray-right"
              x1="335"
              y1="184"
              x2="359"
              y2="162"
              stroke="rgba(104,222,255,0.92)"
              strokeWidth="1.3"
              filter={`url(#${gid}-ray-right)`}
            />
            <g clipPath={`url(#p3-cone-clip-${gid})`}>
              <line
                className="proj-wave-1"
                data-role="wave-1"
                x1="250"
                y1="182"
                x2="380"
                y2="182"
                stroke="rgba(130,232,255,0.86)"
                strokeWidth="1.4"
              />
              <line
                className="proj-wave-2"
                data-role="wave-2"
                x1="250"
                y1="182"
                x2="380"
                y2="182"
                stroke="rgba(255,126,104,0.78)"
                strokeWidth="1.2"
              />
              <line
                className="proj-wave-3"
                data-role="wave-3"
                x1="250"
                y1="182"
                x2="380"
                y2="182"
                stroke="rgba(255,255,255,0.72)"
                strokeWidth="0.95"
              />
              <circle
                className="proj-photon-1"
                data-role="photon-1"
                cx="306"
                cy="182"
                r="1.35"
                fill="#ffffff"
              />
              <circle
                className="proj-photon-2"
                data-role="photon-2"
                cx="322"
                cy="182"
                r="1.2"
                fill="#82e2ff"
              />
              <circle
                className="proj-photon-3"
                data-role="photon-3"
                cx="290"
                cy="182"
                r="1.15"
                fill="#ff9480"
              />
            </g>
          </g>
        </g>
        <g className="proj-emitter-group">
          <line
            data-role="e3-groove"
            x1="274"
            y1="184"
            x2="337"
            y2="184"
            stroke="#151b22"
            strokeWidth="3.6"
            strokeLinecap="butt"
          />
          <line
            className="proj-lens-flare"
            data-role="emitter-lens-l"
            x1="276"
            y1="183.6"
            x2="306"
            y2="183.6"
            stroke="#ff5e44"
            strokeWidth="1.85"
            filter={`url(#${gid}-lens)`}
          />
          <line
            className="proj-lens-flare"
            data-role="emitter-lens-r"
            x1="306"
            y1="183.6"
            x2="335"
            y2="183.6"
            stroke="#62daff"
            strokeWidth="1.85"
            filter={`url(#${gid}-lens)`}
          />
          <line
            className="proj-lens-flare"
            data-role="e3-core"
            x1="286"
            y1="183.6"
            x2="325"
            y2="183.6"
            stroke="#ffffff"
            strokeWidth="0.95"
          />
        </g>
      </svg>
    </div>
  );
}
function RecordFrame() {
  return (
    <svg className="rec-frame-svg" viewBox="0 0 380 264" preserveAspectRatio="none" aria-hidden="true">
      <g className="rec-exp-ribs">
        <polygon className="rec-rib-1" points="292,3 310,3 272,263 254,263" />
        <polygon className="rec-rib-2" points="322,3 379,3 348,263 291,263" />
      </g>
      <rect
        className="rec-exp-outline"
        x="0.7"
        y="3.7"
        width="378.6"
        height="259.6"
        vectorEffect="non-scaling-stroke"
      />
      <polygon className="rec-tab-poly" points="0,3 10.5,3 10.5,45 0,56" />
      <polyline
        className="rec-frame-line"
        points="0.6,56 0.6,263.2 379.4,263.2"
        fill="none"
        strokeWidth="1.1"
        vectorEffect="non-scaling-stroke"
      />
    </svg>
  );
}
function RestFrame() {
  return (
    <svg className="ref-rest-svg" viewBox="0 0 380 110" preserveAspectRatio="none" aria-hidden="true">
      <rect className="r5-bg" x="1" y="2" width="378" height="107" />
      <polygon className="r5-tab" points="0,3 10.5,3 10.5,47 0,58" />
      <polyline
        className="r5-frame"
        points="0.6,58 0.6,109.2 379.4,109.2"
        fill="none"
        strokeWidth="1.1"
        vectorEffect="non-scaling-stroke"
      />
      <polygon className="r5-under" points="276,17 380,17 380,100 254,100" />
      <polygon
        className="r5-plate"
        points="264,25 352,25 358,31 374,31 374,108.6 242,108.6"
        strokeWidth="1"
        vectorEffect="non-scaling-stroke"
      />
      <rect className="r5-notch" x="364" y="22" width="10" height="3.5" />
      <line className="r5-rule" x1="252" y1="101" x2="366" y2="101" strokeWidth="1" />
    </svg>
  );
}
function Wing() {
  return (
    <>
      <div className="thick-stack" aria-hidden="true">
        {[
          'shadow-penumbra',
          'shadow-umbra',
          'thick-layer thick-l3',
          'thick-layer thick-l2',
          'thick-layer thick-l1',
        ].map((layer) => (
          <svg key={layer} className={layer} viewBox="0 0 380 186" preserveAspectRatio="none">
            <polygon points={WING_POLY} />
          </svg>
        ))}
      </div>
      <RestFrame />
      <svg className="ref-dark-svg" viewBox="0 0 380 186" preserveAspectRatio="none" aria-hidden="true">
        <polygon className="wing-fill" points={WING_POLY} />
        <g className="svg-ribs">
          <polygon className="wing-rib-1" points="274,52 292,52 266,185 248,185" />
          <polygon className="wing-rib-2" points="304,52 365,52 339,185 278,185" />
        </g>
        <polygon className="wing-outline" points={WING_POLY} />
        <polyline className="wing-top-line" points="0,0.6 198,0.6 212,15.4 371.5,15.4" />
        <g className="svg-hatches">
          {Array.from({ length: 9 }, (_, i) => (
            <line
              key={i}
              x1={296 + i * 7}
              y1="38"
              x2={303.2 + i * 7}
              y2="22"
              strokeWidth="1.2"
              style={{ '--h-delay': Math.round(310 * (0.38 + (i / 8) * 0.34)) + 'ms' } as CSSProperties}
            />
          ))}
        </g>
      </svg>
    </>
  );
}
export function CardFinish({ records }: { records: boolean }) {
  return (
    <>
      <div aria-hidden="true" className={records ? 'rec-vfx-layer' : 'vfx-layer'}>
        {Array.from({ length: 12 }, (_, i) => (
          <i
            key={i}
            className={'blade' + (i % 2 ? ' alt' : '')}
            style={
              {
                left: -6 + (i * 112) / 12 + '%',
                width: (112 / 12) * 1.32 + '%',
                '--p': i / 11,
              } as CSSProperties
            }
          />
        ))}
      </div>
      <div className="mat-fx" aria-hidden="true">
        {['texture', 'glare', 'sheen', 'rim'].map((part) => (
          <i key={part} className={'mat-layer mat-' + part}>{part !== 'rim' && <i className="mat-ink" />}</i>
        ))}
      </div>
    </>
  );
}
function ProjectedAction({
  label,
  action,
  disabled = false,
  records = false,
}: {
  label: string;
  action: () => void;
  disabled?: boolean;
  records?: boolean;
}) {
  const corners = records ? '12,0.8 113.2,0.8 102,33.2 0.8,33.2' : '13,0.8 113.2,0.8 101,36.2 0.8,36.2';
  return (
    <div className="exp-cta-portal">
      <div className="holo-boot-wrap">
        <div className="holo-parallax-wrap">
          <div className="holo-unit">
            {['cyan', 'red'].map((color) => (
              <div
                key={color}
                aria-hidden="true"
                className={`holo-ghost holo-ghost-${color}${records ? ' rec-holo-ghost' : ''}`}
              >
                <span className="holo-ghost-txt">
                  {label}
                  <ArrowRight />
                </span>
              </div>
            ))}
            <button
              className={'exp-cta' + (records ? ' rec-exp-cta' : '')}
              onClick={action}
              disabled={disabled}
            >
              <span className="holo-plasma-bg" />
              <span className="exp-cta-txt">
                {label}
                <ArrowRight />
              </span>
              <span className="holo-optical-sweep" />
              <span className="holo-scan-veil" />
            </button>
            <svg
              className="holo-laser-rim"
              viewBox={`0 0 114 ${records ? 34 : 37}`}
              preserveAspectRatio="none"
              aria-hidden="true"
            >
              <polygon className="rim-glow" points={corners} />
              <polygon className="rim-core" points={corners} />
            </svg>
          </div>
        </div>
      </div>
    </div>
  );
}
function CardSlot({
  id,
  expanded,
  toggle,
  children,
}: {
  id: Panel;
  expanded: boolean;
  toggle: () => void;
  children: ReactNode;
}) {
  const slot = useRef<HTMLDivElement>(null),
    card = useRef<HTMLElement>(null),
    origin = useRef(28);
  const records = id === 'records';
  useLayoutEffect(() => {
    if (!expanded || !slot.current || !card.current) return;
    const element = records ? slot.current : card.current;
    element.classList.add('anim-run');
    const stop = createHoloCardPhysics(slot.current, card.current, origin.current);
    const timer = window.setTimeout(() => element.classList.remove('anim-run'), 620);
    return () => {
      clearTimeout(timer);
      element.classList.remove('anim-run');
      stop();
    };
  }, [expanded, records]);
  return (
    <div
      ref={slot}
      className={(records ? 'rec-slot' : 'ref-card-slot') + (expanded ? ' is-active' : '')}
      data-slot={id}
      data-sensor={id}
      onClick={(event) => {
        if (
          !(event.target instanceof Element) ||
          event.target.closest('button,input,summary,a,[data-viz-stop],[data-rec-drawer]')
        )
          return;
        const rect = event.currentTarget.getBoundingClientRect();
        origin.current = ((event.clientX - rect.left) / rect.width) * 100;
        toggle();
      }}
    >
      {!records && <div className="expanded-hit-pad" aria-hidden="true" />}
      <article
        ref={card}
        data-phys={id}
        className={`phys-card ${records ? 'rec-panel' : 'ref-card'}${expanded && !records ? ' is-selected' : ''}`}
      >
        {records ? <RecordFrame /> : <Wing />}
        <CardFinish records={records} />
        {children}
      </article>
    </div>
  );
}
export default function SceneHome({
  nativeSection,
  active = true,
  onHomeRead,
  onOpenSettings,
  onRecords,
  onResume,
  onPlans,
  onReview,
  onCoach,
  onNew,
  opening,
}: {
  nativeSection?: { name: Panel | 'resume-action' } | null;
  active?: boolean;
  onOpenSettings: () => void;
  onRecords: () => void;
  onHomeRead: (ready: boolean) => void;
  onResume: (entry: ResumeEntry) => void;
  onPlans: (id?: string) => void;
  onReview: (id: string) => void;
  onCoach: () => void;
  onNew: () => void;
  opening: boolean;
}) {
  const boot = (() => {
    if (!initialBoot?.overview || !initialBoot?.stats) return null;
    const currentDeviceZone = deviceZone();
    if (initialBoot.device_zone && initialBoot.device_zone !== currentDeviceZone) return null;
    const statsZone =
      initialBoot.stats_zone || initialBoot.preferences?.statistics_timezone || currentDeviceZone;
    if (initialBoot.anchor && initialBoot.anchor !== localDate(statsZone)) return null;
    return {
      zone: statsZone,
      name: initialBoot.preferences?.teacher_display_name || '老师',
      overview: initialBoot.overview,
      stats: initialBoot.stats,
      coach: initialBoot.coach ?? null,
    };
  })();
  const [panel, setPanel] = useState<Panel | null>(null),
    [zone, setZone] = useState(boot?.zone ?? deviceZone),
    [overview, setOverview] = useState<HomeOverview | null>(boot?.overview ?? null),
    [stats, setStats] = useState<Statistics | null>(boot?.stats ?? null),
    [coach, setCoach] = useState<CoachView | null>(boot?.coach ?? null);
  const [name, setName] = useState(boot?.name ?? '老师'),
    [errors, setErrors] = useState<Record<string, string>>({}),
    [reload, setReload] = useState(0);
  const theme = useSyncExternalStore(subscribeTheme, getTheme);
  const usedInitialBoot = useRef(Boolean(boot));
  const [recordKey, setRecordKey] = useState(0);
  useSyncRefresh(() => setReload((n) => n + 1));
  useEffect(() => {
    let alive = true;
    if (!active) return;
    if (reload === 0 && usedInitialBoot.current) {
      usedInitialBoot.current = false;
      onHomeRead(true);
      markStartupStage('home-data-ready');
      if (!coach) {
        void getCoach('global')
          .then((v) => {
            if (alive) setCoach(v);
          })
          .catch((e) => {
            if (alive)
              setErrors((old) => ({ ...old, coach: e instanceof Error ? e.message : '读取失败，请重试。' }));
          });
      }
      return () => {
        alive = false;
      };
    }
    setErrors({});
    const failed = (key: string, cause: unknown) => {
      if (alive)
        setErrors((old) => ({
          ...old,
          [key]: cause instanceof Error ? cause.message : '读取失败，请重试。',
        }));
    };
    const homeRead = homeOverview(deviceZone())
      .then((v) => {
        if (alive) setOverview(v);
      })
      .catch((e) => failed('overview', e));
    const statsRead = getStatistics('week', localDate(zone), zone)
      .then((v) => {
        if (alive) setStats(v);
      })
      .catch((e) => failed('stats', e));
    void Promise.all([homeRead, statsRead]).then(() => {
      if (!alive) return;
      onHomeRead(true);
      markStartupStage(reload === 0 ? 'home-data-ready' : 'home-refresh-ready');
      return getCoach('global')
        .then((v) => {
          if (alive) setCoach(v);
        })
        .catch((e) => failed('coach', e));
    });
    void getPreferences()
      .then((v) => {
        if (alive) {
          setName(v.teacher_display_name || '老师');
          setZone(v.statistics_timezone || deviceZone());
        }
      })
      .catch((e) => failed('name', e));
    return () => {
      alive = false;
    };
  }, [active, zone, reload]);
  useEffect(() => {
    const dataSettled = Boolean((overview || errors.overview) && (stats || errors.stats));
    if (active && dataSettled) {
      markVisualReady('home-visual-ready');
    }
  }, [active, overview, stats, errors.overview, errors.stats]);
  useEffect(() => {
    const refresh = () => setReload((n) => n + 1),
      preference = (e: Event) => {
        const value = (e as CustomEvent<UserPreferences>).detail;
        setName(value.teacher_display_name || '老师');
        setZone(value.statistics_timezone || deviceZone());
      };
    window.addEventListener('focus', refresh);
    window.addEventListener('nautilus:clock-changed', refresh);
    window.addEventListener('nautilus:preferences-changed', preference);
    return () => {
      window.removeEventListener('focus', refresh);
      window.removeEventListener('nautilus:clock-changed', refresh);
      window.removeEventListener('nautilus:preferences-changed', preference);
    };
  }, []);
  useEffect(() => {
    if (!active) {
      setPanel(null);
      return;
    }
    const close = () => setPanel(null);
    const escape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') close();
    };
    window.addEventListener('nautilus:home-root', close);
    window.addEventListener('keydown', escape);
    return () => {
      window.removeEventListener('nautilus:home-root', close);
      window.removeEventListener('keydown', escape);
    };
  }, [active]);
  useEffect(() => {
    const erased = () => {
      setRecordKey((k) => k + 1);
      setOverview(null);
      setCoach(null);
      setStats(null);
      setReload((n) => n + 1);
    };
    window.addEventListener('nautilus:content-erased', erased);
    return () => window.removeEventListener('nautilus:content-erased', erased);
  }, []);
  const handledSection = useRef<typeof nativeSection>(null);
  useEffect(() => {
    if (!active || !nativeSection || handledSection.current === nativeSection) return;
    if (nativeSection.name === 'resume-action' && !overview && !errors.overview) return;
    handledSection.current = nativeSection;
    if (nativeSection.name === 'resume-action') {
      if (overview?.resume) onResume(overview.resume);
      else if (errors.overview) setPanel('resume');
      else onNew();
    } else setPanel(nativeSection.name);
  }, [nativeSection, active, overview, errors.overview]);
  const latest = overview?.resume;
  const pending = overview?.items.filter((i) => i.status !== 'completed') ?? [],
    completed = overview?.items.filter((i) => i.status === 'completed') ?? [];

  const toggle = (id: Panel) => setPanel((current) => (current === id ? null : id));
  const candidate = coach?.candidates[0];
  const row = pending[0] ?? completed[0] ?? overview?.overdue[0];
  const counts = overview ? (
    <>
      待学 <b>{pending.length}</b> 项 · 完成 <b>{completed.length}</b> 项
    </>
  ) : errors.overview ? (
    '安排暂不可读'
  ) : (
    '正在读取安排…'
  );
  const cleanPreview = (text?: string | null) =>
    text
      ? text
          .replace(/!\[[^\]]*\]\([^)]*\)/g, '')
          .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
          .replace(/[`*_~#>]+/g, '')
          .replace(/\s+/g, ' ')
          .trim()
      : undefined;
  const resumeAction = () => (latest ? onResume(latest) : errors.overview ? setPanel('resume') : onNew());
  const cards = [
    {
      id: 'today' as const,
      title: '今日学习',
      en: "TODAY'S STUDY",
      label: '安排',
      summary: counts,
      meta: counts,
      detail: row?.title ?? '今天还没有安排',
      sub:
        row &&
        [
          row.plan_title,
          new Intl.DateTimeFormat('zh-CN', {
            timeZone: zone,
            month: 'numeric',
            day: 'numeric',
            hour: '2-digit',
            minute: '2-digit',
          }).format(new Date(row.due_at)),
          row.estimate_min != null ? `预计 ${row.estimate_min} 分钟` : null,
        ]
          .filter(Boolean)
          .join(' · '),
      action: () => onPlans(),
      disabled: false,
      error: errors.overview,
    },
    {
      id: 'resume' as const,
      title: '继续学习',
      en: 'CONTINUE',
      label: '继续',
      summary: latest?.title ?? (overview ? '从一个问题开始' : '正在读取上次学习…'),
      meta: latest?.brief?.plan_title ?? '上次进度',
      detail: latest?.title ?? '还没有可继续的学习对话',
      sub: cleanPreview(latest?.preview?.content),
      action: resumeAction,
      disabled: opening || !overview,
      error: errors.overview,
    },
    {
      id: 'teacher' as const,
      title: name,
      en: 'MENTOR',
      label: '聊聊',
      summary: candidate?.title ?? '聊聊你的学习',
      meta: '学习建议',
      detail: candidate?.title ?? '聊聊你的学习',
      sub: cleanPreview(candidate?.explanation),
      action: onCoach,
      disabled: opening,
      error: errors.coach || errors.name,
    },
  ];
  return (
    <section
      className={'scene-home home-shell' + (panel ? ' has-expanded' : '')}
      data-nautilus-theme={theme}
      data-day-proj="dp4"
      data-panel={panel ?? 'home'}
      data-home-ready={Boolean(overview && stats)}
      aria-label="学习首页"
    >
      <svg className="home-bg-svg" viewBox="0 0 412 885" preserveAspectRatio="none" aria-hidden="true">
        <defs>
          <pattern id="home-grid" width="28" height="28" patternUnits="userSpaceOnUse">
            <path className="home-grid-path" d="M 28 0 L 0 0 0 28" fill="none" strokeWidth="0.6" />
          </pattern>
        </defs>
        <rect width="412" height="885" fill="url(#home-grid)" />
        <polygon className="home-wedge-poly" points="300,0 412,0 412,170 232,170" />
      </svg>
      <header className="ak-top">
        <div className="brand-h1">
          <span className="brand-h1-marks" aria-hidden="true">
            <i className="m-blue"></i>
            <i className="m-red"></i>
          </span>
          <div className="brand-h1-text">
            <div className="brand-h1-row">
              <strong>学海无涯</strong>
              <span className="brand-h1-slash" aria-hidden="true"></span>
              <span className="brand-h1-hatches" aria-hidden="true">
                <i></i>
                <i></i>
                <i></i>
                <i></i>
                <i></i>
                <i></i>
              </span>
            </div>
            <small>NAUTILUS</small>
          </div>
        </div>
        <div className="ak-dual-blade">
          <button
            className="ak-blade-theme"
            aria-label={theme === 'day' ? '切换黑夜模式' : '切换白天模式'}
            onClick={(event) => toggleThemeWithTransition({ originEl: event.currentTarget })}
          >
            {theme === 'day' ? (
              <svg width="20" height="20" viewBox="0 0 24 24" aria-hidden="true">
                <path d="M20.2 14.6A8.5 8.5 0 0 1 9.4 3.8a8.5 8.5 0 1 0 10.8 10.8Z" />
              </svg>
            ) : (
              <svg width="20" height="20" viewBox="0 0 24 24" aria-hidden="true">
                <circle cx="12" cy="12" r="4" />
                <path d="M12 2.5v2.2M12 19.3v2.2M4.6 4.6l1.6 1.6M17.8 17.8l1.6 1.6M2.5 12h2.2M19.3 12h2.2M4.6 19.4l1.6-1.6M17.8 6.2l1.6-1.6" />
              </svg>
            )}
          </button>
          <span className="ak-blade-sep" />
          <button className="ak-blade-set" aria-label="打开设置" onClick={onOpenSettings}>
            <svg width="20" height="20" viewBox="0 0 24 24" aria-hidden="true">
              <path d="M20 7h-9m3 10H5" />
              <circle cx="17" cy="17" r="3" />
              <circle cx="7" cy="7" r="3" />
            </svg>
          </button>
        </div>
      </header>
      <div className="top-depth-veil" aria-hidden="true" onClick={() => setPanel(null)} />
      <div className="home-body">
        <div className="depth-backdrop" aria-hidden="true" onClick={() => setPanel(null)} />
        <CardSlot id="records" expanded={panel === 'records'} toggle={() => toggle('records')}>
          <HomeStatistics
            key={recordKey}
            initial={stats}
            errorMessage={errors.stats}
            timezone={zone}
            expanded={panel === 'records'}
            toggle={() => toggle('records')}
            retry={() => setReload((n) => n + 1)}
            projection={<Projection />}
            action={<ProjectedAction records label="完整记录" action={onRecords} />}
          />
        </CardSlot>
        <div className="cards-stack">
          {cards.map((c) => {
            const expanded = panel === c.id;
            return (
              <CardSlot key={c.id} id={c.id} expanded={expanded} toggle={() => toggle(c.id)}>
                {expanded && <Projection />}
                <button
                  className="r5-jump-btn"
                  tabIndex={expanded ? -1 : 0}
                  disabled={c.disabled}
                  aria-label={c.title + '：' + c.label}
                  onClick={c.action}
                >
                  {c.label}
                  <ArrowRight />
                </button>
                <div className="ref-card-inner">
                  <div className="ref-card-head">
                    <div className="ref-head-left">
                      <i className="ref-dark-slash" />
                      <div className="ref-titles ref-card-content-wake">
                        <h3>
                          <button onClick={() => toggle(c.id)} aria-expanded={expanded}>
                            {c.title}
                          </button>
                        </h3>
                        <span className="ref-en">{c.en}</span>
                        <div className="ref-rest-sub">{c.summary}</div>
                      </div>
                    </div>
                  </div>
                  <div className="ref-expand" inert={!expanded} aria-hidden={!expanded}>
                    <div className="ref-expand-clip">
                      <div className="ref-expand-inner">
                        <div className="ref-card-content-wake">
                          <div className="exp-meta">{c.meta}</div>
                          <div className="exp-rule" />
                        </div>
                        <div className="exp-row">
                          <div className="exp-detail ref-card-content-wake">
                            {c.error ? (
                              <span role="alert">
                                {c.error} <button onClick={() => setReload((n) => n + 1)}>重试</button>
                              </span>
                            ) : (
                              <>
                                <strong>
                                  {row?.kind === 'review' && c.id === 'today' ? (
                                    <button onClick={() => onReview(row.id)}>{c.detail}</button>
                                  ) : (
                                    c.detail
                                  )}
                                </strong>
                                <small>{c.sub}</small>
                              </>
                            )}
                          </div>
                          {expanded && (
                            <ProjectedAction label={c.label} disabled={c.disabled} action={c.action} />
                          )}
                        </div>
                      </div>
                    </div>
                  </div>
                </div>
              </CardSlot>
            );
          })}
        </div>
      </div>
    </section>
  );
}
