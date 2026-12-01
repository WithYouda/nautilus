import { useId, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { BookOpen, ChartNoAxesCombined, ChevronDown, ChevronRight, Clock3, CodeXml, Cpu, Image, ScanText, MessageCircleQuestion, Search, Wrench } from 'lucide-react';
import type { ProcessPart } from './AssistantResponse';
import { ThinkingGlyph } from './studyRoomTheme';
import { modelBrand } from './modelBrand';
import ComposerDrawer from './ComposerDrawer';
import LearningMarkdown from './LearningMarkdown';
import type { SearchTrace } from './SearchResults';
import StudySearchSources, { StudySourceList } from './StudySearchSources';

const statusLabel: Record<ProcessPart['status'], string> = { running:'进行中', succeeded:'已完成', failed:'失败', canceled:'已取消', interrupted:'已中断' };
export function studyClock(ms: number) { return (Math.max(0,ms)/1000).toFixed(1)+' 秒'; }

export function StudyProcessHead({ model, phase, time, failed = false, children }: {
  model?: string | null; phase: 'thinking' | 'tool' | 'waiting' | 'done'; time?: number; failed?: boolean; children: ReactNode;
}) {
  const autoOpen = phase !== 'done' || failed;
  const [open, setOpen] = useState(autoOpen);
  const card = useRef<HTMLElement>(null);
  const title = useRef<HTMLSpanElement>(null);
  const duration = useRef<HTMLTimeElement>(null);
  useLayoutEffect(() => setOpen(autoOpen), [autoOpen]);
  useLayoutEffect(() => {
    const el = card.current!, parent = el.parentElement!;
    function measure() {
      const css = getComputedStyle(parent);
      const available = parent.clientWidth - parseFloat(css.paddingLeft) - parseFloat(css.paddingRight);
      // Compact grid: glyph + chevron + three gaps + inline padding + border.
      const compact = 36 + 14 + 3 * 5 + 15 + 2 +
        title.current!.getBoundingClientRect().width + duration.current!.getBoundingClientRect().width;
      el.style.setProperty('--open-w', available + 'px');
      el.style.setProperty('--closed-w', Math.min(available, Math.ceil(compact)) + 'px');
    }
    measure();
    const observer = new ResizeObserver(measure);
    [parent, title.current!, duration.current!].forEach(node => observer.observe(node));
    return () => observer.disconnect();
  }, []);
  const id = useId();
  const text = {thinking:'正在思考', tool:'调用工具', waiting:'等待回复', done:time === undefined ? '过程记录' : '思考了'}[phase];
  return <section ref={card} className={'study-process'+(open?'':' is-closed')} aria-label="回答过程">
    <button type="button" className="study-process-head" data-phase={phase} aria-controls={id} aria-expanded={open} onClick={() => setOpen(!open)}>
      <span className="glyph-slot"><ThinkingGlyph model={model} playing={phase!=='done'}/></span><span ref={title} className="study-process-title">{text}</span>
      <time ref={duration} aria-label={time===undefined ? '整体耗时未记录' : '整体耗时 '+studyClock(time)}>{time===undefined?'—':studyClock(time)}</time>
      <ChevronDown className="study-process-chevron" size={14}/></button>
    <div id={id} className="study-process-wrap" inert={!open}><div><div className="study-steps">{children}</div></div></div>
  </section>;
}

export function StudyThought({ part, model, active, elapsed }: { part: ProcessPart; model?: string | null; active:boolean; elapsed?:number }) {
  const [chosen, setChosen] = useState<boolean | null>(null);
  const open = chosen ?? active;
  const box = useRef<HTMLDivElement>(null);
  const lastTop = useRef(0);
  const followingRef = useRef(true);
  const touchYRef = useRef<number | null>(null);
  const programmaticScrollRef = useRef(false);
  const [paused, setPaused] = useState(false);
  function pause() {
    if (!active || !box.current || box.current.scrollHeight <= box.current.clientHeight + 2) return;
    followingRef.current = false;
    programmaticScrollRef.current = false;
    setPaused(true);
  }
  useLayoutEffect(() => {
    setChosen(null);
    followingRef.current = true;
    setPaused(false);
  }, [active]);
  useLayoutEffect(() => {
    const node = box.current;
    if (!node || !active || !open || !followingRef.current) return;
    programmaticScrollRef.current = true;
    node.scrollTop = node.scrollHeight;
    lastTop.current = node.scrollTop;
  }, [active, open, part.text]);
  const brand = modelBrand(model);
  return <div className="study-step">
    <button type="button" className="study-step-action" aria-expanded={open} onClick={() => setChosen(!open)}>
      <span className="study-step-axis">{brand ? <img src={'/model-icons/'+brand+'.svg'} alt=""/> : <Cpu size={15}/>}</span>
      <span>{active?'正在思考':elapsed===undefined?'思考摘要':'思考了 '+studyClock(elapsed)}</span><ChevronDown className="study-step-arrow" size={13}/>
    </button>
    <div className={'study-thought-wrap'+(open?'':' is-collapsed')} inert={!open}><div className="study-thought-clip">
      <div className="study-thought-box"><div ref={box} tabIndex={0} aria-label="思考内容"
        className={'study-thought-scroll study-thought ai-markdown '+(active?'is-live':'is-review')}
        onTouchStart={e => { touchYRef.current = e.touches[0]?.clientY ?? null; }}
        onTouchMove={e => {
          const y = e.touches[0]?.clientY;
          if (y === undefined) return;
          if (touchYRef.current !== null && y > touchYRef.current + 2) pause();
        }}
        onTouchEnd={() => { touchYRef.current = null; }}
        onWheel={e => { if (e.deltaY < 0) pause(); }}
        onKeyDown={e => { if (['ArrowUp', 'PageUp', 'Home'].includes(e.key)) pause(); }}
        onScroll={e => {
          const node = e.currentTarget;
          const gap = node.scrollHeight - node.clientHeight - node.scrollTop;
          const previous = lastTop.current;
          lastTop.current = node.scrollTop;
          if (!active) return;
          if (programmaticScrollRef.current && node.scrollTop >= previous - 1) {
            if (gap < 6) programmaticScrollRef.current = false;
            return;
          }
          if (node.scrollTop < previous - 1 && gap > 8) pause();
          else if (node.scrollTop > previous && gap < 6) {
            followingRef.current = true;
            setPaused(false);
          }
        }}><LearningMarkdown>{part.text || ''}</LearningMarkdown></div>
        <button type="button" className="follow-latest-btn" hidden={!active || !paused} onClick={() => {
          followingRef.current = true;
          programmaticScrollRef.current = true;
          setPaused(false);
          box.current?.scrollTo({top:box.current.scrollHeight,
            behavior:matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth'});
        }}>↓ 回到最新</button>
      </div></div></div>
  </div>;
}

const icons = {auto_ocr:ScanText,get_time_info:Clock3, generate_image:Image, ask_user:MessageCircleQuestion, eval_javascript:CodeXml, chart_display:ChartNoAxesCombined};
export function StudyTool({ part, active, detail }: {part:ProcessPart; active:boolean; detail?:ReactNode}) {
  const [open, setOpen] = useState(false);
  const name = part.name || '';
  const isSearch = ['native_search','search_web','scrape_web'].includes(name);
  const result = isSearch ? part.result as SearchTrace | undefined : undefined;
  const hits = result?.items || [];
  const query = part.query || result?.query || (name === 'scrape_web' ? part.url || result?.url : undefined);
  const title = isSearch ? (name==='scrape_web'?'读取网页':'搜索网页') + (query?'：'+query:'') :
    part.label || ({auto_ocr:'识别图片文字',generate_image:'生成图片', search_knowledge_base:'检索本地知识库', read_knowledge_note:'读取知识库笔记'}[name]) || '调用工具';
  const status = part.status==='running' && !active ? 'interrupted' : part.status;
  const Icon = isSearch ? Search : icons[name as keyof typeof icons] || (detail ? BookOpen : Wrench);
  const answer = [...(part.answer?.selections ?? []), part.answer?.text].filter(Boolean).join('\n');
  return <div className="study-step">
    <button type="button" className="study-step-action" aria-haspopup="dialog" aria-expanded={open} onClick={() => setOpen(true)}>
      <span className="study-step-axis"><Icon size={15}/></span><span className={isSearch ? 'study-search-title' : undefined} title={title}>{title}</span>
      {isSearch && result && status==='succeeded' ? <small>{hits.length} 条结果</small> : status!=='succeeded' && <small>{active&&name==='ask_user'?'等你回答':statusLabel[status]}</small>}
      <ChevronRight className="study-step-arrow" size={13}/>
    </button>
    {hits.length>0 && <StudySearchSources hits={hits}/>}
    {status==='failed' && part.message && <p className="study-step-error">{part.message}</p>}
    {answer && <div className="study-question-receipt">{part.question && <p>{part.question}</p>}<p>你的回答：{answer}</p></div>}
    <ComposerDrawer open={open} title={isSearch?'搜索结果':'工具详情'} onClose={() => setOpen(false)} className="study-tool-sheet">
      <h3>{isSearch?'搜索结果':title}</h3>{isSearch && <div className="study-result-query">{query || part.url || '网页'} {result && <small>{hits.length} 个网页</small>}</div>}
      {!isSearch && <div className="study-call-details">
        <ToolCall part={part} status={status}/>
        {detail}
        {answer && <p className="study-question-receipt">{answer}</p>}
      </div>}
      {isSearch && <>
        <StudySourceList hits={hits}/>
        {result?.answer && <p>{result.answer}</p>}{!part.message && result?.message && <p>{result.message}</p>}
        {part.message && <p>{part.message}</p>}
        {!hits.length && !result?.answer && !part.message && <p>{status==='succeeded'?(result?'没有找到网页':'已完成检索'):statusLabel[status]}</p>}
      </>}
    </ComposerDrawer>
  </div>;
}

function ToolCall({part, status}: {part:ProcessPart; status:ProcessPart['status']}) {
  const args = part.call_args;
  const command = typeof args?.tool === 'string' && args.tool ? args.tool : part.name;
  const start = Date.parse(part.started_at);
  const elapsed = status === 'running' && Number.isFinite(start) ? Math.max(part.duration_ms, Date.now() - start) : part.duration_ms;
  const fields: [string, unknown][] = [
    ['提示词', args?.prompt],
    ['润色后提示词', args?.revised_prompt !== args?.prompt && args?.revised_prompt],
    ['模型', args?.model],
  ];
  return <>
    <div className="study-call-head"><code>{command}</code><span>{statusLabel[status]}</span>
      {part.started_at && <time>{studyClock(elapsed)}</time>}</div>
    <dl>{fields.map(([label, value]) => typeof value === 'string' && value &&
      <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
    {args && <section><h4>调用参数</h4><pre tabIndex={0}><code>{command}({JSON.stringify(args, null, 2)})</code></pre></section>}
    {(part.message || part.summary) && <section><h4>执行结果</h4>
      {part.summary && part.summary !== part.message && <p>{part.summary}</p>}
      {part.message && <p>{part.message}</p>}</section>}
  </>;
}
