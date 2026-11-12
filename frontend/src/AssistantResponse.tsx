import { useEffect, useRef, useState } from 'react';
import { BookOpen, PanelsTopLeft, ChevronDown, ChevronUp, Clock3, ExternalLink, Globe2, Search, X } from 'lucide-react';
import LearningMarkdown from './LearningMarkdown';
import SearchResults, { SearchSuggestions, type SearchTrace } from './SearchResults';
import DialogPortal from './DialogPortal';
import type { KnowledgeReference } from './api';

type ProcessStatus = 'running' | 'succeeded' | 'failed' | 'canceled' | 'interrupted';
export type ProcessPart = {
  id: string; type: 'activity' | 'reasoning' | 'text' | 'tool'; status: ProcessStatus;
  started_at: string; finished_at?: string; duration_ms: number;
  text?: string; label?: string; call_id?: string; name?: string; query?: string; url?: string; summary?: string;
  service_name?: string; result?: SearchTrace | KnowledgeToolResult; message?: string;
  check_steps?: Array<{ op: string; status: 'running' | 'succeeded' | 'failed' | 'not_run'; selector?: string; relative_to?: string; value?: string; start?: number; end?: number; feedback?: string }>;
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

function useElapsed(part: ProcessPart, active: boolean) {
  const [receivedAt, setReceivedAt] = useState(() => performance.now());
  const [now, setNow] = useState(() => performance.now());
  useEffect(() => { setReceivedAt(performance.now()); }, [part.id, part.duration_ms]);
  useEffect(() => {
    if (!active) return;
    const timer = window.setInterval(() => setNow(performance.now()), 100);
    return () => window.clearInterval(timer);
  }, [active]);
  return active ? part.duration_ms + Math.max(0, now - receivedAt) : part.duration_ms;
}

function ReasoningStep({ part, streaming, traceStatus }: { part: ProcessPart; streaming: boolean; traceStatus: ProcessStatus }) {
  const active = part.status === 'running' && streaming;
  const shouldOpen = active || traceStatus !== 'succeeded';
  const [open, setOpen] = useState(shouldOpen);
  const elapsed = useElapsed(part, active);
  const label = active ? '思考中' : part.status === 'failed' ? '思考失败' : part.status === 'canceled' ? '思考已取消' : part.status === 'interrupted' || part.status === 'running' ? '思考已中断' : '已思考';
  useEffect(() => { setOpen(shouldOpen); }, [shouldOpen, part.id]);
  return <div className="ai-process-step ai-process-reasoning">
    <button className="ai-process-step-head" type="button" aria-expanded={open} onClick={() => setOpen(value => !value)}>
      <Clock3 size={15} aria-hidden="true" /><span>{label}</span><small>{formatDuration(elapsed)}</small>{open ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
    </button>
    {open && part.text && <div className={`ai-process-reasoning-text${active ? ' is-preview' : ''}`}>{part.text}</div>}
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
  harness_recall: '取回先前的结果', artifact_repair: '修正新作品', artifact_inspect: '检查原作品', artifact_edit: '局部修改作品',
  artifact_read: '读取原作品', artifact_create: '创作新作品', artifact_propose: '准备修改稿', artifact_verify: '检查作品', artifact_commit: '选定作品版本',
};
const actionStatus: Record<ProcessStatus, string> = {
  running: '进行中', succeeded: '已完成', failed: '失败', canceled: '已取消', interrupted: '已中断',
};

const toolLabels: Record<string, string> = {
  search_web: '联网搜索', scrape_web: '读取网页', native_search: '模型内置搜索',
  search_knowledge_base: '检索本地知识库', read_knowledge_note: '读取知识库笔记',
  harness_recall: '取回先前结果', artifact_diagnosis: '检查原作品', artifact_verdict: '核对作品修改',
};

function ToolStep({ part, streaming, onExpandGroup }: { part: ProcessPart; streaming: boolean; onExpandGroup: () => void }) {
  const [open, setOpen] = useState(true);
  const [showDetail, setShowDetail] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const dialogRef = useRef<HTMLElement>(null);
  const localKnowledge = part.name === 'search_knowledge_base' || part.name === 'read_knowledge_note';
  const knowledgeResult = localKnowledge ? part.result as KnowledgeToolResult | undefined : undefined;
  const result = localKnowledge ? undefined : part.result as SearchTrace | undefined;
  const count = knowledgeResult?.count ?? knowledgeResult?.references?.length ?? result?.items?.length ?? 0;
  const domains = [...new Set((result?.items ?? []).flatMap(item => { try { const url = new URL(item.url); return ['http:', 'https:'].includes(url.protocol) ? [url.hostname.replace(/^www\./, '')] : []; } catch { return []; } }))].slice(0, 3);
  const title = toolLabels[part.name ?? ''] ?? `执行工具：${part.name || '未知工具'}`;
  const searchTool = ['search_web', 'scrape_web', 'native_search'].includes(part.name ?? '');
  const active = part.status === 'running' && streaming;
  const elapsed = useElapsed(part, active);
  const status = active ? '进行中' : actionStatus[part.status];
  useEffect(() => {
    if (part.status === 'failed' || part.status === 'canceled' || part.status === 'interrupted') setOpen(true);
  }, [part.id, part.status]);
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
  const action = part.name && artifactActions[part.name];
  if (action) {
    const expandable = Boolean(part.summary || part.message);
    return <div className="ai-process-step ai-process-tool">
      {expandable ? <button className="ai-process-step-head" type="button" aria-expanded={open} onClick={() => { onExpandGroup(); setOpen(value => !value); }}>
        <PanelsTopLeft size={15} aria-hidden="true" /><span>{action}</span><small>{status} · {formatDuration(elapsed)}</small>{open ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
      </button> : <div className="ai-process-step-head">
        <PanelsTopLeft size={15} aria-hidden="true" /><span>{action}</span><small>{status} · {formatDuration(elapsed)}</small>
      </div>}
      {open && expandable && <div className="ai-process-tool-summary ai-process-tool-summary--artifact">
        <p>工具：{part.name}</p>
        {part.summary && <p>{part.summary}</p>}
        {part.message && <p role={part.status === 'failed' ? 'alert' : undefined}>{part.message}</p>}
        {!!part.check_steps?.length && <ol className="ai-process-check-steps">{part.check_steps.map((step, index) => <li key={`${step.op}-${index}`} data-status={step.status}>
          <strong>{index + 1}. {checkLabels[step.op] || step.op}</strong><span>{checkStatuses[step.status]}</span>
          {step.selector && <code>{step.selector}</code>}{step.relative_to && <code>相对 {step.relative_to}</code>}
          {step.value !== undefined && <span>预期/输入：{step.value}</span>}
          {step.start !== undefined && step.end !== undefined && <span>范围：{step.start}–{step.end}</span>}
          {step.feedback && <p role="alert">{step.feedback}</p>}
        </li>)}</ol>}
      </div>}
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
      {result && result.status === 'succeeded' && <button ref={triggerRef} type="button" className="ai-process-detail-trigger" onClick={() => { onExpandGroup(); setShowDetail(true); }}>查看来源与检索过程 <ExternalLink size={13} /></button>}
    </div>}
    {showDetail && result && <DialogPortal><div className="ai-process-detail-backdrop" onMouseDown={event => { if (event.target === event.currentTarget) setShowDetail(false); }}><section ref={dialogRef} tabIndex={-1} className="ai-process-detail" role="dialog" aria-modal="true" aria-label="联网搜索详情"><header><h2>{title}详情</h2><button type="button" className="icon-button" aria-label="关闭搜索详情" onClick={() => setShowDetail(false)}><X size={18} /></button></header><SearchResults trace={result} expanded showSuggestions={false} /></section></div></DialogPortal>}
  </div>;
}

const checkLabels: Record<string, string> = { visible: '可见性', text: '文字', click: '点击', fill: '输入', absent: '元素不存在', value: '输入值', state: '界面状态', reload: '刷新', horizontal_span: '横向布局' };
const checkStatuses: Record<NonNullable<ProcessPart['check_steps']>[number]['status'], string> = { running: '进行中', succeeded: '已通过', failed: '失败', not_run: '未执行' };

function ThinkingGroup({ parts, streaming, traceStatus }: { parts: ProcessPart[]; streaming: boolean; traceStatus: ProcessStatus }) {
  const [expanded, setExpanded] = useState(false);
  const collapsible = parts.length > 2 && !streaming && traceStatus === 'succeeded';
  const visible = collapsible && !expanded ? parts.slice(-2) : parts;
  return <div className="ai-process-group" aria-label="思考与工具调用过程">
    {collapsible && <button className="ai-process-more" type="button" onClick={() => setExpanded(value => !value)}>{expanded ? '收起较早步骤' : `展开较早的 ${parts.length - 2} 个步骤`}{expanded ? <ChevronUp size={14} /> : <ChevronDown size={14} />}</button>}
    <div className="ai-process-timeline">{visible.map(part => part.type === 'activity' ? <ModelActivityStep key={part.id} part={part} streaming={streaming} /> : part.type === 'reasoning' ? <ReasoningStep key={part.id} part={part} streaming={streaming} traceStatus={traceStatus} /> : <ToolStep key={part.id} part={part} streaming={streaming} onExpandGroup={() => setExpanded(true)} />)}</div>
  </div>;
}

function processBlocks(parts: ProcessPart[]) {
  const blocks: Array<{ type: 'thinking'; parts: ProcessPart[] } | { type: 'text'; part: ProcessPart }> = [];
  for (const part of parts) {
    if (part.type === 'text') blocks.push({ type: 'text', part });
    else {
      const last = blocks.at(-1);
      if (last?.type === 'thinking') last.parts.push(part);
      else blocks.push({ type: 'thinking', parts: [part] });
    }
  }
  return blocks;
}

export default function AssistantResponse({ trace, content, reasoningContent, searchTrace, streaming }: {
  trace?: GenerationTrace | null; content: string; reasoningContent?: string | null;
  searchTrace?: SearchTrace | null; streaming: boolean;
}) {
  if (trace?.version === 1 && trace.parts.length) {
    const hasText = trace.parts.some(part => part.type === 'text');
    return <div className="ai-assistant-response">{processBlocks(trace.parts).map(block => block.type === 'thinking'
      ? <ThinkingGroup key={`group-${block.parts[0].id}`} parts={block.parts} streaming={streaming} traceStatus={trace.status} />
      : block.part.text && <div key={block.part.id} className="ai-message-content ai-markdown"><LearningMarkdown>{block.part.text}</LearningMarkdown></div>)}
      {!hasText && content && <div className="ai-message-content ai-markdown"><LearningMarkdown>{content}</LearningMarkdown></div>}
      {!hasText && !content && streaming && <ThinkingIndicator />}
      {trace.parts.filter(part => part.type === 'tool' && part.result && 'search_suggestions_html' in part.result && part.result.search_suggestions_html).map(part => <SearchSuggestions key={`suggestions-${part.id}`} html={(part.result as SearchTrace).search_suggestions_html} />)}
    </div>;
  }
  const actualSearch = searchTrace && searchTrace.mode !== 'off' && !['off', 'not_used', 'queued'].includes(searchTrace.status);
  return <div className="ai-assistant-response">
    {(reasoningContent || actualSearch) && <div className="ai-process-group" aria-label="思考与工具调用过程">
      {reasoningContent && <details className="ai-process-legacy-reasoning" open={streaming}><summary>{streaming ? '思考中' : '已思考'}</summary><pre>{reasoningContent}</pre></details>}
      {actualSearch && <details className="ai-process-legacy-search"><summary>{searchTrace.status === 'running' ? '正在搜索' : searchTrace.status === 'failed' ? '搜索失败' : '已搜索'}{searchTrace.query ? `：${searchTrace.query}` : ''}</summary><SearchResults trace={searchTrace} expanded showSuggestions={false} /></details>}
    </div>}
    {content ? <div className="ai-message-content ai-markdown"><LearningMarkdown>{content}</LearningMarkdown></div> : streaming && <ThinkingIndicator />}
    {actualSearch && <SearchSuggestions html={searchTrace.search_suggestions_html} />}
  </div>;
}

function ThinkingIndicator() {
  return <div className="ai-thinking-indicator" role="status" aria-label="正在思考"><i /><i /><i /></div>;
}
