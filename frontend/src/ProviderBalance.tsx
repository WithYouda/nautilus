import {useEffect, useId, useRef, useState} from 'react';
import {ChevronRight, RefreshCw} from 'lucide-react';
import {getBalanceSettings, getLastBalance, queryBalance, tickBalances, type BalanceSettings, type BalanceSnapshot} from './api';
import SearchSelect from './SearchSelect';

export function useForegroundBalances(authenticated: boolean) {
  useEffect(() => {
    if (!authenticated) return;
    let disposed = false, running = false, pending = false, timeout: number;
    async function wake() {
      window.clearTimeout(timeout);
      if (disposed || document.hidden) return;
      if (running) { pending = true; return; }
      running = true;
      let delay: number | null = 60;
      try {
        const result = await tickBalances();
        delay = result.next_seconds;
        if (!disposed && result.providers.length) window.dispatchEvent(new Event('nautilus:balance-updated'));
      } catch { /* Recheck when online or after a minute while visible. */ }
      finally {
        running = false;
        if (!disposed && !document.hidden && (pending || delay !== null)) {
          timeout = window.setTimeout(wake, pending ? 0 : Math.max(1000, (delay ?? 60) * 1000));
        }
        pending = false;
      }
    }
    void wake();
    document.addEventListener('visibilitychange', wake);
    window.addEventListener('online', wake);
    window.addEventListener('pageshow', wake);
    window.addEventListener('nautilus:model-settings-changed', wake);
    return () => {
      disposed = true;
      window.clearTimeout(timeout);
      document.removeEventListener('visibilitychange', wake);
      window.removeEventListener('online', wake);
      window.removeEventListener('pageshow', wake);
      window.removeEventListener('nautilus:model-settings-changed', wake);
    };
  }, [authenticated]);
}

const intervals = [
  {value:'0',label:'关闭'}, {value:'15',label:'15 分钟'}, {value:'30',label:'30 分钟'},
  {value:'60',label:'1 小时'}, {value:'360',label:'6 小时'}, {value:'1440',label:'24 小时'}
];
type Props = {
  provider?:string; baseUrl:string; official:boolean; savedConnection:boolean;
  draft:BalanceSettings|null; onChange:(settings:BalanceSettings)=>void; revision?:string;
};
function initialSettings(baseUrl:string):BalanceSettings {
  let host = '';
  try { host = new URL(baseUrl).hostname; } catch { /* The provider URL is still being edited. */ }
  let url = '', path = 'data.balance';
  if (host === 'api.deepseek.com') { url='https://api.deepseek.com/user/balance'; path='balance_infos[0].total_balance'; }
  if (['api.moonshot.cn','api.moonshot.ai'].includes(host)) { url='https://'+host+'/v1/users/me/balance'; path='data.available_balance'; }
  return {method:'GET', url, path, header:'Authorization: Bearer {{apiKey}}', body:'', interval_minutes:0, after_reply:true};
}
function amountText({currency,amount}:BalanceSnapshot) {
  if (currency === 'CNY') return '¥'+amount;
  if (currency === 'USD') return '$'+amount;
  return [amount,currency].filter(Boolean).join(' ');
}
function updatedTime(seconds:number) {
  const date = new Date(seconds*1000);
  const clock = date.toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit',hour12:false});
  return (date.toDateString() === new Date().toDateString() ? '' : date.toLocaleDateString('zh-CN')+' ') + clock;
}

export default function ProviderBalance({provider,baseUrl,official,savedConnection,draft,onChange,revision}:Props) {
  const [open,setOpen]=useState(false),[loading,setLoading]=useState(!!provider),[reading,setReading]=useState(false);
  const [saved,setSaved]=useState<BalanceSettings|null>(null),[last,setLast]=useState<BalanceSnapshot|null>(null);
  const [error,setError]=useState(''),[reload,setReload]=useState(0);
  const panelId=useId(), active=useRef(true), heading=useRef<HTMLDivElement>(null);
  useEffect(()=>{
    if (!open) return;
    const row=heading.current, scroller=row?.closest('.provider-scroll');
    if(row && scroller) scroller.scrollBy({
      top:row.getBoundingClientRect().top-scroller.getBoundingClientRect().top-12,
      behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'instant':'smooth'
    });
  },[open]);
  useEffect(()=>{active.current=true;return()=>{active.current=false}},[]);
  useEffect(()=>{
    if (!provider || official) return;
    let live=true;
    setLoading(true);
    getBalanceSettings(provider).then(({last_balance,...settings})=>{
      if(live){setSaved(settings);setLast(last_balance);setError('')}
    }).catch(e=>{if(live)setError(e.message)}).finally(()=>{if(live)setLoading(false)});
    return()=>{live=false};
  },[provider,official,revision,reload]);
  useEffect(()=>{
    if (!provider || official || !savedConnection) return;
    let live=true,sequence=0;
    async function read() {
      if(document.hidden)return;
      const current=++sequence;
      try {const value=await getLastBalance(provider!);if(live&&current===sequence)setLast(value)}
      catch { /* Keep the last known successful balance. */ }
    }
    // A committed reply may finish in another view while this editor remains open.
    const interval=window.setInterval(read,15000);
    window.addEventListener('nautilus:balance-updated',read);
    document.addEventListener('visibilitychange',read);
    return()=>{live=false;clearInterval(interval);window.removeEventListener('nautilus:balance-updated',read);document.removeEventListener('visibilitychange',read)};
  },[provider,official,savedConnection]);
  const settings=draft ?? saved ?? initialSettings(baseUrl);
  const snapshot=savedConnection ? last : null;
  const change=(patch:Partial<BalanceSettings>)=>{onChange({...settings,...patch});setError('')};
  async function refresh() {
    if (reading) return;
    if (!provider || !savedConnection || draft) {setError('请先保存配置，再刷新余额');return}
    if (!settings.url) {setOpen(true);setError('请填写余额查询地址');return}
    setReading(true);setError('');
    try {
      await queryBalance(provider);
      const value=await getLastBalance(provider);
      if(active.current)setLast(value);
      window.dispatchEvent(new Event('nautilus:balance-updated'));
    } catch(e) {if(active.current)setError((e as Error).message)}
    finally {if(active.current)setReading(false)}
  }
  return <section className="provider-balance">
    <div className="balance-heading" ref={heading}><h3><button type="button" aria-expanded={open} aria-controls={panelId} onClick={()=>setOpen(!open)}>
      <span className="balance-caption">账户余额<ChevronRight size={14}/></span>
      {!official&&<span className="balance-amount">{snapshot?<><strong>{amountText(snapshot)}</strong><small title={new Date(snapshot.updated_at*1000).toLocaleString()}>{updatedTime(snapshot.updated_at)} 更新</small></>:<small>尚未查询</small>}</span>}
    </button></h3>{!official&&<button type="button" className="balance-refresh" aria-label="立即刷新余额" disabled={reading||loading} onClick={()=>void refresh()}><RefreshCw size={16} className={reading?'spinning':''}/></button>}</div>
    {error&&<p role="alert" className="form-error">{error}{!saved&&provider&&<button type="button" onClick={()=>setReload(n=>n+1)}>重试</button>}</p>}
    {open&&<div className="balance-panel" id={panelId}>{official?<a href="https://platform.openai.com/settings/organization/billing/overview" target="_blank" rel="noopener noreferrer">打开 OpenAI 官方账单 ↗</a>:
      <fieldset disabled={loading||!!provider&&!saved}>
        <h4>余额查询配置</h4>
        <div className="balance-request"><div className="field">请求方法<SearchSelect label="请求方法" value={settings.method} options={['GET','POST'].map(value=>({value,label:value}))} onChange={v=>change({method:v as BalanceSettings['method']})}/></div>
        <label className="field">查询地址<input type="url" value={settings.url} onChange={e=>change({url:e.target.value})}/></label></div>
        <label className="field">余额字段<input className="balance-code" value={settings.path} onChange={e=>change({path:e.target.value})}/></label>
        <details><summary>请求头<ChevronRight size={14} aria-hidden="true"/></summary><textarea aria-label="余额查询请求头" rows={2} spellCheck={false} value={settings.header} onChange={e=>change({header:e.target.value})}/></details>
        {settings.method==='POST'&&<label className="field">请求体<textarea rows={2} value={settings.body} onChange={e=>change({body:e.target.value})}/></label>}
        <h4 className="balance-auto">自动更新余额</h4>
        <div className="balance-option">使用期间定时更新<SearchSelect label="使用期间定时更新" value={String(settings.interval_minutes)} options={intervals} onChange={v=>change({interval_minutes:Number(v)})}/></div>
        <label className="provider-switch-row">每次回复完成后更新<input type="checkbox" role="switch" checked={settings.after_reply} onChange={e=>change({after_reply:e.target.checked})}/></label>
      </fieldset>}</div>}
  </section>;
}
