import { useEffect, useLayoutEffect, useRef, useState, type PointerEvent, type RefObject } from 'react';
import { ArrowLeft, Download, Pencil, Highlighter, Undo2, Redo2, Minus, Plus, Maximize } from 'lucide-react';
import { canStorePicture, pngFrom, pngName, type StudyPicture } from './study-image-files';

type Point = { x: number; y: number };
type Stroke = { points: Point[]; color: string; width: number; marker: boolean };
type Pointer = Point & { start: Point; multi: boolean; dragged: boolean };
const point = (event: { clientX: number; clientY: number }): Point => ({ x: event.clientX, y: event.clientY });
const distance = (a: Point, b: Point) => Math.hypot(a.x - b.x, a.y - b.y);
const center = (a: Point, b: Point) => ({ x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 });

function draw(ctx: CanvasRenderingContext2D, line: Stroke) {
  const [first, ...rest] = line.points;
  ctx.save(); ctx.strokeStyle = ctx.fillStyle = line.color; ctx.globalAlpha = line.marker ? .38 : 1;
  ctx.lineWidth = line.width; ctx.lineCap = ctx.lineJoin = 'round'; ctx.beginPath();
  if (rest.some(pt => pt.x !== first.x || pt.y !== first.y)) {
    ctx.moveTo(first.x, first.y);
    for (const pt of rest) ctx.lineTo(pt.x, pt.y);
    ctx.stroke();
  } else { ctx.arc(first.x, first.y, line.width / 2, 0, Math.PI * 2); ctx.fill(); }
  ctx.restore();
}

export function usePictureDialog(ref: RefObject<HTMLDialogElement | null>) {
  useLayoutEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    dialog.showModal();
    return () => { dialog.close(); };
  }, [ref]);
}

type ViewerProps = {
  picture: StudyPicture; original: () => Promise<File>; close: () => void;
  canAttach: boolean; canSave: boolean; busy: boolean; message: string;
  run: (work: () => Promise<void>) => void; download: (file: File) => Promise<void>;
  attach: (file: File) => Promise<void>; pick: (file: File) => void;
};
export default function StudyPictureViewer({ picture, original, close, canAttach, canSave, busy, message, run, download, attach, pick }: ViewerProps) {
  const dialog = useRef<HTMLDialogElement>(null), stage = useRef<HTMLDivElement>(null), board = useRef<HTMLDivElement>(null);
  const ink = useRef<HTMLCanvasElement>(null), bitmap = useRef<HTMLImageElement | null>(null);
  const source = useRef<HTMLImageElement>(null), output = useRef<HTMLOutputElement>(null);
  const [ready, setReady] = useState(false), [broken, setBroken] = useState(false), [editing, setEditing] = useState(false);
  const [marker, setMarker] = useState(false), [color, setColor] = useState('#c64430');
  const [history, setHistory] = useState({ undo: false, redo: false });
  const pose = useRef({ zoom: 1, x: 0, y: 0, fit: 1 });
  const strokes = useRef<Stroke[]>([]), undone = useRef<Stroke[]>([]), active = useRef<Stroke | null>(null);
  const pointers = useRef(new Map<number, Pointer>()), lastTap = useRef<(Point & { time: number }) | null>(null);
  const frame = useRef(0), alive = useRef(true);
  usePictureDialog(dialog);

  function setPose() {
    const wrapper = board.current, plane = stage.current, data = source.current;
    if (!wrapper || !plane || !data?.naturalWidth) return;
    const p = pose.current, sw = plane.clientWidth, sh = plane.clientHeight;
    p.fit = Math.min(Math.max(1, sw - 16) / data.naturalWidth, Math.max(1, sh - 12) / data.naturalHeight, 1.5);
    const w = data.naturalWidth * p.fit, h = data.naturalHeight * p.fit;
    const bx = Math.max(0, (w * p.zoom - sw) / 2), by = Math.max(0, (h * p.zoom - sh) / 2);
    p.x = Math.max(-bx, Math.min(bx, p.x)); p.y = Math.max(-by, Math.min(by, p.y));
    wrapper.style.width = w + 'px'; wrapper.style.height = h + 'px';
    wrapper.style.transform = 'translate(-50%, -50%) translate(' + p.x + 'px, ' + p.y + 'px) scale(' + p.zoom + ')';
    if (output.current) output.current.value = Math.round(p.zoom * 100) + '%';
  }
  function zoom(value: number, from?: Point, to = from) {
    const p = pose.current, before = p.zoom;
    p.zoom = Math.max(.25, Math.min(8, value));
    if (from && to && stage.current) {
      const r = stage.current.getBoundingClientRect(), cx = r.left + r.width / 2, cy = r.top + r.height / 2;
      p.x = to.x - cx - (from.x - cx - p.x) * p.zoom / before;
      p.y = to.y - cy - (from.y - cy - p.y) * p.zoom / before;
    }
    setPose();
  }
  function paint() {
    const canvas = ink.current, ctx = canvas?.getContext('2d');
    if (!canvas || !ctx) return;
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    for (const line of strokes.current) draw(ctx, line);
    if (active.current) draw(ctx, active.current);
  }
  function invalidate() {
    if (!frame.current) frame.current = requestAnimationFrame(() => { frame.current = 0; paint(); });
  }
  function syncHistory() {
    setHistory({ undo: !!strokes.current.length, redo: !!undone.current.length });
    invalidate();
  }
  function position(pt: Point) {
    const rect = board.current!.getBoundingClientRect(), data = bitmap.current!;
    return { x: (pt.x - rect.left) * data.naturalWidth / rect.width, y: (pt.y - rect.top) * data.naturalHeight / rect.height };
  }
  function down(event: PointerEvent<HTMLDivElement>) {
    if (!ready || event.button !== 0 || busy) return;
    const pt = point(event), tracking = pointers.current;
    event.currentTarget.setPointerCapture(event.pointerId);
    tracking.set(event.pointerId, { ...pt, start: pt, multi: false, dragged: false });
    if (tracking.size > 1) {
      tracking.forEach(item => { item.multi = true; }); lastTap.current = null; active.current = null; invalidate(); return;
    }
    if (editing && bitmap.current) {
      const start = position(pt);
      if (start.x < 0 || start.y < 0 || start.x > bitmap.current.naturalWidth || start.y > bitmap.current.naturalHeight) return;
      active.current = { points: [start], color, marker, width: (marker ? 12 : 3) * bitmap.current.naturalWidth / board.current!.getBoundingClientRect().width };
      invalidate();
    }
  }
  function move(event: PointerEvent<HTMLDivElement>) {
    const tracking = pointers.current, previous = tracking.get(event.pointerId);
    if (!previous) return;
    const pt = point(event), other = [...tracking.entries()].find(([id]) => id !== event.pointerId)?.[1];
    if (other) zoom(pose.current.zoom * distance(pt, other) / Math.max(1, distance(previous, other)), center(previous, other), center(pt, other));
    else if (editing && !previous.multi && active.current) { active.current.points.push(position(pt)); invalidate(); }
    else if (!editing || previous.multi) {
      if (distance(pt, previous.start) > 3) previous.dragged = true;
      if (previous.dragged) { pose.current.x += pt.x - previous.x; pose.current.y += pt.y - previous.y; setPose(); }
    }
    Object.assign(previous, pt);
  }
  function end(event: PointerEvent<HTMLDivElement>, canceled: boolean) {
    const track = pointers.current.get(event.pointerId);
    if (!track) return;
    pointers.current.delete(event.pointerId);
    if (editing && active.current && !track.multi) {
      if (!canceled) { active.current.points.push(position(point(event))); strokes.current.push(active.current); undone.current = []; }
      active.current = null; syncHistory();
    } else if (!editing && !canceled && !track.dragged && !track.multi) {
      const last = lastTap.current, now = performance.now();
      if (last && now - last.time < 340 && distance(track, last) < 23) { zoom(pose.current.zoom > 1 ? 1 : 2.5, track); lastTap.current = null; }
      else lastTap.current = { x: track.x, y: track.y, time: now };
    }
  }
  useEffect(() => {
    alive.current = true;
    const plane = stage.current!;
    const observer = new ResizeObserver(setPose); observer.observe(plane);
    const wheel = (e: WheelEvent) => { e.preventDefault(); zoom(pose.current.zoom * Math.exp(-e.deltaY * .002), point(e)); };
    plane.addEventListener('wheel', wheel, { passive: false });
    return () => { alive.current = false; observer.disconnect(); plane.removeEventListener('wheel', wheel); cancelAnimationFrame(frame.current); };
  }, []);
  async function loadBitmap() {
    if (!bitmap.current) {
      const file = await original();
      const image = new Image(), href = URL.createObjectURL(file);
      try { image.src = href; await image.decode(); }
      finally { URL.revokeObjectURL(href); }
      if (!alive.current) throw Error('图片已关闭。');
      if (image.naturalWidth * image.naturalHeight > 32_000_000) throw Error('这张图太大，暂时无法标注。');
      bitmap.current = image;
      ink.current!.width = image.naturalWidth; ink.current!.height = image.naturalHeight;
    }
    return bitmap.current;
  }
  async function resultFile(forMaterial: boolean) {
    const file = await original();
    if (!strokes.current.length && (!forMaterial || canStorePicture(file))) return file;
    const image = await loadBitmap();
    const canvas = document.createElement('canvas');
    canvas.width = image.naturalWidth; canvas.height = image.naturalHeight;
    const ctx = canvas.getContext('2d');
    if (!ctx) throw Error('图片导出失败。');
    ctx.drawImage(image, 0, 0);
    for (const line of strokes.current) draw(ctx, line);
    return pngFrom(canvas, pngName(file.name, !!strokes.current.length));
  }
  return <dialog ref={dialog} className="study-picture-viewer" aria-label="查看图片" onCancel={e => { e.preventDefault(); close(); }}>
    <header><button type="button" aria-label="返回对话" onClick={close}><ArrowLeft /></button><strong>{picture.name}</strong><span>
      <button type="button" aria-label="下载图片" disabled={!ready || busy} onClick={() => run(async () => download(await resultFile(false)))}><Download /></button>
      <button type="button" aria-label="编辑图片" aria-pressed={editing} disabled={!ready || busy} onClick={() => run(async () => { if (!editing) await loadBitmap(); setEditing(!editing); })}><Pencil /></button>
    </span></header>
    <div ref={stage} className={'study-picture-stage' + (editing ? ' is-editing' : '')} onPointerDown={down} onPointerMove={move} onPointerUp={e => end(e, false)} onPointerCancel={e => end(e, true)}>
      <div ref={board} className="study-picture-board" hidden={!ready}><img ref={source} src={picture.src} alt={picture.name} referrerPolicy="no-referrer" draggable={false} onLoad={() => { setReady(true); setPose(); }} onError={() => setBroken(true)} />
        <canvas ref={ink} width="1" height="1" aria-label="图片标注" /></div>
      {broken && <p role="alert">图片读取失败。</p>}
    </div>
    <footer>{editing ? <><div className="picture-actions" role="group" aria-label="标注工具">
      <button type="button" aria-label="铅笔" aria-pressed={!marker} onClick={() => setMarker(false)}><Pencil /></button><button type="button" aria-label="荧光笔" aria-pressed={marker} onClick={() => setMarker(true)}><Highlighter /></button>
      {([['朱红色', '#c64430'], ['钢蓝色', '#275c80']] as const).map(([name, hex]) => <button key={hex} type="button" aria-label={name} aria-pressed={color === hex} onClick={() => setColor(hex)}><i style={{ backgroundColor: hex }}/></button>)}
      <button type="button" aria-label="撤销笔画" disabled={!history.undo || busy} onClick={() => { undone.current.push(strokes.current.pop()!); syncHistory(); }}><Undo2 /></button>
      <button type="button" aria-label="重做笔画" disabled={!history.redo || busy} onClick={() => { strokes.current.push(undone.current.pop()!); syncHistory(); }}><Redo2 /></button>
    </div><div className="picture-actions">{canAttach && <button type="button" className="picture-primary" disabled={busy} onClick={() => run(async () => attach(await resultFile(true)))}>放入输入框</button>}
      {canSave && <button type="button" disabled={busy} onClick={() => run(async () => pick(await resultFile(true)))}>保存到资料区</button>}</div></> :
      <div className="picture-actions"><button type="button" aria-label="缩小" onClick={() => zoom(pose.current.zoom / 1.5)}><Minus /></button><output ref={output}>{Math.round(pose.current.zoom * 100)}%</output>
        <button type="button" aria-label="放大" onClick={() => zoom(pose.current.zoom * 1.5)}><Plus /></button><button type="button" aria-label="适应屏幕" onClick={() => { pose.current.x = pose.current.y = 0; zoom(1); }}><Maximize /></button></div>}</footer>
    {message && <p className="study-picture-notice" role="status">{message}</p>}
  </dialog>;
}
