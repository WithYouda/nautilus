import { useEffect, useRef, useState } from 'react';
import { ChevronLeft, GitBranch, GitMerge } from 'lucide-react';
import DialogPortal from './DialogPortal';
import { getBranchMap, type BranchMapData } from './api';
import BranchCanvas from './BranchCanvas';
import BranchComparison from './BranchComparison';
import type { Position } from './branchLayout';
import './styles/branch-map.css';

type Kind = 'conversation' | 'discussion';
type Props = {
  kind: Kind;
  id: string;
  disabled?: boolean;
  revision?: string;
  visible?: boolean;
  onVisibleChange?: (value: boolean) => void;
  onNavigate: (id: string, source?: string) => Promise<void> | void;
  onRenamed?: () => Promise<void> | void;
};
export default function BranchMap({
  kind,
  id,
  disabled = false,
  revision,
  visible,
  onVisibleChange,
  onNavigate,
  onRenamed,
}: Props) {
  const [local, setLocal] = useState(false);
  const open = visible ?? local,
    setOpen = onVisibleChange ?? setLocal;
  const [data, setData] = useState<BranchMapData | null>(null),
    [error, setError] = useState(''),
    [refresh, setRefresh] = useState(0);
  const [mode, setMode] = useState<'browse' | 'pick' | 'review'>('browse'),
    [picks, setPicks] = useState<string[]>([]);
  const [review, setReview] = useState<string[] | null>(null),
    [reading, setReading] = useState(false);
  const [detail, setDetail] = useState<string | null>(null),
    [busy, setBusy] = useState(false);
  const releaseHistory = useRef<() => Promise<void>>(() => Promise.resolve());
  const restoreHistory = useRef<() => void>(() => {});
  const goBack = useRef<() => void>(() => {}),
    fromSource = useRef<() => void>(() => {});
  const dialog = useRef<HTMLElement>(null);
  const placements = useRef<Record<string, Record<string, Position>>>({});
  const current = useRef({ id, open });
  current.current = { id, open };
  function cancel() {
    setMode('browse');
    setReading(false);
    setPicks([]);
    setReview(null);
    setDetail(null);
    setError('');
  }
  function back() {
    if (busy) return;
    if (reading) {
      fromSource.current();
      return;
    }
    if (mode === 'review') {
      setMode('pick');
      return;
    }
    if (detail) {
      setDetail(null);
      return;
    }
    if (mode === 'pick') {
      cancel();
      return;
    }
    setOpen(false);
  }
  goBack.current = back;
  const backCloses = useRef(false);
  backCloses.current = !busy && !reading && mode === 'browse' && !detail;
  useEffect(() => {
    if (!open) {
      cancel();
      setData(null);
      setBusy(false);
      return;
    }
    let active = true;
    setError('');
    getBranchMap(kind, id)
      .then((result) => {
        if (active) setData(result);
      })
      .catch((e) => {
        if (active) setError(e instanceof Error ? e.message : '分支图加载失败');
      });
    return () => {
      active = false;
    };
  }, [open, kind, id, revision, refresh]);
  useEffect(() => {
    if (!open) return;
    const marker = crypto.randomUUID?.() ?? String(Date.now() + Math.random());
    const element=document.documentElement;
    const push=()=>{
      element.dataset.branchHistory=marker;
      history.pushState({...history.state,nautilusBranchMap:marker},'');
    };
    const clear=()=>{if(element.dataset.branchHistory===marker)delete element.dataset.branchHistory;};
    let popped = false;
    function consume(e: PopStateEvent) {
      (e as PopStateEvent & { nautilusBranchHandled?: boolean }).nautilusBranchHandled = true;
      e.stopImmediatePropagation();
    }
    function pop(e: PopStateEvent) {
      consume(e);
      if (backCloses.current) {
        popped = true;
      } else {
        push();
      }
      goBack.current();
    }
    let disposed = false,
      releasing: Promise<void> | null = null;
    restoreHistory.current = () => {
      if (!disposed && popped) {
        popped = false;
        releasing = null;
        push();
        window.addEventListener('popstate', pop, true);
      }
    };
    releaseHistory.current = () => {
      if (releasing) return releasing;
      if (popped || history.state?.nautilusBranchMap !== marker) return Promise.resolve();
      popped = true;
      window.removeEventListener('popstate', pop, true);
      releasing = new Promise<void>((resolve) => {
        window.addEventListener(
          'popstate',
          (e) => {
            consume(e);
            resolve();
          },
          { once: true, capture: true },
        );
        history.back();
      });
      return releasing;
    };
    queueMicrotask(() => {
      if (!disposed) {
        push();
        window.addEventListener('popstate', pop, true);
      }
    });
    const erased = () => {
      cancel();
      setData(null);
      setRefresh((n) => n + 1);
    };
    window.addEventListener('nautilus:content-erased', erased);
    const previous = document.activeElement as HTMLElement | null;
    dialog.current?.querySelector<HTMLButtonElement>('[data-branch-back]')?.focus();
    function key(e: KeyboardEvent) {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopImmediatePropagation();
        goBack.current();
        return;
      }
      if (e.key !== 'Tab') return;
      const items = Array.from(
        dialog.current?.querySelectorAll<HTMLElement>('button:not(:disabled),input,textarea,summary') ?? [],
      ).filter((el) => el.getClientRects().length);
      if (items.length && e.shiftKey && document.activeElement === items[0]) {
        e.preventDefault();
        items.at(-1)?.focus();
      }
      if (items.length && !e.shiftKey && document.activeElement === items.at(-1)) {
        e.preventDefault();
        items[0].focus();
      }
    }
    window.addEventListener('keydown', key, true);
    return () => {
      disposed = true;
      window.removeEventListener('nautilus:content-erased', erased);
      window.removeEventListener('keydown', key, true);
      window.removeEventListener('popstate', pop, true);
      if (!popped && history.state?.nautilusBranchMap === marker) {
        window.addEventListener('popstate',e=>{consume(e);queueMicrotask(clear);},{once:true,capture:true});
        history.back();
      }else{
        queueMicrotask(clear);
      }
      if (previous?.isConnected) previous.focus();
    };
  }, [open]);
  async function navigate(target: string, source?: string) {
    if (disabled || busy) return;
    setBusy(true);
    setError('');
    try {
      await releaseHistory.current();
      await onNavigate(target, source);
      setOpen(false);
    } catch (reason) {
      restoreHistory.current();
      if (current.current.open) setError(reason instanceof Error ? reason.message : '暂时无法打开对话');
    } finally {
      setBusy(false);
    }
  }
  function pick(target: string) {
    setReview(null);
    setPicks((prev) =>
      prev.includes(target) ? prev.filter((x) => x !== target) : prev.length < 2 ? [...prev, target] : prev,
    );
  }
  return (
    <aside className="branch-map-sidebar" aria-label="分支图">
      {visible === undefined && (
        <button
          type="button"
          className="branch-map-trigger"
          aria-haspopup="dialog"
          aria-expanded={open}
          onClick={() => setOpen(true)}
        >
          <GitBranch size={15} />
          分支图
        </button>
      )}
      {open && (
        <DialogPortal>
          <section
            ref={dialog}
            aria-label="分支图"
            role="dialog"
            aria-modal="true"
            className="branch-map-dialog branch-view"
          >
            <header className="br-header">
              <button
                type="button"
                data-branch-back
                className="br-icon"
                disabled={busy}
                onClick={back}
                aria-label={
                  reading
                    ? '返回合并稿'
                    : mode === 'review'
                      ? '返回图中选取'
                      : mode === 'pick'
                        ? '返回分支图'
                        : detail
                          ? '收起节点详情'
                          : '关闭分支图'
                }
              >
                <ChevronLeft />
              </button>
              <h2>
                {reading
                  ? '来源原文'
                  : mode === 'review'
                    ? '合并对话'
                    : mode === 'pick'
                      ? `选择来源 ${picks.length}/2`
                      : '分支图'}
              </h2>
              {mode !== 'browse' && (
                <button type="button" className="br-cancel-merge" disabled={busy} onClick={cancel}>
                  取消合并
                </button>
              )}
              {mode === 'browse' && data && data.nodes.filter((n) => n.available).length >= 2 && (
                <button
                  type="button"
                  className="br-merge"
                  disabled={disabled || busy}
                  onClick={() => {
                    setMode('pick');
                    setDetail(null);
                  }}
                >
                  <GitMerge />
                  合并对话
                </button>
              )}
              {mode === 'pick' && (
                <button
                  type="button"
                  className="br-merge"
                  aria-pressed="true"
                  disabled={disabled || picks.length !== 2}
                  onClick={() => {
                    setReview(picks);
                    setMode('review');
                  }}
                >
                  比较来源
                </button>
              )}
            </header>
            {error && (
              <p role="alert" className="br-state">
                {error}{' '}
                {(!data || mode === 'browse') && (
                  <button type="button" onClick={() => setRefresh((n) => n + 1)}>
                    重试
                  </button>
                )}
              </p>
            )}
            {!data && !error && (
              <p role="status" className="br-state">
                正在加载分支图…
              </p>
            )}
            {data && (
              <div className="br-layout" hidden={mode === 'review'}>
                <BranchCanvas
                  placements={placements}
                  nodes={data.nodes}
                  current={data.current_id}
                  kind={kind}
                  picking={mode === 'pick'}
                  picks={picks}
                  disabled={disabled || busy}
                  onPick={pick}
                  detail={detail}
                  onDetail={setDetail}
                  onNavigate={(next, source) => void navigate(next, source)}
                  onRename={(target, title) => {
                    setData((d) =>
                      d
                        ? {
                            ...d,
                            nodes: d.nodes.map((n) => ({
                              ...n,
                              ...(n.id === target ? { title } : {}),
                              merge_sources: n.merge_sources?.map((s) => (s.id === target ? { ...s, title } : s)),
                            })),
                          }
                        : d,
                    );
                    void Promise.resolve(onRenamed?.()).catch(() => setError('标题已保存，请刷新对话列表。'));
                  }}
                />
              </div>
            )}
            {data && review && (
              <div className="br-review" hidden={mode !== 'review'}>
                <BranchComparison
                  kind={kind}
                  left={review[0]}
                  right={review[1]}
                  initiator={id}
                  nodes={data.nodes}
                  onSaved={async (target) => {
                    await releaseHistory.current();
                    try {
                      await onNavigate(target);
                      setOpen(false);
                    } catch (e) {
                      restoreHistory.current();
                      throw e;
                    }
                  }}
                  onBusy={setBusy}
                  onRead={setReading}
                  backRef={fromSource}
                  onBack={() => setMode('pick')}
                />
              </div>
            )}
          </section>
        </DialogPortal>
      )}
    </aside>
  );
}
