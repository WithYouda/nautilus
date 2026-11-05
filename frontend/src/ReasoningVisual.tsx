import { useLayoutEffect, useRef } from 'react';
import type { ReasoningChoice } from './api';

const colors = ['#aab5bd', '#718392', '#2f7fb3', '#ae871e', '#d87620', '#e6532f', '#d52b2b'];
export function reasoningLevel(choice?: ReasoningChoice | null) {
  if (choice?.mode === 'off') return 0;
  const effort = choice?.mode === 'effort' || choice?.mode === 'budget' ? choice.effort : undefined;
  return ({ minimal: 2, low: 2, medium: 3, high: 4, xhigh: 5, max: 6 } as Record<string, number>)[effort ?? ''] ?? 1;
}
export function ReasoningDial({ choice }: { choice?: ReasoningChoice | null }) {
  const level = reasoningLevel(choice), angle = [-80, -40, 0, 40, 80][Math.max(0, level - 2)];
  // Approved C: 225° rim, optically centered; end needles stay 10° above horizontal.
  const dy = 10 * Math.sin(Math.PI / 8), dx = 10 * Math.cos(Math.PI / 8);
  return <svg className="reasoning-dial" viewBox="0 0 24 24" aria-hidden="true" data-level={level} style={{ color: colors[level] }}>
    <g transform={`translate(0 ${-dy / 2})`}>
      <path data-rim d={`M${12 - dx} ${16 + dy}A10 10 0 1 1 ${12 + dx} ${16 + dy}`} strokeWidth="1.8"/>
      <g data-needle style={{ transform: `rotate(${angle}deg)`, opacity: level >= 2 ? 1 : 0 }}><path d="M12 16V7.5" strokeWidth="1.9"/></g>
      <g data-auto style={{ opacity: level === 1 ? 1 : 0 }}><path d="m12 8.7 .9 2.4 2.4 .9-2.4 .9-.9 2.4-.9-2.4-2.4-.9 2.4-.9Z" strokeWidth="1.5"/></g>
      <g data-off style={{ opacity: level === 0 ? 1 : 0 }}><path d="M6.2 16 17.8 7.6" stroke="white" strokeWidth="3.7"/><path d="M6.2 16 17.8 7.6" strokeWidth="1.6"/></g>
    </g>
  </svg>;
}

const route = 'M15 76C15 39 40 10 64 22S74 67 49 57S67 11 86 18';
const palette = [[146,162,173],[115,145,163],[82,120,143],[60,92,111],[211,57,34]];
export function routeColor(t: number) {
  const p = Math.max(0, Math.min(1, t)) * 4, i = Math.min(3, Math.floor(p)), f = p - i;
  return `rgb(${palette[i].map((v, k) => Math.round(v + (palette[i + 1][k] - v) * f)).join(',')})`;
}
/** The approved 03 route: same geometry and 35ms convergence, no React render per frame. */
export function ReasoningRoute({ progress, active }: { progress: number; active: boolean }) {
  const svg = useRef<SVGSVGElement>(null), target = useRef(progress), current = useRef(progress), kick = useRef<() => void>(() => {});
  target.current = Math.max(0, Math.min(1, progress));
  useLayoutEffect(() => {
    const node = svg.current;
    if (!node || !active) return;
    const trail = node.querySelector<SVGPathElement>('[data-trail]')!, marker = node.querySelector<SVGGElement>('[data-marker]')!;
    const node1 = node.querySelector('[data-node1]')!, node2 = node.querySelector('[data-node2]')!;
    const len = trail.getTotalLength(), samples = Array.from({ length: 201 }, (_, i) => {
      const p = trail.getPointAtLength(i / 200 * len), q = trail.getPointAtLength(Math.min(len, i / 200 * len + .5));
      return { x: p.x, y: p.y, a: Math.atan2(q.y - p.y, q.x - p.x) * 180 / Math.PI + 90 };
    });
    const reduce = matchMedia('(prefers-reduced-motion: reduce)');
    let frame = 0, last = 0;
    const paint = () => {
      const t = current.current, c = routeColor(t), f = (.04 + .92 * t) * 200, i = Math.floor(f), v = f - i, a = samples[i], b = samples[Math.min(200, i + 1)];
      trail.setAttribute('stroke', c); trail.setAttribute('stroke-dashoffset', String(1 - (.04 + .92 * t)));
      marker.setAttribute('transform', `translate(${a.x + (b.x - a.x) * v} ${a.y + (b.y - a.y) * v}) rotate(${a.a + (b.a - a.a) * v})`);
      marker.setAttribute('opacity', String(.45 + .55 * t));
      node1.setAttribute('fill', t > .32 ? c : '#b7c8d3'); node2.setAttribute('fill', t > .65 ? c : '#b7c8d3');
    };
    const stop = () => { cancelAnimationFrame(frame); frame = 0; last = 0; node.dataset.moving = 'false'; };
    const step = (now: number) => {
      const dt = last ? Math.min(50, now - last) : 16; last = now;
      current.current += (target.current - current.current) * (1 - Math.exp(-dt / 35));
      if (Math.abs(current.current - target.current) < .0008) current.current = target.current;
      paint();
      if (current.current !== target.current) frame = requestAnimationFrame(step); else stop();
    };
    kick.current = () => {
      if (document.hidden) { stop(); return; }
      if (reduce.matches) { stop(); current.current = target.current; paint(); }
      else if (!frame) { node.dataset.moving = 'true'; frame = requestAnimationFrame(step); }
    };
    current.current = target.current; paint();
    document.addEventListener('visibilitychange', kick.current); reduce.addEventListener('change', kick.current);
    return () => { stop(); document.removeEventListener('visibilitychange', kick.current); reduce.removeEventListener('change', kick.current); kick.current = () => {}; };
  }, [active]);
  useLayoutEffect(() => { if (active) kick.current(); }, [progress, active]);
  return <svg ref={svg} className="reasoning-route" viewBox="0 0 100 100" aria-hidden="true"><g fill="none">
    <path d={route} stroke="#e1e9ee" strokeWidth="1.7"/>
    <path data-trail d={route} stroke="#52788f" strokeWidth="2.6" pathLength="1" strokeDasharray="1"/>
    <path d="M10 84 90 77" stroke="#161b1f" strokeWidth="2.4"/>
    <circle cx="15" cy="76" r="3" fill="#b4c6d1" stroke="white" strokeWidth="2"/>
    <circle data-node1 cx="64" cy="22" r="3" stroke="white" strokeWidth="2"/>
    <circle data-node2 cx="49" cy="57" r="3" stroke="white" strokeWidth="2"/>
    <g data-marker><path d="M0 -8 7 5 0 2-7 5Z" fill="#d73520"/><path d="M-7 8 0 5 7 8" stroke="#161b1f" strokeWidth="1.8"/></g>
  </g></svg>;
}
