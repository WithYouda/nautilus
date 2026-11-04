import { useLayoutEffect, useRef, useState } from 'react';

/** The approved C1 outline follows the available title width, without skewing the layout. */
export default function ConversationTitle({ title }: { title: string }) {
  const ref = useRef<HTMLHeadingElement>(null);
  const [width, setWidth] = useState(240);
  useLayoutEffect(() => {
    const node = ref.current;
    const text = node?.querySelector('span');
    if (!node || !text) return;
    let active = true;
    const fit = () => {
      if (!active) return;
      const base = parseFloat(getComputedStyle(text).getPropertyValue('--room-title-size')) || 30;
      text.style.fontSize = `${base}px`;
      const available = text.clientWidth;
      if (available > 0 && text.scrollWidth > available) {
        let size = Math.max(20, Math.floor(base * available / text.scrollWidth));
        text.style.fontSize = `${size}px`;
        while (size > 20 && text.scrollWidth > text.clientWidth) text.style.fontSize = `${--size}px`;
      }
      const frameWidth = node.getBoundingClientRect().width;
      const frameAngle = -Math.atan2(8, Math.max(1, frameWidth - 17)) * 180 / Math.PI;
      text.style.setProperty('--room-title-frame-angle', `${frameAngle.toFixed(2)}deg`);
      setWidth(frameWidth);
    };
    const observer = new ResizeObserver(fit);
    observer.observe(node.parentElement ?? node);
    window.addEventListener('resize', fit);
    void document.fonts.ready.then(fit);
    fit();
    return () => { active = false; observer.disconnect(); window.removeEventListener('resize', fit); };
  }, [title]);
  return <h1 ref={ref} className="room-conversation-title" title={title}>
    <svg viewBox={`0 0 ${width} 60`} preserveAspectRatio="none" aria-hidden="true">
      <g transform="scale(1 .82)">
        <path fill="none" stroke="#D73520" strokeWidth="2.5" d={`M2 50 L18 9 L${width-2} 1 L${width-17} 53`} />
        <path fill="none" stroke="#161B1F" strokeWidth="2.5" d={`M2 59 L12 55 L${width-21} 49 L${width-8} 25`} />
      </g>
    </svg>
    <span>{title}</span>
  </h1>;
}
