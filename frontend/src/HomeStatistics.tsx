import { useEffect, useRef, useState } from 'react';
import { getStatistics, localDate, timeText, type Period, type Statistics } from './home-api';
const periods: { id: Period; label: string }[] = [{ id: 'day', label: '日' }, { id: 'week', label: '周' }, { id: 'month', label: '月' }, { id: 'year', label: '年' }];
const dateAt = (first: string, day: number) => { const d = new Date(`${first}T12:00:00Z`); d.setUTCDate(d.getUTCDate()+day); return d.toISOString().slice(0, 10); };
function label(data: Statistics, index: number) {
  if (data.kind === 'day') return `${String(index).padStart(2, '0')}:00–${String(index+1).padStart(2, '0')}:00`;
  if (data.kind === 'week') return `${dateAt(data.first, Math.floor(index/6)).slice(5)} ${index%6*4}:00–${(index%6+1)*4}:00`;
  if (data.kind === 'month') return dateAt(data.first, index);
  return `${data.first.slice(0,4)}-${String(index+1).padStart(2,'0')}`;
}
export default function HomeStatistics({ timezone, initial }: { timezone: string; initial?: Statistics | null }) {
  const [kind, setKind] = useState<Period>('week'), [anchor, setAnchor] = useState(() => localDate(timezone));
  const [data, setData] = useState<Statistics | null>(initial??null), [error, setError] = useState(''), [loading, setLoading] = useState(!initial), [selected, setSelected] = useState<number | null>(null), [reload, setReload] = useState(0);
  const serial = useRef(0);
  useEffect(() => { const update = () => setReload(n=>n+1); window.addEventListener('nautilus:clock-changed', update); return () => window.removeEventListener('nautilus:clock-changed', update); }, []);
  useEffect(() => {
    if(reload===0&&initial&&kind==='week'&&anchor===localDate(timezone)&&initial.timezone===timezone){setData(initial);setLoading(false);setSelected(null);return;}
    const id = ++serial.current; setLoading(true); setError(''); setSelected(null);
    void getStatistics(kind, anchor, timezone).then(value => { if (serial.current === id) setData(value); }).catch(cause => { if (serial.current === id) setError(cause.message); }).finally(()=>{ if(serial.current===id)setLoading(false); });
    return () => { serial.current++; };
  }, [kind, anchor, timezone, reload, initial]);
  function shift(direction: number) {
    const d = new Date(`${data?.first ?? anchor}T12:00:00Z`);
    if (kind === 'year') d.setUTCFullYear(d.getUTCFullYear()+direction);
    else if(kind==='month') d.setUTCMonth(d.getUTCMonth()+direction);
    else d.setUTCDate(d.getUTCDate()+direction*(kind==='week'?7:1));
    setAnchor(d.toISOString().slice(0,10));
  }
  // Week colour belongs to the day's total, while each radial length is a four-hour slot.
  const values = data ? kind==='week' ? Array.from({length:7},(_,day)=>data.bins.slice(day*6,day*6+6).reduce((sum,bin)=>sum+bin.seconds,0)) : data.bins.map(bin=>bin.seconds) : [];
  const positive = values.filter(value=>value>0);
  const min = positive.length ? Math.min(...positive) : 0, max = positive.length ? Math.max(...positive) : 0;
  const maxBin = data ? Math.max(0,...data.bins.map(bin=>bin.seconds)) : 0;
  const scale = Math.max(kind==='day'?3600:kind==='week'?14400:maxBin, maxBin, 1);
  const today = localDate(timezone);
  const point=(radius:number,angle:number)=>[180+radius*Math.cos(angle),174+radius*Math.sin(angle)];
  const wedge=(angle:number,half:number,outer:number)=>[point(92,angle-half),point(outer,angle-half),point(outer,angle+half),point(92,angle+half)].map(p=>p.join(',')).join(' ');
  return <div className="home-statistics">
    <div className="stat-periods" aria-label="统计范围">{periods.map(p=><button key={p.id} aria-pressed={kind===p.id} onClick={()=>setKind(p.id)}>{p.label}</button>)}</div>
    <div className="stat-date"><button aria-label="上一时段" onClick={()=>shift(-1)}>←</button><label><span className="sr-only">统计日期</span><input aria-label="统计日期" type="date" value={anchor} onChange={e=>{if(e.target.value)setAnchor(e.target.value);}} /></label><button aria-label="下一时段" onClick={()=>shift(1)}>→</button><button onClick={()=>setAnchor(localDate(timezone))}>今天</button></div>
    {loading ? <p role="status">正在读取记录…</p> : error ? <p role="alert">{error} <button onClick={()=>setReload(n=>n+1)}>重试</button></p> : data && <>
      <div className="stat-dial">
        <svg viewBox="0 0 360 232" role="group" aria-label={kind==='week'?'每周42个时段，每天6个4小时时段':'学习时长图'}>
          {data.bins.map((bin,i)=>{
            const key=label(data,i), day=Math.floor(i/6), angle=-Math.PI+(i+.5)*Math.PI/data.bins.length, half=Math.PI/data.bins.length*.32;
            const hot=kind==='week'?dateAt(data.first,day)===today:kind==='month'?key===today:kind==='year'?key===today.slice(0,7):false;
            const amount=values[kind==='week'?day:i], strength=max===min?.3:.3+.7*(amount-min)/(max-min);
            const colour=hot?`rgba(209,54,32,${strength})`:`rgba(48,99,124,${strength})`;
            return <g className="dial-slot" key={i} role="button" tabIndex={0} aria-label={`${key}，${timeText(bin.seconds)}`} aria-pressed={selected===i} onClick={()=>setSelected(selected===i?null:i)} onKeyDown={e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();setSelected(selected===i?null:i);}}}>
              <title>{key} · {timeText(bin.seconds)}</title>
              <polygon className="dial-track" points={wedge(angle,half,146)} fill="#e7eaeb" stroke={selected===i?'#222025':'none'} strokeWidth="1.2"/>
              {bin.seconds>0 && <polygon points={wedge(angle,half,92+Math.max(2,54*bin.seconds/scale))} fill={colour}/>}
            </g>;
          })}
          {Array.from({length:kind==='week'?7:kind==='day'?7:kind==='year'?12:Math.ceil(data.bins.length/5)},(_,i)=>{
            const at=kind==='week'?i*6+2.5:kind==='day'?Math.min(23,i*4):kind==='year'?i:i*5;
            const angle=-Math.PI+(at+.5)*Math.PI/data.bins.length, [x,y]=point(164,angle);
            const text=kind==='week'?['一','二','三','四','五','六','日'][i]:kind==='day'?Math.min(23,i*4):kind==='year'?i+1:Math.min(data.bins.length,i*5+1);
            return <text key={i} x={x} y={y} textAnchor="middle" dominantBaseline="middle" className="dial-label">{text}</text>;
          })}
        </svg>
        <div className="dial-total"><div className="dial-days"><strong>{data.days}</strong><span>天</span></div><p>累计学习 <b>{Math.floor(data.seconds/60)}</b> 分钟{data.seconds%60>=1&&<small> · {Math.floor(data.seconds%60)} 秒</small>}</p></div>
      </div>
      <p className="stat-range">{data.first} — {dateAt(data.last,-1)}{(kind==='month'||kind==='year')&&` · 外缘 ${timeText(scale)}`}</p>
      {data.seconds===0 && <p className="stat-empty">这段时间还没有已结束的计时。</p>}
      {selected!==null && <section className="stat-breakdown" aria-label="时长明细"><h3>{label(data,selected)} <small>{timeText(data.bins[selected].seconds)}</small></h3>
        {(kind==='month'||kind==='year') && <button onClick={()=>{setAnchor(kind==='year'?`${data.first.slice(0,4)}-${String(selected+1).padStart(2,'0')}-01`:dateAt(data.first,selected));setKind(kind==='year'?'month':'day');}}>查看{kind==='year'?'本月':'当天'}</button>}
        {!data.bins[selected].segments.length ? <p>没有已结束的计时。</p> : <ul>{data.bins[selected].segments.map((s,i)=><li key={i}><time>{s.start.replace('T',' ')}</time><br/>至 <time>{s.end.replace('T',' ')}</time><span> · {timeText(s.seconds)} · 主动计时</span></li>)}</ul>}
      </section>}
    </>}
  </div>;
}
