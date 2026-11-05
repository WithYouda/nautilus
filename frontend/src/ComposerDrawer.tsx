import { createContext, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import DialogPortal from './DialogPortal';
import './styles/composer-drawer.css';

export const ComposerToolsContext = createContext<{ tools?: ReactNode } | null>(null);
let activeDrawers = 0;
let originalRootInert = false;

/** Shared bottom sheet for the composer's existing controls. Keeps exit motion mounted. */
export default function ComposerDrawer({ open, onClose, title, children, className = '', suspended = false, overlay, layerClassName = '', swipeFromContent = false }: {
  open: boolean; onClose: () => void; title: string; children: ReactNode; className?: string; suspended?: boolean; overlay?: ReactNode; layerClassName?: string; swipeFromContent?: boolean;
}) {
  const [present, setPresent] = useState(open);
  const panel = useRef<HTMLElement>(null), layer = useRef<HTMLDivElement>(null);
  const close = useRef(onClose); close.current = onClose;
  const startY = useRef<number | null>(null);
  useLayoutEffect(() => {
    if (open) { setPresent(true); return; }
    const timer = window.setTimeout(() => setPresent(false), matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 220);
    return () => clearTimeout(timer);
  }, [open]);
  useEffect(() => {
    if (!present || !open || suspended) return;
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const root = document.getElementById('root');
    if (activeDrawers++ === 0) originalRootInert = !!root?.inert;
    const layers = [...document.querySelectorAll<HTMLElement>('.composer-drawer-layer')];
    const parent = layers[layers.indexOf(layer.current!) - 1], parentInert = parent?.inert;
    if (root) root.inert = true;
    if (parent) parent.inert = true;
    panel.current?.focus({ preventScroll: true });
    const key = (event: KeyboardEvent) => {
      const dialogs = [...document.querySelectorAll<HTMLElement>('[role="dialog"]')].filter(n => n.getClientRects().length && !n.closest('[inert]'));
      const top = dialogs.at(-1);
      if (top?.closest('.composer-drawer-layer') !== layer.current) return;
      if (event.key === 'Escape') { event.preventDefault(); event.stopImmediatePropagation(); close.current(); }
      if (event.key !== 'Tab') return;
      const controls = [...(top?.querySelectorAll<HTMLElement>('button:not(:disabled),input:not(:disabled),select:not(:disabled),textarea:not(:disabled),a[href],summary,[tabindex="0"]') ?? [])].filter(n => n.getClientRects().length && !n.closest('[inert]'));
      const first = controls[0], last = controls.at(-1);
      if (!first) { event.preventDefault(); return; }
      if (event.shiftKey && (document.activeElement === first || document.activeElement === panel.current)) { event.preventDefault(); last?.focus(); }
      else if (!event.shiftKey && (document.activeElement === last || document.activeElement === panel.current)) { event.preventDefault(); first.focus(); }
    };
    document.addEventListener('keydown', key, true);
    return () => {
      document.removeEventListener('keydown', key, true);
      activeDrawers--;
      if (root) root.inert = activeDrawers > 0 || originalRootInert;
      if (parent) parent.inert = !!parentInert;
      if (previous?.isConnected && !previous.closest('[inert]')) previous.focus({ preventScroll: true });
    };
  }, [present, open, suspended]);
  if (!present) return null;
  return <DialogPortal><div ref={layer} className={`composer-drawer-layer ${layerClassName}${open ? '' : ' is-closing'}`} onPointerDown={event => { if (event.target === event.currentTarget && !suspended) onClose(); }}>
    <section ref={panel} role="dialog" aria-modal="true" aria-label={title} tabIndex={-1} inert={!open || suspended || !!overlay} className={`composer-drawer ${className}`}
      onPointerDown={event => {
        if (!swipeFromContent || event.button !== 0 || panel.current?.scrollTop || !(event.target instanceof Element) || event.target.closest('button,input,select,textarea,a,summary,[role="slider"]')) return;
        startY.current = event.clientY; event.currentTarget.setPointerCapture(event.pointerId);
      }}
      onPointerMove={event => { if (startY.current !== null) panel.current?.style.setProperty('--drawer-drag', `${Math.max(0, event.clientY - startY.current)}px`); }}
      onPointerUp={event => { if (startY.current === null) return; const distance = event.clientY - startY.current; startY.current = null; panel.current?.style.removeProperty('--drawer-drag'); if (distance > 48) onClose(); }}
      onPointerCancel={() => { startY.current = null; panel.current?.style.removeProperty('--drawer-drag'); }}>
      <button type="button" className="composer-drawer-handle" aria-label={`收起${title}`} onClick={onClose}
        onPointerDown={event => { startY.current = event.clientY; event.currentTarget.setPointerCapture(event.pointerId); }}
        onPointerMove={event => { if (startY.current !== null) panel.current?.style.setProperty('--drawer-drag', `${Math.max(0, event.clientY - startY.current)}px`); }}
        onPointerUp={event => { const distance = startY.current === null ? 0 : event.clientY - startY.current; startY.current = null; panel.current?.style.removeProperty('--drawer-drag'); if (distance > 48) onClose(); }}
        onPointerCancel={() => { startY.current = null; panel.current?.style.removeProperty('--drawer-drag'); }}><span/></button>
      {children}
    </section>{overlay}
  </div></DialogPortal>;
}
