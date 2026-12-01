import { createPortal } from 'react-dom';
import { usePictureAttachment } from "./StudyImageRoom";
import { deviceDraftKey, readLocalDraft, writeLocalDraft, type AttachmentDraft } from './device-drafts';
import { useContext, useEffect, useRef, useState } from 'react';
import UploadedPicker from './UploadedPicker';
import AttachmentCamera from './AttachmentCamera';
import { Plus, FileText, Image, History, Camera } from 'lucide-react';
import { getMaterials, uploadMaterial, type MaterialKind, type MaterialVersion, type SourceScope } from './api';
import { AttachmentDialog, AttachmentOcrReview, AttachmentPreview } from './AttachmentReview';
import AttachmentCard from './AttachmentCard';
import ImageModelSettings from './ImageModelSettings';
import AttachmentInputChoice from './AttachmentInputChoice';
import { attachmentChanged, attachmentError, imageFileAccept, latestUploadedAttachments, materialFileAccept, uploadedAttachments } from './AttachmentSupport';
import './styles/composer-attachments.css';
import ComposerDrawer, { ComposerToolsContext } from './ComposerDrawer';

export default function ComposerAttachments({ kind, id, identity, contextKey, scope, versions, onChange, onVersions, onEnsure, onDraftChange, onBusyChange, clearSignal = 0, disabled, supportsImages, discussionModel, triggerSlot }: {
  triggerSlot?: HTMLElement | null; kind: MaterialKind; id: string | null; identity: string | null; contextKey?: string; scope: SourceScope; versions: MaterialVersion[];
  onChange: (scope: SourceScope) => Promise<boolean> | void; onVersions: (versions: MaterialVersion[]) => void;
  onEnsure?: () => Promise<string>; onDraftChange?: (ids: string[]) => void; onBusyChange?: (busy: boolean) => void; clearSignal?: number; disabled?: boolean; supportsImages?: boolean | null; discussionModel?: boolean;
}) {
  const composerTools = useContext(ComposerToolsContext);
  const [menu, setMenu] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [uploading, setUploading] = useState('');
  const [localVersions, setLocalVersions] = useState<MaterialVersion[]>([]);
  const [draftIds, setDraftIds] = useState<string[]>([]);
  const draftKey = id ? deviceDraftKey(identity, 'attachments-' + kind, id) : null;
  const draftContext = JSON.stringify([draftKey, contextKey]);
  const [loadedDraftContext, setLoadedDraftContext] = useState('');
  const lastClearSignal = useRef(clearSignal);
  const draft = useRef<string[]>([]);
  const [preview, setPreview] = useState<MaterialVersion | null>(null);
  const [review, setReview] = useState<MaterialVersion | null>(null);
  const [settings, setSettings] = useState(false);
  const [unselected, setUnselected] = useState<string[]>([]);
  const [history, setHistory] = useState(false);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [camera, setCamera] = useState(false);
  const [chosenIds, setChosenIds] = useState<string[]>([]);
  const inputImage = useRef<HTMLInputElement>(null);
  const inputFile = useRef<HTMLInputElement>(null);
  const plus = useRef<HTMLButtonElement>(null);
  const popover = useRef<HTMLDivElement>(null);
  const scene = !!composerTools;
  useEffect(() => {
    if (!menu || !scene) return;
    const outside = (event: PointerEvent) => {
      if (!(event.target instanceof Node) || plus.current?.contains(event.target) || popover.current?.contains(event.target)) return;
      if (!popover.current?.querySelector('button[aria-expanded="true"]')) setMenu(false);
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || popover.current?.querySelector('button[aria-expanded="true"]')) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      setMenu(false);
      plus.current?.focus();
    };
    document.addEventListener('pointerdown', outside, true);
    document.addEventListener('keydown', escape, true);
    return () => {
      document.removeEventListener('pointerdown', outside, true);
      document.removeEventListener('keydown', escape, true);
    };
  }, [menu, scene]);
  const generation = useRef(0);
  const creating = useRef(false);
  const operation = useRef(false);
  const live = useRef({ kind, id, identity, contextKey, scope, versions, onChange, onVersions, onDraftChange, onBusyChange });
  const previous = live.current;
  const preparingInitial = previous.id === null && id !== null && previous.kind === kind && previous.contextKey === contextKey;
  if (previous.kind !== kind || previous.contextKey !== contextKey || previous.id !== id && !(creating.current && previous.id === null) || previous.identity !== identity && !(creating.current && previous.identity === null)) generation.current++;
  live.current = { kind, id, identity, contextKey, scope, versions, onChange, onVersions, onDraftChange, onBusyChange };
  function updateDraft(ids: string[]) { draft.current = ids; setDraftIds(ids); live.current.onDraftChange?.(ids); }
  useEffect(() => {
    if (creating.current && id) { setLoadedDraftContext(draftContext); return; }
    if (!preparingInitial) setMenu(false);
    setBusy(false); setError(''); setUploading(''); setLocalVersions([]); setPreview(null); setReview(null); setSettings(false); setUnselected([]); setHistory(false); setHistoryLoading(false); setChosenIds([]); setCamera(false);
    const saved = readLocalDraft<AttachmentDraft>(draftKey);
    updateDraft(Array.isArray(saved?.ids) ? saved.ids.filter(value => typeof value === 'string') : []);
    setUnselected(Array.isArray(saved?.unselected) ? saved.unselected.filter(value => typeof value === 'string') : []);
    setLoadedDraftContext(draftContext); operation.current = false;
  }, [kind, id, identity, contextKey]);
  useEffect(() => {
    if (lastClearSignal.current === clearSignal) return;
    lastClearSignal.current = clearSignal;
    updateDraft([]); setUnselected([]);
  }, [clearSignal]);
  useEffect(() => {
    if (loadedDraftContext !== draftContext) return;
    if (!writeLocalDraft(draftKey, draftIds.length || unselected.length ? { ids: draftIds, unselected } : null)) setError('附件草稿暂时无法保存到本机。');
  }, [loadedDraftContext, draftContext, draftKey, draftIds, unselected]);
  useEffect(() => { live.current.onBusyChange?.(busy || unselected.some(versionId => !scope.version_ids.includes(versionId))); }, [busy, unselected, scope.version_ids]);
  useEffect(() => () => { generation.current++; live.current.onBusyChange?.(false); }, []);
  const purgedGroups = new Set(versions.filter(item => item.purged_at).map(item => item.material_id));
  useEffect(() => {
    const purged = new Set(versions.filter(item => item.purged_at).map(item => item.material_id));
    if (!purged.size) return;
    const retained = (versionId: string) => ![...versions, ...localVersions].some(item => item.id === versionId && purged.has(item.material_id));
    setLocalVersions(previous => previous.filter(item => !purged.has(item.material_id)));
    setPreview(previous => previous && purged.has(previous.material_id) ? null : previous);
    setReview(previous => previous && purged.has(previous.material_id) ? null : previous);
    setUnselected(previous => previous.filter(retained)); setChosenIds(previous => previous.filter(retained)); updateDraft(draft.current.filter(retained));
  }, [versions]);
  const all = [...new Map([...localVersions, ...versions].map(item => [item.id, item])).values()].filter(item => !item.purged_at && !purgedGroups.has(item.material_id));
  const files = uploadedAttachments(all);
  const groups = latestUploadedAttachments(all);
  const cards = files.filter(item => draftIds.includes(item.id) && scope.version_ids.includes(item.id) || unselected.includes(item.id));
  function scopeWith(selected: MaterialVersion[]): SourceScope {
    const latest = live.current.scope;
    const materialIds = new Set(selected.map(item => item.material_id));
    const known = [...live.current.versions, ...localVersions, ...selected];
    const rest = latest.version_ids.filter(versionId => !known.some(item => item.id === versionId && materialIds.has(item.material_id)));
    const ids = [...rest, ...selected.map(item => item.id)];
    const images = (latest.image_version_ids ?? []).filter(versionId => ids.includes(versionId));
    const { image_version_ids: _previous, ...base } = latest;
    return { ...base, mode: latest.mode === 'unspecified' ? 'reference' : latest.mode, version_ids: ids, ...(images.length ? { image_version_ids: images } : {}) };
  }
  async function reference(selected: MaterialVersion[], target = live.current.id, expected = generation.current): Promise<boolean> {
    if (!target || generation.current !== expected || live.current.id !== target) return false;
    const applied = await live.current.onChange(scopeWith(selected));
    if (generation.current !== expected) return false;
    if (applied === false) { setError('附件已保存，但尚未加入本次附件。请核对当前状态后重试。'); return false; }
    const materialIds = new Set(selected.map(item => item.material_id));
    const known = [...live.current.versions, ...localVersions, ...selected];
    updateDraft([...draft.current.filter(versionId => !known.some(item => item.id === versionId && materialIds.has(item.material_id))), ...selected.map(item => item.id)]);
    setUnselected(previous => previous.filter(value => !selected.some(item => item.id === value) && !known.some(item => item.id === value && materialIds.has(item.material_id)))); setError(''); return true;
  }
  async function upload(fileList: FileList | File[] | null) {
    if (!fileList?.length || operation.current || disabled) return false;
    const chosen = [...fileList]; const expected = generation.current;
    operation.current = true; setBusy(true); setMenu(false); setError('');
    let target = id;
    const failures: string[] = [];
    const valid = () => generation.current === expected && (live.current.id === target || creating.current && live.current.id === null);
    try {
      if (!target) {
        if (!onEnsure) throw new Error('请先打开对话。');
        creating.current = true; target = await onEnsure();
        if (!valid()) return false;
      }
      for (const file of chosen) {
        if (!valid()) break;
        setUploading(file.name);
        let savedResult: MaterialVersion | null = null;
        try {
          const saved = await uploadMaterial(kind, target, file); savedResult = saved;
          attachmentChanged(kind, target);
          if (!valid()) break;
          setLocalVersions(previous => [...previous.filter(item => item.id !== saved.id), saved]);
          const data = await getMaterials(kind, target);
          if (!valid()) break;
          live.current.onVersions(data.versions);
          // Use the latest parent scope after both awaits, never the selection at upload start.
          const applied = await reference([saved], target, expected);
          if (!applied && valid()) { setUnselected(previous => [...new Set([...previous, saved.id])]); failures.push(`${file.name}：已保存，尚未加入本次附件，可重试添加。`); }
        } catch (reason) { if (valid()) { if (savedResult) { setUnselected(previous => [...new Set([...previous, savedResult!.id])]); failures.push(`${file.name}：已保存，可重试添加。${attachmentError(reason)}`); } else failures.push(`${file.name}：${attachmentError(reason)}`); } }
      }
      if (valid() && failures.length) setError(failures.join('\n'));
      return valid() && failures.length === 0;
    } catch (reason) { if (generation.current === expected) setError(attachmentError(reason)); return false; }
    finally {
      creating.current = false;
      if (generation.current === expected) { operation.current = false; setBusy(false); setUploading(''); }
      if (inputFile.current) inputFile.current.value = ''; if (inputImage.current) inputImage.current.value = '';
    }
  }
  usePictureAttachment(id && !disabled ? file => upload([file]) : null);
  async function confirmed(version: MaterialVersion) {
    const current = generation.current;
    setLocalVersions(previous => [...previous.filter(item => item.id !== version.id), version]);
    setUnselected(previous => [...new Set([...previous, version.id])]);
    if (live.current.id) {
      const fresh = await getMaterials(kind, live.current.id);
      if (generation.current !== current) return false;
      live.current.onVersions(fresh.versions);
    }
    return reference([version], live.current.id, current);
  }
  async function removeReference(version: MaterialVersion) {
    if (unselected.includes(version.id) && !scope.version_ids.includes(version.id)) { setUnselected(previous => previous.filter(value => value !== version.id)); setError(''); return; }
    const expected = generation.current;
    const latest = live.current;
    const remaining = latest.scope.version_ids.filter(value => value !== version.id);
    const images = (latest.scope.image_version_ids ?? []).filter(value => remaining.includes(value));
    const { image_version_ids: _previous, ...base } = latest.scope;
    const applied = await latest.onChange({ ...base, version_ids: remaining, mode: remaining.length || latest.scope.knowledge_base ? latest.scope.mode : 'unspecified', ...(images.length ? { image_version_ids: images } : {}) });
    if (generation.current !== expected) return;
    if (applied === false) setError('移除未保存，请核对当前状态后重试。');
    else { updateDraft(draft.current.filter(value => value !== version.id)); setUnselected(previous => previous.filter(value => value !== version.id)); setError(''); }
  }
  async function openHistory() {
    setMenu(false); setHistory(true); setChosenIds([]); setCamera(false); setError('');
    if (!id) return;
    const expected = generation.current; const target = id; setHistoryLoading(true);
    try { const fresh = await getMaterials(kind, target); if (generation.current === expected && live.current.id === target) live.current.onVersions(fresh.versions); }
    catch (reason) { if (generation.current === expected) setError(attachmentError(reason)); }
    finally { if (generation.current === expected) setHistoryLoading(false); }
  }
  async function addHistory() {
    if (busy || !chosenIds.length) return;
    const expected = generation.current; setBusy(true);
    try { if (await reference(groups.filter(item => chosenIds.includes(item.id))) && generation.current === expected) setHistory(false); }
    catch (reason) { if (generation.current === expected) setError(attachmentError(reason)); }
    finally { if (generation.current === expected) setBusy(false); }
  }
  const imageSelected = files.some(item => scope.version_ids.includes(item.id) && (item.attachment?.mode === 'image' || scope.image_version_ids?.includes(item.id)));
  const attachmentActions = <div className="attachment-quick-actions">
    <button disabled={disabled||busy} type="button" onClick={()=>{setMenu(false);setCamera(true);}}><span><Camera/></span>拍照</button>
    <button disabled={disabled||busy} type="button" onClick={()=>{inputImage.current?.click();setMenu(false);}}><span><Image/></span>图片</button>
    <button disabled={disabled||busy} type="button" onClick={()=>{inputFile.current?.click();setMenu(false);}}><span><FileText/></span>文件</button>
    {!composerTools && <button disabled={disabled||busy} type="button" onClick={()=>void openHistory()}><span><History/></span>已上传</button>}
  </div>;
  const picker = <div className="attachment-picker" onKeyDown={event => {
      if (event.key === 'Escape' && menu) { event.preventDefault(); event.stopPropagation(); setMenu(false); plus.current?.focus(); }
    }}><button ref={plus} className="icon-button attachment-plus" type="button" aria-label={composerTools ? "更多输入功能" : "添加图片或文件"} aria-expanded={menu} disabled={disabled || busy} onClick={() => setMenu(value => !value)}><Plus size={20} /></button>
      <input ref={inputImage} type="file" aria-label="选择上传图片" accept={imageFileAccept} multiple hidden onChange={event => void upload(event.target.files)} />
      <input ref={inputFile} type="file" aria-label="选择上传文件" accept={materialFileAccept} multiple hidden onChange={event => void upload(event.target.files)} />
    </div>;
  return <div className="composer-attachments">
    {triggerSlot ? createPortal(picker, triggerSlot) : picker}
    {composerTools ? menu && <div ref={popover} className="composer-plus-popover" role="dialog" aria-label="更多输入功能">
      {attachmentActions}
      <div className="plus-divider" />
      <div className="attachment-extra-actions" data-empty-materials={scope.version_ids.length === 0}>
        {composerTools.tools}
        <button type="button" aria-label="已上传" disabled={disabled || busy} onClick={() => void openHistory()}><History/>已上传附件</button>
      </div>
    </div> : <ComposerDrawer open={menu} onClose={()=>setMenu(false)} title="更多输入功能" className="composer-more-drawer">
      {attachmentActions}
    </ComposerDrawer>}
    {camera && <AttachmentCamera onClose={()=>{setCamera(false);setMenu(true);}} onPhoto={file=>{setCamera(false);void upload([file]);}}/>}
    {(cards.length > 0 || busy || error) && <div className="composer-attachment-cards" aria-label="待发送附件">
      {busy && !history && <p role="status">正在保存附件：{uploading || '正在打开对话…'}</p>}
      {id && cards.length > 0 && <div className="composer-attachment-strip">{cards.map(version => <AttachmentCard key={version.id} kind={kind} id={id} version={version} disabled={disabled || busy} pending={unselected.includes(version.id) && !scope.version_ids.includes(version.id)} onOpen={() => setPreview(version)} onRemove={() => void removeReference(version)} onRetry={() => void reference([version])} />)}</div>}
      {imageSelected && supportsImages !== true && <p className="attachment-model-hint">{supportsImages === false ? '当前模型不支持图片。' : '当前模型的图片能力未确认。'}{discussionModel ? '可到学习室更换模型，或识别文字。' : '可更换模型，或识别文字。'} <button className="text-button" type="button" onClick={() => setSettings(true)}>图片与 OCR 模型设置</button></p>}
      {error && !history && <p className="form-error" role="alert">{error}</p>}
    </div>}
    {history && <UploadedPicker kind={kind} id={id} items={groups} chosen={chosenIds} loading={historyLoading} busy={busy||!!disabled} error={error}
      toggle={key=>setChosenIds(prev=>prev.includes(key)?prev.filter(v=>v!==key):[...prev,key])}
      onClose={()=>{setHistory(false);setMenu(true);}} onAdd={()=>void addHistory()}/>}
    {id && preview && <AttachmentPreview key={`${id}:${preview.id}`} kind={kind} id={id} version={preview} onClose={() => setPreview(null)}>
      <AttachmentInputChoice version={preview} scope={scope} disabled={disabled || busy} onChange={onChange} />
      {preview.attachment && ['image', 'pdf'].includes(preview.attachment.kind) && (!preview.inherited || preview.library) && <button className="button button--quiet" type="button" disabled={disabled || busy} onClick={() => { setPreview(null); setReview(preview); }}>{preview.attachment.origin === 'ocr' ? '修改核对文字' : '识别与核对文字'}</button>}
    </AttachmentPreview>}
    {id && review && <AttachmentOcrReview key={`${id}:${review.id}`} kind={kind} id={id} version={review} onConfirmed={confirmed} onClose={() => setReview(null)} />}
    {settings && <AttachmentDialog title="图片与 OCR 模型设置" onClose={() => setSettings(false)}><ImageModelSettings /></AttachmentDialog>}
  </div>;
}
