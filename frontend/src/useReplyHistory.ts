import { useEffect, useMemo, useRef, useState } from 'react';

type Node = { id: string; parentId: string | null; groupId?: string };
type SharedSelection = { leaf: string | null; paths: Record<string, string>; ready: boolean; select: (leaf: string, paths: Record<string, string>) => Promise<boolean> };
const storageKey = (scope: string) => `nautilus.reply-selection.v1:${scope}`;
function savedSelection(scope: string) {
  try { return window.localStorage.getItem(storageKey(scope)); } catch { return null; }
}

// An answer version owns its descendants. Selecting an older version restores
// that path; regenerating it creates a new leaf without erasing the old path.
export default function useReplyHistory(scope: string, nodes: Node[], activeId?: string | null, shared?: SharedSelection) {
  const [following, setFollowing] = useState(true);
  const acceptedLeaf = useRef<{scope:string;id:string}|null>(null);
  useEffect(() => { setFollowing(true); }, [scope, activeId]);
  const [choices, setChoices] = useState<Record<string, string>>({});
  const paths = useRef<Record<string, Record<string, string>>>({});
  if (!shared && !paths.current[scope]) {
    let saved: Record<string, string> = {};
    try {
      const value = JSON.parse(window.localStorage.getItem(`${storageKey(scope)}:paths`) ?? '{}');
      if (value && typeof value === 'object' && !Array.isArray(value)) {
        saved = Object.fromEntries(Object.entries(value).filter((entry): entry is [string, string] => typeof entry[1] === 'string'));
      }
    } catch { /* Optional view state. */ }
    paths.current[scope] = saved;
  }
  const remembered = { ...(shared?.paths ?? paths.current[scope] ?? {}) };
  const byId = useMemo(() => new Map(nodes.map(node => [node.id, node])), [nodes]);
  function ancestry(id: string | null) {
    const result: string[] = [];
    const seen = new Set<string>();
    while (id && byId.has(id) && !seen.has(id)) {
      seen.add(id); result.unshift(id); id = byId.get(id)!.parentId;
    }
    return result;
  }
  function select(id: string) {
    if (shared && !shared.ready) return false;
    for (const ancestor of ancestry(id)) {
      remembered[ancestor] = id;
      const group = byId.get(ancestor)?.groupId;
      if (group) remembered[`group:${group}`] = ancestor;
    }
    if (shared) return shared.select(id, remembered);
    paths.current[scope] = remembered;
    setChoices(previous => ({ ...previous, [scope]: id }));
    try {
      window.localStorage.setItem(storageKey(scope), id);
      window.localStorage.setItem(`${storageKey(scope)}:paths`, JSON.stringify(remembered));
    } catch { /* Optional view state. */ }
    return true;
  }
  useEffect(() => { if (activeId && !shared) select(activeId); }, [scope, activeId]);
  // An accepted response already identifies the exact new path. Do not hide
  // it while the separately refreshed shared selection is still in flight.
  if (activeId) acceptedLeaf.current = {scope, id:activeId};
  const pendingLeaf = acceptedLeaf.current?.scope === scope ? acceptedLeaf.current.id : null;
  const liveLeaf = following ? activeId ?? (!shared?.ready ? pendingLeaf : null) : null;
  let leaf: string | null = shared ? liveLeaf && byId.has(liveLeaf) ? liveLeaf : shared.leaf : activeId ?? choices[scope] ?? savedSelection(scope);
  if (!shared && (!leaf || !byId.has(leaf))) leaf = nodes.at(-1)?.id ?? null;
  const path = useMemo(() => ancestry(leaf), [leaf, byId]);
  function switchVersion(id: string) {
    setFollowing(false);
    const visited = new Set<string>();
    while (!visited.has(id)) {
      visited.add(id);
      // Return to the last viewed descendant, including an older answer version.
      // Only IDs are stored, and every restored relation is checked against live data.
      const saved = remembered[id];
      if (saved && byId.has(saved) && ancestry(saved).includes(id)) { id = saved; break; }
      const child = nodes.filter(node => node.parentId === id).at(-1);
      if (!child) break;
      id = child.id;
    }
    select(id);
  }
  function preferredVersion(groupId: string, fallback: string) {
    const id = remembered[`group:${groupId}`];
    return id && byId.get(id)?.groupId === groupId ? id : fallback;
  }
  return { path, leaf, select, locate: (id: string) => { setFollowing(false); return select(id); }, switchVersion, preferredVersion, following };
}
