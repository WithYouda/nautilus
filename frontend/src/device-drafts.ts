// Device-only input state. These keys are never sent to the business or sync APIs.
declare global {
  interface Window { NautilusDrafts?: { read(key: string): string | null; write(key: string, value: string): boolean } }
}
export function readDraftStorage(key: string): string | null {
  const native = window.NautilusDrafts;
  if (!native) return localStorage.getItem(key);
  const current = native.read(key);
  if (current !== null) return current;
  const legacy = localStorage.getItem(key);
  if (legacy !== null && native.write(key, legacy)) {
    try { localStorage.removeItem(key); } catch { /* The committed native copy is authoritative. */ }
  }
  return legacy;
}
export function writeDraftStorage(key: string, value: string | null): boolean {
  if (window.NautilusDrafts) {
    // The tombstone also prevents an older WebView storage copy from reviving
    // a sent/canceled draft after process death during legacy-cache deletion.
    return window.NautilusDrafts.write(key, value ?? 'null');
  }
  if (value === null) localStorage.removeItem(key); else localStorage.setItem(key, value);
  return true;
}
export function deviceDraftKey(owner: string | null | undefined, kind: string, id: string): string | null {
  return owner ? 'nautilus.device-draft:' + JSON.stringify([owner, kind, id]) : null;
}
export function readLocalDraft<T extends object>(key: string | null): T | null {
  try {
    const value = key ? JSON.parse(readDraftStorage(key) ?? 'null') : null;
    return value && typeof value === 'object' && !Array.isArray(value) ? value as T : null;
  } catch { return null; }
}
export function writeLocalDraft(key: string | null, value: object | null): boolean {
  if (!key) return true;
  try {
    return writeDraftStorage(key, value ? JSON.stringify(value) : null);
  } catch { return false; }
}
export type AttachmentDraft = { ids: string[]; unselected: string[] };
export function acceptDraftAttachments(owner: string | null | undefined, kind: string, id: string, accepted: string[]) {
  const key = deviceDraftKey(owner, 'attachments-' + kind, id);
  const saved = readLocalDraft<AttachmentDraft>(key);
  if (!saved) return;
  const next = { ids: (saved.ids ?? []).filter(value => !accepted.includes(value)), unselected: (saved.unselected ?? []).filter(value => !accepted.includes(value)) };
  writeLocalDraft(key, next.ids.length || next.unselected.length ? next : null);
}
