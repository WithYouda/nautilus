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
        <path fill="#D73520" d={`M0 51 L17 8 L${width} 0 L${width-16} 59 L${width-20} 50 L${width-7} 8 L20 17Z`} />
        <path fill="#161B1F" d={`M0 60 L11 55 L10 63 L${width-20} 50 L${width-7} 25 L${width-16} 59 L8 72 L9 63 L0 64Z`} />
      </g>
    </svg>
    <span>{title}</span>
  </h1>;
}
