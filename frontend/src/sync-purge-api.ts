import { learningRequest } from './api';

export type PurgeScope = { enabled: boolean; digest?: string; target_devices?: string[] };
export const getPurgeScope = (kind: string, id: string) => learningRequest<PurgeScope>(`/api/sync/purges/${encodeURIComponent(kind)}/${encodeURIComponent(id)}/preview`);
export { purgeHeaders } from './api';
export function purgeScopeText(scope: PurgeScope) {
  return scope.enabled ? `将清除已知的 ${scope.target_devices?.length ?? 0} 台设备上的受管理副本。离线设备下次连接时处理；收到清除确认前会保留待处理状态。` : '';
}
export async function confirmPurgeScope(kind: string, id: string, message: string, retry = false): Promise<PurgeScope | null> {
  const scope = await getPurgeScope(kind, id);
  return retry && !scope.enabled || window.confirm([message, purgeScopeText(scope)].filter(Boolean).join('\n\n')) ? scope : null;
}
