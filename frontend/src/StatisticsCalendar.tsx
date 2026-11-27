import { useEffect, useRef, useState, type ReactNode } from 'react';
import { ChevronDown } from 'lucide-react';

export type DateRange = { start: string; end: string };
const dateAt = (first: string, days: number) => {
  const date = new Date(`${first}T12:00:00Z`);
  date.setUTCDate(date.getUTCDate() + days);
  return date.toISOString().slice(0, 10);
};
const display = (value: string) => value.replaceAll('-', '.');

export default function StatisticsCalendar({ value, today, onChange, heading }: {
  value: DateRange; today: string; onChange: (range: DateRange) => void; heading?: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const [month, setMonth] = useState(value.start.slice(0, 7));
  const [start, setStart] = useState(value.start), [end, setEnd] = useState<string | null>(value.end);
  const [choosingEnd, setChoosingEnd] = useState(false), [error, setError] = useState('');
  const root = useRef<HTMLDivElement>(null), trigger = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    const outside = (event: PointerEvent) => {
      if (!choosingEnd && !root.current?.contains(event.target as Node)) setOpen(false);
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.stopImmediatePropagation(); setOpen(false); trigger.current?.focus();
      }
    };
    document.addEventListener('pointerdown', outside);
    window.addEventListener('keydown', escape, true);
    return () => { document.removeEventListener('pointerdown', outside); window.removeEventListener('keydown', escape, true); };
  }, [open, choosingEnd]);
  function toggle() {
    if (open) { setOpen(false); return; }
    setMonth(value.start.slice(0, 7)); setStart(value.start); setEnd(value.end); setChoosingEnd(false); setError(''); setOpen(true);
  }
  function move(months: number) {
    const date = new Date(`${month}-01T12:00:00Z`);
    date.setUTCMonth(date.getUTCMonth() + months);
    setMonth(date.toISOString().slice(0, 7));
  }
  function choose(value: string) {
    setError('');
    if (!choosingEnd) { setStart(value); setEnd(null); setChoosingEnd(true); }
    else if (value < start) setError('结束日期不能早于开始日期');
    else { setEnd(value); setChoosingEnd(false); onChange({ start, end: value }); }
  }
  const first = `${month}-01`, offset = (new Date(`${first}T12:00:00Z`).getUTCDay() + 6) % 7;
  const days = Array.from({ length: 42 }, (_, i) => dateAt(first, i - offset));
  return <div className="statistics-calendar" ref={root} data-open={open}>
    <div className={heading ? 'drawer-top-bar' : undefined}>
      {heading}
      <button ref={trigger} className="stats-calendar-trigger" aria-label="选择统计日期范围" aria-expanded={open} onClick={toggle}>
        <span>{display(value.start)}{value.start !== value.end && ` — ${display(value.end)}`}</span><ChevronDown size={15}/>
      </button>
    </div>
    <div className="stats-calendar-expand" inert={!open} aria-hidden={!open}>
      <div className="stats-calendar-clip"><section className="stats-calendar-panel" aria-label="统计日期范围">
        <header className="stats-calendar-heading">
          <button type="button" aria-label="上一年" onClick={() => move(-12)}>{'<<'}</button>
          <button type="button" aria-label="上个月" onClick={() => move(-1)}>{'<'}</button>
          <strong aria-live="polite">{month.slice(0, 4)}年{Number(month.slice(5))}月</strong>
          <button type="button" aria-label="下个月" onClick={() => move(1)}>{'>'}</button>
          <button type="button" aria-label="下一年" onClick={() => move(12)}>{'>>'}</button>
        </header>
        <div className="stats-calendar-weekdays" aria-hidden="true">{['一','二','三','四','五','六','日'].map(day => <span key={day}>{day}</span>)}</div>
        <div className="stats-calendar-days">
          {days.map(day => <button key={day} type="button" aria-label={day} aria-pressed={day >= start && day <= (end ?? start)} aria-current={day === today ? 'date' : undefined}
            className={`${day.startsWith(month) ? '' : 'is-adjacent '}${day === start ? 'is-start ' : ''}${day === end ? 'is-end' : ''}`}
            onClick={() => choose(day)}>{Number(day.slice(8))}</button>)}
        </div>
        <p className="stats-calendar-selection" aria-live="polite">{error || (choosingEnd ? `${display(start)} — 选择结束日期` : `${display(start)} — ${display(end ?? start)}`)}</p>
      </section></div>
    </div>
  </div>;
}
