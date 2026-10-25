import { useEffect, useState } from 'react';

export function useNextSuggestion(kind: 'conversation' | 'discussion', scopeId: string | null, answerId: string | null, enabled: boolean, sourceKey: string) {
  const key = JSON.stringify([kind, scopeId, answerId, sourceKey]);
  const [result, setResult] = useState<{ key: string; content: string } | null>(null);
  useEffect(() => {
    if (!enabled || !scopeId || !answerId) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    const url = `/api/next-suggestion/${kind}/${encodeURIComponent(scopeId)}/${encodeURIComponent(answerId)}`;
    const load = async (start: boolean) => {
      try {
        const response = await fetch(url, { method: start ? 'POST' : 'GET', credentials: 'include', cache: 'no-store', signal: controller.signal });
        if (!response.ok) return;
        const value = await response.json() as { status: string; content?: string };
        if (controller.signal.aborted) return;
        setResult(value.status === 'ready' && value.content ? { key, content: value.content } : null);
        if (value.status === 'pending') timer = setTimeout(() => void load(false), 1000);
      } catch { /* Suggestions never block composing a message. */ }
    };
    setResult(null);
    void load(true);
    return () => { controller.abort(); if (timer) clearTimeout(timer); };
  }, [kind, scopeId, answerId, enabled, sourceKey, key]);
  return enabled && result?.key === key ? result.content : '';
}
