import { learningRequest } from './api';

export type Conflict = { kind: string; object_id: string; versions: number; resolvable: boolean };
export type ConflictHistory = { event: { event_id: string; event_type: string; occurred_at: string; payload_json: string }; source_device_id: string; private_content: { source_table: string; row: { content?: string | null; content_json?: string | null } }[]; content_cleared: boolean };
export type ConflictVersion = { revision_id: string; revision: { origin_device_id: string; created_at: string }; body: Record<string, unknown>; history?: ConflictHistory[] };
export type ConflictPreview = { kind: string; object_id: string; heads: string[]; selected: string | null; versions: ConflictVersion[] };
export const getConflicts = () => learningRequest<{ enabled: boolean; items: Conflict[] }>('/api/sync/conflicts');
export const getConflict = (item: Conflict) => learningRequest<ConflictPreview>(`/api/sync/conflicts/preview?kind=${encodeURIComponent(item.kind)}&identifier=${encodeURIComponent(item.object_id)}`);
export const resolveConflict = (value: ConflictPreview, selected: string) => learningRequest<{ preview: ConflictPreview }>('/api/sync/conflicts/resolve', {
  method: 'POST', body: JSON.stringify({ kind: value.kind, object_id: value.object_id, expected_heads: value.heads, selected_head: selected }),
});
