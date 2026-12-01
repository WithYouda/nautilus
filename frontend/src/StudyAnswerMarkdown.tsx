import { Children, cloneElement, isValidElement, memo, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore, type ReactNode } from 'react';
import { unified } from 'unified';
import remarkParse from 'remark-parse';
import remarkGfm from 'remark-gfm';
import remarkMath from 'remark-math';
import LearningMarkdown, { normalizeMathDelimiters, renderLearningMarkdown } from './LearningMarkdown';

const parser = unified().use(remarkParse).use(remarkGfm).use(remarkMath);
const motion = () => matchMedia('(prefers-reduced-motion: reduce)');
function subscribe(fn: () => void) {
  const query = motion();
  query.addEventListener('change', fn);
  return () => query.removeEventListener('change', fn);
}

type Segment = { size: number; render: (shown: number, settled: number) => ReactNode };
function compile(node: ReactNode): Segment {
  if (typeof node === 'string') {
    const ends = [0];
    for (const token of node.matchAll(/\p{Script=Han}{1,3}|(?:(?!\p{Script=Han})[\p{L}\p{N}_])+|\s+|./gsu)) ends.push(token.index + token[0].length);
    return {size: ends.length - 1, render(shown, settled) {
      const count = Math.min(shown, ends.length - 1);
      if (settled >= count) return node.slice(0, ends[count]);
      const stable = Math.min(count, Math.max(0, settled));
      const pieces: ReactNode[] = [node.slice(0, ends[stable])];
      for (let i = stable; i < count; i++)
        pieces.push(<span key={i} className="study-answer-chunk">{node.slice(ends[i], ends[i + 1])}</span>);
      return pieces;
    }};
  }
  if (!isValidElement<{children?:ReactNode; className?:string; node?:{tagName?:string}}>(node)) return {size:0, render:() => node};
  // These elements must reach their component/renderer intact, including code
  // fences, math trees, image viewers and interactive learning artifacts.
  if (!node.props.children || node.type === 'code' || node.props.node?.tagName === 'pre'
    || node.type === 'pre' || /\bkatex\b/.test(node.props.className ?? '')) {
    return {size:1, render:shown => shown > 0 ? node : null};
  }
  const children = Children.toArray(node.props.children).map(compile);
  const size = children.reduce((sum, child) => sum + child.size, 0);
  return {size, render(shown, settled) {
    if (shown <= 0) return null;
    if (settled >= size) return node;
    let offset = 0;
    return cloneElement(node, {}, children.map(child => {
      const result = child.render(Math.max(0, shown - offset), Math.max(0, settled - offset));
      offset += child.size;
      return result;
    }));
  }};
}

function splitBlocks(text: string) {
  const source = normalizeMathDelimiters(text);
  // References and footnotes can change earlier blocks from anywhere in the
  // document. Keep those documents in one Markdown scope.
  if (/^\s*\[[^\n]+\]:/m.test(source)) return [source];
  return parser.parse(source).children.map(block =>
    source.slice(block.position!.start.offset, block.position!.end.offset));
}

const AnswerBlock = memo(function AnswerBlock({block, shown, settled}: {block:Segment; shown:number; settled:number}) {
  return block.render(shown, settled);
});

function Flow({text,live}: {text:string;live:boolean}) {
  const cache = useRef<Array<{source:string; block:Segment}>>([]);
  const blocks = useMemo(() => splitBlocks(text).map((source,i) => {
    const old = cache.current[i];
    return old?.source === source ? old : {source,block:compile(renderLearningMarkdown(source))};
  }), [text]);
  const size = blocks.reduce((sum, item) => sum + item.block.size, 0);
  const [frame, setFrame] = useState({shown:0, settled:0});
  const pending = useRef(0);
  const clock = useRef({credit:0,last:0,shown:0, settled:0, target:0, at:0, rate:0, deadline:0,
    batches:[] as {end:number; expires:number}[]});
  useLayoutEffect(() => { cache.current = blocks; }, [blocks]);
  useLayoutEffect(() => {
    if (!live) {cancelAnimationFrame(pending.current);pending.current=0;return;}
    const state = clock.current;
    const now = performance.now();
    const added = size - state.target;
    if (added < 0) {
      state.shown = state.settled = Math.min(size, state.shown);
      state.batches = [];
    }
    const elapsed = Math.max(16, Math.min(180, now - state.at));
    state.rate = Math.max(added / elapsed, (size - state.shown) / 110);
    state.deadline = now + 155;
    state.target = size;
    state.at = now;
    if (pending.current) return;
    state.last = now;
    function tick(t:number) {
      const size = state.target;
      state.credit += Math.max(0,t-state.last) * Math.max(state.rate,(size-state.shown)/Math.max(1,state.deadline-t));
      state.last = t;
      const count = Math.min(size, state.shown + Math.floor(state.credit));
      if (count > state.shown) {
        state.credit -= count - state.shown;
        state.shown = count;
        state.batches.push({end:count,expires:t+230});
      }
      if (count === size) state.credit = 0;
      while (state.batches.length && state.batches[0].expires <= t) state.settled = state.batches.shift()!.end;
      // Very fast bursts settle older text immediately, bounding animated DOM.
      state.settled = Math.max(state.settled, state.shown - 48);
      const settled = state.settled;
      setFrame(old => old.shown === count && old.settled === settled ? old : {shown:count, settled});
      pending.current = count < size || state.batches.length ? requestAnimationFrame(tick) : 0;
    }
    pending.current = requestAnimationFrame(tick);
  }, [size,live]);
  useLayoutEffect(() => () => { cancelAnimationFrame(pending.current); pending.current=0; }, []);
  let offset = 0;
  return <div className={live ? "study-answer-flow" : undefined}>{blocks.map(({block},i) => {
    const shown = live ? Math.min(block.size, Math.max(0, frame.shown-offset)) : block.size;
    const settled = live ? Math.min(block.size, Math.max(0,frame.settled-offset)) : block.size;
    offset += block.size;
    return shown > 0 && <AnswerBlock key={i} block={block} shown={shown} settled={settled}/>;
  })}</div>;
}

const listenWhileStatic = () => () => {};
function MotionAnswer({text,live}: {text:string;live:boolean}) {
  const reduced = useSyncExternalStore(live ? subscribe : listenWhileStatic, () => motion().matches);
  return reduced ? <LearningMarkdown>{text}</LearningMarkdown> : <Flow text={text} live={live}/>;
}
export default function StudyAnswerMarkdown({text,live}:{text:string;live:boolean}) {
  // Preserve mounted code blocks, math and image viewers across the final
  // snapshot. History takes the normal static Markdown path on first render.
  const [streamed] = useState(live);
  return <div className="ai-message-content ai-markdown">{live || streamed ? <MotionAnswer text={text} live={live}/> : <LearningMarkdown>{text}</LearningMarkdown>}</div>;
}
