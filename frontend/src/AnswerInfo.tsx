import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react';
import { CircleAlert } from 'lucide-react';
import type { ModelRunConfig, ModelSource } from './api';
import type { GenerationTrace } from './AssistantResponse';
import { reasoningLabel } from './ReasoningControl';
import { getPreferences, type UserPreferences } from './preferences';
import DialogPortal from './DialogPortal';
import useChatPopover from './useChatPopover';
import './styles/chat-controls.css';

const MetricsContext = createContext(false);
export function AnswerMetricsProvider({ children }: { children: ReactNode }) {
  const [shown, setShown] = useState(false);
  useEffect(() => {
    let active = true;
    void getPreferences().then(value => { if (active) setShown(Boolean(value.show_answer_metrics)); }).catch(() => {});
    const update = (event: Event) => setShown(Boolean((event as CustomEvent<UserPreferences>).detail.show_answer_metrics));
    window.addEventListener('nautilus:preferences-changed', update);
    return () => { active = false; window.removeEventListener('nautilus:preferences-changed', update); };
  }, []);
  return <MetricsContext.Provider value={shown}>{children}</MetricsContext.Provider>;
}
const sourceLabels: Record<ModelSource['kind'], string> = { global: '全局默认', plan: '计划', task: '任务', conversation: '当前对话', discussion: '当前对话', run: '仅本次', model: '模型配置' };
function source(value?: ModelSource | null) { return value ? `来自${sourceLabels[value.kind]}` : ''; }
function metrics(trace?: GenerationTrace | null) {
  const usage = trace?.usage;
  const duration = usage?.generation_ms ?? trace?.elapsed_ms;
  const count = (value?: number | null) => value == null ? '—' : value.toLocaleString();
  const speed = usage?.output_tokens != null && usage.generation_ms > 0 ? (usage.output_tokens * 1000 / usage.generation_ms).toFixed(1) : '—';
  return [
    ['输入', `${count(usage?.input_tokens)} token`, `cached ${count(usage?.cached_tokens)}`],
    ['输出', `${count(usage?.output_tokens)} token`, ''],
    ['速度', `${speed} token/s`, ''],
    ['生成时长', duration == null ? '—' : `${(duration / 1000).toFixed(1)} 秒`, ''],
  ];
}
export function AnswerMetrics({ trace }: { trace?: GenerationTrace | null }) {
  const shown = useContext(MetricsContext);
  if (!shown || !trace || trace.status === 'running') return null;
  return <div className="answer-metrics-footer" aria-label="回答生成信息">{metrics(trace).map(([label, value, extra]) => <span key={label}>{label} {value}{extra && <span> · {extra}</span>}</span>)}</div>;
}
export default function AnswerInfo({ config, trace }: { config?: ModelRunConfig | null; trace?: GenerationTrace | null }) {
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null), panel = useRef<HTMLElement>(null);
  const close = useCallback(() => setOpen(false), []);
  const position = useChatPopover(open, trigger, panel, close);
  useEffect(() => setOpen(false), [config, trace?.started_at]);
  if (!config && !trace) return null;
  return <>
    <button ref={trigger} type="button" className="icon-button answer-info-trigger" aria-label="模型配置信息" title="模型配置信息" aria-expanded={open} aria-haspopup="dialog" onClick={() => setOpen(value => !value)}><CircleAlert size={18}/></button>
    {open && <DialogPortal><section ref={panel} tabIndex={-1} className="answer-info-popover chat-light-panel" role="dialog" aria-label="模型配置信息" style={position}>
      <div className="answer-config-rows">
        <div><span>{[config?.provider_display_name, config?.model_display_name ?? config?.model_id].filter(Boolean).join(' · ') || '未记录模型'}</span><small>{source(config?.sources?.model)}</small></div>
        {config?.reasoning && <div><span>思考 {reasoningLabel(config.reasoning)}</span><small>{source(config.sources?.reasoning)}</small></div>}
        {config?.persona && <div><span>人格：{config.persona.name} · 第{config.persona.version}版</span></div>}
      </div>
      <dl className="answer-generation-metrics">{metrics(trace).map(([label, value, extra]) => <div key={label}><dt>{label}</dt><dd>{value}{extra && <small>{extra}</small>}</dd></div>)}</dl>
      {config?.reasoning_parameters && Object.keys(config.reasoning_parameters).length > 0 && <details className="answer-parameters"><summary>思考请求参数</summary><pre>{JSON.stringify(config.reasoning_parameters, null, 2)}</pre></details>}
    </section></DialogPortal>}
  </>;
}
