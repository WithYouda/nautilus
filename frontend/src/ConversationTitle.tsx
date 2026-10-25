import { useLayoutEffect, useRef, useState } from 'react';

/** The approved C1 outline follows the available title width, without skewing the layout. */
export default function ConversationTitle({ title }: { title: string }) {
  const ref = useRef<HTMLHeadingElement>(null);
  const [width, setWidth] = useState(240);
  useLayoutEffect(() => {
    const node = ref.current;
    if (!node) return;
    const observer = new ResizeObserver(() => setWidth(node.getBoundingClientRect().width));
    observer.observe(node);
    return () => observer.disconnect();
  }, []);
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
