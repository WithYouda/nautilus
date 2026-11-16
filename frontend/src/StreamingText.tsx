import { useLayoutEffect, useRef, useState } from 'react';
import { ArrowDown } from 'lucide-react';

// The network supplies snapshots. Paint only newly arrived characters, with one
// frame callback per visible pane. Pace the cursor from arrivals in this stage.
export default function StreamingText({ text, active, label, code = false, offset = 0 }: {
  text: string; active: boolean; label: string; code?: boolean; offset?: number;
}) {
  const box = useRef<HTMLDivElement>(null);
  const body = useRef<HTMLSpanElement>(null);
  const painted = useRef('');
  const origin = useRef(offset);
  const pace = useRef({ received: 0, at: 0, rate: 0, credit: 0, frameAt: 0,
    packets: [] as { end: number; at: number }[] });
  const following = useRef(true);
  const lastTop = useRef(0);
  const touchY = useRef<number | null>(null);
  const [paused, setPaused] = useState(false);

  useLayoutEffect(() => {
    const node = box.current, span = body.current;
    if (!node || !span) return;
    const now = performance.now();
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (paused && active && origin.current !== offset) return;
    const replaced = origin.current !== offset || !text.startsWith(painted.current);
    const clock = pace.current;
    if (replaced || !active || reduced) {
      span.textContent = text;
      painted.current = text;
      origin.current = offset;
      clock.received = text.length;
      clock.at = now;
      clock.credit = clock.rate = 0;
      clock.packets = [];
      if (active && following.current) {
        node.scrollTop = node.scrollHeight;
        lastTop.current = node.scrollTop;
      }
      return;
    }
    const added = text.length - clock.received;
    if (added > 0) {
      const interval = Math.max(16, now - clock.at);
      if (clock.at) {
        const weight = 1 - Math.exp(-interval / 380);
        clock.rate += (1000 * added / interval - clock.rate) * weight;
      } else {
        clock.rate = added / .18;
        clock.credit = 1;
        clock.frameAt = now;
      }
      clock.received = text.length;
      clock.at = now;
      clock.packets.push({end: text.length, at: now});
    }
    let frame = 0;
    function draw(t: number) {
      if (!node || !span) return;
      const dt = Math.min(100, Math.max(0, t - clock.frameAt)) / 1000;
      clock.frameAt = t;
      const from = painted.current.length;
      const backlog = text.length - from;
      // Target 180ms of incoming text. Release old packets within 350ms,
      // including the final few characters when the provider goes silent.
      clock.credit += dt * Math.max(0, clock.rate + (backlog - clock.rate * .18) / .26);
      let end = Math.min(text.length, from + Math.floor(clock.credit));
      while (clock.packets.length && t - clock.packets[0].at >= 350)
        end = Math.max(end, clock.packets.shift()!.end);
      if (end > from && end < text.length && /[\uD800-\uDBFF]/.test(text[end - 1])) end++;
      if (end > from) {
        const chunk = text.slice(from, end);
        if (span.lastChild instanceof Text) span.lastChild.appendData(chunk);
        else span.append(document.createTextNode(chunk));
        painted.current = text.slice(0, end);
        clock.credit = Math.max(0, clock.credit - (end - from));
        while (clock.packets.length && clock.packets[0].end <= end) clock.packets.shift();
      }
      let gap = 0;
      if (following.current) {
        gap = node.scrollHeight - node.clientHeight - node.scrollTop;
        if (gap > 1) node.scrollTop += Math.min(gap, Math.max(1, gap * (1 - Math.exp(-dt / .055))));
        lastTop.current = node.scrollTop;
      }
      if (!clock.packets.length) clock.credit = 0;
      if (clock.packets.length || gap > 1) frame = requestAnimationFrame(draw);
    }
    draw(now);
    return () => cancelAnimationFrame(frame);
  }, [text, offset, active, paused]);

  function pause() {
    if (!active || !box.current || box.current.scrollHeight <= box.current.clientHeight) return;
    following.current = false;
    setPaused(true);
  }
  function follow() {
    following.current = true;
    setPaused(false);
    if (box.current) {
      box.current.scrollTop = box.current.scrollHeight;
      lastTop.current = box.current.scrollTop;
    }
  }
  return <div className="ai-process-reasoning-wrap">
    <div ref={box} tabIndex={0} aria-label={label} className={'ai-process-reasoning-text' + (active ? ' is-preview' : '') + (code ? ' is-code' : '')}
      onWheel={e => { if (e.deltaY < 0) pause(); }}
      onTouchStart={e => { touchY.current = e.touches[0]?.clientY ?? null; }}
      onTouchMove={e => { const y = e.touches[0]?.clientY; if (y !== undefined && touchY.current !== null && y > touchY.current + 2) pause(); touchY.current = y ?? null; }}
      onKeyDown={e => { if (['ArrowUp', 'PageUp', 'Home'].includes(e.key)) pause(); }}
      onScroll={e => {
        const node = e.currentTarget;
        if (active && following.current && node.scrollTop < lastTop.current - 1) pause();
        else if (!following.current && node.scrollHeight - node.clientHeight - node.scrollTop < 3) follow();
        lastTop.current = node.scrollTop;
      }}><span ref={body} /></div>
    {active && paused && <button className="ai-process-follow" type="button" onClick={follow}><ArrowDown size={13} />回到最新</button>}
  </div>;
}
