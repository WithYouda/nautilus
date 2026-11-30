import { createContext, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { ChevronDown, Download, FileText, Folder } from 'lucide-react';
import type { MaterialKind } from './api';
import { attachmentChanged, attachmentError } from './AttachmentSupport';
import DialogPortal from './DialogPortal';
import StudyPictureViewer, { usePictureDialog } from './StudyPictureViewer';
import { canStorePicture, downloadPicture, pngFrom, pngName, readPicture, savePicture, type ImageScope, type StudyPicture } from './study-image-files';
import './styles/study-picture.css';

type Point = { x: number; y: number };
type Attach = (file: File) => Promise<boolean>;
type PictureRoom = { open: (picture: StudyPicture, at?: Point) => void; register: (attach: Attach) => () => void };
const PictureContext = createContext<PictureRoom | null>(null);

export function usePictureAttachment(attach: Attach | null) {
  const room = useContext(PictureContext), live = useRef(attach);
  live.current = attach;
  const enabled = !!attach;
  useLayoutEffect(() => {
    if (room && enabled) return room.register(file => live.current?.(file) ?? Promise.resolve(false));
  }, [room, enabled]);
}

export function StudyImageRoom({ kind, id, children }: { kind: MaterialKind; id: string | null; children: ReactNode }) {
  const current = kind + ':' + (id ?? '');
  const [active, setActive] = useState<{ key: string; picture: StudyPicture; point?: Point } | null>(null);
  const handler = useRef<Attach | null>(null);
  const context = useMemo<PictureRoom>(() => ({
    open: (picture, point) => setActive({ key: current, picture, point }),
    register: attach => { handler.current = attach; return () => { if (handler.current === attach) handler.current = null; }; },
  }), [current]);
  useEffect(() => { setActive(previous => previous?.key === current ? previous : null); }, [current]);
  return <PictureContext.Provider value={context}>{children}
    {active?.key === current && <DialogPortal><PictureSession picture={active.picture} at={active.point} scope={id ? { kind, id } : null}
      attach={handler.current ? async file => !!(await handler.current?.(file)) : null} close={() => setActive(null)} /></DialogPortal>}
  </PictureContext.Provider>;
}

export function StudyMarkdownImage({ src, alt, title, className, label }: { src: string; alt: string; title?: string; className?: string; label?: string }) {
  const room = useContext(PictureContext);
  const timer = useRef(0), origin = useRef<Point | null>(null), suppressed = useRef(false);
  const clear = useCallback(() => { window.clearTimeout(timer.current); origin.current = null; }, []);
  useEffect(() => clear, [src, clear]);
  const im = <img src={src || undefined} alt={alt} title={title} draggable={false} referrerPolicy="no-referrer" />;
  if (!src || !room) return im;
  const picture = { src, name: alt || title || '图片' };
  return <button type="button" className={className || 'study-picture-thumb'} aria-label={label || '查看图片：' + picture.name}
    onPointerDown={e => {
      clear(); suppressed.current = false;
      if (!e.isPrimary || e.button !== 0) return;
      const at = { x: e.clientX, y: e.clientY }; origin.current = at;
      timer.current = window.setTimeout(() => { suppressed.current = true; room.open(picture, at); }, 480);
    }}
    onPointerMove={e => { if (origin.current && Math.hypot(e.clientX - origin.current.x, e.clientY - origin.current.y) > 8) clear(); }}
    onPointerCancel={clear} onPointerLeave={clear} onPointerUp={clear}
    onContextMenu={e => { e.preventDefault(); e.stopPropagation(); clear(); suppressed.current = true; room.open(picture, { x: e.clientX, y: e.clientY }); }}
    onClick={e => { e.preventDefault(); e.stopPropagation(); if (!suppressed.current) room.open(picture); suppressed.current = false; }}>{im}</button>;
}

function PictureSession({ picture, scope, at, attach, close }: { picture: StudyPicture; scope: ImageScope | null; at?: Point; attach: Attach | null; close: () => void }) {
  const [menu, setMenu] = useState(!!at), [picker, setPicker] = useState<File | null>(null);
  const [message, setMessage] = useState(''), [busy, setBusy] = useState(false);
  const lock = useRef(false), alive = useRef(true), request = useRef<AbortController | null>(null), notice = useRef(0);
  const originalFile = useRef<Promise<File> | null>(null);
  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; request.current?.abort(); window.clearTimeout(notice.current); };
  }, []);
  function original() {
    if (!originalFile.current) {
      const controller = new AbortController(); request.current = controller;
      originalFile.current = readPicture(picture, scope, controller.signal).catch(e => { originalFile.current = null; throw e; });
    }
    return originalFile.current;
  }
  function inform(text: string) {
    if (!alive.current) return;
    setMessage(text); window.clearTimeout(notice.current);
    notice.current = window.setTimeout(() => { setMessage(''); }, 3800);
  }
  function dismiss() {
    if (picker && !at) setPicker(null);
    else close();
  }
  useEffect(() => {
    const back = (event: Event) => { event.preventDefault(); dismiss(); };
    document.addEventListener('nautilus:study-back', back);
    return () => document.removeEventListener('nautilus:study-back', back);
  });
  async function run(work: () => Promise<void>) {
    if (lock.current || !alive.current) return;
    lock.current = true; setBusy(true); setMessage('');
    try { await work(); }
    catch (reason) { inform(attachmentError(reason)); }
    finally { lock.current = false; if (alive.current) setBusy(false); }
  }
  async function materialFile() {
    const file = await original();
    if (canStorePicture(file)) return file;
    const image = new Image(), url = URL.createObjectURL(file);
    try {
      image.src = url; await image.decode();
      if (image.naturalWidth * image.naturalHeight > 32_000_000) throw Error('这张图太大，暂时无法保存。');
      const canvas = document.createElement('canvas'); canvas.width = image.naturalWidth; canvas.height = image.naturalHeight;
      const ctx = canvas.getContext('2d'); if (!ctx) throw Error('图片读取失败。');
      ctx.drawImage(image, 0, 0); return pngFrom(canvas, pngName(file.name, false));
    } finally { URL.revokeObjectURL(url); }
  }
  async function save(destination: 'room' | 'library') {
    if (!scope || !picker) return;
    await savePicture(scope, picker, destination); attachmentChanged(scope.kind, scope.id);
    if (!alive.current) return;
    setPicker(null);
    const done = '已保存到' + (destination === 'room' ? '当前对话资料' : '个人资料库');
    if (at) { setMenu(false); setMessage(done); notice.current = window.setTimeout(close, 1800); }
    else inform(done);
  }
  async function add(file: File) {
    if (!alive.current) return;
    if (!attach || !await attach(file)) throw Error('暂时无法加入输入框，请核对附件后重试。');
    if (alive.current) close();
  }
  return <>
    {!at && <StudyPictureViewer picture={picture} original={original} close={close} busy={busy} canSave={!!scope} canAttach={!!attach} run={run}
      download={downloadPicture} attach={add} pick={setPicker} message={picker ? '' : message} />}
    {menu && at && <PictureDialog name="图片操作" at={at} close={close}>
      <button type="button" disabled={busy} onClick={() => void run(async () => {
        const file = await original(); if (alive.current) { await downloadPicture(file); close(); }
      })}><Download />下载</button>
      {scope && <button type="button" disabled={busy} onClick={() => void run(async () => {
        const file = await materialFile(); if (alive.current) { setMenu(false); setPicker(file); }
      })}><Folder />保存到资料区</button>}
      {message && <p role="status">{message}</p>}
    </PictureDialog>}
    {picker && <PictureDialog name="保存到资料区" close={dismiss}><header><strong>保存到资料区</strong><button type="button" aria-label="取消保存" onClick={dismiss}><ChevronDown /></button></header>
      <button type="button" disabled={busy} onClick={() => void run(() => save('room'))}><FileText />当前对话资料</button>
      <button type="button" disabled={busy} onClick={() => void run(() => save('library'))}><Folder />个人资料库</button>
      {message && <p role="status">{message}</p>}
    </PictureDialog>}
    {at && !menu && !picker && message && <p role="status" className="study-picture-notice">{message}</p>}
  </>;
}

function PictureDialog({ name, at, close, children }: { name: string; at?: Point; close: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null), outside = useRef(false);
  usePictureDialog(ref);
  useLayoutEffect(() => {
    const d = ref.current;
    if (!at || !d) return;
    d.style.left = Math.max(7, Math.min(innerWidth - d.offsetWidth - 7, at.x - 15)) + 'px';
    d.style.top = Math.max(7, Math.min(innerHeight - d.offsetHeight - 7, at.y + 6)) + 'px';
  }, [at]);
  return <dialog ref={ref} aria-label={name} className={'study-picture-dialog' + (at ? ' is-context' : '')}
    onCancel={e => { e.preventDefault(); close(); }}
    onPointerDown={e => {
      const r = e.currentTarget.getBoundingClientRect(); outside.current = e.target === e.currentTarget && (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom);
    }} onClick={e => { if (outside.current && e.target === e.currentTarget) close(); outside.current = false; }}>
    {children}</dialog>;
}
