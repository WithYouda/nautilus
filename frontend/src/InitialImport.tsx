import { ChevronRight } from 'lucide-react';
import './styles/settings-subpages.css';
import { useEffect, useRef, useState } from 'react';
import DialogPortal from './DialogPortal';
import './styles/initial-import.css';

type Availability = { available: boolean; can_import?: boolean; reason?: string };
type Review = { digest: string; conversations: number; messages: number; originals: number; material_versions: number; plans: number; settings: number };
async function request<T>(path = '', init?: RequestInit): Promise<T> {
  const response = await fetch('/api/initial-import' + path, init);
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new Error(typeof body?.detail === 'string' ? body.detail : '导入未完成，请重试。');
  }
  return response.status === 204 ? undefined as T : response.json();
}

export default function InitialImport() {
  const [availability, setAvailability] = useState<Availability | null>(null);
  const [open, setOpen] = useState(false), [review, setReview] = useState<Review | null>(null);
  const [busy, setBusy] = useState(false), [confirming, setConfirming] = useState(false), [error, setError] = useState('');
  const file = useRef<HTMLInputElement>(null), trigger = useRef<HTMLButtonElement>(null);
  const abort = useRef<AbortController | null>(null), epoch = useRef(0), mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    void request<Availability>().then(value => { if (mounted.current) setAvailability(value); }).catch(() => {});
    const failed = () => { setBusy(false); setConfirming(false); setError('暂时无法重新打开，请退出应用后重试。'); };
    window.addEventListener('nautilus-import-restart-failed', failed);
    return () => { mounted.current = false; epoch.current++; abort.current?.abort(); window.removeEventListener('nautilus-import-restart-failed', failed); };
  }, []);
  async function close() {
    if (confirming) return;
    epoch.current++; abort.current?.abort(); setOpen(false); setReview(null); setError(''); setBusy(true);
    try { await request('', { method: 'DELETE' }); } catch { /* A confirmed import is recovered on the next native startup. */ }
    finally { if (mounted.current) { setBusy(false); trigger.current?.focus(); } }
  }
  useEffect(() => {
    if (!open) return;
    const escape = (event: KeyboardEvent) => { if (event.key === 'Escape') void close(); };
    window.addEventListener('keydown', escape); return () => window.removeEventListener('keydown', escape);
  }, [open, confirming]);
  async function choose(selected?: File) {
    if (!selected || busy) return;
    const current = ++epoch.current; const controller = new AbortController(); abort.current = controller;
    setBusy(true); setReview(null); setError('');
    const body = selected;
    try { const value = await request<Review>('/preview', { method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body, signal: controller.signal }); if (mounted.current && epoch.current === current) setReview(value); }
    catch (reason) { if (mounted.current && epoch.current === current && !controller.signal.aborted) setError(reason instanceof Error ? reason.message : '文件无法读取。'); }
    finally { if (mounted.current && epoch.current === current) setBusy(false); if (file.current) file.current.value = ''; }
  }
  async function confirm() {
    if (!review || busy) return;
    setBusy(true); setConfirming(true); setError('');
    try {
      const value = await request<{ restart_token: string }>('/confirm', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ digest: review.digest }) });
      if (!window.NautilusSession?.restartForImport?.(value.restart_token)) throw new Error('导入已确认，请重新打开应用。');
    } catch (reason) { setError(reason instanceof Error ? reason.message : '导入未完成。'); setBusy(false); setConfirming(false); }
  }
  if (!availability?.available) return null;
  return <><button className="sync-settings-link sp-row" ref={trigger} disabled={busy} onClick={() => { setOpen(true); setError(''); }}><span className="sp-row-title">从电脑导入数据</span><ChevronRight size={16} aria-hidden="true" /></button>
    {open && <DialogPortal><div className="dialog-backdrop" role="presentation" onMouseDown={event => { if (event.target === event.currentTarget) void close(); }}>
      <section className="initial-import-dialog sp-surface sp-subpage" role="dialog" aria-modal="true" aria-labelledby="initial-import-title">
        <h2 id="initial-import-title">导入学习数据</h2>
        {availability.can_import ? <>
          {review ? <><p>{review.conversations} 个对话 · {review.messages} 条消息<br />{review.originals} 份原件 · {review.material_versions} 个资料版本<br />{review.plans} 个计划 · {review.settings} 组设置</p>
            <p>导入后，请在本机重新填写密钥并授权文件夹。</p>
            <button className="button button--dark" disabled={busy} onClick={() => void confirm()}>{confirming ? '正在导入…' : '确认导入'}</button></>
            : <><p>选择从电脑导出的学海无涯数据文件。</p><button className="button button--quiet" disabled={busy} onClick={() => file.current?.click()}>{busy ? '正在检查文件…' : '选择文件'}</button></>}
          <input ref={file} type="file" accept=".nautilus,.zip" hidden aria-label="选择学习数据文件" onChange={event => void choose(event.target.files?.[0])} />
        </> : <p>{availability.reason === 'initial_import_target_drafts' ? '请先处理此设备尚未发送的草稿。' : '此设备已有内容或设置，无法直接导入。'}</p>}
        {error && <p role="alert" className="form-error">{error}</p>}
        <div className="initial-import-actions"><button className="text-button" aria-label="关闭导入" disabled={confirming} onClick={() => void close()}>{review ? '取消导入' : '返回'}</button></div>
      </section>
    </div></DialogPortal>}
  </>;
}
