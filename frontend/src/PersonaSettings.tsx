import './styles/settings-subpages.css';
import {InlineChoices} from './SearchSelect';
import { useEffect, useRef, useState } from 'react';
import { changePersona, exportPersona, getPersonas, personaKey, previewPersona, type PersonaPreview, type PersonaState, type PersonaStyle, type PersonaVersion } from './persona-api';
import './PersonaSettings.css';

const labels = { neutral: '平和', warm: '温和支持', direct: '直接明确', plain: '自然简洁', lively: '生动有趣', formal: '严谨正式', concise: '简短', balanced: '适中', detailed: '充分说明', gentle: '温和提醒' };
function PersonaSummary({ style }: { style: PersonaStyle }) {
  return <div className="persona-style">{style.character_name && <p>角色自称：{style.character_name}</p>}{style.identity && <p>{style.identity}</p>}<p>称呼用户：{style.address || '不特别称呼'} · 语气：{labels[style.tone]}</p><p>措辞：{labels[style.phrasing]} · 详略：{labels[style.detail]} · 提醒：{labels[style.reminders]}</p>{style.traits.length > 0 && <ul>{style.traits.map((item, index) => <li key={index}>{item}</li>)}</ul>}{Boolean(style.scenario_rules?.length) && <><p>不同场景</p><ul>{style.scenario_rules!.map((item, index) => <li key={index}>{item}</li>)}</ul></>}</div>;
}

export default function PersonaSettings({onDirtyChange}:{onDirtyChange?:(changed:boolean)=>void}={}) {
  const [state, setState] = useState<PersonaState | null>(null), [selected, setSelected] = useState('');
  const [editing, setEditing] = useState(false), [editingId, setEditingId] = useState<string | undefined>(), [name, setName] = useState(''), [description, setDescription] = useState('');
  const [preview, setPreview] = useState<PersonaPreview | null>(null), [busy, setBusy] = useState(false), [error, setError] = useState(''), [notice, setNotice] = useState('');
  const live = useRef(false), fileInput = useRef<HTMLInputElement>(null);
  const pending = useRef<Parameters<typeof changePersona>[0] | null>(null);
  useEffect(() => { let active = true; live.current = true; void getPersonas().then(value => { if (active) setState(value); }).catch(reason => { if (active) setError(reason.message); }); return () => { active = false; live.current = false; }; }, []);
  const profile = state?.profiles.find(item => item.id === selected), current = profile?.versions.at(-1);
  const active = state?.profiles.find(item => item.id === state.active_id)?.versions.at(-1);
  const personaDirty=editing && (preview!==null || name!==(editingId?current?.name??'':'') || description!==(editingId?current?.description??'':''));
  useEffect(()=>{onDirtyChange?.(personaDirty);return()=>onDirtyChange?.(false)},[personaDirty,onDirtyChange]);
  function edit(version?: PersonaVersion) { setEditing(true); setEditingId(version ? selected : undefined); setName(version?.name ?? ''); setDescription(version?.description ?? ''); setPreview(null); setNotice(''); setError(''); }
  async function generate() {
    setBusy(true); setError(''); setPreview(null);
    try { const result = await previewPersona({ name, description, profile_id: editingId, request_key: personaKey() }); if (live.current) setPreview(result); }
    catch (reason) { if (live.current) setError(reason instanceof Error ? reason.message : '无法生成预览，描述已保留。'); }
    finally { if (live.current) setBusy(false); }
  }
  async function importFile(file?: File) {
    if (!file) return;
    setError(''); setNotice('');
    if (file.size > 64 * 1024) { setError('人格文件不能超过64KB。'); return; }
    setBusy(true);
    try {
      const content: unknown = JSON.parse(await file.text());
      const result = await previewPersona({ package: content, request_key: personaKey() });
      if (live.current) { setEditing(true); setEditingId(undefined); setName(result.package.name); setDescription(result.package.description); setPreview(result); }
    } catch (reason) { if (live.current) setError(reason instanceof SyntaxError ? '请选择有效的人格JSON文件。' : reason instanceof Error ? reason.message : '人格文件无法读取。'); }
    finally { if (live.current) setBusy(false); }
  }
  async function change(action: Parameters<typeof changePersona>[0]['action'], extra: Partial<Parameters<typeof changePersona>[0]> = {}) {
    if (!state) return;
    pending.current ??= { action, expected_revision: state.revision, request_key: personaKey(), ...extra };
    setBusy(true); setError(''); setNotice('');
    try {
      const result = await changePersona(pending.current);
      if (!live.current) return;
      setState(result); setSelected(action === 'confirm' ? result.active_id ?? '' : selected); pending.current = null;
      setEditing(false); setPreview(null);
      setNotice(action === 'disable' ? '人格已停用。' : '人格已启用，作为全局默认。');
      window.dispatchEvent(new Event('nautilus:learning-state-changed'));
    } catch (reason) { if (live.current) { setError(reason instanceof Error ? reason.message : '保存未成功，请重试。'); pending.current = null; } }
    finally { if (live.current) setBusy(false); }
  }
  async function reload() {
    setBusy(true); setError('');
    try { const value = await getPersonas(); if (live.current) setState(value); }
    catch (reason) { if (live.current) setError(reason instanceof Error ? reason.message : '读取失败。'); }
    finally { if (live.current) setBusy(false); }
  }
  async function download() {
    if (!profile) return;
    setBusy(true); setError('');
    try {
      const value = await exportPersona(profile.id);
      if (!live.current) return;
      const name = `${value.name.replace(/[\\/:*?"<>|]/g, '_')}.persona.json`;
      const content = JSON.stringify(value, null, 2);
      const nativeFiles = (window as Window & { NautilusFiles?: { saveJson(name: string, content: string): void } }).NautilusFiles;
      if (nativeFiles) { nativeFiles.saveJson(name, content); return; }
      const url = URL.createObjectURL(new Blob([content], { type: 'application/json' }));
      const link = document.createElement('a'); link.href = url; link.download = name; link.click(); URL.revokeObjectURL(url);
    }
    catch (reason) { if (live.current) setError(reason instanceof Error ? reason.message : '导出失败。'); }
    finally { if (live.current) setBusy(false); }
  }
  return <section className="persona-settings sp-surface sp-subpage sp-stack" id="persona-settings" aria-label="老师人格">
    {!state && !error && <p role="status">正在读取人格…</p>}
    {state && <>
      {!editing && <>
      <div className="sp-sec">
        <div className="sp-sec-head"><span><b>01</b> // 默认人格</span>
          {active && <button className="sp-head-act" type="button" disabled={busy} onClick={() => void change('disable')}>停用</button>}
        </div>
        <div className="sp-card is-pad"><label className="field"><span>默认老师人格</span>
          <InlineChoices label="默认老师人格" value={state.active_id ?? ''} disabled={busy}
            onChange={id => { if (id !== (state.active_id ?? '')) void (id ? change('activate', { profile_id: id }) : change('disable')); }}>
            <option value="">未启用</option>
            {state.profiles.map(item => <option key={item.id} value={item.id}>{item.versions.at(-1)?.name}</option>)}
          </InlineChoices>
        </label></div>
      </div>
      <div className="sp-sec">
        <div className="sp-sec-head"><span><b>02</b> // 已保存人格（{state.profiles.length}）</span>
          <div className="sp-actions"><button className="sp-head-act" type="button" disabled={busy} onClick={() => edit()}>新建人格</button>
            <button className="sp-head-act" type="button" disabled={busy} onClick={() => fileInput.current?.click()}>导入</button></div>
        </div>
        <div className="sp-card">
          {!state.profiles.length && <div className="sp-row"><span className="sp-row-sub">暂无已保存人格</span></div>}
          {state.profiles.map(item => {
            const version = item.versions.at(-1);
            const enabled = state.active_id === item.id;
            return <div key={item.id} className="sp-row">
              <button className="persona-item sp-row-main" disabled={busy} type="button" aria-expanded={selected === item.id && !editing}
                onClick={() => { setSelected(selected === item.id && !editing ? '' : item.id); setEditing(false); setPreview(null); setNotice(''); }}>
                <span className="sp-row-title is-strong">{version?.name} {enabled && <span className="sp-badge is-on">默认</span>}</span>
                <span className="sp-row-sub">{version && labels[version.style.tone]} · {version && labels[version.style.detail]}</span>
              </button>
              <input className="sp-switch" type="checkbox" checked={enabled} disabled={busy} aria-label={`启用 ${version?.name}`}
                onChange={() => void (enabled ? change('disable') : change('activate', { profile_id: item.id }))} />
            </div>;
          })}
        </div>
      </div>
      </>}
      <input className="persona-file" ref={fileInput} type="file" accept=".json,application/json" aria-label="导入人格文件" disabled={busy} onChange={event => { const file = event.target.files?.[0]; event.target.value = ''; void importFile(file); }} />
      {editing && <div className="persona-editor sp-card is-pad">
        <label className="field"><span>人格名称</span><input aria-label="人格名称" value={name} maxLength={60} disabled={busy} onChange={event => { setName(event.target.value); setPreview(null); }} /></label>
        <label className="field"><span>人格描述</span><textarea rows={4} value={description} disabled={busy} placeholder="描述语气、节奏与提醒风格" onChange={event => { setDescription(event.target.value); setPreview(null); }} /></label>
        <div className="sp-actions"><button className="button button--quiet button--compact" type="button" disabled={busy || !name.trim() || !description.trim()} onClick={() => void generate()}>{busy ? '处理中…' : '生成人格预览'}</button><button className="text-button" type="button" disabled={busy} onClick={() => { setEditing(false); setPreview(null); }}>取消编辑</button></div>
        {preview && <div className="persona-preview" aria-label="人格预览"><h4>{preview.package.name}</h4><PersonaSummary style={preview.package.style} />{preview.sample_reply && <blockquote><span>说话示例</span><p>{preview.sample_reply}</p></blockquote>}{preview.issues.length > 0 && <div role="alert"><p>请先修改这些要求：</p><ul>{preview.issues.map((issue, index) => <li key={index}>{issue}</li>)}</ul></div>}<button className="button button--dark button--compact" type="button" disabled={busy || !preview.can_confirm} onClick={() => void change('confirm', { preview_id: preview.preview_id })}>确认并启用</button></div>}
      </div>}
      {current && !editing && <div className="sp-card is-pad"><div className="sp-sec-head"><span>{current.name}</span><button className="sp-head-act" type="button" disabled={busy} onClick={() => edit(current)}>编辑</button></div><details><summary>人格详情与历史</summary><PersonaSummary style={current.style} /><details><summary>原始描述</summary><p className="persona-description">{current.description}</p></details><button className="text-button" type="button" disabled={busy} onClick={() => void download()}>导出当前人格</button>
        {[...profile!.versions].reverse().map(version => <details key={version.version} className="persona-version"><summary>第{version.version}版 · {new Date(version.created_at).toLocaleString()}</summary><p>{version.name}</p><PersonaSummary style={version.style} />{version.version !== current.version && <button className="text-button" type="button" disabled={busy} onClick={() => void change('restore', { profile_id: profile!.id, version: version.version })}>恢复并启用此版</button>}</details>)}
      </details></div>}
    </>}
    {notice && <p role="status">{notice}</p>}{error && <p className="form-error" role="alert">{error}<button className="text-button" type="button" disabled={busy} onClick={() => void reload()}>读取最新人格</button></p>}
  </section>;
}
