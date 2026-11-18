import { useEffect, useLayoutEffect, useRef, useState, type PointerEvent, type RefObject } from 'react';
import { ChevronDown, ChevronRight, GripHorizontal, Heart, Search, Wallet } from 'lucide-react';
import { getBalanceSettings, queryBalance, type ModelOptions } from './api';
import { modelBrand } from './modelBrand';
import { ModelAttributeTags } from './ProviderModelForm';

export type ProbeChoice = { id: string; hasRoute: boolean } & Pick<ModelOptions, 'type' | 'name' | 'inputs' | 'outputs' | 'abilities'>;
type Preferences = { favorites: string[]; collapsed: boolean };
type Quota = { provider: string; expires: number; text: string };
export type QuotaCache = RefObject<Quota | null>;

export function useProbePreferences(provider?: string) {
  const key = provider && 'nautilus.probe-picker.' + provider;
  const [preferences, change] = useState<Preferences>(() => {
    try {
      const saved = JSON.parse((key && localStorage.getItem(key)) || 'null');
      if (Array.isArray(saved?.favorites)) return {
        favorites: saved.favorites.filter((id: unknown) => typeof id === 'string'),
        collapsed: saved.collapsed === true
      };
    } catch { /* A device can start with its default layout. */ }
    return { favorites: [], collapsed: false };
  });
  const [storageError, setStorageError] = useState(false);
  useEffect(() => {
    if (!key) return;
    try { localStorage.setItem(key, JSON.stringify(preferences)); setStorageError(false); }
    catch { setStorageError(true); }
  }, [key, preferences]);
  return { preferences, change, storageError };
}

function ProviderQuota({ provider, cache }: { provider?: string; cache: QuotaCache }) {
  const [text, setText] = useState('');
  useEffect(() => {
    let live = true;
    async function load() {
      if (!provider) return;
      if (cache.current?.provider === provider && cache.current.expires > Date.now()) {
        setText(cache.current.text);
        return;
      }
      try {
        const settings = await getBalanceSettings(provider);
        if (!live || !settings.url) return;
        setText('…');
        const recent = settings.last_balance;
        const result = recent && Date.now()-recent.updated_at*1000 < 120000 ? recent : await queryBalance(provider);
        if (!recent || result !== recent) window.dispatchEvent(new Event('nautilus:balance-updated'));
        const amount = [result.amount, result.currency].filter(Boolean).join(' ');
        if (live) {
          cache.current = { provider, expires: Date.now() + 120000, text: amount };
          setText(amount);
        }
      } catch { if (live) setText('余额读取失败'); }
    }
    void load();
    return () => { live = false; };
  }, [provider, cache]);
  return text ? <span className="probe-quota"><Wallet size={13}/>{text}</span> : null;
}

export function ProbeBrand({ name, fallback }: { name: string; fallback?: string | null }) {
  const icon = modelBrand(name) || fallback;
  return icon ? <img alt="" src={'/model-icons/' + icon + '.svg'} draggable={false}/> :
    <b aria-hidden="true">{Array.from(name.trim())[0]?.toUpperCase()}</b>;
}

type Props = {
  choices: ProbeChoice[]; current: string; providerName: string; providerIcon?: string;
  quotaProvider?: string; quotaCache: QuotaCache; layout: ReturnType<typeof useProbePreferences>;
  onSelect: (id: string) => void; onProvider: () => void;
};

export default function ProbeModelPicker(props: Props) {
  const { choices, current, providerName, providerIcon, layout, onSelect, onProvider } = props;
  const { preferences, change } = layout;
  const [query, setQuery] = useState('');
  const terms = query.toLowerCase().trim().split(/\s+/).filter(Boolean);
  const collapsed = preferences.collapsed && !terms.length;
  const filtered = choices.filter(m => terms.every(term => [m.id, m.name].some(value => value.toLowerCase().includes(term))));
  const favorites = preferences.favorites.flatMap(id => choices.find(m => m.id === id) ?? []);
  const list = useRef<HTMLDivElement>(null);
  const header = useRef<HTMLButtonElement>(null);
  const hold = useRef<{ timer: number; x: number; y: number } | null>(null);
  const drag = useRef<{ id: string; x: number; y: number; order: string[]; frame: number } | null>(null);
  const [dragOrder, setDragOrder] = useState<string[] | null>(null);
  const ordered = dragOrder ? dragOrder.flatMap(id => choices.find(m => m.id === id) ?? []) : favorites;
  const stopHold = () => { if (hold.current) clearTimeout(hold.current.timer); hold.current = null; };
  useEffect(() => () => { stopHold(); if (drag.current) cancelAnimationFrame(drag.current.frame); }, []);
  useLayoutEffect(() => {
    const selected = list.current?.querySelector<HTMLElement>('[aria-pressed="true"].probe-select');
    // Scroll only within the list so the search field and bottom chip stay in place.
    if (list.current) list.current.scrollTop = selected
      ? selected.offsetTop - (header.current?.offsetHeight ?? 0)
      : header.current?.parentElement?.offsetTop ?? 0;
  }, []);

  function startHold(event: PointerEvent, action: () => void) {
    if (event.button !== 0) return;
    stopHold();
    hold.current = { x: event.clientX, y: event.clientY, timer: window.setTimeout(() => { hold.current = null; action(); }, 480) };
  }
  function moved(event: PointerEvent) {
    if (hold.current && Math.hypot(event.clientX - hold.current.x, event.clientY - hold.current.y) > 8) stopHold();
  }
  function move(order: string[], id: string, target: string) {
    const next = [...order];
    const from = next.indexOf(id), to = next.indexOf(target);
    if (from < 0 || to < 0 || from === to) return order;
    next.splice(from, 1); next.splice(to, 0, id);
    return next;
  }
  function dragFrame() {
    const d = drag.current, scroller = list.current;
    if (!d || !scroller) return;
    const bounds = scroller.getBoundingClientRect();
    if (d.y < bounds.top + 36) scroller.scrollTop -= 7;
    if (d.y > bounds.bottom - 36) scroller.scrollTop += 7;
    const target = document.elementFromPoint(d.x, d.y)?.closest<HTMLElement>('[data-favorite]')?.dataset.favorite;
    if (target && target !== d.id) {
      d.order = move(d.order, d.id, target);
      setDragOrder(d.order);
    }
    d.frame = requestAnimationFrame(dragFrame);
  }
  function finishDrag(commit: boolean) {
    stopHold();
    const d = drag.current;
    if (!d) return;
    cancelAnimationFrame(d.frame);
    if (commit) change(p => ({ ...p, favorites: d.order }));
    drag.current = null; setDragOrder(null);
  }

  function row(model: ProbeChoice, pinned: boolean) {
    const favorite = preferences.favorites.includes(model.id);
    return <div className="probe-card" key={model.id} data-selected={current === model.id} data-favorite={pinned ? model.id : undefined}
      data-dragging={pinned && drag.current?.id === model.id || undefined}>
      <button type="button" className="probe-select" aria-label={model.name} aria-pressed={current === model.id}
        onPointerDown={e => startHold(e, onProvider)} onPointerMove={moved} onPointerUp={stopHold} onPointerCancel={stopHold} onPointerLeave={stopHold}
        onContextMenu={e => { e.preventDefault(); stopHold(); onProvider(); }} onClick={() => onSelect(model.id)}>
        <span className="probe-avatar"><ProbeBrand name={model.id} fallback={modelBrand(model.name) || providerIcon}/></span>
        <span className="probe-copy"><strong>{model.name}</strong><ModelAttributeTags options={model} hasRoute={model.hasRoute}/></span>
      </button>
      <button type="button" className="probe-heart" aria-label={(favorite ? '取消收藏 ' : '收藏 ') + model.name} aria-pressed={favorite}
        onClick={() => change(p => ({ ...p, favorites: p.favorites.includes(model.id) ? p.favorites.filter(id => id !== model.id) : [...p.favorites, model.id] }))}>
        <Heart size={20} fill={favorite ? 'currentColor' : 'none'}/>
      </button>
      {pinned && <button type="button" className="probe-grip" aria-label={'调整收藏顺序 ' + model.name}
        onTouchStart={e => e.stopPropagation()} onContextMenu={e => e.preventDefault()}
        onPointerDown={e => {
          const {clientX: x, clientY: y} = e;
          e.currentTarget.setPointerCapture(e.pointerId);
          startHold(e, () => {
            drag.current = { id: model.id, x, y, order: [...preferences.favorites], frame: requestAnimationFrame(dragFrame) };
            setDragOrder(drag.current.order); navigator.vibrate?.(12);
          });
        }} onPointerMove={e => {
          if (drag.current) { drag.current.x = e.clientX; drag.current.y = e.clientY; } else moved(e);
        }} onPointerUp={() => finishDrag(true)} onPointerCancel={() => finishDrag(false)}
        onKeyDown={e => {
          if (!['ArrowUp', 'ArrowDown'].includes(e.key)) return;
          e.preventDefault();
          const to = favorites[favorites.findIndex(m => m.id === model.id) + (e.key === 'ArrowUp' ? -1 : 1)];
          if (to) change(p => ({ ...p, favorites: move(p.favorites, model.id, to.id) }));
        }}><GripHorizontal size={20}/></button>}
    </div>;
  }
  return <>
    <label className="probe-search"><Search size={22}/><input type="text" aria-label="搜索测试模型" placeholder="输入模型名称搜索"
      value={query} onChange={e => setQuery(e.target.value)} spellCheck={false} autoCapitalize="none" enterKeyHint="search"/></label>
    <div ref={list} className="probe-list">
      {ordered.length > 0 && <section><h3 className="probe-group">收藏</h3>{ordered.map(m => row(m, true))}</section>}
      <section><button ref={header} className="probe-group" type="button" aria-expanded={!collapsed}
        onClick={() => change(p => ({ ...p, collapsed: !p.collapsed }))}>
        {collapsed ? <ChevronRight size={16}/> : <ChevronDown size={16}/>}<span>{providerName}</span>
        <ProviderQuota provider={props.quotaProvider} cache={props.quotaCache}/>
      </button>{!collapsed && filtered.map(m => row(m, false))}</section>
    </div>
    {layout.storageError && <small role="status">选模偏好未能保存到本机</small>}
    <div className="probe-jumps"><button type="button" aria-label={'定位到' + providerName} onClick={() => {
      if (list.current && header.current) list.current.scrollTo({top: header.current.parentElement!.offsetTop, behavior:'smooth'});
    }}><ProbeBrand name={providerName} fallback={providerIcon}/>{providerName}</button></div>
  </>;
}
