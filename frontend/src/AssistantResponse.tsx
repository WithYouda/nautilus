import { StudyProcessHead, StudyThought, StudyTool } from './StudyProcess';
import StudyAnswerMarkdown from './StudyAnswerMarkdown';
import StudyChart, { type StudyChartData } from './StudyChart';
import './styles/study-process.css';
import { memo, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { CodeXml, BookOpen, Circle, CircleAlert, CircleCheck, PanelsTopLeft, ChevronDown, ChevronRight, ChevronUp, Clock3, ExternalLink, Globe2, LoaderCircle, Search, Sparkles, X } from 'lucide-react';
import StreamingText from './StreamingText';
import ArtifactEditDetails, { type EditArgs, type EditRow } from './ArtifactEditDetails';
import LearningMarkdown from './LearningMarkdown';
import SearchResults, { SearchSuggestions, type SearchTrace } from './SearchResults';
import DialogPortal from './DialogPortal';
import type { KnowledgeReference } from './api';

type ProcessStatus = 'running' | 'succeeded' | 'failed' | 'canceled' | 'interrupted';
export type ProcessPart = {
  id: string; type: 'activity' | 'reasoning' | 'code' | 'text' | 'tool'; status: ProcessStatus;
  started_at: string; finished_at?: string; duration_ms: number;
  text?: string; offset?: number; code_ref?: string; label?: string; call_id?: string; name?: string; query?: string; url?: string; summary?: string;
  service_name?: string; result?: SearchTrace | KnowledgeToolResult; message?: string;
  check_plan?: Array<Record<string, unknown>>;
  call_args?: Record<string, unknown>;
  chart?: StudyChartData; question?: string; answer?: {selections: string[]; text: string};
  edit_args?: EditArgs; edit_file?: string; edit_rows?: EditRow[];
  check_steps?: Array<{ index?: number; op: string; status: 'pending' | 'running' | 'succeeded' | 'failed' | 'not_run' | 'interrupted'; selector?: string; relative_to?: string; value?: string; start?: number; end?: number; feedback?: string }>;
};
type KnowledgeToolResult = { status?: ProcessStatus; references?: KnowledgeReference[]; count?: number; has_more?: boolean; complete?: boolean; unreadable_count?: number };
export type GenerationTrace = {
  version: 1; status: ProcessStatus; started_at: string; finished_at?: string;
  elapsed_ms: number; parts: ProcessPart[];
  usage?: { input_tokens: number | null; output_tokens: number | null; cached_tokens: number | null; generation_ms: number; requests: number };
};

function formatDuration(ms: number) {
  const seconds = Math.max(0, ms) / 1000;
  return `${seconds < 10 ? seconds.toFixed(1) : Math.round(seconds)} 秒`;
}

function useElapsed(part: Pick<ProcessPart, 'id' | 'duration_ms'>, active: boolean) {
  const { id, duration_ms } = part;
  const anchor = useRef({ id, start: performance.now() - duration_ms });
  const [now, setNow] = useState(() => performance.now());
  useLayoutEffect(() => {
    const tick = performance.now();
    const start = tick - duration_ms;
    anchor.current = { id, start: active && id === anchor.current.id ? Math.min(anchor.current.start, start) : start };
  }, [id, duration_ms, active]);
  useEffect(() => {
    if (!active) return;
    const timer = window.setInterval(() => setNow(performance.now()), 100);
    return () => window.clearInterval(timer);
  }, [active]);
  return active ? Math.max(duration_ms, now - anchor.current.start) : duration_ms;
}

function LiveTotal({ elapsed }: { elapsed: number }) {
  const ms = useElapsed({ id: 'total', duration_ms: elapsed }, true);
  return <>{formatDuration(ms)}</>;
}

function ReasoningStep({ part, streaming }: { part: ProcessPart; streaming: boolean }) {
  const active = part.status === 'running' && streaming;
  const shouldOpen = active;
  const [open, setOpen] = useState(shouldOpen);
  const elapsed = useElapsed(part, active);
  const code = part.type === 'code';
  const label = code ? '编写代码' : active ? '思考中' : part.status === 'failed' ? '思考失败' : part.status === 'canceled' ? '思考已取消' : part.status === 'interrupted' || part.status === 'running' ? '思考已中断' : '已思考';
  useLayoutEffect(() => { setOpen(shouldOpen); }, [shouldOpen, part.id, part.status]);
  return <div className="ai-process-step ai-process-reasoning">
    <button className="ai-process-step-head" type="button" aria-expanded={open} onClick={() => setOpen(value => !value)}>
      {code ? <CodeXml size={15} /> : <Clock3 size={15} aria-hidden="true" />}<span>{label}</span><small>{formatDuration(elapsed)}</small>{open ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
    </button>
    {open && part.text && <StreamingText text={part.text} active={active} offset={part.offset} code={code} label={code ? "作品代码片段" : "思考内容"} />}
  </div>;
}

function ModelActivityStep({ part, streaming }: { part: ProcessPart; streaming: boolean }) {
  const active = part.status === 'running' && streaming;
  const elapsed = useElapsed(part, active);
  const status = active ? '进行中' : actionStatus[part.status];
  const label = part.label === '模型调用' ? '等待模型回复' : (part.label || '等待模型回复');
  return <div className="ai-process-step ai-process-activity">
    <div className="ai-process-step-head"><Clock3 size={15} aria-hidden="true" /><span>{label}</span><small>{status} · {formatDuration(elapsed)}</small></div>
    {part.message && <p className="ai-process-error" role="alert">{part.message}</p>}
  </div>;
}

const artifactActions: Record<string, string> = {
  harness_recall: '取回先前的结果', artifact_repair: '修正新作品', artifact_inspect: '检查原作品', artifact_edit: '修改',
  artifact_read: '读取原作品', artifact_create: '制作交互内容', artifact_propose: '准备修改稿', artifact_verify: '检查作品', artifact_commit: '选定作品版本',
};

function artifactAction(part: ProcessPart) {
  const action = part.name && artifactActions[part.name];
  if (!action) return undefined;
  if (part.label) return part.label;
  // Older saved traces already distinguish the empty-argument instructions call.
  if (part.summary?.startsWith('读取作品操作说明') || part.message?.startsWith('已返回操作说明')) return '读取交互内容运行说明';
  return action;
}
const actionStatus: Record<ProcessStatus, string> = {
  running: '进行中', succeeded: '已完成', failed: '失败', canceled: '已取消', interrupted: '已中断',
};

const toolLabels: Record<string, string> = {
  search_web: '联网搜索', scrape_web: '读取网页', native_search: '模型内置搜索',
  search_knowledge_base: '检索本地知识库', read_knowledge_note: '读取知识库笔记',
  harness_recall: '取回先前结果', artifact_diagnosis: '检查原作品', artifact_verdict: '核对作品修改',
};

function ShortArtifactCall({ part }: { part: ProcessPart }) {
  const [expanded, setExpanded] = useState(false);
  const args = part.call_args;
  const verify = part.name === 'artifact_verify';
  if (!args && !verify) return <small>{part.name} · 未记录参数</small>;
  const digest = args?.candidate_digest;
  const proposal = part.name === 'artifact_propose';
  const preview = proposal ? 'artifact_propose({parent_digest: …, code: …, checks: […]})' : verify
    ? (typeof digest === 'string' ? `artifact_verify({candidate_digest: "${digest.slice(0, 8)}…", checks: […]})` : 'artifact_verify(…)')
    : part.name + '({' + Object.entries(args ?? {}).map(([key, value]) => key + ': ' + JSON.stringify(value)).join(', ') + '})';
  return <div className="artifact-edit-detail">
    <button className="artifact-edit-command" type="button" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
      <code>{preview}</code><ChevronRight size={14}/>
    </button>
    {expanded && (args ? <pre aria-label={proposal ? '完整修改命令' : verify ? '完整检查命令' : '完整参数'}>{verify || proposal
      ? part.name + '(' + JSON.stringify(args, null, 2) + ')' : JSON.stringify(args, null, 2)}</pre> : <small>未记录完整参数</small>)}
  </div>;
}

function CreationCheckCall({ part }: { part: ProcessPart }) {
  const [open, setOpen] = useState(false);
  const call = <code>{part.name}(…)</code>;
  return <div className="artifact-edit-detail">
    <button type="button" className="artifact-edit-command" aria-label={part.name + ' 检查参数'}
      aria-expanded={open} onClick={() => setOpen(!open)}>{call}<small>{actionStatus[part.status]}</small><ChevronRight size={14}/></button>
    {open && <>{part.summary && <p>{part.summary}</p>}{part.check_plan &&
      <pre aria-label="检查参数">{JSON.stringify({checks: part.check_plan}, null, 2)}</pre>}{part.message && <p>{part.message}</p>}</>}
  </div>;
}

function ArtifactStatusIcon({ status }: { status: ProcessStatus }) {
  if (status === 'running') return <LoaderCircle className="ai-process-check-spinner" size={16} aria-hidden="true" />;
  if (status === 'succeeded') return <CircleCheck className="ai-process-check-passed" size={16} aria-hidden="true" />;
  if (status === 'failed') return <CircleAlert className="ai-process-check-failed" size={16} aria-hidden="true" />;
  return <PanelsTopLeft size={15} aria-hidden="true" />;
}

function ToolStep({ part, streaming, nested = false }: { part: ProcessPart; streaming: boolean; nested?: boolean }) {
  const active = streaming && part.status === 'running';
  const shortCall = part.name === 'artifact_read' || part.name === 'artifact_commit';
  const verify = part.name === 'artifact_verify';
  const combined = Boolean(part.edit_args?.checks || (part.name === 'artifact_propose' && part.call_args?.checks));
  const createCheck = (part.name === 'artifact_create' || part.name === 'artifact_repair') &&
    Boolean(part.check_plan || part.check_steps?.length || part.summary?.includes('开始执行作品检查'));
  const compactCheck = verify || combined || createCheck;
  const compact = shortCall || part.label === '读取交互内容运行说明';
  const shouldOpen = active && !compact;
  const [open, setOpen] = useState(shouldOpen);
  const [showDetail, setShowDetail] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const dialogRef = useRef<HTMLElement>(null);
  const checkListRef = useRef<HTMLOListElement>(null);
  const followChecks = useRef(true);
  const localKnowledge = part.name === 'search_knowledge_base' || part.name === 'read_knowledge_note';
  const knowledgeResult = localKnowledge ? part.result as KnowledgeToolResult | undefined : undefined;
  const result = localKnowledge ? undefined : part.result as SearchTrace | undefined;
  const count = knowledgeResult?.count ?? knowledgeResult?.references?.length ?? result?.items?.length ?? 0;
  const domains = [...new Set((result?.items ?? []).flatMap(item => { try { const url = new URL(item.url); return ['http:', 'https:'].includes(url.protocol) ? [url.hostname.replace(/^www\./, '')] : []; } catch { return []; } }))].slice(0, 3);
  const title = toolLabels[part.name ?? ''] ?? `执行工具：${part.name || '未知工具'}`;
  const searchTool = ['search_web', 'scrape_web', 'native_search'].includes(part.name ?? '');
  const elapsed = useElapsed(part, active);
  const toolStatus = part.status === 'running' && !streaming ? 'interrupted' : part.status;
  const status = actionStatus[toolStatus];
  const checkingArtifact = Boolean(part.check_steps?.length || part.summary?.includes('开始执行作品检查'));
  useLayoutEffect(() => { setOpen(shouldOpen); }, [part.id, shouldOpen]);
  useEffect(() => {
    if (!showDetail) return;
    dialogRef.current?.focus();
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') { setShowDetail(false); return; }
      if (event.key !== 'Tab' || !dialogRef.current) return;
      const elements = Array.from(dialogRef.current.querySelectorAll<HTMLElement>('a[href],button:not([disabled]),[tabindex]:not([tabindex="-1"])'));
      if (!elements.length) return;
      const first = elements[0], last = elements[elements.length - 1];
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
    };
    document.addEventListener('keydown', handleKey);
    return () => { document.removeEventListener('keydown', handleKey); triggerRef.current?.focus(); };
  }, [showDetail]);
  const action = artifactAction(part);
  useLayoutEffect(() => {
    const list = checkListRef.current;
    if (list && open && active && followChecks.current) list.scrollTop = list.scrollHeight;
  }, [part.check_steps, open, active]);
  if (action) {
    const checkList = !!part.check_steps?.length && <ol ref={checkListRef} className="ai-process-check-steps" onScroll={event => {
          const list = event.currentTarget;
          followChecks.current = list.scrollHeight - list.clientHeight - list.scrollTop < 16;
        }}>{part.check_steps.map((step, index) => {
          const rowNumber = step.index ?? index + 1;
          const spinning = active && (step.status === 'pending' || step.status === 'running');
          const mark = <span className="ai-process-check-mark" aria-hidden="true">{spinning ? <LoaderCircle className="ai-process-check-spinner" size={16} />
              : step.status === 'succeeded' ? <CircleCheck className="ai-process-check-passed" size={16} />
                : step.status === 'failed' ? <CircleAlert className="ai-process-check-failed" size={16} /> : <Circle size={16} />}</span>;
          const title = <strong>{rowNumber}. {checkLabels[step.op] || step.op}</strong>;
          const status = <span>{checkStatuses[step.status]}</span>;
          const details = <>
              {step.selector && <code>{step.selector}</code>}{step.relative_to && <code>相对 {step.relative_to}</code>}
              {step.value !== undefined && <span>{step.op === 'fill' ? '填写内容' : '预期值'}：{step.value}</span>}
              {step.start !== undefined && step.end !== undefined && <span>范围：{step.start}–{step.end}</span>}
              {step.feedback && <p role="alert">{step.feedback}</p>}
            </>;
          return <li key={`${rowNumber}-${step.op}`} data-status={step.status} className={compactCheck ? 'artifact-check-result' : undefined}>
            {compactCheck ? <details>
              <summary>{mark}{title}{status}<ChevronRight size={13} aria-hidden="true" /></summary>
              <div className="ai-process-check-copy"><code>{step.op}</code>{details}</div>
            </details> : <>{mark}<div className="ai-process-check-copy">
              <div className="ai-process-check-heading">{title}{status}</div>{details}
            </div></>}
          </li>;
        })}</ol>;
    const expandable = Boolean(verify || shortCall || part.edit_args || part.summary || part.message || part.check_steps?.length);
    const details = <div className="ai-process-tool-summary ai-process-tool-summary--artifact">
        {(createCheck || nested) ? <CreationCheckCall part={part}/> : shortCall || verify || (combined && part.name === 'artifact_propose') ? <ShortArtifactCall part={part}/> : part.name === 'artifact_edit' ? <ArtifactEditDetails part={part}/> : <p>实际工具：{part.name}</p>}
        {!compactCheck && checkingArtifact && <p>检查执行：本机隔离浏览器</p>}
        {!compactCheck && !shortCall && part.name !== 'artifact_edit' && part.summary && <p>{part.summary}</p>}
        {part.message && (!compactCheck || (part.status !== 'succeeded' && !part.check_steps?.some(step => step.status === 'failed' && step.feedback))
          || !part.check_steps?.length) && <p role={part.status === 'failed' ? 'alert' : undefined}>{part.message}</p>}
        {combined || createCheck ? <details className="ai-process-step artifact-inline-checks" open={active}>
          <summary className="ai-process-step-head">
            <ArtifactStatusIcon status={toolStatus} /><span>检查作品</span>
            <small>{status}</small><ChevronDown size={14} aria-hidden="true" />
          </summary>{checkList}
        </details> : checkList}
      </div>;
    if (nested) return details;
    return <div className="ai-process-step ai-process-tool">
      {expandable ? <button className="ai-process-step-head" type="button" aria-expanded={open} onClick={() => setOpen(value => !value)}>
        <ArtifactStatusIcon status={toolStatus} /><span>{action}</span><small>{status} · {formatDuration(elapsed)}</small>{open ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
      </button> : <div className="ai-process-step-head">
        <ArtifactStatusIcon status={toolStatus} /><span>{action}</span><small>{status} · {formatDuration(elapsed)}</small>
      </div>}
      {open && expandable && details}
    </div>;
  }
  return <div className="ai-process-step ai-process-tool">
    <button className="ai-process-step-head" type="button" aria-expanded={open} onClick={() => setOpen(value => !value)}>
      {localKnowledge ? <BookOpen size={15} aria-hidden="true" /> : searchTool ? <Search size={15} aria-hidden="true" /> : <PanelsTopLeft size={15} aria-hidden="true" />}<span>{title}{part.query ? `：${part.query}` : ''}</span><small>{searchTool && part.status === 'succeeded' ? `${count} 条来源 · ${formatDuration(elapsed)}` : `${status} · ${formatDuration(elapsed)}`}</small>{open ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
    </button>
    {open && <div className="ai-process-tool-summary">
      <span>工具：{part.name}</span>
      {part.service_name && <span>{part.service_name}</span>}
      {part.url && <span className="ai-process-tool-url">{part.url}</span>}
      {result?.answer && <p>{result.answer}</p>}
      {part.message && <p>{part.message}</p>}
      {knowledgeResult && <>
        <p>本地只读检索；本次实际读取的保存证据可在回答资料范围中回看。</p>
        {knowledgeResult.references?.map((reference, index) => <p key={`${reference.version_id}:${index}`}>{reference.marker ? `${reference.marker} · ` : ''}第 {reference.start_line}–{reference.end_line} 行 · 内容指纹 {reference.sha256.slice(0, 12)}…</p>)}
        {knowledgeResult.has_more && <p>还有更多可读取内容，本次没有自动读取全部笔记。</p>}
        {(knowledgeResult.complete === false || Boolean(knowledgeResult.unreadable_count)) && <p role="status">部分文件或目录未能读取，本次结果可能不完整。</p>}
      </>}
      {!!domains.length && <div className="ai-process-domains">{domains.map(domain => <span key={domain}><Globe2 size={12} />{domain}</span>)}{count > domains.length && <span>+{count - domains.length}</span>}</div>}
      {result && result.status === 'succeeded' && <button ref={triggerRef} type="button" className="ai-process-detail-trigger" onClick={() => setShowDetail(true)}>查看来源与检索过程 <ExternalLink size={13} /></button>}
    </div>}
    {showDetail && result && <DialogPortal><div className="ai-process-detail-backdrop" onMouseDown={event => { if (event.target === event.currentTarget) setShowDetail(false); }}><section ref={dialogRef} tabIndex={-1} className="ai-process-detail" role="dialog" aria-modal="true" aria-label="联网搜索详情"><header><h2>{title}详情</h2><button type="button" className="icon-button" aria-label="关闭搜索详情" onClick={() => setShowDetail(false)}><X size={18} /></button></header><SearchResults trace={result} expanded showSuggestions={false} /></section></div></DialogPortal>}
  </div>;
}

const checkLabels: Record<string, string> = { visible: '可见性', text: '核对文字', click: '点击控件', fill: '填写控件', absent: '元素不存在', value: '核对控件值', state: '核对保存状态', reload: '刷新', horizontal_span: '横向布局' };
const checkStatuses: Record<NonNullable<ProcessPart['check_steps']>[number]['status'], string> = { pending: '待检查', running: '进行中', succeeded: '已通过', failed: '未通过', not_run: '未执行', interrupted: '未完成' };

function CreationStep({ source, tool, streaming }: { source: ProcessPart; tool?: ProcessPart; streaming: boolean }) {
  const active = streaming && (!tool || tool.status === 'running');
  const openByDefault = active || tool?.status === 'failed' || source.status === 'failed';
  const [open, setOpen] = useState(openByDefault);
  useLayoutEffect(() => setOpen(openByDefault), [openByDefault]);
  const status = active ? 'running' : tool?.status ?? (source.status === 'succeeded' ? 'interrupted' : source.status);
  return <div className="ai-process-step ai-process-tool artifact-creation-step">
    <button className="ai-process-step-head" type="button" aria-expanded={open} onClick={() => setOpen(!open)}>
      <ArtifactStatusIcon status={status}/><span>{tool?.label || source.label || '制作交互内容'}</span>
      <small>{actionStatus[status]}</small>{open ? <ChevronUp size={14}/> : <ChevronDown size={14}/>}
    </button>
    {open && <div className="artifact-creation-children">
      <ReasoningStep part={source} streaming={streaming && !tool}/>
      {tool && <ToolStep part={tool} streaming={streaming} nested/>}
    </div>}
  </div>;
}

function creationLinks(parts: ProcessPart[]) {
  const calls = new Map(parts.filter(p => p.type === 'tool' && p.name === 'artifact_create' && p.code_ref)
    .map(p => [p.code_ref, p]));
  // v46 stored the preview before the tool without an explicit link. Only
  // pair a solitary adjacent preview and creation, never a batch or guide.
  const paired = new Map<string, ProcessPart>();
  parts.forEach((p, index) => {
    if (p.type !== 'code') return;
    const next = parts[index + 1];
    const legacy = !p.name && parts[index - 1]?.type !== 'code' && next?.type === 'tool'
      && next.name === 'artifact_create' && !next.code_ref && artifactAction(next) !== '读取交互内容运行说明'
      && parts[index + 2]?.type !== 'tool';
    const call = calls.get(p.call_id) ?? (legacy ? next : undefined);
    if (call) paired.set(p.id, call);
  });
  return {paired, nested:new Set(Array.from(paired.values(), p => p.id))};
}
function ThinkingGroup({ parts, streaming }: { parts: ProcessPart[]; streaming: boolean }) {
  const {paired,nested} = creationLinks(parts);
  return <div className="ai-process-group" aria-label="思考与工具调用过程">
    <div className="ai-process-timeline">{parts.map(part => {
      if (nested.has(part.id)) return null;
      if (part.type === 'code' && (part.name === 'artifact_create' || paired.has(part.id)))
        return <CreationStep key={part.id} source={part} tool={paired.get(part.id)} streaming={streaming}/>;
      if (part.type === 'activity') return <ModelActivityStep key={part.id} part={part} streaming={streaming}/>;
      if (part.type === 'reasoning' || part.type === 'code') return <ReasoningStep key={part.id} part={part} streaming={streaming}/>;
      return <ToolStep key={part.id} part={part} streaming={streaming}/>;
    })}</div>
  </div>;
}

function processBlocks(parts: ProcessPart[]) {
  const blocks: Array<{ type: 'thinking'; parts: ProcessPart[] } | { type: 'text'; part: ProcessPart } | { type: 'chart'; part: ProcessPart }> = [];
  for (const part of parts) {
    if (part.type === 'text') blocks.push({ type: 'text', part });
    else {
      const last = blocks.at(-1);
      if (last?.type === 'thinking') last.parts.push(part);
      else blocks.push({ type: 'thinking', parts: [part] });
      if (part.name==='chart_display' && part.status==='succeeded' && part.chart) blocks.push({type:'chart',part});
    }
  }
  return blocks;
}

function RoomThinking({ model, active, parts, failed, traceStartedAt, traceElapsedMs, nextStartedAt }: {
  model?:string | null; active:boolean; parts:ProcessPart[]; failed?:boolean;
  traceStartedAt?:string; traceElapsedMs?:number; nextStartedAt?:string;
}) {
  const [early, setEarly] = useState(false);
  const {paired,nested} = creationLinks(parts);
  const rows = parts.filter(p => !nested.has(p.id));
  const running = active ? parts.slice().reverse().find(p => p.status==='running') : undefined;
  const thinking = running?.type==='reasoning';
  const start = Date.parse(traceStartedAt ?? '');
  const end = Date.parse(nextStartedAt || parts.at(-1)?.finished_at || '');
  const recorded = traceElapsedMs ?? 0;
  const duration = active
    ? Math.max(recorded, Number.isFinite(start) ? Date.now() - start : 0)
    : Number.isFinite(end - start) ? Math.max(0, end - start) : recorded;
  const elapsed = useElapsed({id:'room-process', duration_ms:duration}, active);
  const visible = early?rows:rows.slice(-2);
  const phase = !active?'done':running?.type==='tool'||running?.type==='code'?'tool':thinking?'thinking':'waiting';
  return <StudyProcessHead model={model} failed={failed} phase={phase} time={active || traceElapsedMs !== undefined ? elapsed : undefined}>
    {rows.length>2 && <button type="button" className="study-early-toggle" aria-expanded={early} onClick={() => setEarly(!early)}>
      <ChevronDown size={13}/>{early?'收起':'展开'}前 {rows.length-2} 步</button>}
    <div className="study-visible-steps">{visible.map(p => {
      if (p.type==='reasoning') return <StudyThought key={p.id} model={model} part={p} active={p===running} elapsed={p.started_at ? p.duration_ms : undefined}/>;
      if (p.type==='code' || artifactAction(p) || p.type==='activity') {
        return <div key={p.id} className="study-step study-artifact-step">{p.type==='activity' ? <ModelActivityStep part={p} streaming={active}/>
          : p.type==='code' && (p.name==='artifact_create' || paired.has(p.id)) ? <CreationStep source={p} tool={paired.get(p.id)} streaming={active}/>
          : p.type==='code' ? <ReasoningStep part={p} streaming={active}/> : <ToolStep part={p} streaming={active}/>}</div>;
      }
      const knowledge = p.name==='search_knowledge_base'||p.name==='read_knowledge_note' ? p.result as KnowledgeToolResult : undefined;
      const detail = knowledge && <div>
        <p>读到 {knowledge.count ?? knowledge.references?.length ?? 0} 条资料</p>
        {knowledge.references?.map((r,i) => <p key={i}>{r.marker && r.marker+' · '}第 {r.start_line}–{r.end_line} 行 · {r.sha256.slice(0,12)}…</p>)}
        {knowledge.has_more && <p>还有更多可读取的内容。</p>}
        {(knowledge.complete===false || Boolean(knowledge.unreadable_count)) && <p>部分资料未能读取。</p>}</div>;
      return <StudyTool key={p.id} part={p} active={active && p.status==='running'} detail={detail}/>;
    })}</div>
  </StudyProcessHead>;
}

function AssistantResponse({ scene, model, trace, content, reasoningContent, searchTrace, streaming, unsuccessful }: {
  scene?: boolean; model?: string | null;
  trace?: GenerationTrace | null; content: string; reasoningContent?: string | null;
  searchTrace?: SearchTrace | null; streaming: boolean; unsuccessful?: boolean;
}) {
  const completed = !streaming && (trace ? trace.status === 'succeeded' : searchTrace?.status !== 'failed');
  const [expanded, setExpanded] = useState(!completed);
  useEffect(() => { setExpanded(!completed); }, [completed, trace?.started_at]);
  // Waiting belongs in the live overview; keep explicit errors in the ordered steps.
  const hasTrace = trace?.version === 1 && Boolean(trace.parts.length);
  const parts = trace?.parts.filter(part => {
    if (part.type === 'activity') return Boolean(part.message || part.label !== '模型调用');
    // Older clients recorded search permission as a running tool before the provider chose to search.
    if (part.name==='native_search' && !part.call_id && searchTrace?.status==='not_used') return false;
    return true;
  }) ?? [];
  const steps = parts.filter(part => part.type !== 'text');
  const actualSearch = searchTrace && searchTrace.mode !== 'off' && !['off','not_used','queued'].includes(searchTrace.status)
    && Boolean(searchTrace.status === 'succeeded' || searchTrace.items?.length || searchTrace.requests?.length || searchTrace.query);
  const stepCount = hasTrace ? steps.length : Number(Boolean(reasoningContent)) + Number(Boolean(actualSearch));
  const last = trace?.parts.at(-1);
  const liveLabel = last?.type === 'tool' ? (artifactAction(last) || toolLabels[last.name ?? ''] || '正在执行工具')
    : last?.type === 'code' ? '正在编写作品代码'
    : last?.type === 'reasoning' || (!hasTrace && reasoningContent) ? '正在思考'
    : last?.type === 'text' ? '正在回复' : '等待回复';
  if (scene) {
    const failed = unsuccessful || !!trace && ['failed','interrupted','canceled'].includes(trace.status);
    const legacy: ProcessPart[] = [];
    if (!hasTrace && reasoningContent) legacy.push({ id:'legacy-thinking', type:'reasoning', text:reasoningContent,
      status:streaming&&!content&&!actualSearch?'running':'succeeded', started_at:'', duration_ms:0 });
    const oldRequests = !hasTrace && actualSearch && (searchTrace.requests?.length ?? 0)>1 ? searchTrace.requests : undefined;
    for (const [index,request] of (oldRequests ?? []).entries()) {
      legacy.push({ id:'legacy-request-'+index, type:'tool', name:request.action==='search'?'search_web':'scrape_web',
        query:request.query, url:request.url, message:request.message, started_at:'', duration_ms:0,
        status:request.status==='failed'?'failed':request.status==='running'?'running':'succeeded' });
    }
    if (!hasTrace && actualSearch && !oldRequests) legacy.push({ id:'legacy-search', type:'tool',
      name:searchTrace.mode==='native'?'native_search':'search_web', query:searchTrace.query, result:searchTrace,
      status:searchTrace.status==='failed'?'failed':searchTrace.status==='running'?'running':'succeeded', started_at:'', duration_ms:0 });
    const timeline = hasTrace ? parts : legacy;
    if (actualSearch && searchTrace.items?.length) {
      const assigned = new Set(timeline.flatMap(p => p.result && 'items' in p.result ? p.result.items?.map(i => i.url) ?? [] : []));
      const extra = searchTrace.items.filter(hit => !assigned.has(hit.url));
      if (extra.length) {
        const step = [...timeline].reverse().find(p => p.type === 'tool' && ['native_search','search_web','scrape_web'].includes(p.name ?? ''));
        if (step) {
          const previous = step.result as SearchTrace | undefined;
          timeline[timeline.indexOf(step)] = {...step, result:{...searchTrace, ...previous, items:[...previous?.items ?? [], ...extra]}};
        } else {
          const firstText = timeline.findIndex(p => p.type === 'text');
          timeline.splice(firstText < 0 ? timeline.length : firstText, 0, {id:'search-sources', type:'tool',
            name:searchTrace.mode === 'native' ? 'native_search' : 'search_web', result:searchTrace,
            status:'succeeded', started_at:'', duration_ms:0});
        }
      }
    }
    const blocks = processBlocks(timeline);
    const nextStart = (index:number) => {
      const next = blocks[index + 1];
      return next?.type === 'text' ? next.part.started_at : undefined;
    };
    const hasText = blocks.some(block => block.type === 'text' && block.part.text);
    const fallbackText = !hasText && Boolean(content);
    const live = streaming && !failed;
    const timing = {traceStartedAt:trace?.started_at, traceElapsedMs:trace?.elapsed_ms};
    return <div className="ai-assistant-response room-response">
      {!blocks.length && live && !content && <RoomThinking key="block-0" model={model} active parts={[]} {...timing}/>}
      {blocks.map((block, index) => block.type === 'text'
        ? block.part.text && <StudyAnswerMarkdown key={block.part.id} text={block.part.text} live={live && index === blocks.length - 1}/>
        : block.type==='chart' ? <StudyChart key={'chart-'+block.part.id} data={block.part.chart!}/>
        : <RoomThinking key={'block-'+index} model={model} parts={block.parts} failed={failed} {...timing}
            nextStartedAt={nextStart(index)}
            active={live && (!trace || trace.status === 'running') && index === blocks.length - 1 && !fallbackText}/>)}
      {fallbackText && <StudyAnswerMarkdown text={content} live={live}/>}
      {trace?.parts.flatMap(part => part.type === 'tool' && part.result && 'search_suggestions_html' in part.result && part.result.search_suggestions_html
        ? [<SearchSuggestions key={part.id} html={part.result.search_suggestions_html}/>] : [])}
      {!hasTrace && actualSearch && <SearchSuggestions html={searchTrace.search_suggestions_html}/>}
    </div>;
  }
  const overview = (stepCount > 0 || streaming) && <button className={`ai-process-overview${streaming ? ' is-running' : ''}`} type="button" aria-expanded={expanded} onClick={() => setExpanded(value => !value)}>
    <Sparkles size={16} aria-hidden="true" /><span>{streaming ? liveLabel : '思考与工具'}</span>
    <small>{!streaming && `${stepCount} 个步骤`}{streaming && (!trace || trace.status === 'running') ? <LiveTotal elapsed={trace?.elapsed_ms ?? 0} /> : trace && `${!streaming ? ' · ' : ''}${formatDuration(trace.elapsed_ms)}`}</small>
    {expanded ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
  </button>;
  if (trace?.version === 1 && trace.parts.length) {
    const hasText = trace.parts.some(part => part.type === 'text');
    return <div className="ai-assistant-response">{overview}{processBlocks(parts).map(block => block.type === 'thinking'
      ? expanded && <ThinkingGroup key={`group-${block.parts[0].id}`} parts={block.parts} streaming={streaming} />
      : block.type==='chart' ? <StudyChart key={'chart-'+block.part.id} data={block.part.chart!}/>
      : block.part.text && <div key={block.part.id} className="ai-message-content ai-markdown"><LearningMarkdown>{block.part.text}</LearningMarkdown></div>)}
      {!hasText && content && <div className="ai-message-content ai-markdown"><LearningMarkdown>{content}</LearningMarkdown></div>}
      {trace.parts.filter(part => part.type === 'tool' && part.result && 'search_suggestions_html' in part.result && part.result.search_suggestions_html).map(part => <SearchSuggestions key={`suggestions-${part.id}`} html={(part.result as SearchTrace).search_suggestions_html} />)}
      {streaming && <ThinkingIndicator />}
    </div>;
  }
  return <div className="ai-assistant-response">
    {overview}
    {expanded && (reasoningContent || actualSearch) && <div className="ai-process-group" aria-label="思考与工具调用过程">
      {reasoningContent && <details className="ai-process-legacy-reasoning" open={streaming && !content}><summary>{streaming && !content ? '思考中' : '已思考'}</summary><StreamingText text={reasoningContent} active={streaming && !content} label="思考内容" /></details>}
      {actualSearch && <details className="ai-process-legacy-search" open={streaming && searchTrace.status === 'running'}><summary>{searchTrace.status === 'running' ? '正在搜索' : searchTrace.status === 'failed' ? '搜索失败' : '已搜索'}{searchTrace.query ? `：${searchTrace.query}` : ''}</summary><SearchResults trace={searchTrace} expanded showSuggestions={false} /></details>}
    </div>}
    {content && <div className="ai-message-content ai-markdown"><LearningMarkdown>{content}</LearningMarkdown></div>}
    {actualSearch && <SearchSuggestions html={searchTrace.search_suggestions_html} />}
    {streaming && <ThinkingIndicator />}
  </div>;
}

function ThinkingIndicator() {
  return <div className="ai-thinking-indicator" role="status" aria-label="正在生成回答"><i /><i /><i /></div>;
}

export default memo(AssistantResponse);
