import { useLayoutEffect, useRef, useState } from 'react';
import { clockTick } from './clock-haptics';

export default function ClockWheel({ unit, value, onChange, onClose }: { unit: 'hours' | 'minutes'; value: number; onChange: (value: number) => void; onClose: () => void }) {
  const count = unit === 'hours' ? 24 : 60, label = unit === 'hours' ? '小时' : '分钟';
  const wheel = useRef<HTMLDivElement>(null), index = useRef(count * 3 + value), timeout = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [selected, setSelected] = useState(index.current);
  useLayoutEffect(() => {
    const node = wheel.current!; node.scrollTop = index.current * 52; node.focus({ preventScroll: true });
    return () => { if (timeout.current) clearTimeout(timeout.current); };
  }, []);
  function scroll() {
    const node = wheel.current!;
    const next = Math.max(0, Math.min(count * 7 - 1, Math.round(node.scrollTop / 52)));
    if (next !== index.current) { index.current = next; setSelected(next); onChange(next % count); clockTick(); }
    if (timeout.current) clearTimeout(timeout.current);
    timeout.current = setTimeout(() => {
      if (index.current < count || index.current >= count * 6) {
        index.current = count * 3 + index.current % count;
        setSelected(index.current); node.scrollTop = index.current * 52;
      }
    }, 160);
  }
  return <div className="clock-wheel-layer" onPointerDown={event => { if (event.target === event.currentTarget) onClose(); }}>
    <section className="clock-wheel-dialog" role="dialog" aria-modal="true" aria-label={`选择${label}`}>
      <div className="clock-wheel-title">{label}</div><div className="clock-wheel-wrap">
        <div ref={wheel} className="clock-wheel" role="spinbutton" tabIndex={0} aria-label={label} aria-valuemin={0} aria-valuemax={count - 1} aria-valuenow={value} onScroll={scroll}
          onKeyDown={event => { if (['ArrowDown', 'ArrowUp'].includes(event.key)) { event.preventDefault(); wheel.current?.scrollBy({ top: event.key === 'ArrowDown' ? 52 : -52, behavior: 'instant' }); } }}>
          {Array.from({ length: count * 7 }, (_, i) => <div key={i} className={`clock-tick${i === selected ? ' selected' : ''}`} aria-hidden="true" onClick={() => wheel.current?.scrollTo({ top: i * 52, behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth' })}>{String(i % count).padStart(2, '0')}</div>)}
        </div><span className="clock-wheel-unit">{label}</span>
      </div><button type="button" className="clock-done" onClick={onClose}>完成</button>
    </section>
  </div>;
}
