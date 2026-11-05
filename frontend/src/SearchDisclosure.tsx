import { useId, useState, type ReactNode } from 'react';
import { ChevronDown } from 'lucide-react';

/** Search forms share the same quiet, animated disclosure row. */
export default function SearchDisclosure({ title, hint, children }: { title: string; hint?: string; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  return <section className={`search-disclosure${open ? ' is-open' : ''}`}>
    <button type="button" className="search-disclosure-toggle" aria-expanded={open} aria-controls={id} onClick={() => setOpen(value => !value)}>
      <span><strong>{title}</strong>{hint && <small>{hint}</small>}</span><ChevronDown size={18} />
    </button>
    <div id={id} className="search-disclosure-content" inert={!open} aria-hidden={!open}><div><div className="search-disclosure-inner">{children}</div></div></div>
  </section>;
}
