import { Fragment, createContext,useContext,Children, isValidElement, type ReactNode, useEffect, useLayoutEffect, useId, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Check, ChevronDown } from 'lucide-react';

export type SelectOption = { value: string; label: string; content?: ReactNode; selectedContent?: ReactNode; group?: string; disabled?: boolean };

export default function SearchSelect({ id:buttonId, label, descriptionId, value, options, disabled, onChange }: {
  id?:string; label: string; descriptionId?: string; value: string; options: SelectOption[]; disabled?: boolean; onChange: (value: string) => void;
}) {
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const [position, setPosition] = useState<{ left: number; width: number; top?: number; bottom?: number; maxHeight: number } | null>(null);
  const selected = options.findIndex(option => option.value === value);
  const [highlight, setHighlight] = useState(0);
  const [expanded, setExpanded] = useState(false);
  const open = () => { setHighlight(Math.max(0, selected)); setExpanded(true); };
  const close = () => setExpanded(false);
  useLayoutEffect(() => {
    if (!expanded || !trigger.current) { setPosition(null); return; }
    const button = trigger.current;
    function place() {
      const rect = button.getBoundingClientRect();
      const below = window.innerHeight - rect.bottom - 8;
      const above = rect.top - 8;
      const up = below < Math.min(210, options.length * 40 + 8) && above > below;
      setPosition({ left: rect.left, width: rect.width, maxHeight: Math.min(260, up ? above : below),
        ...(up ? { bottom: window.innerHeight - rect.top + 3 } : { top: rect.bottom + 3 }) });
    }
    place();
    const observer = new ResizeObserver(place);
    observer.observe(button);
    const panel = button.closest('.composer-drawer');
    if (panel) observer.observe(panel);
    document.addEventListener('scroll', place, true);
    window.addEventListener('resize', place);
    return () => {
      observer.disconnect();
      document.removeEventListener('scroll', place, true);
      window.removeEventListener('resize', place);
    };
  }, [expanded, options.length]);
  const choose = (index: number) => { if(!options[index]||options[index].disabled)return;close(); onChange(options[index].value); };
  useEffect(() => {
    if (!expanded) return;
    const outside = (event: Event) => {
      if (event.target instanceof Node && !trigger.current?.contains(event.target) && !list.current?.contains(event.target)) close();
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); close(); }
    };
    document.addEventListener('pointerdown', outside, true);
    window.addEventListener('keydown', escape, true);
    return () => {
      document.removeEventListener('pointerdown', outside, true);
      window.removeEventListener('keydown', escape, true);
    };
  }, [expanded]);
  useEffect(() => {
    const menu = list.current, option = menu?.querySelectorAll('[role=option]')[highlight] as HTMLElement | undefined;
    if (!menu || !option) return;
    if (option.offsetTop < menu.scrollTop) menu.scrollTop = option.offsetTop;
    else if (option.offsetTop + option.offsetHeight > menu.scrollTop + menu.clientHeight)
      menu.scrollTop = option.offsetTop + option.offsetHeight - menu.clientHeight;
  }, [expanded, highlight]);
  return <><button id={buttonId} type="button" ref={trigger} role="combobox" aria-label={label} aria-describedby={descriptionId}
    className="search-inline-select" aria-expanded={!!position} aria-controls={position ? id : undefined}
    aria-activedescendant={position ? `${id}-${highlight}` : undefined} disabled={disabled}
    onBlur={close} onClick={() => expanded ? close() : open()}
    onKeyDown={event => {
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault();
        if (!position) open();
        else setHighlight(index => Math.max(0, Math.min(options.length - 1, index + (event.key === 'ArrowDown' ? 1 : -1))));
      } else if (position && (event.key === 'Enter' || event.key === ' ')) { event.preventDefault(); choose(highlight); }
      else if (position && (event.key === 'Home' || event.key === 'End')) { event.preventDefault(); setHighlight(event.key === 'Home' ? 0 : options.length - 1); }
    }}>{options[selected]?.selectedContent ?? options[selected]?.content ?? options[selected]?.label ?? value}<ChevronDown size={15} aria-hidden="true" /></button>
    {position && createPortal(<div ref={list} role="listbox" aria-label={label} id={id} className="search-inline-options" style={position}
      onPointerDown={event => event.stopPropagation()} onClick={event => event.stopPropagation()}>
      {options.map((option, index) => <Fragment key={option.value}>{option.group && option.group !== options[index-1]?.group && <div className="fm-opt-group">{option.group}</div>}<div id={`${id}-${index}`} role="option" aria-disabled={option.disabled||undefined} aria-selected={index === selected}
        className={index === highlight ? 'is-highlighted' : ''} onMouseDown={event => event.preventDefault()} onClick={() => choose(index)}>
        {option.content ?? option.label}{index === selected && <Check size={15} aria-hidden="true" />}</div></Fragment>)}
    </div>, trigger.current?.closest('.composer-drawer-layer') ?? document.body)}</>;
}

export const InlineChoicesContext=createContext(false);

/** Keep the same labels, values and disabled states as the form's option list. */
export function InlineChoices({children,value,...props}: {
  id?:string; label:string; value:string|number; disabled?:boolean; onChange:(value:string)=>void; children:ReactNode
}){
  const inline=useContext(InlineChoicesContext);
  if(!inline)return <select id={props.id} aria-label={props.label} value={value} disabled={props.disabled} onChange={e=>props.onChange(e.target.value)}>{children}</select>;
  const options=Children.toArray(children).flatMap(child=>{
    if(!isValidElement<{value:string|number; children:ReactNode; disabled?:boolean}>(child)||child.type!=='option')return [];
    return [{value:String(child.props.value),label:Children.toArray(child.props.children).join(''),disabled:child.props.disabled}];
  });
  return <SearchSelect {...props} value={String(value)} options={options}/>;
}
