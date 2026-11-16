import { useLayoutEffect, useRef, useState } from 'react';
import { ArrowDown } from 'lucide-react';

// The network supplies snapshots. Paint only newly arrived characters, with one
// frame callback per visible pane. A large burst gets the same time budget.
export default function StreamingText({ text, active, label, code = false, offset = 0 }: {
  text: string; active: boolean; label: string; code?: boolean; offset?: number;
}) {
  const box = useRef<HTMLDivElement>(null);
  const body = useRef<HTMLSpanElement>(null);
  const painted = useRef('');
  const origin = useRef(offset);
  const motion = useRef<Animation | null>(null);
  const following = useRef(true);
  const lastTop = useRef(0);
  const touchY = useRef<number | null>(null);
  const [paused, setPaused] = useState(false);

  useLayoutEffect(() => {
    const node = box.current, span = body.current;
    if (!node || !span) return;
    const now = performance.now();
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    // Carry an unfinished compositor animation across a burst. Once the pane
    // overflows, lay out each incoming batch once and animate only its offset.
    const carry = motion.current?.playState === 'running'
      ? new DOMMatrixReadOnly(getComputedStyle(span).transform).m42 : 0;
    motion.current?.cancel();
    motion.current = null;
    if (paused && active && origin.current !== offset) return;
    const replaced = origin.current !== offset || !text.startsWith(painted.current);
    const oldTop = node.scrollTop;
    const filled = node.scrollHeight > node.clientHeight + 1;
    if (replaced) {
      painted.current = '';
      origin.current = offset;
      span.replaceChildren();
    }
    const from = painted.current.length;
    if (filled || paused || !active || reduced) {
      const chunk = text.slice(from);
      if (chunk) {
        if (span.lastChild instanceof Text) span.lastChild.appendData(chunk);
        else span.append(document.createTextNode(chunk));
      }
      painted.current = text;
      if (active && following.current) {
        node.scrollTop = node.scrollHeight;
        lastTop.current = node.scrollTop;
        const shift = Math.min(node.clientHeight * .7, Math.max(0, node.scrollTop - oldTop + carry));
        if (shift > 1 && !reduced && !replaced) {
          motion.current = span.animate([{transform: `translateY(${shift}px)`}, {transform:'translateY(0)'}],
            {duration: 135, easing: 'cubic-bezier(.18,.55,.4,1)'});
        }
      }
      return;
    }
    const duration = active && !reduced && from > 0 ? Math.min(145, (text.length - from) * 6) : 0;
    let frame = 0;
    function draw(t: number) {
      if (!node || !span) return;
      const fraction = duration ? Math.min(1, Math.max(0, (t - now) / duration)) : 1;
      let end = from + Math.ceil((text.length - from) * fraction);
      if (end < text.length && text.charCodeAt(end - 1) >= 0xd800 && text.charCodeAt(end - 1) <= 0xdbff) end++;
      if (end > painted.current.length) {
        const chunk = text.slice(painted.current.length, end);
        const tail = span.lastChild;
        if (tail instanceof Text) tail.appendData(chunk);
        else span.append(document.createTextNode(chunk));
        painted.current = text.slice(0, end);
      }
      if (following.current) {
        node.scrollTop = node.scrollHeight;
        lastTop.current = node.scrollTop;
      }
      if (fraction < 1) frame = requestAnimationFrame(draw);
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
