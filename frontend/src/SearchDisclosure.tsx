import { useId, useState, type ReactNode } from 'react';
import { ChevronDown } from 'lucide-react';

/** Search forms share the same quiet, animated disclosure row. */
export default function SearchDisclosure({ title, hint, children, icon, className = '', defaultOpen = false }: { title: string; hint?: string; children: ReactNode; icon?: ReactNode; className?: string; defaultOpen?: boolean }) {
  const [open, setOpen] = useState(defaultOpen);
  const id = useId();
  return <section className={`search-disclosure ${className}${open ? ' is-open' : ''}`}>
    <button type="button" className="search-disclosure-toggle" aria-expanded={open} aria-controls={id} onClick={() => setOpen(value => !value)}>
      {icon && <span className="search-disclosure-icon" aria-hidden="true">{icon}</span>}<span className="search-disclosure-copy"><strong>{title}</strong>{hint && <small>{hint}</small>}</span><ChevronDown size={18} />
    </button>
    <div id={id} className="search-disclosure-content" inert={!open} aria-hidden={!open}><div><div className="search-disclosure-inner">{children}</div></div></div>
  </section>;
}
