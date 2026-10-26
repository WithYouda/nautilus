import { useEffect, useState } from 'react';
import { getPurgeScope, purgeScopeText, type PurgeScope } from './sync-purge-api';
import type { PurgeReport } from './api';

export function usePurgeScope(kind: string, id: string, open: boolean) {
  const [value, setValue] = useState<{ target: string; scope: PurgeScope } | null>(null);
  const [error, setError] = useState('');
  const [epoch, setEpoch] = useState(0);
  const target = `${kind}:${id}`;
  useEffect(() => {
    let active = true;
    setValue(null); setError('');
    if (open) getPurgeScope(kind, id).then(scope => { if (active) setValue({ target, scope }); }).catch(reason => {
      if (active) setError(reason instanceof Error ? reason.message : '无法核对清除范围');
    });
    return () => { active = false; };
  }, [kind, id, open, epoch, target]);
  const scope = open && value?.target === target ? value.scope : null;
  return { ready: scope !== null, digest: scope?.digest, scope, error, refresh: () => setEpoch(value => value + 1) };
}

export function PurgeScopeNotice({ value }: { value: ReturnType<typeof usePurgeScope> }) {
  if (value.error) return <p role="alert">{value.error} <button className="text-button" type="button" onClick={value.refresh}>重新核对</button></p>;
  if (!value.ready) return <p role="status">正在核对清除范围…</p>;
  return value.scope?.enabled ? <p>{purgeScopeText(value.scope)} <button className="text-button" type="button" onClick={value.refresh}>重新核对范围</button></p> : null;
}

export function PurgeDeviceStatus({ report }: { report: PurgeReport | null }) {
  if (!report?.sync) return null;
  const counts = Object.values(report.sync.devices);
  const cleared = counts.filter(value => value === 'erased').length;
  const unreachable = counts.filter(value => value === 'unreachable').length;
  return <p role="status">{report.sync.complete ? `已知的 ${counts.length} 台设备均已确认清除。` : `${cleared} / ${counts.length} 台设备已确认清除，${counts.length - cleared} 台待处理。${unreachable ? `其中 ${unreachable} 台当前无法连接，重新连接后继续处理。` : ''}`}</p>;
}
