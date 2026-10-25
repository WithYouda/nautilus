import { useEffect, useState } from 'react';
import { ApiError, decideOutboundRequest, getOutboundRequests, type OutboundRequest } from './api';
import './styles/outbound-approval.css';

type Props = { kind: 'conversation' | 'discussion'; scopeId: string | null; active: boolean };

function queryParameters(url: string) {
  try { return Array.from(new URL(url).searchParams.entries()).map(([key, value]) => `${key}: ${value}`).join('\n'); }
  catch { return ''; }
}


function readableBody(body: string): string {
  try { return JSON.stringify(JSON.parse(body), null, 2); }
  catch { return body; }
}

export default function OutboundApproval({ kind, scopeId, active }: Props) {
  const [items, setItems] = useState<OutboundRequest[]>([]);
  const [error, setError] = useState('');
  const [busyId, setBusyId] = useState<string | null>(null);
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    setItems([]);
    setError('');
    if (!scopeId || !active) return;
    let live = true;
    let loading = false;
    const load = async () => {
      if (loading) return;
      loading = true;
      try {
        const result = await getOutboundRequests(kind, scopeId);
        if (live) { setItems(result.items); setError(''); }
      } catch (reason) {
        if (live) setError(reason instanceof Error ? reason.message : '无法读取待确认的外发请求。');
      } finally { loading = false; }
    };
    void load();
    const timer = window.setInterval(() => void load(), 1000);
    return () => { live = false; window.clearInterval(timer); };
  }, [kind, scopeId, active, revision]);

  if (!scopeId || (!active && !items.length)) return null;

  const decide = async (item: OutboundRequest, decision: 'approve' | 'deny' | 'cancel') => {
    if (busyId) return;
    setBusyId(item.id);
    setError('');
    try {
      await decideOutboundRequest(item.id, item.digest, decision);
      setItems(previous => previous.filter(entry => entry.id !== item.id));
      setRevision(value => value + 1);
    } catch (reason) {
      if (reason instanceof ApiError && reason.status === 409) {
        setError('这次外发请求已失效，正在读取当前待确认内容。');
        setRevision(value => value + 1);
      } else setError(reason instanceof Error ? reason.message : '处理失败，请重试。');
    } finally { setBusyId(null); }
  };

  return <section className="outbound-approval" aria-label="外发确认">
    {error && <p role="alert" className="outbound-approval__error">{error}</p>}
    {items.map(item => <article key={item.id} className="outbound-approval__card">
      <div className="outbound-approval__body"><h3>确认这次外发</h3>
      {item.reason && <p>{item.reason}</p>}
      <dl><dt>发送给</dt><dd>{item.service_name}</dd></dl>
      {item.query ? <><strong>本次检索内容</strong><pre>{item.query}</pre></>
        : <><strong>本次发送内容</strong><pre>{item.body ? readableBody(item.body) : `${item.method} ${item.url}`}</pre></>}
      <details><summary>查看完整请求</summary>
        <p className="outbound-approval__literal">{item.method} {item.url}</p>
        {queryParameters(item.url) && <><strong>网址中的查询参数</strong><pre>{queryParameters(item.url)}</pre></>}
        {item.body && <><strong>请求正文</strong><pre>{readableBody(item.body)}</pre></>}
        <strong>请求头</strong><pre>{Object.entries(item.headers).map(([name, value]) => `${name}: ${value}`).join('\n') || '（无请求头）'}</pre>
      </details>
      <p className="outbound-approval__meaning">仅允许这次发送；拒绝后使用已有依据回答；取消则停止本轮。</p>
      </div><div className="outbound-approval__actions">
        <button className="button button--accent" type="button" disabled={Boolean(busyId)} onClick={() => void decide(item, 'approve')}>允许这次发送</button>
        <button className="button button--quiet" type="button" disabled={Boolean(busyId)} onClick={() => void decide(item, 'deny')}>拒绝这次发送</button>
        <button className="button button--danger" type="button" disabled={Boolean(busyId)} onClick={() => void decide(item, 'cancel')}>取消本轮回答</button>
      </div>
    </article>)}
  </section>;
}
