export type Expression = number | string | [string, ...Expression[]];
export type Parameter = { id: string; label: string; min: number; max: number; step: number; initial: number; unit?: string };
type PanelBase = { id: string; title: string };
export type InteractivePanel = PanelBase & (
  | { type: 'metric'; expression: Expression; unit?: string; digits?: number }
  | { type: 'bars'; unit?: string; items: { label: string; expression: Expression }[] }
  | { type: 'curve'; x_min: number; x_max: number; x_label: string; y_label: string; series: { label: string; expression: Expression }[] }
  | { type: 'steps'; items: { title: string; text: string; values?: number[]; highlight?: number[] }[] }
  | { type: 'choice'; question: string; options: { label: string; feedback: string }[] }
);
export type InteractiveSpec = {
  version: 1; title: string; description: string; prediction: string; explanation: string;
  parameters: Parameter[]; derived: { id: string; expression: Expression }[]; panels: InteractivePanel[];
};
// These definitions are validated by the local host from the completed answer.
// The Markdown renderer must match the exact code; it never trusts arbitrary fences.
export type GenerativeSpec = { version: 2; initialHeight: number; css: string; html: string; jsFunctions: string; jsExpressions: string[] };
export type GenerativeAttempt = { version: 2; id: string; answer_id: string; digest: string; text: string; state: unknown };
export type InteractionSubmission = InteractiveAttempt | GenerativeAttempt;
export type InteractiveDefinition = { local_state_parent?: { answer_id: string; digest: string; shape: string }; initial_state?: unknown; code: string; digest: string; spec?: InteractiveSpec | GenerativeSpec; error?: string };
export type Checkpoint = { parameters: Record<string, number>; selections: Record<string, number> };
export type InteractiveAttempt = Checkpoint & {
  version: 1; id: string; answer_id: string; digest: string; prediction: string; skipped_prediction: boolean;
  explanation: string; checkpoints: Checkpoint[]; omitted_checkpoints: number;
};
export type InteractiveDraft = InteractiveAttempt & { phase: 'predict' | 'explore' | 'saved' };

export function evaluate(expression: Expression, values: Record<string, number | null>): number | null {
  let result: number | null;
  if (typeof expression === 'number') result = expression;
  else if (typeof expression === 'string') result = values[expression] ?? null;
  else {
    const [op, ...children] = expression;
    const inputs = children.map(child => evaluate(child, values));
    if (inputs.some(value => value === null)) return null;
    const args = inputs as number[];
    switch (op) {
      case 'add': result = args.reduce((a, b) => a + b, 0); break;
      case 'sub': result = args[0] - args[1]; break;
      case 'mul': result = args.reduce((a, b) => a * b, 1); break;
      case 'div': result = args[1] === 0 ? null : args[0] / args[1]; break;
      case 'pow': result = Math.pow(args[0], args[1]); break;
      case 'min': result = Math.min(...args); break;
      case 'max': result = Math.max(...args); break;
      case 'abs': result = Math.abs(args[0]); break;
      case 'sqrt': result = Math.sqrt(args[0]); break;
      case 'exp': result = Math.exp(args[0]); break;
      case 'ln': result = Math.log(args[0]); break;
      case 'sin': result = Math.sin(args[0]); break;
      case 'cos': result = Math.cos(args[0]); break;
      default: return null;
    }
  }
  return result !== null && Number.isFinite(result) && Math.abs(result) <= 1e100 ? result : null;
}

export function valuesFor(spec: InteractiveSpec, parameters: Record<string, number>) {
  const values: Record<string, number | null> = { ...parameters };
  for (const derived of spec.derived) values[derived.id] = evaluate(derived.expression, values);
  return values;
}

export function formatNumber(value: number | null, digits = 2): string {
  if (value === null || !Number.isFinite(value)) return '不可计算';
  if (Math.abs(value) > 999999 || (value !== 0 && (Math.abs(value) < 0.0001 || Number(value.toFixed(digits)) === 0))) return value.toExponential(digits);
  return Number(value.toFixed(digits)).toLocaleString('zh-CN', { maximumFractionDigits: digits });
}

export function barGeometry(values: (number | null)[], unit?: string) {
  const low = Math.min(0, ...values.map(value => value ?? 0));
  const maximum = Math.max(unit === '%' ? 100 : 0, ...values.map(value => value ?? 0));
  const high = maximum === low ? low + 1 : maximum, span = high - low;
  return { low, high, zero: 100 * -low / span, bars: values.map(value => ({
    left: 100 * (Math.min(0, value ?? 0) - low) / span, width: 100 * Math.abs(value ?? 0) / span,
  })) };
}

export function initialDraft(spec: InteractiveSpec, answerId: string, digest: string): InteractiveDraft {
  return { version: 1, id: crypto.randomUUID?.() ?? `${Date.now()}-${Math.random()}`, answer_id: answerId, digest,
    phase: 'predict', prediction: '', skipped_prediction: false, explanation: '', checkpoints: [], omitted_checkpoints: 0,
    parameters: Object.fromEntries(spec.parameters.map(p => [p.id, p.initial])), selections: {} };
}

export function appendCheckpoint(draft: InteractiveDraft): InteractiveDraft {
  const point = { parameters: { ...draft.parameters }, selections: { ...draft.selections } };
  if (JSON.stringify(draft.checkpoints.at(-1)) === JSON.stringify(point)) return draft;
  if (draft.checkpoints.length >= 120) return { ...draft, omitted_checkpoints: draft.omitted_checkpoints + 1 };
  return { ...draft, checkpoints: [...draft.checkpoints, point] };
}

export function attemptSummary(spec: InteractiveSpec, attempt: InteractiveAttempt): string {
  const values = valuesFor(spec, attempt.parameters);
  const lines = [`我尝试了「${spec.title}」。`, '', attempt.skipped_prediction ? '开始前：我选择先探索，没有先写预测。' : `我的预测：${attempt.prediction}`, ''];
  for (const p of spec.parameters) lines.push(`${p.label}：${formatNumber(attempt.parameters[p.id], 6)}${p.unit ? ' ' + p.unit : ''}`);
  for (const panel of spec.panels) {
    if (panel.type === 'metric') lines.push(`${panel.title}：${formatNumber(evaluate(panel.expression, values), panel.digits ?? 2)} ${panel.unit ?? ''}`.trim());
    if (panel.type === 'bars') lines.push(`${panel.title}：${panel.items.map(item => `${item.label} ${formatNumber(evaluate(item.expression, values))}${panel.unit ?? ''}`).join('，')}`);
    if (panel.type === 'choice' && attempt.selections[panel.id] !== undefined) lines.push(`${panel.title}：选择了「${panel.options[attempt.selections[panel.id]].label}」，已查看该选项的解释。`);
    if (panel.type === 'steps') lines.push(`${panel.title}：停在第 ${(attempt.selections[panel.id] ?? 0) + 1} 步「${panel.items[attempt.selections[panel.id] ?? 0].title}」。`);
  }
  lines.push('', `我的解释：${attempt.explanation}`, '', '请结合我的预测、实际操作和解释给出反馈。');
  return lines.join('\n');
}

export function restoreDraft(value: unknown, spec: InteractiveSpec, answerId: string, digest: string): InteractiveDraft | null {
  if (!value || typeof value !== 'object') return null;
  const draft = value as InteractiveDraft;
  if (draft.version !== 1 || draft.answer_id !== answerId || draft.digest !== digest || typeof draft.id !== 'string'
      || !['predict', 'explore', 'saved'].includes(draft.phase) || typeof draft.prediction !== 'string' || draft.prediction.length > 4000
      || typeof draft.explanation !== 'string' || draft.explanation.length > 8000 || typeof draft.skipped_prediction !== 'boolean'
      || !Array.isArray(draft.checkpoints) || draft.checkpoints.length > 120 || !Number.isSafeInteger(draft.omitted_checkpoints) || draft.omitted_checkpoints < 0) return null;
  function validPoint(point: Checkpoint) {
    if (!point?.parameters || !point.selections || Object.keys(point.parameters).length !== spec.parameters.length) return false;
    if (!spec.parameters.every(p => typeof point.parameters[p.id] === 'number' && Number.isFinite(point.parameters[p.id]) && point.parameters[p.id] >= p.min && point.parameters[p.id] <= p.max)) return false;
    return Object.entries(point.selections).every(([id, index]) => {
      const panel = spec.panels.find(p => p.id === id);
      const count = panel?.type === 'steps' ? panel.items.length : panel?.type === 'choice' ? panel.options.length : 0;
      return Number.isInteger(index) && index >= 0 && index < count;
    });
  }
  return validPoint(draft) && draft.checkpoints.every(validPoint) ? draft : null;
}

export function pendingInteractiveId(serialized: string | undefined): string {
  try { const value = JSON.parse(serialized ?? 'null'); return typeof value?.id === 'string' ? value.id : 'other-request'; }
  catch { return 'other-request'; }
}
