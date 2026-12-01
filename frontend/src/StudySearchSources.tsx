import { useEffect, useId, useRef, useState, type CSSProperties, type KeyboardEvent, type PointerEvent } from 'react';
import { safeUrl, type SearchTrace } from './SearchResults';

import { getPagePreview, type PagePreview } from './searchApi';

type Hit = NonNullable<SearchTrace['items']>[number];
const previewCache = new Map<string, Promise<PagePreview | null>>();
const queue: Array<() => void> = [];
let activeRequests = 0;

function loadPreview(url:string) {
  const cached = previewCache.get(url);
  if (cached) return cached;
  const pending = new Promise<PagePreview | null>(resolve => {
    function start() {
      activeRequests++;
      getPagePreview(url).then(resolve, () => resolve(null)).finally(() => {
        activeRequests--;
        queue.shift()?.();
      });
    }
    if (activeRequests < 4) start();
    else queue.push(start);
  });
  previewCache.set(url, pending);
  return pending;
}

function useSource(hit:Hit): Hit {
  const pageUrl = safeUrl(hit.url);
  const guessedIcon = pageUrl && hit.favicon_url === new URL('/favicon.ico', pageUrl).href;
  const url = (!hit.favicon_url || guessedIcon || !hit.thumbnail_url) && pageUrl;
  const [loaded, setLoaded] = useState<{key:string; data:PagePreview}>();
  useEffect(() => {
    if (!url) return;
    let current = true;
    void loadPreview(url).then(data => { if (data && current) setLoaded({key:url, data}); });
    return () => { current = false; };
  }, [url]);
  if (!loaded || loaded.key !== url) return hit;
  const icon = guessedIcon ? loaded.data.favicon_url || hit.favicon_url : hit.favicon_url || loaded.data.favicon_url;
  return {...hit, favicon_url:icon || undefined,
    thumbnail_url:hit.thumbnail_url || loaded.data.thumbnail_url || undefined,
    site_name:hit.site_name || loaded.data.site_name || undefined};
}
function site(hit: Hit) {
  const link = safeUrl(hit.url);
  return hit.site_name || (link ? new URL(link).hostname.replace(/^www\./, '') : '网页');
}
function SiteBadge({ hit }: { hit: Hit }) {
  const [loaded, setLoaded] = useState('');
  const icon = hit.favicon_url && safeUrl(hit.favicon_url);
  return <span aria-hidden="true" className="study-site-badge">
    {Array.from(site(hit))[0]}{icon && <img alt="" draggable={false} src={icon} referrerPolicy="no-referrer"
      style={{opacity: loaded === icon ? 1 : 0}} onLoad={event => {
        const img = event.currentTarget;
        const show = () => { if (img.isConnected && img.src === icon && img.naturalWidth) setLoaded(icon); };
        void img.decode().then(show, show);
      }} onError={() => setLoaded('')}/>}
  </span>;
}
function PagePhoto({ hit:source }: { hit: Hit }) {
  const hit = useSource(source);
  const [decoded, setDecoded] = useState('');
  const url = hit.thumbnail_url && safeUrl(hit.thumbnail_url);
  return <span className="study-source-media">
    <span className="study-page-identity"><SiteBadge hit={hit}/><span>{hit.title || site(hit)}</span></span>
    {url && <img className="study-shot" alt="" draggable={false} referrerPolicy="no-referrer" decoding="async" src={url}
      style={{opacity: decoded === url ? 1 : 0}} onError={() => setDecoded('')} onLoad={event => {
        const img = event.currentTarget;
        void img.decode().then(() => { if (img.isConnected && img.src === url && img.naturalWidth) setDecoded(url); }).catch(() => {});
      }}/>}
  </span>;
}

export function StudySourceList({ hits }: { hits: Hit[] }) {
  return <ol className="study-source-list">{hits.map((hit, index) => <SourceListItem key={index} source={hit}/>)}</ol>;
}
function SourceListItem({source}:{source:Hit}) {
  const hit = useSource(source);
  return <li>
    <a href={safeUrl(hit.url) ?? undefined} target="_blank" rel="noopener noreferrer">
      <PagePhoto hit={hit}/><span className="study-hit-copy"><span><SiteBadge hit={hit}/>{site(hit)}</span>
      <strong>{hit.title || hit.url}</strong>{hit.text && <small>{hit.text}</small>}</span>
    </a></li>;
}

export default function StudySearchSources({ hits }: { hits: Hit[] }) {
  const id = useId();
  const rail = useRef<HTMLDivElement>(null);
  const deck = useRef<HTMLDivElement>(null);
  const drag = useRef<{id: number; x: number; y: number; start: number; moved: boolean} | null>(null);
  const suppress = useRef(0);
  const [fraction, setFraction] = useState(0);
  const count = hits.length;
  const step = count > 3 ? (count - 3) * 42 / (count - 1) : 42;
  const clamp = (n: number) => Math.max(0, Math.min(n, count - 1));
  const selected = clamp(Math.round(fraction));
  function go(n: number, instant = false) {
    rail.current?.scrollTo({ top: clamp(n) * step, behavior: instant || matchMedia('(prefers-reduced-motion:reduce)').matches ? 'instant' : 'smooth' });
  }
  function keys(e: KeyboardEvent<HTMLDivElement>) {
    const positions: Record<string, number> = { ArrowUp: selected - 1, ArrowLeft: selected - 1, ArrowDown: selected + 1, ArrowRight: selected + 1, Home: 0, End: count - 1 };
    if (e.key in positions) {
      e.preventDefault(); rail.current?.focus({preventScroll:true}); go(positions[e.key]);
    } else if (e.key === 'Enter' && e.target === rail.current) {
      e.preventDefault(); deck.current?.querySelector<HTMLAnchorElement>('a[tabindex="0"]')?.click();
    }
  }
  function gestures(horizontal: boolean) {
    function end(e: PointerEvent<HTMLDivElement>, cancel: boolean) {
      const d = drag.current;
      if (d?.id !== e.pointerId) return;
      if (d.moved) {
        const dx = e.clientX - d.x;
        let target = Math.round((rail.current?.scrollTop ?? 0) / step);
        if (horizontal && Math.abs(dx) > 25 && target === Math.round(d.start)) target -= Math.sign(dx);
        if (rail.current) rail.current.style.scrollSnapType = '';
        suppress.current = performance.now() + 280;
        go(cancel ? Math.round(d.start) : target);
        if (e.currentTarget.hasPointerCapture(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId);
      }
      drag.current = null;
    }
    return {
      onPointerDown(e: PointerEvent<HTMLDivElement>) {
        if (!e.isPrimary || e.button !== 0 || (!horizontal && e.pointerType !== 'mouse')) return;
        drag.current = { id:e.pointerId, x:e.clientX, y:e.clientY, start:(rail.current?.scrollTop ?? 0) / step, moved:false };
      },
      onPointerMove(e: PointerEvent<HTMLDivElement>) {
        const d = drag.current;
        if (d?.id !== e.pointerId || !rail.current) return;
        const dx = e.clientX - d.x, dy = e.clientY - d.y;
        const main = horizontal ? dx : dy, cross = horizontal ? dy : dx;
        if (!d.moved) {
          if (Math.abs(cross) > 8 && Math.abs(cross) > Math.abs(main)) { drag.current = null; return; }
          if (Math.abs(main) < 5) return;
          d.moved = true; rail.current.style.scrollSnapType = 'none'; e.currentTarget.setPointerCapture(e.pointerId);
        }
        go(d.start - main / (horizontal ? Math.max(56, e.currentTarget.clientWidth * .5) : step), true);
      },
      onPointerUp: (e: PointerEvent<HTMLDivElement>) => end(e, false),
      onPointerCancel: (e: PointerEvent<HTMLDivElement>) => end(e, true)
    };
  }
  if (!count) return null;
  return <div className="study-linked-sources">
    <div className={'study-source-index' + (count <= 3 ? ' is-short' : '')} ref={rail} role="listbox" tabIndex={0}
      aria-label="网页标题，上下滚动选择" aria-activedescendant={id + selected} onKeyDown={keys}
      onScroll={e => setFraction(clamp(e.currentTarget.scrollTop / step))} {...gestures(false)}>
      {hits.map((hit, i) => <SourceChoice key={i} id={id+i} source={hit} index={i} selected={selected===i}
        onClick={() => { if (performance.now() >= suppress.current) go(i); }}/>)}
      {hits.map((_, i) => <i key={i} aria-hidden="true" className="study-index-snap" style={{top:i*step}}/>)}
    </div>
    <div ref={deck} className="study-source-deck" role="region" aria-label="网页预览，左右滑动切换" onKeyDown={keys}
      {...gestures(true)} onWheel={e => {
        const amount = e.shiftKey ? e.deltaY || e.deltaX : e.deltaX;
        if (amount && (e.shiftKey || Math.abs(amount) > Math.abs(e.deltaY))) go(selected + Math.sign(amount));
      }}>
      {hits.map((hit, i) => {
        const d = i - fraction, a = Math.abs(d), u = Math.min(a, 2);
        const active = i === selected;
        const x = Math.sign(d) * (Math.min(a,1)*19 + Math.min(Math.max(0,a-1),1)*7);
        const style = {'--x': x+'%', '--s': 1-.1*u, '--shade': u*.11, zIndex:1000-Math.round(10*a), visibility:a>2.4?'hidden':'visible'} as CSSProperties;
        return <a key={i} className="study-source-card" href={safeUrl(hit.url) ?? undefined} rel="noopener noreferrer" target="_blank" draggable={false}
          title={hit.title} aria-label={'打开'+site(hit)+'的'+hit.title} aria-hidden={!active} style={style} tabIndex={active?0:-1}
          onClick={e => { if (performance.now()<suppress.current || !active) { e.preventDefault(); if (performance.now()>=suppress.current) go(i); } }}>
          <PagePhoto hit={hit}/></a>;
      })}
    </div>
  </div>;
}

function SourceChoice({id, source, index, selected, onClick}: {
  id:string; source:Hit; index:number; selected:boolean; onClick:() => void;
}) {
  const hit = useSource(source);
  return <div id={id} className="study-source-choice" role="option" aria-selected={selected}
    title={(hit.title || hit.url) + ' · ' + site(hit)} onClick={onClick}>
    <span className="study-source-ordinal">{index+1}</span><SiteBadge hit={hit}/><span className="study-source-title">
      <strong>{hit.title || hit.url}</strong><small>{site(hit)}</small>
    </span></div>;
}
