import {
  Fragment,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type PointerEvent,
  type MutableRefObject,
} from 'react';
import { Circle, GitBranch, GitMerge, Minus, Pencil, Plus, Scan } from 'lucide-react';
import { renameBranchNode, type BranchMapNode } from './api';
import { BranchJump } from './BranchSourceLink';
import { drawEdges, layoutNodes, nearestSlot, tileHeight, visibleNodes, type Position } from './branchLayout';

type Props = {
  placements: MutableRefObject<Record<string, Record<string, Position>>>;
  kind: 'conversation' | 'discussion';
  current: string;
  nodes: BranchMapNode[];
  picking: boolean;
  picks: string[];
  disabled: boolean;
  onPick: (id: string) => void;
  onNavigate: (id: string, source?: string) => void;
  onRename: (id: string, title: string) => void;
  detail: string | null;
  onDetail: (id: string | null) => void;
};
const emptyPositions: Record<string, Position> = {};
const letter = (n: number) => (n === 0 ? 'A' : 'B');
export default function BranchCanvas({
  placements,
  kind,
  current,
  nodes: raw,
  picking,
  picks,
  disabled,
  onPick,
  onNavigate,
  onRename,
  detail,
  onDetail,
}: Props) {
  const viewRef = useRef<HTMLDivElement>(null),
    shell = useRef<HTMLDivElement>(null),
    inspector = useRef<HTMLElement>(null);
  const [wide, setWide] = useState(() => window.innerWidth >= 700);
  const width = wide ? 180 : 144,
    orientation = wide ? 'wide' : 'phone';
  const [saved, setSaved] = useState(placements.current);
  useLayoutEffect(() => {
    placements.current = saved;
  }, [placements, saved]);
  const nodes = useMemo(() => visibleNodes(raw), [raw]);
  const positions = useMemo(
    () => layoutNodes(nodes, wide, width, saved[orientation] ?? emptyPositions),
    [nodes, wide, width, saved, orientation],
  );
  const edges = useMemo(() => drawEdges(nodes, positions, width, wide), [nodes, positions, width, wide]);
  const [view, setView] = useState({ scale: 1, x: 0, y: 0 });
  const [edit, setEdit] = useState(false),
    [title, setTitle] = useState(''),
    [saving, setSaving] = useState(false),
    [error, setError] = useState('');
  const selected = nodes.find((n) => n.id === (detail ?? current)),
    shown = detail && !picking ? selected : undefined;
  const ancestors = useMemo(() => {
    const set = new Set<string>();
    const visit = (id: string) => {
      if (set.has(id)) return;
      set.add(id);
      nodes.find((n) => n.id === id)?.inputs.forEach(visit);
    };
    if (selected) visit(selected.id);
    return set;
  }, [nodes, selected]);
  const fit = () => {
    const el = viewRef.current;
    if (!el || !el.clientWidth || !el.clientHeight || !positions.size) return;
    const all = [...positions.values()],
      left = Math.min(...all.map((p) => p.x)) - 19,
      top = Math.min(...all.map((p) => p.y)) - 19;
    const w = Math.max(...all.map((p) => p.x)) + width + 19 - left,
      h = Math.max(...all.map((p) => p.y)) + tileHeight + 19 - top;
    const scale = Math.min(el.clientWidth / w, el.clientHeight / h, 1.14);
    setView({
      scale,
      x: (el.clientWidth - w * scale) / 2 - left * scale,
      y: (el.clientHeight - h * scale) / 2 - top * scale,
    });
  };
  const fitRef = useRef(fit);
  fitRef.current = fit;
  useLayoutEffect(() => {
    const node = viewRef.current;
    if (!node) return;
    const resize = () => {
      if (node.clientWidth) {
        setWide(node.clientWidth >= 700);
        fitRef.current();
      }
    };
    const observer = new ResizeObserver(resize);
    observer.observe(node);
    resize();
    return () => observer.disconnect();
  }, []);
  useLayoutEffect(() => {
    fitRef.current();
  }, [orientation, nodes.length]);
  useEffect(() => {
    setEdit(false);
    setError('');
  }, [detail]);
  const place = useCallback(() => {
    const el = inspector.current,
      wrap = shell.current,
      vp = viewRef.current;
    const tile = vp?.querySelector<HTMLElement>(`[data-node-id="${CSS.escape(detail ?? '')}"]`);
    if (!el || !wrap || !tile || !vp) return;
    const r = tile.getBoundingClientRect(),
      s = wrap.getBoundingClientRect(),
      clip = vp.getBoundingClientRect();
    if (r.top > clip.bottom || r.bottom < clip.top || r.left > clip.right || r.right < clip.left) {
      onDetail(null);
      return;
    }
    const x = r.x - s.x,
      y = r.y - s.y,
      w = el.offsetWidth,
      h = el.offsetHeight;
    const side =
      x + r.width + 7 + w <= s.width - 6
        ? 'right'
        : x - 7 - w >= 6
          ? 'left'
          : y + r.height + 7 + h <= s.height - 6
            ? 'below'
            : 'above';
    const px = side === 'right' ? x + r.width + 7 : side === 'left' ? x - 7 - w : x + (r.width - w) / 2;
    const py = side === 'below' ? y + r.height + 7 : side === 'above' ? y - h - 7 : y + (r.height - h) / 2;
    el.style.left = Math.max(6, Math.min(s.width - w - 6, px)) + 'px';
    el.style.top = Math.max(6, Math.min(s.height - h - 6, py)) + 'px';
  }, [detail, onDetail]);
  useLayoutEffect(() => {
    place();
  }, [place, view, positions, edit]);
  useLayoutEffect(() => {
    if (!inspector.current) return;
    const observer = new ResizeObserver(place);
    observer.observe(inspector.current);
    return () => observer.disconnect();
  }, [shown, place]);
  const zoomAt = useCallback((factor: number, previous: Position, next: Position = previous) => {
    const bounds = viewRef.current?.getBoundingClientRect();
    if (!bounds) return;
    setView((v) => {
      const scale = Math.min(2.5, Math.max(0.2, v.scale * factor)),
        f = scale / v.scale;
      return {
        scale,
        x: next.x - bounds.left - (previous.x - bounds.left - v.x) * f,
        y: next.y - bounds.top - (previous.y - bounds.top - v.y) * f,
      };
    });
  }, []);
  useEffect(() => {
    const vp = viewRef.current;
    if (!vp) return;
    function wheel(e: WheelEvent) {
      e.preventDefault();
      zoomAt(
        Math.exp(
          -Math.max(
            -500,
            Math.min(500, e.deltaY * (e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? vp!.clientHeight : 1)),
          ) * 0.002,
        ),
        { x: e.clientX, y: e.clientY },
      );
    }
    vp.addEventListener('wheel', wheel, { passive: false });
    return () => vp.removeEventListener('wheel', wheel);
  }, [zoomAt]);
  function zoom(factor: number) {
    const r = viewRef.current!.getBoundingClientRect();
    zoomAt(factor, { x: r.left + r.width / 2, y: r.top + r.height / 2 });
  }
  const pointers = useRef(
    new Map<number, { start: Position; last: Position; node?: string; origin?: Position; dragged: boolean }>(),
  );
  const suppress = useRef(false),
    lastTap = useRef<{ id: string; time: number } | null>(null);
  function down(e: PointerEvent<HTMLDivElement>) {
    if (e.button !== 0) return;
    const tile = (e.target as Element).closest<HTMLButtonElement>('[data-node-id]'),
      node = tile?.dataset.nodeId;
    const point = { x: e.clientX, y: e.clientY };
    pointers.current.set(e.pointerId, {
      start: point,
      last: point,
      node: picking ? undefined : node,
      origin: node ? positions.get(node) : undefined,
      dragged: false,
    });
    (tile ?? e.currentTarget).setPointerCapture(e.pointerId);
    suppress.current = false;
  }
  const nodeFrame = useRef(0),
    pendingMove = useRef<Record<string, Position> | null>(null);
  function flushMove() {
    cancelAnimationFrame(nodeFrame.current);
    nodeFrame.current = 0;
    const next = pendingMove.current;
    pendingMove.current = null;
    if (next) setSaved((s) => ({ ...s, [orientation]: next }));
  }
  useEffect(() => () => cancelAnimationFrame(nodeFrame.current), []);
  function move(e: PointerEvent<HTMLDivElement>) {
    const drag = pointers.current.get(e.pointerId);
    if (!drag) return;
    const point = { x: e.clientX, y: e.clientY },
      other = [...pointers.current.entries()].find(([id]) => id !== e.pointerId)?.[1];
    if (other) {
      const pivot = other.last;
      const middle = (p: Position) => ({ x: (p.x + pivot.x) / 2, y: (p.y + pivot.y) / 2 });
      const dist = (p: Position) => Math.hypot(p.x - pivot.x, p.y - pivot.y);
      zoomAt(dist(point) / Math.max(1, dist(drag.last)), middle(drag.last), middle(point));
      drag.dragged = other.dragged = true;
      drag.node = other.node = undefined;
    } else {
      const dx = point.x - drag.start.x,
        dy = point.y - drag.start.y;
      if (!drag.dragged && Math.hypot(dx, dy) < 5) return;
      drag.dragged = true;
      if (drag.node && drag.origin) {
        const pos = nearestSlot(
          { x: drag.origin.x + dx / view.scale, y: drag.origin.y + dy / view.scale },
          width,
          [...positions].filter(([id]) => id !== drag.node).map(([, p]) => p),
          22,
        );
        pendingMove.current = { ...Object.fromEntries(positions), [drag.node]: pos };
        if (!nodeFrame.current) nodeFrame.current = requestAnimationFrame(flushMove);
      } else {
        const delta = { x: point.x - drag.last.x, y: point.y - drag.last.y };
        setView((v) => ({ ...v, x: v.x + delta.x, y: v.y + delta.y }));
      }
    }
    drag.last = point;
    suppress.current = true;
    lastTap.current = null;
    onDetail(null);
  }
  function tap(id: string, keyboard: boolean) {
    if (suppress.current && !keyboard) {
      suppress.current = false;
      return;
    }
    if (picking) {
      onPick(id);
      return;
    }
    const now = performance.now();
    if (!keyboard && lastTap.current?.id === id && now - lastTap.current.time < 360) {
      lastTap.current = null;
      onNavigate(id);
      return;
    }
    lastTap.current = keyboard ? null : { id, time: now };
    onDetail(id);
  }
  async function rename() {
    if (!shown || !title.trim() || saving) return;
    setSaving(true);
    setError('');
    try {
      await renameBranchNode(kind, shown.id, title.trim());
      onRename(shown.id, title.trim());
      setEdit(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : '标题保存失败');
    } finally {
      setSaving(false);
    }
  }
  return (
    <div className="br-layout">
      <div className="br-canvas" ref={shell}>
        <div className="br-legend" aria-label="连线图例">
          <span>分支</span>
          <span>合并</span>
        </div>
        <div
          className="br-viewport branch-map-viewport"
          ref={viewRef}
          aria-label="对话关系画布"
          onPointerDown={down}
          onPointerMove={move}
          onPointerUp={(e) => {
            pointers.current.delete(e.pointerId);
            flushMove();
          }}
          onPointerCancel={(e) => {
            pointers.current.delete(e.pointerId);
            suppress.current = true;
          }}
          onClick={(e) => {
            if (!(e.target as Element).closest('button') && !suppress.current) onDetail(null);
          }}
        >
          <div
            className="br-world branch-map-canvas"
            style={{ transform: `translate(${view.x}px,${view.y}px) scale(${view.scale})` }}
          >
            <svg className="br-tracks branch-map-lines" width="1" height="1" aria-hidden="true">
              <defs>
                <marker
                  id="branch-merge-arrow"
                  viewBox="0 0 10 10"
                  refX="8"
                  refY="5"
                  markerUnits="userSpaceOnUse"
                  markerWidth="10"
                  markerHeight="10"
                  orient="auto"
                >
                  <polygon points="1,0 9,5 1,10 3,5" fill="var(--red)" />
                </marker>
              </defs>
              {edges.map((edge) => (
                <Fragment key={edge.source + ':' + edge.target}>
                  <path
                    data-source-id={edge.source}
                    data-target-id={edge.target}
                    className={`br-track ${edge.merged ? 'is-merge' : ''} ${ancestors.has(edge.target) ? 'is-active' : ''}`}
                    markerEnd={edge.merged ? 'url(#branch-merge-arrow)' : undefined}
                    strokeDasharray={edge.indirect ? '5 4' : undefined}
                    d={edge.d}
                  />
                  {edge.merged && !picking && edge.target === selected?.id && (
                    <g className="br-wire-key" transform={`translate(${edge.port.join(',')})`}>
                      <circle r="7.5" />
                      <text y="3.3">{letter(edge.index)}</text>
                    </g>
                  )}
                </Fragment>
              ))}
            </svg>
            {nodes.map((node) => {
              const p = positions.get(node.id)!,
                merged = Boolean(node.merge_sources?.length),
                picked = picks.indexOf(node.id),
                currentNode = node.id === current;
              const mark = picking ? picked : (selected?.merge_sources?.findIndex((s) => s.id === node.id) ?? -1);
              const Icon = merged ? GitMerge : node.parent_id ? GitBranch : Circle;
              return (
                <button
                  key={node.id}
                  type="button"
                  data-node-id={node.id}
                  title={node.title}
                  aria-current={currentNode ? 'true' : undefined}
                  aria-pressed={picking ? picked >= 0 : selected?.id === node.id}
                  className={`br-node branch-map-node ${currentNode ? 'is-current' : ''} ${merged ? 'is-merged' : ''} ${selected?.id === node.id ? 'is-selected' : ''} ${picking && picked >= 0 ? 'is-picked is-merge-selected' : ''}`}
                  disabled={picking && picked < 0 && picks.length === 2}
                  style={{ left: p.x, top: p.y, width, height: tileHeight }}
                  onClick={(e) => tap(node.id, e.detail === 0)}
                >
                  <span className="br-node-meta">
                    <Icon />
                    {merged ? '合并结论' : node.parent_id ? '分支' : '起点'}
                    {currentNode ? ' · 当前' : ''}
                    {mark >= 0 && <b className="br-ticket branch-map-pick-badge">{letter(mark)}</b>}
                  </span>
                  <strong>{node.title}</strong>
                </button>
              );
            })}
          </div>
        </div>
        {shown && (
          <aside className="br-inspector branch-map-detail" ref={inspector} aria-label="所选对话">
            {edit ? (
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  void rename();
                }}
              >
                <input
                  autoFocus
                  className="br-input"
                  aria-label="对话标题"
                  maxLength={60}
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                />
                <div className="br-actions">
                  <button className="br-primary" disabled={saving || !title.trim()}>
                    保存
                  </button>
                  <button type="button" className="br-secondary" onClick={() => setEdit(false)}>
                    取消
                  </button>
                </div>
              </form>
            ) : (
              <>
                <div className="br-detail-head">
                  <h3>{shown.merge_sources?.length ? '合并来源' : shown.parent_id ? '分出问题' : '起始问题'}</h3>
                  <button
                    type="button"
                    className="br-icon"
                    aria-label="编辑标题"
                    disabled={disabled}
                    onClick={() => {
                      setTitle(shown.title);
                      setEdit(true);
                    }}
                  >
                    <Pencil />
                  </button>
                </div>
                {shown.merge_sources?.length ? (
                  <div className="branch-map-merge-sources">
                    {shown.merge_sources.map((s, i) => (
                      <button
                        key={s.id}
                        type="button"
                        className="br-source"
                        disabled={!s.available || disabled}
                        onClick={() => onNavigate(s.id, s.source_id)}
                      >
                        <b className="br-key">{letter(i)}</b>
                        <span className="br-source-copy">
                          <strong>{s.title}</strong>
                          {s.question && <small>{s.question}</small>}
                        </span>
                        <BranchJump />
                      </button>
                    ))}
                  </div>
                ) : (
                  <p className="br-excerpt">
                    {shown.missingSource
                      ? shown.inputs.length
                        ? '中间对话已删除'
                        : '来源对话已删除'
                      : (shown.source_excerpt ?? shown.title)}
                  </p>
                )}
                <div className="br-actions">
                  <button
                    type="button"
                    disabled={disabled}
                    className="br-primary"
                    onClick={() => onNavigate(shown.id)}
                  >
                    <BranchJump />
                    {kind === 'conversation' ? '打开对话' : '打开讨论'}
                  </button>
                  {!shown.merge_sources?.length && !shown.missingSource && shown.parent_id && shown.source_id && (
                    <button
                      type="button"
                      className="br-secondary"
                      disabled={disabled}
                      onClick={() => onNavigate(shown.parent_id!, shown.source_id!)}
                    >
                      查看分出位置
                      <BranchJump />
                    </button>
                  )}
                </div>
              </>
            )}
            {error && <p role="alert">{error}</p>}
          </aside>
        )}
        <div className="br-canvas-tools">
          <div className="br-toolset">
            <button
              type="button"
              className="br-icon"
              aria-label="缩小"
              disabled={view.scale <= 0.2}
              onClick={() => zoom(1 / 1.2)}
            >
              <Minus />
            </button>
            <output aria-label="缩放比例">{Math.round(view.scale * 100)}%</output>
            <button
              type="button"
              className="br-icon"
              aria-label="放大"
              disabled={view.scale >= 2.5}
              onClick={() => zoom(1.2)}
            >
              <Plus />
            </button>
            <button type="button" className="br-icon br-fit" aria-label="适应画布" onClick={fit}>
              <Scan />
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
