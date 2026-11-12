import { useEffect, useMemo, useRef, useState } from 'react';
import { CodeXml, PanelsTopLeft } from 'lucide-react';
import type { InteractiveHost } from './InteractiveLearning';
import type { GenerativeAttempt, GenerativeSpec, InteractiveDefinition } from './interactive-learning';
import { readLocalDraft } from './device-drafts';
import { interactiveDraftKey, saveInteractiveDraft } from './interactive-drafts';
import { frameHead, validWidgetState, type WidgetState } from './generative-frame';
import { compatibleWidgetState } from './widget-state-shape';
import { useEmbeddedInput } from './embedded-input';
import { OpenGenUIContentSchema } from './vendor/openintelligentui/schema';
import { OpenGenUIActivityRenderer } from './vendor/openintelligentui/renderer';
import { SandboxHostContext, type SandboxHost } from './vendor/openintelligentui/host-context';
import type { SandboxInstance } from './vendor/openintelligentui/websandbox-loader';
import { z } from 'zod';
import './styles/generative-ui.css';

// Same sendPrompt argument contract as OpenIntelligentUI's sandbox-functions.ts.
const sendPromptParameters = z.object({ text: z.string().trim().min(1).max(4000) });

export default function GenerativeWidget({ host, definition, spec, observationHead }: {
  host: InteractiveHost; definition: InteractiveDefinition; spec: GenerativeSpec;
  observationHead?: string; // Trusted checker instrumentation, supplied only by its isolated host.
}) {
  // Polling/history refreshes replace metadata objects without changing the artifact.
  // Keep the upstream renderer mounted while this exact answer digest is unchanged.
  const stableSpec = useMemo(() => spec, [definition.digest]);
  const source = `${host.kind}:${host.id}:${host.answerId}:${definition.digest}`;
  const focus = useEmbeddedInput();
  const currentHost = useRef(host); currentHost.current = host;
  const sandbox = useRef<SandboxInstance | null>(null);
  const gesture = useRef(0);
  const [error, setError] = useState('');
  const [storageError, setStorageError] = useState('');
  const stateValid = useRef(true);
  const [head, setHead] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const [showCode, setShowCode] = useState(false);
  const live = useRef(true), sending = useRef(false);
  const pending = useRef<GenerativeAttempt | null>(null);
  const [seed] = useState<{ value: WidgetState; inherited?: boolean }>(() => {
    const readSaved = (answer: string, digest: string): WidgetState | null => {
      try {
        const key = interactiveDraftKey(host.owner, host.kind, host.id, answer);
        const saved = JSON.parse(readLocalDraft<{ text?: string }>(key)?.text ?? 'null');
        if (saved?.version === 2 && saved.digest === digest && validWidgetState(saved.value)) return saved.value;
      } catch { /* Missing or malformed local data does not seed a work. */ }
      return null;
    };
    const own = readSaved(host.answerId, definition.digest);
    if (own) return { value: own };
    const latest = host.attempts.filter((a): a is GenerativeAttempt => a.version === 2 && a.answer_id === host.answerId && a.digest === definition.digest).at(-1);
    if (validWidgetState(latest?.state)) return { value: latest.state };
    if (validWidgetState(definition.initial_state)) return { value: definition.initial_state };
    const parent = definition.local_state_parent;
    if (parent && host.owner && host.kind === 'conversation' && parent.answer_id !== host.answerId) {
      const old = readSaved(parent.answer_id, parent.digest);
      const inherited = old && compatibleWidgetState(old.state, parent.shape);
      if (inherited != null) return { value: { state: inherited, controls: [] }, inherited: true };
    }
    return { value: { state: null, controls: [] } };
  });
  const state = useRef(seed.value);
  const nativeSupported = !navigator.userAgent.includes('NautilusLocal/') || navigator.userAgent.includes('NautilusGenerative/1');
  useEffect(() => {
    live.current = true;
    let active = true;
    setHead(null); setError(''); setStorageError(''); stateValid.current = true;
    if (nativeSupported) void frameHead(stableSpec, state.current).then(value => { if (active) setHead(value + (observationHead ?? '')); })
      .catch(() => { if (active) setError('交互组件暂时无法加载，请重新载入。'); });
    return () => { active = false; live.current = false; focus.focus(source, false); };
  }, [stableSpec, reload, nativeSupported, focus, source, observationHead]);
  useEffect(() => {
    // Snapshot the child's initial state just once. Later loads use its own
    // draft even when the parent has since been edited.
    if (!seed.inherited || !host.owner) return;
    const key = interactiveDraftKey(host.owner, host.kind, host.id, host.answerId);
    if (!readLocalDraft(key) && !saveInteractiveDraft(host.owner, host.kind, host.id, host.answerId,
      { version: 2, digest: definition.digest, value: seed.value })) setStorageError('这次操作暂时无法保存在本机。');
  }, [definition.digest, host.owner, host.kind, host.id, host.answerId, seed]);
  const adapter = useMemo<SandboxHost>(() => ({
    frameHead: head ?? '',
    created: instance => {
      sandbox.current = instance; gesture.current = 0;
      let capability = '';
      const receive = (event: MessageEvent) => {
        if (event.source !== instance.iframe.contentWindow || event.origin !== 'null') return;
        const data = event.data;
        if (!data || typeof data.capability !== 'string') return;
        if (data.type === 'nautilus-widget-gesture-init' && !capability && /^\d+-\d+-\d+-\d+$/.test(data.capability)) capability = data.capability;
        else if (data.type === 'nautilus-widget-gesture' && capability && data.capability === capability) gesture.current = performance.now();
      };
      window.addEventListener('message', receive);
      const destroy = instance.destroy.bind(instance);
      instance.destroy = () => { window.removeEventListener('message', receive); gesture.current = 0; destroy(); };
    },
    ready: async instance => {
      sandbox.current = instance;
      instance.iframe.title = '交互演示';
      instance.iframe.setAttribute('referrerpolicy', 'no-referrer');
    },
    error: () => { if (live.current) setError('这份交互没有正常运行，可重新载入后再试。'); },
    functions: [
      { name: 'inputFocus', handler: args => {
        if (live.current && args && typeof args === 'object' && 'active' in args && typeof args.active === 'boolean') focus.focus(source, args.active);
        return { ok: true };
      } },
      { name: 'saveState', handler: async args => {
        if (!live.current) throw Error('交互已关闭');
        if (!validWidgetState(args)) {
          stateValid.current = false;
          setStorageError('这次输入较多，尚未保存。请先保留需要的内容。');
          throw Error('交互状态无法保存');
        }
        stateValid.current = true;
        state.current = structuredClone(args);
        const latest = currentHost.current;
        if (!saveInteractiveDraft(latest.owner, latest.kind, latest.id, latest.answerId, { version: 2, digest: definition.digest, value: state.current })) {
          setStorageError('这次操作暂时无法保存在本机。'); throw Error('交互状态无法保存');
        }
        setStorageError('');
        return { ok: true };
      } },
      { name: 'reportError', handler: () => { if (live.current) setError('这份交互没有正常运行，可重新载入后再试。'); return { ok: true }; } },
      { name: 'sendPrompt', handler: async args => {
        const parsed = sendPromptParameters.safeParse(args), latest = currentHost.current;
        if (!parsed.success) throw Error('要继续讨论的内容无效');
        if (!stateValid.current) throw Error('请先缩短输入，再提交当前操作');
        if (!live.current || latest.disabled || sending.current || latest.pendingAttemptId && latest.pendingAttemptId !== pending.current?.id) throw Error('请先完成当前回复');
        if (!gesture.current || performance.now() - gesture.current > 1500) throw Error('请点击交互中的操作后继续');
        gesture.current = 0;
        sending.current = true;
        const attempt = pending.current?.text === parsed.data.text ? pending.current : {
          version: 2 as const, id: crypto.randomUUID?.() ?? `${Date.now()}-${Math.random()}`,
          answer_id: latest.answerId, digest: definition.digest, text: parsed.data.text, state: structuredClone(state.current),
        };
        pending.current = attempt;
        try {
          if (!await latest.onSubmit(attempt.text, attempt)) throw Error('内容已保留，请稍后重试');
          pending.current = null; focus.focus(source, false);
          return { ok: true };
        } finally { sending.current = false; }
      } },
    ],
  }), [head, definition.digest, focus, source]);
  const content = useMemo(() => OpenGenUIContentSchema.parse({ initialHeight: stableSpec.initialHeight, css: stableSpec.css, html: [stableSpec.html], jsFunctions: stableSpec.jsFunctions,
    jsExpressions: stableSpec.jsExpressions, generating: false, cssComplete: true, htmlComplete: true, jsFunctionsComplete: true, jsExpressionsComplete: true }), [stableSpec]);
  return <section className="generative-widget" aria-label="交互演示" data-interactive-digest={definition.digest}>
    <div className="generative-widget__toolbar">
      <button type="button" className="interactive-artifact-view-button" title={showCode ? '渲染作品' : '查看代码'} aria-label={showCode ? '渲染作品' : '查看代码'} onClick={() => setShowCode(value => !value)}>
        {showCode ? <PanelsTopLeft size={16} /> : <CodeXml size={16} />}
      </button>
    </div>
    {showCode && <pre className="interactive-artifact-source" aria-label="作品代码">{JSON.stringify(stableSpec, null, 2)}</pre>}
    <div className="generative-widget__render" hidden={showCode}>
      {!nativeSupported ? <p role="alert">请更新应用和 Android 系统 WebView 后打开这份交互。</p>
        : head ? <SandboxHostContext.Provider value={adapter}><OpenGenUIActivityRenderer key={reload} activityType="open-generative-ui" content={content} message={null} agent={null} /></SandboxHostContext.Provider>
          : !error && <p className="generative-loading" role="status">正在准备交互…</p>}
      {error && <div className="generative-error" role="alert"><p>{error}</p><button type="button" onClick={() => setReload(value => value + 1)}>重新载入</button></div>}
      {storageError && <p className="generative-error" role="alert">{storageError}</p>}
    </div>
  </section>;
}
