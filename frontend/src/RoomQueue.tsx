import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { X } from 'lucide-react';
import { readLocalDraft, writeLocalDraft } from './device-drafts';
import type { ModelOverride } from './api';
import { dissolveElement } from './deleteDissolve';

export type QueuedModel = {
  model_config_token: string; model_override: ModelOverride | null; scopeToken: string; label: string;
};
type Queued = { id: string; text: string; model?: QueuedModel };
type QueueOptions = {
  storageKey: string | null; ready: boolean; accepted: Set<string>;
  send: (item: Queued) => Promise<boolean>; stop: () => Promise<boolean>; active: boolean;
  scopeToken?: string; captureModel: () => QueuedModel | null; consumeOnce: () => void;
  report: (error: string) => void;
};

export function useRoomQueue(options: QueueOptions) {
  const { storageKey, ready, accepted } = options;
  const live = useRef(options);
  live.current = options;
  const [items, setItems] = useState<Queued[]>([]);
  const itemsRef = useRef<Queued[]>([]);
  const [paused, setPaused] = useState(false);
  const departing = useRef(new Map<string, number>());
  const [deleting, setDeleting] = useState<string[]>([]);
  const [waiting, setWaiting] = useState(false);
  const locked = useRef(false);
  useLayoutEffect(() => {
    const saved = readLocalDraft<{ items: Queued[] }>(storageKey)?.items;
    itemsRef.current = Array.isArray(saved) ? saved.filter(item => typeof item?.text === 'string' && typeof item.id === 'string') : [];
    setItems(itemsRef.current); departing.current.clear(); setPaused(false); setDeleting([]); setWaiting(false); locked.current = false;
  }, [storageKey]);
  function show(next: Queued[]) {
    setItems(previous => {
      const visible = [...next];
      for (const [id, index] of departing.current) {
        const row = previous.find(item => item.id === id);
        if (row) visible.splice(Math.min(index,visible.length), 0, row);
      }
      return visible;
    });
  }
  function store(next: Queued[]) {
    if (!writeLocalDraft(storageKey, next.length ? { items: next } : null)) {
      live.current.report('排队消息未能保存，请重试。');
      return false;
    }
    itemsRef.current = next;
    show(next);
    return true;
  }
  function add(item: Queued, first = false) {
    return store(first ? [item, ...itemsRef.current] : [...itemsRef.current, item]);
  }
  async function promote(item: Queued) {
    if (locked.current || deleting.includes(item.id)) return;
    if (!store([item, ...itemsRef.current.filter(other => other.id !== item.id)])) return;
    setPaused(false);
    if (!options.active) return;
    locked.current = true; setWaiting(true);
    try {
      const stopped = await options.stop();
      if (storageKey === live.current.storageKey && !stopped) setPaused(true);
    } finally {
      if (storageKey === live.current.storageKey) { locked.current = false; setWaiting(false); }
    }
  }
  async function remove(item: Queued, element: HTMLElement) {
    if (locked.current || deleting.includes(item.id)) return;
    const next = itemsRef.current.filter(other => other.id !== item.id);
    if (!writeLocalDraft(storageKey, next.length ? { items: next } : null)) {
      live.current.report('取消排队未能保存，请重试。'); return;
    }
    departing.current.set(item.id, items.findIndex(row => row.id === item.id));
    itemsRef.current = next;
    setDeleting(old => [...old, item.id]);
    try { await dissolveElement(element); }
    finally { if (storageKey === live.current.storageKey) { departing.current.delete(item.id); show(itemsRef.current); setDeleting(old => old.filter(id => id !== item.id)); } }
  }
  const changedModel = (item: Queued) => Boolean(item.model && options.scopeToken && item.model.scopeToken !== options.scopeToken);
  function useCurrentModel(item: Queued) {
    const model = options.captureModel();
    if (!model) { options.report('请先选好当前模型，再发送这条消息。'); return; }
    if (!store(itemsRef.current.map(row => row.id === item.id ? { ...row, model } : row))) return;
    options.consumeOnce();
    setPaused(false);
  }
  const head = itemsRef.current[0];
  const needsModel = head && changedModel(head);
  useEffect(() => {
    if (!head || head !== itemsRef.current[0] || !storageKey || locked.current || waiting || deleting.length) return;
    if (accepted.has(head.id)) { if (!store(itemsRef.current.filter(item => item.id !== head.id))) setPaused(true); return; }
    if (!ready || paused || needsModel) return;
    locked.current = true;
    setWaiting(true);
    void live.current.send(head).then(sent => {
      if (live.current.storageKey !== storageKey) return;
      if (!sent || !store(itemsRef.current.filter(item => item.id !== head.id))) setPaused(true);
    }).finally(() => {
      if (live.current.storageKey === storageKey) { locked.current = false; setWaiting(false); }
    });
  }, [head, accepted, ready, paused, needsModel, deleting, storageKey, waiting]);

  const tray = items.length > 0 && <div className="queue-tray" aria-live="polite">{items.map((item, index) =>
    <div key={item.id} className="queue-item">
      <div className="queue-item-copy"><small>{changedModel(item) ? '排队时的设置已变化 · ' + item.model!.label : paused && index === 0 ? '等待重试' : '已排队 #' + (index + 1) + ' · 回答完成后自动发送'}</small><span>{item.text}</span></div>
      <button type="button" className="queue-item-btn is-now" disabled={waiting || deleting.includes(item.id)} onClick={() => changedModel(item) ? useCurrentModel(item) : void promote(item)}>{changedModel(item) ? (options.active || index ? '改用当前设置' : '用当前设置发送') : paused && !options.active ? '重试发送' : '立即插队'}</button>
      <button type="button" aria-label="取消排队" className="queue-item-btn is-del" disabled={waiting || deleting.includes(item.id)} onClick={event => void remove(item, event.currentTarget.parentElement!)}><X size={13}/></button>
    </div>)}</div>;
  return { add, promote, tray };
}
