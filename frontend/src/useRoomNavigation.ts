import { useEffect, useRef, type PointerEvent as ReactPointerEvent } from 'react';

type Options = { enabled: boolean; parent: boolean; blocked: boolean; back: () => void; exit: () => void };

/** Keep the room on the browser stack while consuming one parent or overlay per Back. */
export function useRoomNavigation(options: Options) {
  const live = useRef(options); live.current = options;
  const marker = useRef('');
  const gesture = useRef<{x:number;y:number;id:number;edge:boolean} | null>(null);
  const pill = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (!options.enabled) return;
    marker.current = history.state?.nautilusStudyRoom || 'room-' + Date.now();
    document.documentElement.setAttribute('data-study-room-history',marker.current);
    const push = () => history.pushState({...history.state, nautilusStudyRoom: marker.current}, '');
    if (history.state?.nautilusStudyRoom !== marker.current) push();
    const pop = (event: PopStateEvent) => {
      // A child route such as the branch map owns the entry above ours.
      if (document.documentElement.hasAttribute('data-branch-history')
          || (event as PopStateEvent & {nautilusBranchHandled?:boolean}).nautilusBranchHandled
          || event.state?.nautilusStudyRoom === marker.current) return;
      (event as PopStateEvent & {nautilusStudyRoomHandled?:boolean}).nautilusStudyRoomHandled = true;
      event.stopImmediatePropagation();
      const current = live.current;
      if (!document.dispatchEvent(new Event('nautilus:study-back', {cancelable:true}))) { push(); return; }
      const drawer = document.querySelector('.composer-drawer-layer:not(.is-closing)');
      if (drawer) { push(); document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true})); return; }
      const editor = document.querySelector<HTMLElement>('.scene-composer.is-expanded .composer-expand');
      if (editor) { push(); editor.click(); return; }
      if (current.parent || current.blocked) { push(); current.back(); }
      else current.exit();
    };
    window.addEventListener('popstate',pop,true);
    return () => {
      window.removeEventListener('popstate',pop,true);
      if (document.documentElement.getAttribute('data-study-room-history') === marker.current)
        document.documentElement.removeAttribute('data-study-room-history');
    };
  }, [options.enabled]);

  function clickBack() {
    if (!options.enabled || options.blocked || options.parent) { options.back(); return; }
    if (history.state?.nautilusStudyRoom === marker.current) history.back(); else options.exit();
  }
  function clear(root: HTMLElement) {
    gesture.current = null;
    root.style.removeProperty('--room-edge-offset');
    pill.current?.classList.remove('is-armed');
    pill.current?.removeAttribute('style');
  }
  function start(event: ReactPointerEvent<HTMLDivElement>) {
    if (!options.enabled || options.blocked || !event.isPrimary || event.button !== 0 ||
        !(event.target instanceof Element) || !event.target.closest('.ai-message-list') ||
        event.target.closest('button,input,textarea,select,summary,.interactive-card,pre')) return;
    const edge = event.clientX <= 26;
    if (edge || options.parent) gesture.current = { x:event.clientX, y:event.clientY, id:event.pointerId, edge };
  }
  function move(event: ReactPointerEvent<HTMLDivElement>) {
    const g = gesture.current;
    if (!g || g.id !== event.pointerId || !g.edge) return;
    const dx = Math.max(0,Math.min(110,event.clientX-g.x));
    if (Math.abs(event.clientY-g.y)>12 && Math.abs(event.clientY-g.y)>dx) { clear(event.currentTarget); return; }
    if (!dx || !pill.current) return;
    const progress = Math.min(1,dx/62);
    pill.current.style.opacity = String(Math.min(1,progress*1.25));
    pill.current.style.transform = 'translateX('+(-42+progress*44)+'px) scaleX('+(.7+progress*.34)+')';
    pill.current.classList.toggle('is-armed',dx>=54);
    event.currentTarget.style.setProperty('--room-edge-offset',dx*.24+'px');
  }
  function end(event: ReactPointerEvent<HTMLDivElement>) {
    const g = gesture.current;
    if (!g || g.id !== event.pointerId) return;
    const dx = event.clientX-g.x, dy = Math.abs(event.clientY-g.y);
    clear(event.currentTarget);
    if (options.blocked || !window.getSelection()?.isCollapsed) return;
    if ((g.edge && dx>=54 && dy<dx*.6) || (options.parent && dx<=-58 && dy< -dx*.6)) clickBack();
  }
  return {clickBack, pill, handlers:{onPointerDown:start,onPointerMove:move,onPointerUp:end,
    onPointerCancel:(event:ReactPointerEvent<HTMLDivElement>)=>clear(event.currentTarget)}};
}
