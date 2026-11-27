import './styles/settings-subpages.css';
import { useEffect, useRef, useState } from 'react';
import { disconnectObsidianConnection, getObsidianConnection, saveObsidianConnection, type ObsidianConnection } from './api';
import { obsidianError } from './ObsidianMaterials';
import { chooseAndroidVault } from './android-vault';

/** Connection settings for one local Obsidian vault. Never nested in the outer settings form. */
export default function ObsidianSettings() {
  const android = Boolean(window.NautilusVault);
  const [connection, setConnection] = useState<ObsidianConnection | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [rootPath, setRootPath] = useState('');
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const alive = useRef(true);
  const picker = useRef<AbortController | null>(null);
  useEffect(() => { alive.current = true; return () => { alive.current = false; picker.current?.abort(); }; }, []);
  useEffect(() => { void load(); }, []);
  async function load() {
    setBusy(true); setError('');
    try {
      const data = await getObsidianConnection();
      if (!alive.current) return;
      setConnection(data.connection); setRootPath(data.connection?.root_path ?? ''); setLoaded(true);
    } catch (reason) {
      if (alive.current) setError(obsidianError(reason, '无法读取 Obsidian 连接设置。'));
    } finally { if (alive.current) setBusy(false); }
  }
  async function connect() {
    setBusy(true); setError(''); setNotice('');
    try {
      const data = await saveObsidianConnection(rootPath.trim(), connection?.revision ?? null);
      if (!alive.current) return;
      setConnection(data.connection); setRootPath(data.connection.root_path); setEditing(false);
      setNotice(`已连接笔记库「${data.connection.vault_name}」。`);
    } catch (reason) {
      if (alive.current) setError(obsidianError(reason, '连接失败，请检查路径后重试。'));
    } finally { if (alive.current) setBusy(false); }
  }
  async function chooseFolder() {
    const controller = new AbortController(); picker.current = controller;
    setBusy(true); setError(''); setNotice('');
    try {
      const path = await chooseAndroidVault(controller.signal);
      if (!path || !alive.current) return;
      const data = await saveObsidianConnection(path, connection?.revision ?? null);
      if (!alive.current) return;
      setConnection(data.connection); setRootPath(data.connection.root_path);
    } catch (reason) {
      if (alive.current && !controller.signal.aborted) setError(obsidianError(reason, '无法连接这个文件夹，请重新选择。'));
    } finally {
      if (picker.current === controller) picker.current = null;
      if (alive.current) setBusy(false);
    }
  }
  async function disconnect() {
    if (!connection) return;
    setBusy(true); setError(''); setNotice('');
    try {
      const data = await disconnectObsidianConnection(connection.revision);
      if (!alive.current) return;
      setConnection(data.connection);
      setNotice('已断开，历史引用仍保留。');
    } catch (reason) {
      if (alive.current) setError(obsidianError(reason, '断开失败，请重新读取设置后重试。'));
    } finally { if (alive.current) setBusy(false); }
  }
  const canConnect = Boolean(rootPath.trim()) && !busy;
  return <section className="obsidian-settings sp-surface sp-subpage sp-stack" aria-label="Obsidian 笔记库">
    <div className="sp-sec">
      <div className="sp-sec-head"><span><b>01</b> // Obsidian 笔记库</span>
        {loaded && <span className={`sp-badge${connection?.enabled ? ' is-on' : ''}`}>{connection?.enabled ? '已连接' : '已断开'}</span>}
      </div>
      <div className="sp-card is-pad">
    {!loaded && !error && <p role="status">正在读取连接设置…</p>}
    {loaded && !connection && android && <button type="button" className="button button--quiet" disabled={busy} onClick={() => void chooseFolder()}>{busy ? '正在选择…' : '选择手机文件夹'}</button>}
    {loaded && !connection && !android && <>
      <label className="field"><span>电脑上的笔记库完整路径</span>
        <input value={rootPath} disabled={busy} placeholder="/home/用户名/我的Vault" onChange={event => setRootPath(event.target.value)} onKeyDown={event => { if (event.key === 'Enter') { event.preventDefault(); if (canConnect) void connect(); } }} />
      </label>
      <button type="button" className="button button--quiet" disabled={!canConnect} onClick={() => void connect()}>{busy ? '连接中…' : '连接笔记库'}</button>
    </>}
    {connection && <>
      <div className="sp-row-main"><strong className="sp-row-title">{connection.vault_name}</strong>
        {!android && <span className="sp-row-sub">{connection.root_path}</span>}
      </div>
      <div className="sp-actions">
        {connection.enabled
          ? <button type="button" className="button button--quiet" disabled={busy} onClick={() => void disconnect()}>断开连接</button>
          : <button type="button" className="button button--quiet" disabled={busy} onClick={() => void (android ? chooseFolder() : connect())}>{busy ? '连接中…' : '重新连接'}</button>}
        {android
          ? connection.enabled && <button type="button" className="button button--quiet" disabled={busy} onClick={() => void chooseFolder()}>更换文件夹</button>
          : <button type="button" className="button button--quiet" disabled={busy} onClick={() => { setEditing(value => !value); setRootPath(connection.root_path); setError(''); }}>{editing ? '取消' : '更换文件夹'}</button>}
      </div>
      {editing && !android && <div className="sp-stack">
        <label className="field"><span>电脑上的笔记库完整路径</span>
          <input value={rootPath} disabled={busy} onChange={event => setRootPath(event.target.value)} onKeyDown={event => { if (event.key === 'Enter') { event.preventDefault(); if (canConnect) void connect(); } }} />
        </label>
        <button type="button" className="button button--dark" disabled={!canConnect} onClick={() => void connect()}>{busy ? '保存中…' : '保存新路径'}</button>
        <small className="form-hint">更换文件夹后，已保存的引用仍指向原笔记库。</small>
      </div>}
    </>}
    <p className="sp-hint">只读访问笔记，选入对话的内容会发给当前模型。</p>
      </div>
    </div>
    {notice && <p role="status">{notice}</p>}
    {error && <p className="form-error" role="alert">{error}</p>}
  </section>;
}
