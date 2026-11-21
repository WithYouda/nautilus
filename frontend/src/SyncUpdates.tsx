import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from 'react';
import { learningRequest } from './api';
import { getPreferences } from './preferences';

const Revision = createContext(0);
export const useSyncRevision = () => useContext(Revision);

/** Keep mounted editors and device drafts intact; invalidate only server reads. */
export function SyncUpdates({ children }: { children: ReactNode }) {
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    let active = true, pending = false, previous: string | null | undefined;
    const poll = async () => {
      if (!active || pending || document.visibilityState === 'hidden') return;
      pending = true;
      try {
        const value = await learningRequest<{revision: string | null}>('/api/sync/revision', {cache:'no-store'});
        if (!active) return;
        if (previous === undefined && value.revision === 'native-fast-path') {
          previous = value.revision;
          return;
        }
        if (previous !== value.revision && (previous !== undefined || value.revision !== null)) {
          setRevision(n => n + 1);
          void getPreferences().then(preferences => {
            if (active) window.dispatchEvent(new CustomEvent('nautilus:preferences-changed', {detail:preferences}));
          }).catch(() => {});
        }
        previous = value.revision;
      } catch { /* A failed poll never acknowledges a revision; retry on return. */ }
      finally { pending = false; }
    };
    const onRuntimeReady = () => {
      void poll();
      window.dispatchEvent(new Event('nautilus:balance-updated'));
    };
    void poll();
    const timer = window.setInterval(() => void poll(), 3000);
    window.addEventListener('focus', poll);
    window.addEventListener('nautilus:runtime-ready', onRuntimeReady);
    document.addEventListener('visibilitychange', poll);
    return () => {
      active = false;
      window.clearInterval(timer);
      window.removeEventListener('focus', poll);
      window.removeEventListener('nautilus:runtime-ready', onRuntimeReady);
      document.removeEventListener('visibilitychange', poll);
    };
  }, []);
  return <Revision.Provider value={revision}>{children}</Revision.Provider>;
}

/** Coalesce arrivals during a local edit or request and refresh once it settles. */
export function useSyncRefresh(refresh: () => void | Promise<unknown>, defer = false) {
  const revision = useSyncRevision(), seen = useRef(revision), callback = useRef(refresh);
  callback.current = refresh;
  useEffect(() => {
    if (defer || seen.current === revision) return;
    seen.current = revision;
    void callback.current();
  }, [revision, defer]);
}
