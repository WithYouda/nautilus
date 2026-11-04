import DialogPortal from './DialogPortal';
import StudyClockControls from './StudyClockControls';
import { useSyncRefresh } from './SyncUpdates';
import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from 'react';
import { changeClock, getClock, timeText, type ClockState } from './home-api';
import { coachKey } from './background-coach-api';

type Clock = { state: ClockState | null; seconds: number; busy: boolean; error: string; refresh: () => Promise<void>; act: (operation: string, duration?: number) => Promise<boolean> };
const Context = createContext<Clock | null>(null);
export function StudyClockProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<ClockState | null>(null), [seconds, setSeconds] = useState(0), [busy, setBusy] = useState(false), [error, setError] = useState('');
  const [completion, setCompletion] = useState('');
  useEffect(() => { if (!completion) return; const timer = setTimeout(() => setCompletion(''), 5000); return () => clearTimeout(timer); }, [completion]);
  const sample = useRef({ at: performance.now(), state: null as ClockState | null });
  const retry = useRef<{ operation: string; revision: number; key: string; duration?: number } | null>(null);
  const lock = useRef(false), readEpoch = useRef(0);
  useSyncRefresh(refresh, busy);
  function accept(value: ClockState) {
    if (sample.current.state && value.completed && value.completed.period_id !== sample.current.state.completed?.period_id) {
      setCompletion(value.completed.period_id); window.dispatchEvent(new Event('nautilus:clock-changed'));
    }
    sample.current = { at: performance.now(), state: value }; setState(value); setSeconds(value.period?.seconds ?? 0); }
  async function refresh() {
    if (lock.current) return;
    const epoch = ++readEpoch.current;
    try { const value = await getClock(); if (epoch === readEpoch.current) { accept(value); setError(''); } }
    catch (cause) { if (epoch === readEpoch.current) setError(cause instanceof Error ? cause.message : '计时读取失败。'); }
  }
  useEffect(() => {
    void refresh();
    const poll = window.setInterval(() => { if (!document.hidden) void refresh(); }, 15000);
    const focus = () => { void refresh(); }; window.addEventListener('focus', focus);
    const tick = window.setInterval(() => { const value = sample.current; setSeconds((value.state?.period?.seconds ?? 0) + (value.state?.period?.status === 'running' ? Math.max(0, performance.now()-value.at)/1000 : 0)); }, 1000);
    return () => { readEpoch.current++; clearInterval(poll); clearInterval(tick); window.removeEventListener('focus', focus); };
  }, []);
  useEffect(() => {
    const period = state?.period;
    if (!state || !period?.deadline_at || period.status !== 'running') return;
    const delay = Math.max(0, Date.parse(period.deadline_at) - Date.parse(state.server_now));
    const timer = setTimeout(() => void refresh(), delay + 100);
    return () => clearTimeout(timer);
  }, [state]);
  async function act(operation: string, duration?: number) {
    if (!state || lock.current) return false;
    lock.current = true; readEpoch.current++; setBusy(true); setError('');
    if (!retry.current || retry.current.operation !== operation || retry.current.duration !== duration) retry.current = { operation, revision: state.revision, key: coachKey(), duration };
    try {
      const request = retry.current; accept(await changeClock(operation, request.revision, request.key, request.duration)); retry.current = null;
      window.dispatchEvent(new Event('nautilus:clock-changed'));
      return true;
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '计时操作失败。');
      // Preserve the key after ambiguous network errors; confirmed conflicts need a fresh state.
      if (cause && typeof cause === 'object' && 'status' in cause && cause.status === 409) { retry.current = null; try { accept(await getClock()); } catch { /* Keep last known state. */ } }
      return false;
    } finally { lock.current = false; setBusy(false); }
  }
  return <Context.Provider value={{ state, seconds, busy, error, refresh, act }}>{children}{completion && <DialogPortal><div className="clock-completed" role="status">时间到</div></DialogPortal>}</Context.Provider>;
}
export function useStudyClock() { const value = useContext(Context); if (!value) throw new Error('Clock provider missing'); return value; }
export default function StudyClock({ compact = false, allowStart = false, popover = false }: { compact?: boolean; allowStart?: boolean; popover?: boolean }) {
  const { state, seconds, busy, error, act, refresh } = useStudyClock();
  if (compact && !allowStart && !state?.period && !error) return null;
  if (popover) return <StudyClockControls/>;
  return <section className={`study-clock${compact ? ' is-compact' : ''}`} aria-label="学习计时">
    {state ? <><span className="clock-readout">{state.period ? <><small>{state.period.status === 'running' ? (state.period.duration_seconds == null ? '计时中' : '倒计时') : '已暂停'}</small> <time>{timeText(state.period.duration_seconds == null ? seconds : Math.ceil(Math.max(0, state.period.duration_seconds - seconds)))}</time></> : '学习计时'}</span>
      <div className="clock-actions">{!state.period ? <button onClick={() => void act('start')} disabled={busy}>开始计时</button> : <><button onClick={() => void act(state.period!.status === 'running' ? 'pause' : 'resume')} disabled={busy}>{state.period.status === 'running' ? '暂停' : '继续计时'}</button><button onClick={() => void act('finish')} disabled={busy}>结束</button></>}</div></> : !error && <span>正在读取计时…</span>}
    {error && <p role="alert">{error} <button onClick={() => void refresh()}>刷新计时</button></p>}
  </section>;
}
