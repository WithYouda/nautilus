import { ChevronLeft, ChevronRight, Clock3, Hourglass, Pause, Play, Square } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import ComposerDrawer from './ComposerDrawer';
import { useStudyClock } from './StudyClock';
import { timeText } from './home-api';
import ClockWheel from './ClockWheel';
import { clockNotifications, clockTick } from './clock-haptics';
import './styles/study-clock-controls.css';

export default function StudyClockControls() {
  const { state, seconds, busy, error, act, refresh } = useStudyClock();
  const [open, setOpen] = useState(false), [countdown, setCountdown] = useState(false), [hours, setHours] = useState(0), [minutes, setMinutes] = useState(25);
  const [wheel, setWheel] = useState<'hours' | 'minutes' | null>(null);
  const anchor = useRef<HTMLDivElement>(null), panel = useRef<HTMLDivElement>(null);
  const period = state?.period, paused = period?.status === 'paused';
  const remaining = period?.duration_seconds == null ? seconds : Math.max(0, period.duration_seconds - seconds);
  const fullTime = timeText(period?.duration_seconds == null ? remaining : Math.ceil(remaining));
  const displayed = fullTime.startsWith('00:') ? fullTime.slice(3) : fullTime;
  const close = () => { setWheel(null); setOpen(false); };
  const back = () => { if (wheel) setWheel(null); else close(); };
  useEffect(() => {
    if (!open) return;
    window.addEventListener('nautilus:clock-back', back);
    return () => window.removeEventListener('nautilus:clock-back', back);
  }, [open, wheel]);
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
    <ComposerDrawer open={open} onClose={back} title="计时设置" layerClassName="clock-veil" className={`clock-drawer${countdown ? ' countdown' : ''}`} overlay={wheel && <ClockWheel key={wheel} unit={wheel} value={wheel === 'hours' ? hours : minutes} onChange={wheel === 'hours' ? setHours : setMinutes} onClose={() => { const unit = wheel; setWheel(null); requestAnimationFrame(() => panel.current?.querySelector<HTMLButtonElement>(`[aria-label="调整${unit === 'hours' ? '小时' : '分钟'}"]`)?.focus({ preventScroll: true })); }}/>}>
      <div ref={panel}>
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
      </div>
    </ComposerDrawer>
  </>;
}
