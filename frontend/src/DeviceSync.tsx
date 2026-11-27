import './styles/settings-subpages.css';
import { useEffect, useRef, useState } from 'react';
import { deviceSyncCommand, getDeviceSync, type DeviceSyncState, type SyncReview, type SyncPeer } from './device-sync-api';

export default function DeviceSync({initial,onChanged}:{initial:DeviceSyncState;onChanged:()=>void}) {
  const [state,setState]=useState(initial),[name,setName]=useState(initial.device_name??''),[code,setCode]=useState('');
  const [review,setReview]=useState<SyncReview|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState('');
  const active=useRef(true), pending=useRef(false);
  useEffect(()=>{
    active.current=true;
    const timer=window.setInterval(()=>{if(!pending.current)void getDeviceSync().then(value=>{if(active.current)setState(value);}).catch(()=>{if(active.current)setError('暂时无法读取设备状态。');});},3000);
    return()=>{active.current=false;window.clearInterval(timer);};
  },[]);
  async function act(action:string,values:Record<string,string>={}) {
    if(pending.current)return;
    pending.current=true;setBusy(true);setError('');setNotice('');
    try{
      const next=await deviceSyncCommand(action,values);
      if(!active.current)return;
      setState(next.status);setReview(next.review??null);
      if(action==='rename')setNotice('设备名称已保存。');
      if(action==='unpair')setNotice('已解除配对，已保存的内容各自保留。');
      if(action==='join')setCode('');
      onChanged();
    }catch(reason){if(active.current){setError(reason instanceof Error?reason.message:'同步操作未完成。');if(action==='confirm-review')setReview(null);}}
    finally{pending.current=false;if(active.current)setBusy(false);}
  }
  const peerValues=(peer:SyncPeer)=>({peer_id:peer.id,pairing_id:peer.pairing_id});
  async function copy(){try{await navigator.clipboard.writeText(state.invitation!);setNotice('配对码已复制。');}catch{setNotice('请选中配对码后复制。');}}
  return <section className="device-sync sp-surface sp-subpage sp-stack" aria-label="配对与连接">
    <div className="sp-sec"><div className="sp-sec-head"><span><b>01</b> // 设备同步</span>
      <span className={`sp-badge${state.bound ? ' is-on' : ''}`}>{state.bound ? '已开启' : '未配对'}</span>
    </div><div className="sp-card is-pad">
    <p className="sp-hint">请在同一局域网内打开两台设备上的应用。</p>
    <div className="device-sync-name"><label>本机名称<input aria-label="同步设备名称" maxLength={80} value={name} onChange={event=>setName(event.target.value)}/></label><button className="text-button" disabled={busy||!name.trim()||name===state.device_name} onClick={()=>void act('rename',{name:name.trim()})}>保存名称</button></div>
    {error&&<p role="alert" className="form-error">{error}</p>}{notice&&<p role="status">{notice}</p>}
    {state.error&&<p role="status">同步连接尚未恢复。<button className="text-button" disabled={busy} onClick={()=>void act('retry')}>重试连接</button></p>}
    {review?<div className="device-sync-review">
      <h3>{review.peer_name?`与“${review.peer_name}”同步`:'启用设备同步'}</h3>
      <p>将本机已有的对话、学习记录、计划、资料及学习设置纳入同步。对方确认后开始交换内容。</p>
      <p>{review.conversations} 个对话 · {review.material_versions} 个资料版本 · {review.settings} 组学习设置</p>
      <p className="form-hint">模型密钥、设备权限和未发送草稿留在各自设备。</p>
      <div className="device-sync-actions"><button className="button button--quiet" disabled={busy} onClick={()=>void act('cancel-review')}>返回</button><button className="button button--dark" disabled={busy} onClick={()=>void act('confirm-review',{digest:review.digest})}>{busy?'正在启用…':review.peer_name?'确认配对':'确认并生成配对码'}</button></div>
    </div>:<>
      <div className="device-sync-actions"><button className="button button--quiet" disabled={busy} onClick={()=>void act(state.bound?'invite':'review')}>生成配对码</button>{state.bound&&!state.error&&<button className="text-button" disabled={busy} onClick={()=>void act('retry')}>重试连接</button>}</div>
      {state.invitation&&<div className="device-sync-code"><label>配对码<textarea aria-label="本机配对码" readOnly value={state.invitation} onFocus={event=>event.currentTarget.select()}/></label><span className="form-hint">10 分钟内有效，一次使用。</span><button className="text-button" onClick={()=>void copy()}>复制配对码</button></div>}
      <details><summary>输入另一台设备的配对码</summary><form onSubmit={event=>{event.preventDefault();void act('join',{code:code.trim()});}}><textarea aria-label="另一台设备的配对码" value={code} onChange={event=>setCode(event.target.value)} placeholder="粘贴配对码"/><button className="button button--quiet" disabled={busy||!code.trim()} type="submit">发送配对请求</button></form></details>
    </>}
    </div></div>
    {(state.pending?.length??0)>0&&<div className="device-sync-peers sp-card is-pad"><strong>等待确认</strong>{state.pending!.map(peer=><article key={peer.pairing_id}><strong>{peer.name}</strong><p>{peer.local_confirmed?'本机已确认，等待对方确认':'请在两台设备分别核对并确认。'}</p>{peer.error&&<p role="status">确认尚未完成，可重试或取消。</p>}<div className="device-sync-actions">{!peer.local_confirmed&&!review&&<button className="button button--quiet" disabled={busy} onClick={()=>void act('confirm',peerValues(peer))}>{state.bound?'确认配对':'查看并确认'}</button>}<button className="text-button" disabled={busy} onClick={()=>void act('reject',peerValues(peer))}>取消配对</button></div></article>)}</div>}
    <div className="sp-sec"><div className="sp-sec-head"><span><b>02</b> // 已配对设备（{state.peers?.length ?? 0}）</span></div>
      <div className="device-sync-peers sp-card">{!state.peers?.length && <div className="sp-row"><span className="sp-row-sub">暂无已配对设备</span></div>}
      {state.peers?.map(peer=><article key={peer.pairing_id}><strong>{peer.name}</strong><p>{peer.error?'连接暂时未完成':peer.connected?'已连接':'等待连接'}</p><button className="text-button" disabled={busy} onClick={()=>{if(window.confirm(`解除与“${peer.name}”的配对？已保存的内容会各自保留。`))void act('unpair',peerValues(peer));}}>解除配对</button></article>)}</div></div>
    {!!state.revocations_pending&&<p role="status" className="form-hint">本机已停止与 {state.revocations_pending} 台设备同步，待对方上线接收解除通知。</p>}
  </section>;
}
