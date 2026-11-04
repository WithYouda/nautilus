import { ChevronLeft, ChevronRight, Clock3, Hourglass, Pause, Play, Square } from 'lucide-react';
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import DialogPortal from './DialogPortal';
import { useStudyClock } from './StudyClock';
import { timeText } from './home-api';
import ClockWheel from './ClockWheel';
import { clockNotifications, clockTick } from './clock-haptics';
import './styles/study-clock-controls.css';

export default function StudyClockControls() {
  const { state, seconds, busy, error, act, refresh } = useStudyClock();
  const [open, setOpen] = useState(false), [countdown, setCountdown] = useState(false), [hours, setHours] = useState(0), [minutes, setMinutes] = useState(25);
  const [wheel, setWheel] = useState<'hours' | 'minutes' | null>(null);
  const anchor = useRef<HTMLDivElement>(null), layer = useRef<HTMLDivElement>(null), panel = useRef<HTMLElement>(null);
  const [position, setPosition] = useState({ left: 12, top: 12 });
  const period = state?.period, paused = period?.status === 'paused';
  const remaining = period?.duration_seconds == null ? seconds : Math.max(0, period.duration_seconds - seconds);
  const fullTime = timeText(period?.duration_seconds == null ? remaining : Math.ceil(remaining));
  const displayed = fullTime.startsWith('00:') ? fullTime.slice(3) : fullTime;
  const close = () => { setWheel(null); setOpen(false); };
  const closeRef = useRef(close); closeRef.current = close;
  const wheelRef = useRef(wheel); wheelRef.current = wheel;
  useLayoutEffect(() => {
    if (!open) return;
    function place() {
      const a = anchor.current?.getBoundingClientRect(), p = panel.current;
      if (!a || !p) return;
      const v = window.visualViewport, left = v?.offsetLeft ?? 0, top = v?.offsetTop ?? 0, width = v?.width ?? innerWidth, height = v?.height ?? innerHeight;
      setPosition({ left: Math.max(left + 12, Math.min(a.left, left + width - p.offsetWidth - 12)), top: Math.max(top + 12, Math.min(a.top - p.offsetHeight - 8, top + height - p.offsetHeight - 12)) });
    }
    place(); const observer = new ResizeObserver(place); if (panel.current) observer.observe(panel.current);
    window.visualViewport?.addEventListener('resize', place); window.visualViewport?.addEventListener('scroll', place); window.addEventListener('resize', place);
    return () => { observer.disconnect(); window.visualViewport?.removeEventListener('resize', place); window.visualViewport?.removeEventListener('scroll', place); window.removeEventListener('resize', place); };
  }, [open]);
  useEffect(() => {
    if (!open) return;
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const root = document.getElementById('root'); const wasInert = root?.inert;
    if (root) root.inert = true;
    panel.current?.focus({ preventScroll: true });
    function key(event: KeyboardEvent) {
      if (event.key === 'Escape') { event.preventDefault(); event.stopImmediatePropagation(); if (wheelRef.current) setWheel(null); else closeRef.current(); }
      if (event.key !== 'Tab') return;
      const active = wheelRef.current ? layer.current?.querySelector('.clock-wheel-dialog') : panel.current;
      const controls = [...(active?.querySelectorAll<HTMLElement>('button:not(:disabled),[tabindex="0"]') ?? [])].filter(n => !n.closest('[inert]'));
      if (!controls.length) { event.preventDefault(); return; }
      const first = controls[0], last = controls[controls.length - 1];
      if (event.shiftKey && (document.activeElement === first || document.activeElement === panel.current)) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && (document.activeElement === last || document.activeElement === panel.current)) { event.preventDefault(); first.focus(); }
    }
    const back = () => { if (wheelRef.current) setWheel(null); else closeRef.current(); };
    document.addEventListener('keydown', key, true); window.addEventListener('nautilus:clock-back', back);
    return () => { document.removeEventListener('keydown', key, true); window.removeEventListener('nautilus:clock-back', back); if (root) root.inert = !!wasInert; if (previous?.isConnected) previous.focus({ preventScroll: true }); };
  }, [open]);
  async function begin(duration?: number) {
    if (!state || busy) return;
    if (!duration && period && period.duration_seconds == null) { close(); return; }
    if (duration) clockNotifications();
    if (await act(period ? 'restart' : 'start', duration)) { close(); clockTick(); }
  }
  async function direct(operation: string) { if (await act(operation)) clockTick(); else setOpen(true); }
  return <>
    <div ref={anchor} className={`room-clock clock-controls${paused ? ' is-paused' : ''}`}>
      {period ? <><button type="button" className="clock-direct" disabled={busy} aria-label={paused ? '继续计时' : '暂停计时'} onClick={() => void direct(paused ? 'resume' : 'pause')}>{paused ? <Play size={18}/> : <Pause size={18}/>}</button>
        <button type="button" className="clock-direct" disabled={busy} aria-label="结束计时" onClick={() => void direct('finish')}><Square size={16}/></button>
        <button type="button" className="clock-time" aria-label="学习计时" aria-haspopup="dialog" aria-expanded={open} onClick={() => setOpen(true)}>{displayed}</button></>
        : <button type="button" className="clock-idle" aria-label="学习计时" aria-haspopup="dialog" aria-expanded={open} onClick={() => setOpen(true)}><Clock3 size={20}/></button>}
    </div>
    {open && <DialogPortal><div ref={layer} className="clock-veil" onPointerDown={event => { if (event.target === event.currentTarget) close(); }}>
      <section ref={panel} tabIndex={-1} className={`clock-popover${countdown ? ' countdown' : ''}`} style={position} role="dialog" aria-label="计时设置" aria-modal="true" inert={!!wheel}>
        <div className="clock-track"><div className="clock-mode-panel" inert={countdown}>
          <button type="button" className="clock-mode" disabled={busy || !state} onClick={() => void begin()}><Clock3 size={20}/><span>计时</span></button>
          <button type="button" className="clock-mode" disabled={busy || !state} onClick={() => setCountdown(true)}><Hourglass size={20}/><span>倒计时</span><ChevronRight size={16}/></button>
        </div><div className="clock-duration-panel" inert={!countdown}>
          <button type="button" className="clock-back" aria-label="返回计时选项" onClick={() => setCountdown(false)}><ChevronLeft size={16}/>倒计时</button>
          <div className="clock-presets">{[5, 25, 60].map(n => <button type="button" key={n} aria-pressed={hours * 60 + minutes === n} onClick={() => { setHours(Math.floor(n / 60)); setMinutes(n % 60); clockTick(); }}>{n} 分钟</button>)}</div>
          <div className="clock-custom"><button type="button" className="clock-number" aria-label="调整小时" onClick={() => setWheel('hours')}>{String(hours).padStart(2, '0')}</button><span>小时</span><button type="button" className="clock-number" aria-label="调整分钟" onClick={() => setWheel('minutes')}>{String(minutes).padStart(2, '0')}</button><span>分钟</span></div>
          <button type="button" className="clock-start" disabled={busy || hours + minutes === 0 || !state} onClick={() => void begin((hours * 60 + minutes) * 60)}>开始</button>
        </div></div>
        {error && <p className="clock-error" role="alert">{error}<button type="button" onClick={() => void refresh()}>刷新计时</button></p>}
      </section>
      {wheel && <ClockWheel key={wheel} unit={wheel} value={wheel === 'hours' ? hours : minutes} onChange={wheel === 'hours' ? setHours : setMinutes} onClose={() => { const unit = wheel; setWheel(null); requestAnimationFrame(() => panel.current?.querySelector<HTMLButtonElement>(`[aria-label="调整${unit === 'hours' ? '小时' : '分钟'}"]`)?.focus({ preventScroll: true })); }}/>}
    </div></DialogPortal>}
  </>;
}
