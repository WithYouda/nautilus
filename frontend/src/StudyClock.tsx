import { Clock3 } from 'lucide-react';
import { useSyncRefresh } from './SyncUpdates';
import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from 'react';
import { changeClock, getClock, timeText, type ClockState } from './home-api';
import { coachKey } from './background-coach-api';

type Clock = { state: ClockState | null; seconds: number; busy: boolean; error: string; refresh: () => Promise<void>; act: (operation: string) => Promise<void> };
const Context = createContext<Clock | null>(null);
export function StudyClockProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<ClockState | null>(null), [seconds, setSeconds] = useState(0), [busy, setBusy] = useState(false), [error, setError] = useState('');
  const sample = useRef({ at: performance.now(), state: null as ClockState | null });
  const retry = useRef<{ operation: string; revision: number; key: string } | null>(null);
  const lock = useRef(false), readEpoch = useRef(0);
  useSyncRefresh(refresh, busy);
  function accept(value: ClockState) { sample.current = { at: performance.now(), state: value }; setState(value); setSeconds(value.period?.seconds ?? 0); }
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
  async function act(operation: string) {
    if (!state || lock.current) return;
    lock.current = true; readEpoch.current++; setBusy(true); setError('');
    if (!retry.current || retry.current.operation !== operation) retry.current = { operation, revision: state.revision, key: coachKey() };
    try {
      const request = retry.current; accept(await changeClock(operation, request.revision, request.key)); retry.current = null;
      window.dispatchEvent(new Event('nautilus:clock-changed'));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '计时操作失败。');
      // Preserve the key after ambiguous network errors; confirmed conflicts need a fresh state.
      if (cause && typeof cause === 'object' && 'status' in cause && cause.status === 409) { retry.current = null; try { accept(await getClock()); } catch { /* Keep last known state. */ } }
    } finally { lock.current = false; setBusy(false); }
  }
  return <Context.Provider value={{ state, seconds, busy, error, refresh, act }}>{children}</Context.Provider>;
}
export function useStudyClock() { const value = useContext(Context); if (!value) throw new Error('Clock provider missing'); return value; }
export default function StudyClock({ compact = false, allowStart = false, popover = false }: { compact?: boolean; allowStart?: boolean; popover?: boolean }) {
  const { state, seconds, busy, error, act, refresh } = useStudyClock();
  const elapsed = timeText(seconds);
  if (compact && !allowStart && !state?.period && !error) return null;
  if (popover) return <details className="room-clock">
    <summary aria-label="学习计时" title={state?.period?.status === 'paused' ? '学习计时 · 已暂停' : '学习计时'}><Clock3 size={16}/><span>{state?.period ? elapsed.startsWith('00:') ? elapsed.slice(3) : elapsed : '计时'}</span></summary>
    <div className="room-clock-panel">
      {state ? <>{state.period && <p>{state.period.status === 'running' ? '计时中' : '已暂停'} · {timeText(seconds)}</p>}
        {!state.period ? <button type="button" onClick={() => void act('start')} disabled={busy}>开始计时</button> : <><button type="button" onClick={() => void act(state.period!.status === 'running' ? 'pause' : 'resume')} disabled={busy}>{state.period.status === 'running' ? '暂停' : '继续计时'}</button><button type="button" onClick={() => void act('finish')} disabled={busy}>结束计时</button></>}
      </> : !error && <span>正在读取计时…</span>}
      {error && <p role="alert">{error}<button type="button" onClick={() => void refresh()}>刷新计时</button></p>}
    </div>
  </details>;
  return <section className={`study-clock${compact ? ' is-compact' : ''}`} aria-label="学习计时">
    {state ? <><span className="clock-readout">{state.period ? <><small>{state.period.status === 'running' ? '计时中' : '已暂停'}</small> <time>{timeText(seconds)}</time></> : '学习计时'}</span>
      <div className="clock-actions">{!state.period ? <button onClick={() => void act('start')} disabled={busy}>开始计时</button> : <><button onClick={() => void act(state.period!.status === 'running' ? 'pause' : 'resume')} disabled={busy}>{state.period.status === 'running' ? '暂停' : '继续计时'}</button><button onClick={() => void act('finish')} disabled={busy}>结束</button></>}</div></> : !error && <span>正在读取计时…</span>}
    {error && <p role="alert">{error} <button onClick={() => void refresh()}>刷新计时</button></p>}
  </section>;
}
