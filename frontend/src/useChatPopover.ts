import { useEffect, useLayoutEffect, useRef, useState, type RefObject } from 'react';

export default function useChatPopover(open: boolean, trigger: RefObject<HTMLElement | null>, panel: RefObject<HTMLElement | null>, close: () => void, above = false) {
  const closeRef = useRef(close); closeRef.current = close;
  const [position, setPosition] = useState({ left: 12, top: 12 });
  useLayoutEffect(() => {
    if (!open) return;
    const place = () => {
      if (!trigger.current || !panel.current) return;
      const anchor = trigger.current.getBoundingClientRect(), box = panel.current.getBoundingClientRect();
      const below = anchor.bottom + 8, over = anchor.top - box.height - 8;
      const top = above && over >= 12 ? over : below + box.height <= innerHeight - 12 ? below : Math.max(12, over);
      setPosition({ left: Math.max(12, Math.min(anchor.left, innerWidth - box.width - 12)), top });
    };
    place(); const observer = new ResizeObserver(place); if (panel.current) observer.observe(panel.current);
    window.addEventListener('resize', place); window.addEventListener('scroll', place, true);
    return () => { observer.disconnect(); window.removeEventListener('resize', place); window.removeEventListener('scroll', place, true); };
  }, [open, trigger, panel, above]);
  useEffect(() => {
    if (!open) return;
    panel.current?.focus({ preventScroll: true });
    const outside = (event: PointerEvent) => { if (!panel.current?.contains(event.target as Node) && !trigger.current?.contains(event.target as Node)) closeRef.current(); };
    const escape = (event: KeyboardEvent) => { if (event.key === 'Escape') { event.preventDefault(); closeRef.current(); trigger.current?.focus({ preventScroll: true }); } };
    document.addEventListener('pointerdown', outside); document.addEventListener('keydown', escape);
    return () => { document.removeEventListener('pointerdown', outside); document.removeEventListener('keydown', escape); };
  }, [open, trigger, panel]);
  return position;
}
