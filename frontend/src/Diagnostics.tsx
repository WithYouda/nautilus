import './styles/settings-subpages.css';
import { useEffect, useRef, useState, type RefObject, type PointerEvent as ReactPointerEvent } from 'react';
import { Bug, Minus, Maximize2, Minimize2, Grip, Pause, Play, RefreshCw, Trash2 } from 'lucide-react';
import { getFloatingLog, setFloatingLog, floatingLogEvent, clearDiagnostics, getDiagnosticEntries, getDiagnosticStatus, setDiagnosticEnabled, type DiagnosticEntry, type DiagnosticStatus } from './diagnostics';
import DialogPortal from './DialogPortal';
import SearchSelect from './SearchSelect';
import './styles/diagnostics.css';

function useFloatingLog() {
  const [shown, setShown] = useState(getFloatingLog);
  useEffect(() => {
    const update = () => setShown(getFloatingLog());
    window.addEventListener(floatingLogEvent, update); window.addEventListener('storage', update);
    return () => { window.removeEventListener(floatingLogEvent, update); window.removeEventListener('storage', update); };
  }, []);
  return shown;
}

export function DiagnosticSettings({ onOpen, expanded = false }: { onOpen: () => void; expanded?: boolean }) {
  const floating = useFloatingLog();
  const [status, setStatus] = useState<DiagnosticStatus | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  async function load() {
    setError('');
    try { setStatus(await getDiagnosticStatus()); }
    catch (cause) { setError(cause instanceof Error ? cause.message : '日志设置无法读取。'); }
  }
  useEffect(() => { void load(); }, []);
  async function toggle(enabled: boolean) {
    setBusy(true); setError('');
    try { setStatus(await setDiagnosticEnabled(enabled)); }
    catch (cause) { setError(cause instanceof Error ? cause.message : '日志设置未保存。'); }
    finally { setBusy(false); }
  }
  const content = <div className="sp-stack">
    <div className="sp-sec"><div className="sp-sec-head"><span><b>01</b> // 诊断日志</span></div>
      <div className="sp-card">
        <label className="sp-row"><span className="sp-row-main"><span className="sp-row-title is-strong">开启诊断日志</span><span className="sp-row-sub">不记录对话内容与密钥</span></span>
          <input className="sp-switch" type="checkbox" aria-label="开启诊断日志" checked={status?.enabled ?? false} disabled={!status || busy} onChange={event => void toggle(event.target.checked)} />
        </label>
        <label className="sp-row"><span className="sp-row-title">显示悬浮日志入口</span><input className="sp-switch" type="checkbox" checked={floating} onChange={event => { try { setFloatingLog(event.target.checked); setError(''); } catch { setError('无法保存悬浮日志设置。'); } }} /></label>
      </div>
    </div>
    {status && <RecentLogs enabled={status.enabled} onOpen={onOpen} />}
    {status?.storage_error && <p role="alert">日志文件暂时无法读写，请检查本机存储。</p>}
    {error && <p role="alert">{error} <button type="button" className="text-button" onClick={() => void load()}>重试</button></p>}
  </div>;
  return expanded ? <div className="diagnostic-settings sp-surface sp-subpage">{content}</div>
    : <details className="diagnostic-settings sp-surface sp-subpage"><summary>诊断日志</summary>{content}</details>;

}

const levels = { info: '信息', warning: '警告', error: '错误' };
const modules: Record<string, string> = { system: '系统', runtime: '运行时', materials: '资料', ai: 'AI', provider: '模型服务', learning: '学习', search: '搜索', settings: '设置' };
const events: Record<string, string> = {
  'request.finished': '请求结束', 'material.purge': '资料清除', 'service.started': '服务启动', 'service.stopped': '服务停止',
  'runtime.error': '运行异常', 'runtime.warning': '运行警告',
  'provider.retry': '模型服务连接失败，准备重试', 'provider.recovered': '模型服务连接已恢复',
  'provider.failed': '模型请求失败，不再重试', 'ai.run_finished': 'AI 运行结束',
};
const results: Record<string, string> = { complete: '完成', partial: '未全部完成', pending: '待处理', succeeded: '成功完成', failed: '失败', canceled: '已取消', connected: '连接成功' };
const phases: Record<string, string> = { initial_response: '首次模型请求', tool_continuation: '工具结果续接', history_selection: '历史记录筛选', title: '生成标题', provider_request: '模型请求', ocr: '附件文字识别' };
const scopes = { conversation: '普通对话', discussion: '题目讨论', material_ocr: '附件文字识别' };
const providerKinds: Record<string, string> = { openai_compatible: 'OpenAI 兼容接口', openai_responses: 'OpenAI Responses', anthropic: 'Anthropic', google: 'Google' };
const errorStages: Record<string, string> = { dns: '域名解析', connect: '建立连接', tls: '安全连接', proxy: '代理连接', write: '发送请求', read: '读取响应', pool: '等待可用连接', protocol: '响应协议', http: 'HTTP 响应', overall: '整体请求', canceled: '取消请求', unknown: '未知' };
const errorCodes: Record<string, string> = {
  ocr_failed: '附件文字识别失败', image_model_unverified: '模型图片能力未确认', image_model_unsupported: '模型不支持图片输入', invalid_image_input: '图片输入无法读取',
  dns_temporary: '域名解析暂时失败', dns_not_found: '域名不存在或无法解析',
  connection_refused: '连接被拒绝', connection_reset: '连接被重置', network_unreachable: '网络不可达',
  connect_timeout: '建立连接超时', connect_error: '建立连接失败',
  tls_certificate: '安全证书验证失败', tls_error: '安全连接失败', proxy_error: '代理连接失败',
  write_timeout: '发送请求超时', write_error: '发送请求失败', read_timeout: '读取响应超时', read_error: '读取响应失败',
  pool_timeout: '等待可用连接超时', protocol_error: '响应格式或协议异常',
  http_auth: '模型服务拒绝认证', http_rate_limited: '模型服务限流', http_client_error: '模型服务拒绝请求', http_server_error: '模型服务异常',
  timeout: '模型请求超时', canceled: '请求已取消', unknown_error: '未知错误',
  auth_error: '模型服务拒绝认证', rate_limited: '模型服务限流', endpoint_not_found: '模型接口不存在',
  upstream_error: '模型服务异常', request_error: '模型服务拒绝请求', network_error: '网络连接失败',
  config_error: '模型配置无效', unsupported_provider: '不支持此模型服务类型', provider_error: '模型服务调用失败',
  output_truncated: '模型输出未完整结束', content_filtered: '模型服务未提供可用内容', reasoning_only: '模型仅返回思考内容，没有正文',
};

function RecentLogs({ enabled, onOpen }: { enabled: boolean; onOpen: () => void }) {
  const [entries, setEntries] = useState<DiagnosticEntry[]>([]);
  const [filter, setFilter] = useState('all');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    let active = true;
    setError('');
    void getDiagnosticEntries().then(page => { if (active) setEntries(page.entries); })
      .catch(() => { if (active) setError('暂时无法读取日志。'); });
    return () => { active = false; };
  }, [enabled, refresh]);
  async function clear() {
    if (!window.confirm('清空本机诊断日志？这不会删除学习资料或对话。')) return;
    setBusy(true);
    try { await clearDiagnostics(); setEntries([]); setRefresh(n => n + 1); }
    catch { setError('日志未清空，请重试。'); }
    finally { setBusy(false); }
  }
  const visible = entries.filter(entry => filter === 'all' || (filter === 'info' ? entry.level === 'info' : entry.level !== 'info'));
  return <div className="sp-sec"><div className="sp-sec-head"><span><b>02</b> // 最近记录（{visible.length}）</span>
    <button className="sp-head-act" type="button" disabled={busy || !entries.length} onClick={() => void clear()}>清空</button></div>
    <div className="sp-card is-pad">
      <div className="sp-actions">{[['all','全部'],['info','信息'],['error','异常']].map(([key,label]) =>
        <button type="button" key={key} className="diagnostic-pill" aria-pressed={filter === key} onClick={() => setFilter(key)}>{label}</button>)}</div>
      {visible.length ? <div className="diagnostic-recent-list">{[...visible].reverse().map(entry =>
        <div key={entry.id}><div className="diagnostic-log-meta"><span className={`diagnostic-level is-${entry.level}`}>{levels[entry.level]}</span>
          <span>{modules[entry.module] ?? '其他'}</span><time>{new Date(entry.at).toLocaleTimeString()}</time></div>
          <span className="sp-row-title">{events[entry.event] ?? '操作记录'}</span></div>)}</div> : <p className="sp-hint">暂无符合条件的日志</p>}
      {error && <p role="alert">{error} <button type="button" className="text-button" onClick={() => setRefresh(n => n + 1)}>重试</button></p>}
      {enabled && <button className="button button--quiet" type="button" onClick={onOpen}>打开日志窗口</button>}
    </div>
  </div>;
}

function EntryContent({ entry }: { entry: DiagnosticEntry }) {
  const technicalDetails = entry.error_type || entry.cause_type || entry.errno !== undefined;
  const hasDetails = !(entry.event in events) || Object.keys(entry).some(key => !['id', 'at', 'level', 'module', 'event', 'result'].includes(key))
    || Boolean(entry.result && !results[entry.result]);
  return <>
    <span className="diagnostic-entry-summary">{events[entry.event] ?? '操作记录'}{entry.result && results[entry.result] && ` · ${results[entry.result]}`}{entry.code && errorCodes[entry.code] && ` · ${errorCodes[entry.code]}`}</span>
    {hasDetails && <details className="diagnostic-error-details"><summary>详细信息</summary><div>
    {!(entry.event in events) && <span>{entry.event}</span>}
    {entry.result && !results[entry.result] && <span>{entry.result}</span>}
    {entry.method && <span>{entry.method} {entry.route}</span>}
    {entry.status !== undefined && <span>响应状态 {entry.status}</span>}
    {entry.duration_ms !== undefined && <span>用时 {entry.duration_ms} 毫秒</span>}
    {(entry.scope_kind || entry.phase || entry.request_seq !== undefined) && <span className="diagnostic-entry-context">
      {entry.scope_kind && <span>{scopes[entry.scope_kind]}</span>}
      {entry.phase && <span>阶段：{phases[entry.phase] ?? entry.phase}</span>}
      {entry.request_seq !== undefined && <span>模型请求第{entry.request_seq}轮</span>}
    </span>}
    {(entry.provider_kind || entry.target_host) && <span className="diagnostic-entry-context">
      {entry.provider_kind && <span>接口：{providerKinds[entry.provider_kind] ?? entry.provider_kind}</span>}
      {entry.target_host && <span>目标：{entry.target_host}</span>}
    </span>}
    {(entry.attempt !== undefined || entry.retry_delay_ms !== undefined) && <span className="diagnostic-entry-context">
      {entry.attempt !== undefined && <span>第{entry.attempt}{entry.max_attempts !== undefined ? `/${entry.max_attempts}` : ''}次</span>}
      {entry.retry_delay_ms !== undefined && <span>下次等待{entry.retry_delay_ms}ms</span>}
    </span>}
    {entry.code && <span>{errorCodes[entry.code] && `${errorCodes[entry.code]} · `}<code>{entry.code}</code></span>}
    {entry.error_stage && <span>失败阶段：{errorStages[entry.error_stage] ?? entry.error_stage}</span>}
    {technicalDetails && <>
      {entry.error_type && <span>异常类型：<code>{entry.error_type}</code></span>}
      {entry.cause_type && <span>底层异常：<code>{entry.cause_type}</code></span>}
      {entry.errno !== undefined && <span>系统错误号：<code>{entry.errno}</code></span>}
    </>}
    {entry.source && <code>{entry.source}:{entry.line}</code>}
    {entry.failed_count !== undefined && <span>完成 {entry.cleared_count} 项，失败 {entry.failed_count} 项</span>}
    {entry.run_id && <small>AI 运行编号：{entry.run_id}</small>}
    {entry.request_id && <small>请求编号：{entry.request_id}</small>}
    </div></details>}
  </>;
}

type WindowBounds = { x: number; y: number; width: number; height: number };
function fitWindow(bounds: WindowBounds): WindowBounds {
  const width = Math.min(Math.max(300, bounds.width), window.innerWidth);
  const height = Math.min(Math.max(240, bounds.height), window.innerHeight);
  return { width, height, x: Math.max(0, Math.min(bounds.x, window.innerWidth - width)), y: Math.max(0, Math.min(bounds.y, window.innerHeight - height)) };
}

function LogLauncher({ open, onOpen, buttonRef }: { open: boolean; onOpen: () => void; buttonRef: RefObject<HTMLButtonElement | null> }) {
  const [position, setPosition] = useState<{ x: number; y: number } | null>(null);
  const drag = useRef<{ pointerId: number; startX: number; startY: number; x: number; y: number } | null>(null);
  const moved = useRef(false);
  function fit(value: { x: number; y: number }) {
    const rect = buttonRef.current?.getBoundingClientRect();
    return { x: Math.max(0, Math.min(value.x, window.innerWidth - (rect?.width ?? 80))), y: Math.max(0, Math.min(value.y, window.innerHeight - (rect?.height ?? 40))) };
  }
  useEffect(() => {
    const resize = () => { drag.current = null; setPosition(value => value ? fit(value) : null); };
    window.addEventListener('resize', resize);
    return () => window.removeEventListener('resize', resize);
  }, []);
  return <button ref={buttonRef} type="button" className="diagnostic-launcher sp-surface sp-subpage button button--quiet" title="点击打开日志；拖动移动按钮，方向键微调" aria-expanded={open}
    style={position ? { left: position.x, top: position.y, right: 'auto', bottom: 'auto' } : undefined}
    onPointerDown={event => {
      if (event.button !== 0 || !event.isPrimary) return;
      moved.current = false;
      const rect = event.currentTarget.getBoundingClientRect();
      drag.current = { pointerId: event.pointerId, startX: event.clientX, startY: event.clientY, x: rect.x, y: rect.y };
      event.currentTarget.setPointerCapture(event.pointerId);
    }}
    onPointerMove={event => {
      const current = drag.current;
      if (!current || current.pointerId !== event.pointerId) return;
      const dx = event.clientX - current.startX, dy = event.clientY - current.startY;
      if (!moved.current && Math.hypot(dx, dy) < 5) return;
      moved.current = true;
      setPosition(fit({ x: current.x + dx, y: current.y + dy }));
    }}
    onPointerUp={() => { drag.current = null; }} onPointerCancel={() => { drag.current = null; }} onLostPointerCapture={() => { drag.current = null; }}
    onClick={event => { if (event.detail > 0 && moved.current) { event.preventDefault(); return; } onOpen(); }}
    onKeyDown={event => {
      if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(event.key)) return;
      event.preventDefault();
      const rect = event.currentTarget.getBoundingClientRect();
      setPosition(fit({ x: rect.x + (event.key === 'ArrowRight' ? 10 : event.key === 'ArrowLeft' ? -10 : 0), y: rect.y + (event.key === 'ArrowDown' ? 10 : event.key === 'ArrowUp' ? -10 : 0) }));
    }}><Bug size={15} />日志</button>;
}

export default function Diagnostics() {
  const floating = useFloatingLog();
  const [enabled, setEnabled] = useState(false);
  const [open, setOpen] = useState(false);
  useEffect(() => { if (!floating) setOpen(false); }, [floating]);
  const [maximized, setMaximized] = useState(false);
  const [bounds, setBounds] = useState<WindowBounds>(() => fitWindow({ x: Math.max(16, (window.innerWidth - 760) / 2), y: 80, width: 760, height: 420 }));
  const panel = useRef<HTMLElement>(null);
  const gesture = useRef<{ pointerId: number; x: number; y: number; bounds: WindowBounds; resize: boolean } | null>(null);
  useEffect(() => {
    const fit = () => { gesture.current = null; setBounds(value => fitWindow(value)); };
    window.addEventListener('resize', fit);
    return () => window.removeEventListener('resize', fit);
  }, []);
  useEffect(() => { if (open) panel.current?.focus(); }, [open]);
  function startGesture(event: ReactPointerEvent<HTMLElement>, resize: boolean) {
    if (maximized || event.button !== 0 || (event.target as HTMLElement).closest('button')) return;
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    gesture.current = { pointerId: event.pointerId, x: event.clientX, y: event.clientY, bounds, resize };
  }
  function moveGesture(event: ReactPointerEvent<HTMLElement>) {
    const current = gesture.current;
    if (!current || current.pointerId !== event.pointerId) return;
    const dx = event.clientX - current.x, dy = event.clientY - current.y;
    const initial = current.bounds;
    setBounds(fitWindow(current.resize
      ? { ...initial, width: Math.min(window.innerWidth - initial.x, Math.max(300, initial.width + dx)), height: Math.min(window.innerHeight - initial.y, Math.max(240, initial.height + dy)) }
      : { ...initial, x: initial.x + dx, y: initial.y + dy }));
  }
  function stopGesture() { gesture.current = null; }

  const [entries, setEntries] = useState<DiagnosticEntry[]>([]);
  const [paused, setPaused] = useState(false);
  const [level, setLevel] = useState('all');
  const [module, setModule] = useState('all');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const list = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const sequence = useRef(0);
  const following = useRef(true);
  useEffect(() => {
    let active = true;
    const update = () => { void getDiagnosticStatus().then(value => { if (active) { setEnabled(value.enabled); if (!value.enabled) { setOpen(false); setEntries([]); sequence.current++; } } }).catch(() => { /* Settings offers an explicit retry; learning is independent of diagnostics. */ }); };
    const show = () => { setOpen(true); setPaused(false); };
    update(); window.addEventListener('nautilus:diagnostics-changed', update); window.addEventListener('nautilus:open-diagnostics', show);
    return () => { active = false; sequence.current++; window.removeEventListener('nautilus:diagnostics-changed', update); window.removeEventListener('nautilus:open-diagnostics', show); };
  }, []);
  async function refresh() {
    const request = ++sequence.current;
    try {
      const value = await getDiagnosticEntries();
      if (request !== sequence.current) return;
      setEnabled(value.enabled);
      if (!value.enabled) { setOpen(false); setEntries([]); return; }
      setEntries(value.entries); setError(value.storage_error ? '部分日志文件无法读写，请检查本机存储。' : '');
    } catch (cause) { if (request === sequence.current) setError(cause instanceof Error ? cause.message : '日志读取失败。'); }
  }
  useEffect(() => {
    if (!open || !enabled) return;
    void refresh();
    if (paused) return;
    const timer = window.setInterval(() => { if (!document.hidden) void refresh(); }, 2000);
    return () => { window.clearInterval(timer); sequence.current++; };
  }, [open, enabled, paused]);
  useEffect(() => { if (open && following.current && list.current) list.current.scrollTop = list.current.scrollHeight; }, [entries, open]);
  if (!enabled) return null;
  async function clear() {
    if (!window.confirm('清空本机诊断日志？这不会删除学习资料或对话。')) return;
    sequence.current++; setBusy(true); setError('');
    try { await clearDiagnostics(); setEntries([]); await refresh(); }
    catch (cause) { setError(cause instanceof Error ? cause.message : '日志未清空。'); }
    finally { setBusy(false); }
  }
  const visible = entries.filter(entry => (level === 'all' || entry.level === level) && (module === 'all' || entry.module === module));
  return <>
    {floating && <LogLauncher buttonRef={trigger} open={open} onOpen={() => setOpen(true)} />}
    {open && <DialogPortal><section ref={panel} tabIndex={-1} role="dialog" aria-modal="false" className={`diagnostic-panel sp-surface sp-subpage${maximized ? ' is-maximized' : ''}`} style={maximized ? { left: 0, top: 0, width: '100vw', height: '100dvh' } : { left: bounds.x, top: bounds.y, width: bounds.width, height: bounds.height }} aria-label="诊断日志" onKeyDown={event => { if (event.key === 'Escape') { event.stopPropagation(); setOpen(false); requestAnimationFrame(() => trigger.current?.focus()); } }}>
      <header className="diagnostic-titlebar" onPointerDown={event => startGesture(event, false)} onPointerMove={moveGesture} onPointerUp={stopGesture} onPointerCancel={stopGesture} onLostPointerCapture={stopGesture}>
        <strong tabIndex={0} title="拖动标题栏移动窗口；方向键微调位置" onKeyDown={event => { if (!maximized && ['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(event.key)) { event.preventDefault(); setBounds(value => fitWindow({ ...value, x: value.x + (event.key === 'ArrowRight' ? 10 : event.key === 'ArrowLeft' ? -10 : 0), y: value.y + (event.key === 'ArrowDown' ? 10 : event.key === 'ArrowUp' ? -10 : 0) })); } }}>诊断日志</strong>
        <button type="button" className="icon-button" title={maximized ? '还原窗口' : '最大化日志'} aria-label={maximized ? '还原窗口' : '最大化日志'} onClick={() => setMaximized(value => !value)}>{maximized ? <Minimize2 size={16} /> : <Maximize2 size={16} />}</button>
        <button type="button" className="icon-button" title="最小化日志" aria-label="最小化日志" onClick={() => { setOpen(false); requestAnimationFrame(() => trigger.current?.focus()); }}><Minus size={18} /></button>
      </header>
      <div className="diagnostic-toolbar"><span>{paused ? '已暂停刷新，记录继续' : '实时刷新'} · {visible.length} 条</span>
        <div className="diagnostic-filter"><span>级别</span><SearchSelect label="级别" value={level} onChange={setLevel}
          options={[{ value: 'all', label: '全部' }, ...Object.entries(levels).map(([value,label]) => ({ value,label }))]} /></div>
        <div className="diagnostic-filter"><span>模块</span><SearchSelect label="模块" value={module} onChange={setModule}
          options={[{ value: 'all', label: '全部' }, ...Array.from(new Set(entries.map(entry => entry.module))).sort().map(value => ({ value, label: modules[value] ?? value }))]} /></div>
        <button type="button" className="icon-button" title={paused ? '继续刷新' : '暂停刷新'} aria-label={paused ? '继续刷新' : '暂停刷新'} onClick={() => setPaused(value => !value)}>{paused ? <Play size={15} /> : <Pause size={15} />}</button>
        <button type="button" className="icon-button" title="刷新日志" aria-label="刷新日志" onClick={() => void refresh()}><RefreshCw size={15} /></button>
        <button type="button" className="icon-button" title="清空日志" aria-label="清空日志" disabled={busy} onClick={() => void clear()}><Trash2 size={15} /></button>
      </div>
      {error && <p role="alert">{error}</p>}
      <div ref={list} className="diagnostic-entries" onScroll={event => { const node = event.currentTarget; following.current = node.scrollHeight - node.scrollTop - node.clientHeight < 40; }}>
        {!visible.length && <p>暂无符合条件的日志。</p>}
        {visible.map(entry => <article key={entry.id} className={`diagnostic-entry diagnostic-entry--${entry.level}`}><time>{new Date(entry.at).toLocaleTimeString()}</time><strong>{levels[entry.level]}</strong><span>{modules[entry.module] ?? entry.module}</span><div>
          <EntryContent entry={entry} />
        </div></article>)}
      </div>
      {!maximized && <div className="diagnostic-resize" role="slider" aria-label="调整日志窗口大小" aria-valuetext={`${Math.round(bounds.width)} × ${Math.round(bounds.height)}`} aria-valuenow={Math.round(bounds.width)} aria-valuemin={Math.min(300, window.innerWidth)} aria-valuemax={window.innerWidth} tabIndex={0} title="拖动调整大小；方向键微调" onPointerDown={event => startGesture(event, true)} onPointerMove={moveGesture} onPointerUp={stopGesture} onPointerCancel={stopGesture} onLostPointerCapture={stopGesture} onKeyDown={event => {
        if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(event.key)) return;
        event.preventDefault();
        setBounds(value => fitWindow({ ...value, width: Math.min(window.innerWidth - value.x, Math.max(300, value.width + (event.key === 'ArrowRight' ? 10 : event.key === 'ArrowLeft' ? -10 : 0))), height: Math.min(window.innerHeight - value.y, Math.max(240, value.height + (event.key === 'ArrowDown' ? 10 : event.key === 'ArrowUp' ? -10 : 0))) }));
      }}><Grip size={16} /></div>}
    </section></DialogPortal>}
  </>;
}
