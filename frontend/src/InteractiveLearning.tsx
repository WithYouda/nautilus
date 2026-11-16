import { createContext, useContext, useEffect, useRef, useState } from 'react';
import { ArrowRight, Check, ChevronLeft, ChevronRight, CodeXml, FlaskConical, PanelsTopLeft, RotateCcw } from 'lucide-react';
import { readLocalDraft } from './device-drafts';
import { interactiveDraftKey, saveInteractiveDraft, clearInteractiveDraft } from './interactive-drafts';
import { appendCheckpoint, attemptSummary, barGeometry, evaluate, formatNumber, initialDraft, restoreDraft, valuesFor,
  type InteractiveAttempt, type InteractiveDefinition, type InteractiveDraft, type InteractivePanel, type InteractiveSpec } from './interactive-learning';
import './styles/interactive-learning.css';
import StreamingText from './StreamingText';
import GenerativeWidget from './GenerativeWidget';
import type { InteractionSubmission } from './interactive-learning';

export type InteractiveHost = {
  owner: string | null; kind: 'conversation' | 'discussion'; id: string; answerId: string;
  definitions?: InteractiveDefinition[]; attempts: InteractionSubmission[]; complete: boolean; streaming: boolean; disabled: boolean; pendingAttemptId?: string;
  onSubmit: (content: string, attempt: InteractionSubmission) => Promise<boolean>;
};
export const InteractiveContext = createContext<InteractiveHost | null>(null);

export function InteractiveCode({ code }: { code: string }) {
  const host = useContext(InteractiveContext);
  const definition = host?.definitions?.find(item => item.code === code.trim());
  const [showCode, setShowCode] = useState(false);
  if (host?.streaming) return <div className="interactive-code-progress">
    <div><CodeXml size={16} aria-hidden="true" /><span>正在生成作品代码</span><small>已收到 {code.trimEnd().length.toLocaleString()} 字符</small></div>
    <StreamingText label="最新作品代码片段" code active text={code} />
  </div>;
  if (host?.complete && host.definitions === undefined) return <div className="interactive-pending" role="status"><FlaskConical size={18} /><span>正在载入交互…</span></div>;
  if (!host || !definition?.spec) return <div className="interactive-fallback">
    <p>{definition?.error ?? (host && !host.complete ? '本轮回答未成功发布这份作品，已保留收到的代码。' : '没有找到可展示的作品定义。')}</p>
    <details><summary>查看原始内容</summary><pre>{code}</pre></details>
  </div>;
  const key = `${host.kind}:${host.id}:${host.answerId}:${definition.digest}`;
  const source = JSON.stringify(definition.spec, null, 2);
  if (definition.spec.version === 2) return <GenerativeWidget key={key} host={host} definition={definition} spec={definition.spec} />;
  return <section className="interactive-artifact-view" aria-label={`作品：${definition.spec.title}`}>
    <div className="interactive-artifact-toolbar">
      <button type="button" className="interactive-artifact-view-button" title={showCode ? '渲染作品' : '查看代码'} aria-label={showCode ? '渲染作品' : '查看代码'} onClick={() => setShowCode(value => !value)}>
        {showCode ? <PanelsTopLeft size={16} /> : <CodeXml size={16} />}
      </button>
    </div>
    {showCode ? <pre className="interactive-artifact-source" aria-label="作品代码">{source}</pre> : null}
    <div hidden={showCode}><InteractiveCard key={key} host={host} definition={definition} spec={definition.spec} /></div>
  </section>;
}

function snapshot(draft: InteractiveDraft): InteractiveAttempt {
  const { phase: _phase, ...attempt } = draft;
  return attempt;
}

function InteractiveCard({ host, definition, spec }: { host: InteractiveHost; definition: InteractiveDefinition; spec: InteractiveSpec }) {
  const key = interactiveDraftKey(host.owner, host.kind, host.id, host.answerId);
  const saved = host.attempts.filter((a): a is InteractiveAttempt => a.version === 1 && a.answer_id === host.answerId && a.digest === definition.digest);
  const [draft, setDraft] = useState<InteractiveDraft>(() => {
    const stored = readLocalDraft<{ text?: string }>(key);
    try {
      const restored = restoreDraft(JSON.parse(stored?.text ?? 'null'), spec, host.answerId, definition.digest);
      if (restored) return saved.some(a => a.id === restored.id) ? { ...restored, phase: 'saved' } : restored;
    } catch { /* A malformed device draft cannot supply executable input. */ }
    const latest = saved.at(-1);
    return latest ? { ...latest, phase: 'saved' } : initialDraft(spec, host.answerId, definition.digest);
  });
  const current = useRef(draft);
  const [error, setError] = useState('');
  const [sending, setSending] = useState(false);
  const sendingRef = useRef(false);
  const live = useRef(true);
  useEffect(() => { live.current = true; return () => { live.current = false; }; }, []);
  const recorded = draft.phase === 'saved' || saved.some(a => a.id === draft.id);
  useEffect(() => {
    if (recorded && !clearInteractiveDraft(host.owner, host.kind, host.id, host.answerId)) setError('尝试已保存，本机草稿暂未清理。');
  }, [recorded, host.owner, host.kind, host.id, host.answerId]);
  const locked = host.disabled || sending || recorded || Boolean(host.pendingAttemptId);
  const canSubmit = !host.disabled && !sending && !recorded && (!host.pendingAttemptId || host.pendingAttemptId === draft.id);
  const values = valuesFor(spec, draft.parameters);
  function update(next: InteractiveDraft) {
    current.current = next;
    setDraft(next);
    if (!saveInteractiveDraft(host.owner, host.kind, host.id, host.answerId, next)) setError('这次操作暂时无法保存到本机，请先保留输入内容。');
    else setError('');
  }
  function start(skip: boolean) {
    if (locked || (!skip && !draft.prediction.trim())) return;
    update({ ...draft, phase: 'explore', prediction: skip ? '' : draft.prediction.trim(), skipped_prediction: skip });
  }
  function parameter(id: string, value: number, commit = false) {
    const next = { ...current.current, parameters: { ...current.current.parameters, [id]: value } };
    update(commit ? appendCheckpoint(next) : next);
  }
  function selection(id: string, value: number) {
    if (locked) return;
    update(appendCheckpoint({ ...current.current, selections: { ...current.current.selections, [id]: value } }));
  }
  async function submit() {
    if (!canSubmit || sendingRef.current || !draft.explanation.trim()) return;
    const committed = { ...current.current, explanation: current.current.explanation.trim() };
    update(committed);
    sendingRef.current = true; setSending(true);
    try {
      const attempt = snapshot(committed);
      if (await host.onSubmit(attemptSummary(spec, attempt), attempt)) {
        // The accepted request is already durable even if its AI reply fails.
        const cleared = clearInteractiveDraft(host.owner, host.kind, host.id, host.answerId);
        if (!cleared && live.current) setError('尝试已保存，本机草稿暂未清理。');
        if (live.current) { current.current = { ...committed, phase: 'saved' }; setDraft(current.current); }
      } else if (live.current) setError('尝试还未确认保存。内容已保留，请核对页面提示后重试。');
    } catch (reason) {
      if (live.current) setError(reason instanceof Error ? reason.message : '暂时无法保存，请重试。');
    } finally { sendingRef.current = false; if (live.current) setSending(false); }
  }
  const stage = recorded || draft.explanation.trim() ? 3 : draft.phase === 'predict' ? 1 : 2;
  return <section className="interactive-card" aria-label={`交互练习：${spec.title}`} data-interactive-digest={definition.digest}>
    <header className="interactive-heading"><span className="interactive-emblem" aria-hidden="true"><FlaskConical size={21} /></span><div><span className="interactive-eyebrow">动手理解</span><h3>{spec.title}</h3></div></header>
    <p className="interactive-description">{spec.description}</p>
    <ol className="interactive-stages" aria-label="交互学习步骤">{['先预测', '动手探索', '说说发现'].map((label, index) => <li key={label} className={stage === index + 1 ? 'is-current' : stage > index + 1 ? 'is-past' : ''}><span aria-hidden="true">{index === 0 && draft.skipped_prediction ? '–' : stage > index + 1 ? <Check size={11} /> : index + 1}</span>{index === 0 && draft.skipped_prediction ? '未先预测' : label}</li>)}</ol>
    {draft.phase === 'predict' && !recorded ? <div className="interactive-prediction">
      <label><strong>{spec.prediction}</strong><textarea aria-label="我的预测" value={draft.prediction} rows={3} maxLength={4000} disabled={locked} placeholder="先写下你的判断和理由…" onChange={event => update({ ...draft, prediction: event.target.value })} /></label>
      <div className="interactive-actions"><button type="button" className="interactive-primary" disabled={locked || !draft.prediction.trim()} onClick={() => start(false)}>开始探索 <ArrowRight size={15} /></button><button type="button" className="interactive-quiet" disabled={locked} onClick={() => start(true)}>先探索</button></div>
    </div> : <>
      <details className="interactive-prediction-note"><summary>{draft.skipped_prediction ? '开始前未写预测' : '我的预测'}</summary><p>{draft.skipped_prediction ? '这次选择先探索，再解释观察到的结果。' : draft.prediction}</p></details>
      {!!spec.parameters.length && <div className="interactive-controls" aria-label="实验参数">{spec.parameters.map(p => <div className="interactive-control" key={p.id}>
        <div className="interactive-control-label"><label htmlFor={`${host.answerId}-${p.id}`}>{p.label}</label><output>{formatNumber(draft.parameters[p.id], 6)}{p.unit && <small> {p.unit}</small>}</output></div>
        <input id={`${host.answerId}-${p.id}`} type="range" min={p.min} max={p.max} step={p.step} value={draft.parameters[p.id]} disabled={locked}
          onChange={event => parameter(p.id, Number(event.target.value))} onPointerUp={() => update(appendCheckpoint(current.current))} onKeyUp={() => update(appendCheckpoint(current.current))} onBlur={() => { if (!locked) update(appendCheckpoint(current.current)); }} />
        <div className="interactive-range-ends" aria-hidden="true"><span>{formatNumber(p.min, 6)}</span><span>{formatNumber(p.max, 6)}</span></div>
      </div>)}</div>}
      <div className="interactive-panels">{spec.panels.map(panel => <Panel key={panel.id} panel={panel} values={values} selection={draft.selections[panel.id]} disabled={locked} onSelect={value => selection(panel.id, value)} />)}</div>
      {recorded ? <div className="interactive-saved"><div><Check size={17} /><strong>这次尝试已记录</strong></div><p>{draft.explanation}</p><button type="button" className="interactive-quiet" disabled={host.disabled || sending} onClick={() => update(initialDraft(spec, host.answerId, definition.digest))}><RotateCcw size={14} />再试一次</button></div> : <div className="interactive-explanation">
        <label><strong>{spec.explanation}</strong><textarea aria-label="我的解释" value={draft.explanation} disabled={locked} rows={3} maxLength={8000} placeholder="把你的观察和理由连起来…" onChange={event => update({ ...draft, explanation: event.target.value })} /></label>
        <button type="button" className="interactive-primary" disabled={!canSubmit || !draft.explanation.trim()} onClick={() => void submit()}>{sending ? '正在保存…' : '记录尝试，请 AI 反馈'}<ArrowRight size={15} /></button>
      </div>}
      {(draft.checkpoints.length > 0 || saved.length > 0) && <details className="interactive-history"><summary>操作与尝试记录{saved.length ? ` · ${saved.length} 次尝试` : ''}</summary>
        <ol>{draft.checkpoints.map((point, index) => <li key={index}>{spec.parameters.map(p => `${p.label} ${formatNumber(point.parameters[p.id], 6)}${p.unit ?? ''}`).join(' · ')}{Object.entries(point.selections).map(([id, n]) => { const panel = spec.panels.find(p => p.id === id)!; return <span key={id}> · {panel.title}：{panel.type === 'steps' ? `第 ${n + 1} 步` : panel.type === 'choice' ? panel.options[n].label : ''}</span>; })}</li>)}</ol>
        {draft.omitted_checkpoints > 0 && <p>另外 {draft.omitted_checkpoints} 次调整未逐项保留；最终参数和解释已记录。</p>}
        {saved.length > 1 && saved.slice(0, -1).map((attempt, index) => <details key={attempt.id}><summary>第 {index + 1} 次尝试</summary><p>{attempt.skipped_prediction ? '未先写预测' : attempt.prediction}</p><p>{attempt.explanation}</p></details>)}
      </details>}
    </>}
    {error && <p className="interactive-error" role="alert">{error}</p>}
  </section>;
}

function Panel({ panel, values, selection, disabled, onSelect }: { panel: InteractivePanel; values: Record<string, number | null>; selection?: number; disabled: boolean; onSelect: (index: number) => void }) {
  if (panel.type === 'metric') {
    const value = evaluate(panel.expression, values);
    return <div className="interactive-metric"><span>{panel.title}</span><strong>{formatNumber(value, panel.digits ?? 2)}{value !== null && panel.unit && <small>{panel.unit}</small>}</strong></div>;
  }
  if (panel.type === 'bars') {
    const items = panel.items.map(item => ({ ...item, value: evaluate(item.expression, values) }));
    const { low, high, zero, bars } = barGeometry(items.map(item => item.value), panel.unit);
    return <figure className="interactive-bars"><figcaption>{panel.title}</figcaption>{items.map((item, index) => <div className="interactive-bar-row" key={index}><span>{item.label}</span><div className="interactive-bar-track"><div className={item.value !== null && item.value < 0 ? 'is-negative' : ''} style={{ left: `${bars[index].left}%`, width: `${bars[index].width}%` }} />{low < 0 && <i style={{ left: `${zero}%` }} />}</div><output>{formatNumber(item.value)}{item.value !== null && panel.unit}</output></div>)}<div className="interactive-bar-scale" aria-label="柱状图刻度"><span>{formatNumber(low)}{panel.unit}</span><span>{formatNumber(high)}{panel.unit}</span></div></figure>;
  }
  if (panel.type === 'curve') return <Curve panel={panel} values={values} />;
  if (panel.type === 'steps') {
    const index = selection ?? 0, step = panel.items[index];
    return <section className="interactive-steps" aria-label={panel.title}><div className="interactive-panel-title"><h4>{panel.title}</h4><span>{index + 1} / {panel.items.length}</span></div>
      {step.values && <div className="interactive-sequence" aria-label="当前序列">{step.values.map((value, i) => <span key={i} className={step.highlight?.includes(i) ? 'is-highlighted' : ''}>{formatNumber(value)}</span>)}</div>}
      <strong>{step.title}</strong><p>{step.text}</p><div className="interactive-step-actions"><button type="button" className="interactive-quiet" aria-label={`${panel.title}上一步`} disabled={disabled || index === 0} onClick={() => onSelect(index - 1)}><ChevronLeft size={16} />上一步</button><button type="button" className="interactive-quiet" aria-label={`${panel.title}下一步`} disabled={disabled || index === panel.items.length - 1} onClick={() => onSelect(index + 1)}>下一步<ChevronRight size={16} /></button></div>
    </section>;
  }
  return <fieldset className="interactive-choice"><legend>{panel.title}</legend><p>{panel.question}</p><div>{panel.options.map((option, index) => <button key={index} type="button" role="radio" aria-checked={selection === index} className={selection === index ? 'is-selected' : ''} disabled={disabled} onClick={() => onSelect(index)}><span aria-hidden="true">{String.fromCharCode(65 + index)}</span>{option.label}</button>)}</div>{selection !== undefined && <p className="interactive-choice-feedback" role="status">{panel.options[selection].feedback}</p>}</fieldset>;
}

function Curve({ panel, values }: { panel: Extract<InteractivePanel, { type: 'curve' }>; values: Record<string, number | null> }) {
  const series = panel.series.map(item => ({ label: item.label, points: Array.from({ length: 81 }, (_, i) => {
    const x = panel.x_min + (panel.x_max - panel.x_min) * i / 80;
    return { x, y: evaluate(item.expression, { ...values, x }) };
  }) }));
  const finite = series.flatMap(item => item.points.flatMap(p => p.y === null ? [] : [p.y]));
  const low = finite.every(value => value === 0) ? -.5 : Math.min(0, ...finite);
  const high = finite.every(value => value === 0) ? .5 : Math.max(0, ...finite);
  const span = high - low;
  const yMin = low - span * .08, yMax = high + span * .08;
  const px = (x: number) => 58 + (x - panel.x_min) / (panel.x_max - panel.x_min) * 398;
  const py = (y: number) => 218 - (y - yMin) / (yMax - yMin) * 184;
  const colors = ['#315cbd', '#d74d3b', '#6d56a4', '#397965'];
  return <figure className="interactive-curve"><figcaption>{panel.title}</figcaption><svg viewBox="0 0 480 270" role="img" aria-label={`${panel.title}，横轴${panel.x_label}，纵轴${panel.y_label}`}>
    {Array.from({ length: 4 }, (_, i) => low + (high - low) * i / 3).map((y, i) => <g key={i}><line x1="58" x2="456" y1={py(y)} y2={py(y)} stroke="#e8eaf0" /><text x="49" y={py(y) + 4} textAnchor="end">{formatNumber(y, 1)}</text></g>)}
    <line x1="58" x2="58" y1="28" y2="218" stroke="#c3c7d1" /><line x1="58" x2="456" y1="218" y2="218" stroke="#c3c7d1" />
    {Array.from({ length: 5 }, (_, i) => panel.x_min + (panel.x_max - panel.x_min) * i / 4).map((x, i) => <text key={i} x={px(x)} y="238" textAnchor="middle">{formatNumber(x, 1)}</text>)}
    <text x="58" y="17">{panel.y_label}</text><text x="258" y="261" textAnchor="middle">{panel.x_label}</text>
    {series.map((item, index) => { let gap = true; const d = item.points.map(point => { if (point.y === null) { gap = true; return ''; } const command = gap ? 'M' : 'L'; gap = false; return `${command}${px(point.x)},${py(point.y)}`; }).join(' '); return <path key={index} d={d} fill="none" stroke={colors[index]} strokeWidth="2.5" strokeLinejoin="round" vectorEffect="non-scaling-stroke" />; })}
  </svg><div className="interactive-legend">{series.map((item, i) => <span key={i}><i style={{ background: colors[i] }} />{item.label}</span>)}</div>
    {finite.length !== series.length * 81 && <p className="interactive-math-note">部分位置无法计算，曲线在这些位置断开。</p>}
    <details className="interactive-values"><summary>查看数值</summary><div><table><thead><tr><th>{panel.x_label}</th>{series.map((item, i) => <th key={i}>{item.label}</th>)}</tr></thead><tbody>{[0, 20, 40, 60, 80].map(i => <tr key={i}><th>{formatNumber(series[0].points[i].x)}</th>{series.map((item, j) => <td key={j}>{formatNumber(item.points[i].y)}</td>)}</tr>)}</tbody></table></div></details>
  </figure>;
}
