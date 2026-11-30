import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react';
import { CircleAlert } from 'lucide-react';
import type { ModelRunConfig } from './api';
import type { GenerationTrace } from './AssistantResponse';
import { reasoningLabel } from './ReasoningControl';
import { getPreferences, type UserPreferences } from './preferences';
import DialogPortal from './DialogPortal';
import useChatPopover from './useChatPopover';
import './styles/chat-controls.css';
import './styles/study-process.css';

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
function metrics(trace?: GenerationTrace | null) {
  const usage = trace?.usage;
  const duration = usage?.generation_ms ?? trace?.elapsed_ms;
  const count = (value?: number | null) => value == null ? '—' : value.toLocaleString();
  const speed = usage?.output_tokens != null && usage.generation_ms > 0 ? (usage.output_tokens * 1000 / usage.generation_ms).toFixed(1) : '—';
  return [
    ['输入（缓存）', `${count(usage?.input_tokens)}（${count(usage?.cached_tokens)}）`, 'token'],
    ['输出', count(usage?.output_tokens), 'token'],
    ['速度', speed, 'token/s'],
    ['生成时长', duration == null ? '—' : (duration / 1000).toFixed(2), '秒'],
  ];
}
export function AnswerMetrics({ trace }: { trace?: GenerationTrace | null }) {
  const shown = useContext(MetricsContext);
  if (!shown || !trace || trace.status === 'running') return null;
  return <div className="answer-metrics-footer" aria-label="回答生成信息">{metrics(trace).map(([label, value, extra]) => <span key={label}>{label} {value}{extra && <span> {extra}</span>}</span>)}</div>;
}
export default function AnswerInfo({ config, trace }: { config?: ModelRunConfig | null; trace?: GenerationTrace | null }) {
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null), panel = useRef<HTMLElement>(null);
  const close = useCallback(() => setOpen(false), []);
  const position = useChatPopover(open, trigger, panel, close);
  useEffect(() => setOpen(false), [config?.model_id, trace?.started_at]);
  if (!config && !trace) return null;
  return <>
    <button ref={trigger} type="button" className="icon-button answer-info-trigger" aria-label="回答信息" title="回答信息" aria-expanded={open} aria-haspopup="dialog" onClick={() => setOpen(value => !value)}><CircleAlert size={18}/></button>
    {open && <DialogPortal><section ref={panel} tabIndex={-1} className="answer-info-popover study-answer-receipt chat-light-panel" role="dialog" aria-label="回答信息" style={position}>
      <dl>
        <div><dt>模型</dt><dd>{config?.model_display_name || config?.model_id || '—'}</dd></div>
        <div><dt>思考强度</dt><dd>{config?.reasoning ? reasoningLabel(config.reasoning) : '—'}</dd></div>
        {metrics(trace).map(([label, value, unit]) => <div key={label}><dt>{label}</dt><dd>{value} <small>{unit}</small></dd></div>)}
      </dl>
    </section></DialogPortal>}
  </>;
}
