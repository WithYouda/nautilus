import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { ArrowUp } from 'lucide-react';
import { ApiError, learningRequest } from './api';
import './styles/study-question-dock.css';

type StudyQuestion = {
  id: string; run_id: string; call_id: string; question: string;
  mode: 'text' | 'single' | 'multiple'; options: string[];
};
type Answer = { selections: string[]; text: string };

function QuestionCard({ question, onResolve }: { question: StudyQuestion; onResolve: (id: string) => void }) {
  const [text, setText] = useState('');
  const [selections, setSelections] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const locked = useRef(false);
  const input = useRef<HTMLTextAreaElement>(null);
  const [title, ...context] = question.question.split(/\r?\n/);
  useLayoutEffect(() => {
    const field = input.current;
    if (field) { field.style.height = 'auto'; field.style.height = field.scrollHeight + 'px'; }
  }, [text]);

  async function finish(answer: Answer | null) {
    if (locked.current || (answer && !answer.text.trim() && !answer.selections.length)) return;
    locked.current = true; setBusy(true); setError('');
    const path = '/api/study-questions/' + encodeURIComponent(question.id);
    try {
      if (answer) await learningRequest(path + '/answer', { method: 'POST', body: JSON.stringify(answer) });
      else await learningRequest(path, { method: 'DELETE' });
      onResolve(question.id);
    } catch (reason) {
      if (reason instanceof ApiError && reason.status === 404) { onResolve(question.id); return; }
      locked.current = false; setBusy(false);
      setError(reason instanceof Error ? reason.message : '操作未完成，请重试。');
    }
  }
  return <>
    <section className="study-question-card" aria-label="待回答的问题">
      <header><h3>{title}</h3><button type="button" disabled={busy} onClick={() => void finish(null)}>取消提问</button></header>
      {context.some(line => line.trim()) && <p>{context.join('\n').trim()}</p>}
      {!!question.options.length && <div className="study-question-options">{question.options.map(option => {
        const multiple = question.mode === 'multiple';
        return <button type="button" key={option} disabled={busy}
          aria-pressed={multiple ? selections.includes(option) : undefined}
          onClick={() => multiple ? setSelections(prev => prev.includes(option) ? prev.filter(value => value !== option) : [...prev, option])
            : void finish({ selections: [option], text })}>{option}</button>;
      })}</div>}
      {error && <p role="alert">{error}</p>}
    </section>
    <form className="study-question-entry" aria-label="自己输入回答" onSubmit={event => {
      event.preventDefault(); void finish({ selections, text });
    }}>
      <textarea aria-label="自己输入回答" ref={input} rows={1} maxLength={4000} readOnly={busy} value={text}
        placeholder="自己输入回答…" onChange={event => setText(event.target.value)} onKeyDown={event => {
          if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing && event.nativeEvent.keyCode !== 229) {
            event.preventDefault(); event.currentTarget.form?.requestSubmit();
          }
        }}/>
      <button type="submit" aria-label="发送回答" disabled={busy || (!text.trim() && !selections.length)}><ArrowUp size={21}/></button>
    </form>
  </>;
}

export default function StudyQuestionDock({ kind, scopeId, active, children }: {
  kind: 'conversation' | 'discussion'; scopeId: string | null; active: boolean; children: ReactNode;
}) {
  const [pending, setPending] = useState<{ scope: string; item: StudyQuestion } | null>(null);
  const [readError, setReadError] = useState('');
  const resolved = useRef(new Set<string>());
  useEffect(() => {
    setPending(null); setReadError(''); resolved.current.clear();
    if (!scopeId || !active) return;
    const controller = new AbortController();
    let timer: number;
    const query = new URLSearchParams({ kind, scope_id: scopeId });
    async function poll() {
      try {
        const { items } = await learningRequest<{ items: StudyQuestion[] }>('/api/study-questions?' + query, { signal: controller.signal, cache: 'no-store' });
        if (controller.signal.aborted) return;
        const item = items.find(candidate => !resolved.current.has(candidate.id));
        setPending(previous => item ? previous?.item.id === item.id ? previous : { scope: scopeId!, item } : null);
        setReadError('');
      } catch {
        if (!controller.signal.aborted) setReadError('暂时无法读取模型的提问，正在重连…');
      } finally {
        if (!controller.signal.aborted) timer = window.setTimeout(poll, 1000);
      }
    }
    void poll();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [active, kind, scopeId]);

  const item = active && pending?.scope === scopeId ? pending?.item : null;
  const asking = !!item;
  // Keep the answered card in place for its exit, including its text and selections.
  const [lastItem, setLastItem] = useState(item);
  if (item && lastItem !== item) setLastItem(item);
  const dock = useRef<HTMLDivElement>(null), normal = useRef<HTMLDivElement>(null), question = useRef<HTMLDivElement>(null);
  const animations = useRef<Animation[]>([]);
  const previous = useRef(false);
  useLayoutEffect(() => {
    const host = dock.current!, normalLayer = normal.current!, questionLayer = question.current!;
    const incoming = asking ? questionLayer : normalLayer, outgoing = asking ? normalLayer : questionLayer;
    const fit = () => { host.style.height = incoming.offsetHeight + 'px'; };
    const observer = new ResizeObserver(fit);
    const reduce = matchMedia('(prefers-reduced-motion: reduce)');
    const stop = () => { for (const motion of animations.current) motion.cancel(); animations.current = []; };
    const settle = () => { outgoing.hidden = true; stop(); fit(); if (!asking) setLastItem(null); };
    function reduceChanged() { if (reduce.matches) settle(); }
    const switched = previous.current !== asking;
    previous.current = asking;
    const wasTyping = outgoing.contains(document.activeElement) && document.activeElement instanceof HTMLTextAreaElement;
    const hadFocus = outgoing.contains(document.activeElement);
    const pose = (layer: HTMLElement) => {
      if (!animations.current.length || layer.hidden) return null;
      const style = getComputedStyle(layer);
      return { transform: style.transform, opacity: style.opacity };
    };
    const fromOut = pose(outgoing), fromIn = pose(incoming);
    stop();
    incoming.hidden = false; incoming.inert = false; outgoing.inert = true;
    fit(); observer.observe(incoming);
    if (switched && (asking ? wasTyping : hadFocus && !matchMedia('(pointer: coarse)').matches)) {
      incoming.querySelector('textarea')?.focus({ preventScroll: true });
    }
    if (!switched || reduce.matches || !incoming.animate) settle();
    else {
      const frame = (y: number, opacity = 1, easing = 'ease-out') => ({ transform: 'translateY(' + y + 'px)', opacity, easing });
      const out = outgoing.animate([
        { ...frame(0, 1, asking ? 'ease-in' : 'cubic-bezier(.35,.02,.68,.45)'), ...fromOut },
        frame(asking ? outgoing.offsetHeight + 15 : -outgoing.offsetHeight - 10, asking ? .85 : 0),
      ], { duration: asking ? 215 : 265, fill: 'both' });
      const enter = incoming.animate([
        { ...frame(incoming.offsetHeight + 10, asking ? .88 : 1, 'cubic-bezier(.22,.66,.25,1)'), ...fromIn, offset: 0 },
        { ...frame(asking ? -8 : -6, 1, 'ease-in-out'), offset: .63 },
        { ...frame(2.5, 1, 'ease-in-out'), offset: .82 }, frame(0),
      ], { duration: asking ? 465 : 445, delay: asking ? 65 : 50, fill: 'both' });
      animations.current = [out, enter];
      void enter.finished.then(() => { if (animations.current.includes(enter)) settle(); }, () => {});
    }
    reduce.addEventListener('change', reduceChanged);
    return () => { observer.disconnect(); reduce.removeEventListener('change', reduceChanged); };
  }, [asking]);
  useEffect(() => () => { for (const motion of animations.current) motion.cancel(); }, []);
  return <>
    {active && readError && <p className="study-question-connection" role="status">{readError}</p>}
    <div className="study-question-dock" ref={dock}>
      <div className="study-question-normal" ref={normal}>{children}</div>
      <div className="study-question-layer" ref={question} hidden={!lastItem}>
        {lastItem && <QuestionCard key={lastItem.id} question={lastItem} onResolve={id => {
          resolved.current.add(id); setPending(previous => previous?.item.id === id ? null : previous);
        }}/>}
      </div>
    </div>
  </>;
}
