import { useEffect, useRef, useState } from 'react';
import { ApiError, getQuestionDiscussion, getAiConversation } from './api';
import { deviceDraftKey, readLocalDraft, writeLocalDraft } from './device-drafts';
import { useSyncRefresh } from './SyncUpdates';
import type { InteractiveDefinition, InteractiveDraft } from './interactive-learning';

type Source = { kind: 'conversation' | 'discussion'; scope: string; answer: string; digest: string };
const indexKey = (owner: string) => deviceDraftKey(owner, 'interactive-index', 'v1');
export const interactiveDraftKey = (owner: string | null, kind: string, scope: string, answer: string) =>
  deviceDraftKey(owner, `interactive-${kind}`, JSON.stringify([scope, answer]));

function index(owner: string): Source[] {
  try {
    const value = JSON.parse(readLocalDraft<{ text?: string }>(indexKey(owner))?.text ?? '[]');
    return Array.isArray(value) ? value.filter((s: Source) => s && ['conversation', 'discussion'].includes(s.kind)
      && typeof s.scope === 'string' && /^[a-zA-Z0-9-]{1,100}$/.test(s.scope)
      && typeof s.answer === 'string' && /^[a-zA-Z0-9-]{1,100}$/.test(s.answer)
      && typeof s.digest === 'string' && /^[a-f0-9]{64}$/.test(s.digest)) : [];
  } catch { return []; }
}
const sameSource = (a: Source, b: Source) => a.kind === b.kind && a.scope === b.scope && a.answer === b.answer;

export function saveInteractiveDraft(owner: string | null, kind: Source['kind'], scope: string, answer: string, draft: InteractiveDraft): boolean {
  if (!owner) return false;
  const source = { kind, scope, answer, digest: draft.digest };
  const sources = index(owner);
  if (!sources.some(s => sameSource(s, source) && s.digest === source.digest)) {
    if (!writeLocalDraft(indexKey(owner), { text: JSON.stringify([...sources.filter(s => !sameSource(s, source)), source]) })) return false;
  }
  return writeLocalDraft(interactiveDraftKey(owner, kind, scope, answer), { text: JSON.stringify(draft) });
}

export function clearInteractiveDraft(owner: string | null, kind: Source['kind'], scope: string, answer: string): boolean {
  if (!owner) return true;
  if (!writeLocalDraft(interactiveDraftKey(owner, kind, scope, answer), null)) return false;
  const remaining = index(owner).filter(s => !sameSource(s, { kind, scope, answer, digest: '' }));
  return writeLocalDraft(indexKey(owner), remaining.length ? { text: JSON.stringify(remaining) } : null);
}

export function clearUnavailableInteractiveDrafts(owner: string | null, kind: Source['kind'], scope: string,
  answers: { id: string; interactive?: InteractiveDefinition[] }[], candidates?: Source[]) {
  if (!owner) return true;
  let success = true;
  for (const source of candidates ?? index(owner)) {
    if (source.kind !== kind || source.scope !== scope) continue;
    const answer = answers.find(a => a.id === source.answer);
    if (answer && answer.interactive === undefined) continue;
    if (!answer?.interactive?.some(d => d.spec && d.digest === source.digest)) success = clearInteractiveDraft(owner, kind, scope, source.answer) && success;
  }
  return success;
}

async function cleanSources(owner: string, stillActive: () => boolean): Promise<boolean> {
  // Snapshot candidates first so an older network response cannot erase a new draft.
  const candidates = index(owner), groups = new Map<string, Source>();
  for (const source of candidates) groups.set(`${source.kind}:${source.scope}`, source);
  let success = true;
  for (const source of groups.values()) {
    if (!stillActive()) return success;
    try {
      const answers = source.kind === 'conversation'
        ? (await getAiConversation(source.scope)).messages.filter(m => m.role === 'assistant')
        : (await getQuestionDiscussion(source.scope)).turns;
      if (stillActive()) success = clearUnavailableInteractiveDrafts(owner, source.kind, source.scope, answers, candidates) && success;
    } catch (error) {
      // Network/expired-session failures never mean the user's draft was deleted.
      if (stillActive() && error instanceof ApiError && [403, 404].includes(error.status ?? 0)) {
        success = clearUnavailableInteractiveDrafts(owner, source.kind, source.scope, [], candidates) && success;
      }
    }
  }
  return success;
}

export function useInteractiveDraftMaintenance(owner: string | null): string {
  const [error, setError] = useState('');
  const refresh = useRef<() => void>(() => {});
  useSyncRefresh(() => refresh.current());
  useEffect(() => {
    if (!owner) return;
    let active = true, working = false, again = false;
    const run = async () => {
      if (working) { again = true; return; }
      working = true;
      do {
        again = false;
        const success = await cleanSources(owner, () => active);
        if (active) setError(success ? '' : '部分交互草稿暂未清除，重新打开后会继续处理。');
      } while (active && again);
      working = false;
    };
    refresh.current = () => { void run(); };
    void run();
    window.addEventListener('nautilus:content-erased', refresh.current);
    window.addEventListener('focus', refresh.current);
    const callback = refresh.current;
    return () => { active = false; refresh.current = () => {}; window.removeEventListener('nautilus:content-erased', callback); window.removeEventListener('focus', callback); };
  }, [owner]);
  return error;
}
