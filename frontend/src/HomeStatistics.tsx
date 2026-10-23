import { useEffect, useRef, useState } from 'react';
import StatisticsCalendar, { type DateRange } from './StatisticsCalendar';
import { getStatistics, localDate, timeText, type Period, type Statistics } from './home-api';
const periods: { id: Period; label: string }[] = [{ id: 'day', label: '日' }, { id: 'week', label: '周' }, { id: 'month', label: '月' }, { id: 'year', label: '年' }];
const dateAt = (first: string, day: number) => { const d = new Date(`${first}T12:00:00Z`); d.setUTCDate(d.getUTCDate()+day); return d.toISOString().slice(0, 10); };
function label(data: Statistics, index: number) {
  if (data.kind === 'day') return `${String(index).padStart(2, '0')}:00–${String(index+1).padStart(2, '0')}:00`;
  if (data.kind === 'week') return `${dateAt(data.first, Math.floor(index/6)).slice(5)} ${index%6*4}:00–${(index%6+1)*4}:00`;
  if (data.kind === 'month' || data.kind === 'range') return dateAt(data.first, index);
  return `${data.first.slice(0,4)}-${String(index+1).padStart(2,'0')}`;
}
export default function HomeStatistics({ timezone, initial }: { timezone: string; initial?: Statistics | null }) {
  const [kind, setKind] = useState<Period>('week'), [anchor, setAnchor] = useState(() => localDate(timezone));
  const [range, setRange] = useState<DateRange | null>(null);
  const [data, setData] = useState<Statistics | null>(initial??null), [error, setError] = useState(''), [loading, setLoading] = useState(!initial), [selected, setSelected] = useState<number | null>(null), [reload, setReload] = useState(0);
  const serial = useRef(0);
  useEffect(() => { const update = () => setReload(n=>n+1); window.addEventListener('nautilus:clock-changed', update); return () => window.removeEventListener('nautilus:clock-changed', update); }, []);
  useEffect(() => {
    if(reload===0&&initial&&kind==='week'&&anchor===localDate(timezone)&&initial.timezone===timezone){setData(initial);setLoading(false);setSelected(null);return;}
    const id = ++serial.current; setLoading(true); setError(''); setSelected(null);
    void getStatistics(kind, anchor, timezone, kind==='range'?range?.end:undefined).then(value => { if (serial.current === id) setData(value); }).catch(cause => { if (serial.current === id) setError(cause.message); }).finally(()=>{ if(serial.current===id)setLoading(false); });
    return () => { serial.current++; };
  }, [kind, anchor, timezone, reload, initial, range]);
  function chooseRange(value: DateRange) {
    setRange(value); setAnchor(value.start); setKind('range');
  }
  const shownRange = range && kind==='range' ? range : data ? {start:data.first,end:dateAt(data.last,-1)} : {start:anchor,end:anchor};
  // Week colour belongs to the day's total, while each radial length is a four-hour slot.
  const values = data ? kind==='week' ? Array.from({length:7},(_,day)=>data.bins.slice(day*6,day*6+6).reduce((sum,bin)=>sum+bin.seconds,0)) : data.bins.map(bin=>bin.seconds) : [];
  const positive = values.filter(value=>value>0);
  const min = positive.length ? Math.min(...positive) : 0, max = positive.length ? Math.max(...positive) : 0;
  const maxBin = data ? Math.max(0,...data.bins.map(bin=>bin.seconds)) : 0;
  const scale = Math.max(kind==='day'?3600:kind==='week'?14400:maxBin, maxBin, 1);
  const today = localDate(timezone);
  const point=(radius:number,angle:number)=>[180+radius*Math.cos(angle),174+radius*Math.sin(angle)];
  const wedge=(angle:number,half:number,outer:number)=>[point(92,angle-half*.5),point(outer,angle-half*1.15),point(outer,angle+half*1.15),point(92,angle+half*.5)].map(p=>p.join(',')).join(' ');
  return <div className="home-statistics">
    <div className="stat-periods" aria-label="统计范围">{periods.map(p=><button key={p.id} aria-pressed={kind===p.id} onClick={()=>{setKind(p.id);setRange(null);}}>{p.label}</button>)}</div>
    <StatisticsCalendar value={shownRange} today={today} onChange={chooseRange}/>

    {loading ? <p role="status">正在读取记录…</p> : error ? <p role="alert">{error} <button onClick={()=>setReload(n=>n+1)}>重试</button></p> : data && <>
      <div className="stat-dial">
        <svg viewBox="0 0 360 232" role="group" aria-label={kind==='week'?'每周42个时段，每天6个4小时时段':'学习时长图'}>
          {data.bins.map((bin,i)=>{
            const key=label(data,i), day=Math.floor(i/6), angle=-Math.PI+(i+.5)*Math.PI/data.bins.length, half=Math.min(Math.PI/data.bins.length*.32,.09);
            const hot=kind==='week'?dateAt(data.first,day)===today:(kind==='month'||kind==='range')?key===today:kind==='year'?key===today.slice(0,7):false;
            const amount=values[kind==='week'?day:i], strength=max===min?.3:.3+.7*(amount-min)/(max-min);
            const colour=hot?`rgba(209,54,32,${strength})`:`rgba(48,99,124,${strength})`;
            return <g className="dial-slot" key={i} role="button" tabIndex={0} aria-label={`${key}，${timeText(bin.seconds)}`} aria-pressed={selected===i} onClick={()=>setSelected(selected===i?null:i)} onKeyDown={e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();setSelected(selected===i?null:i);}}}>
              <title>{key} · {timeText(bin.seconds)}</title>
              <polygon className="dial-track" points={wedge(angle,half,146)} fill="#f1f2f2" stroke="#161b1f" strokeWidth={selected===i?1.8:.75}/>
              {bin.seconds>0 && <polygon points={wedge(angle,half*.72,92+Math.max(2,51*bin.seconds/scale))} fill={colour}/>}
              <path className="dial-red-edge" d={`M${point(146,angle-half*1.15).join(',')} L${point(146,angle+half*1.15).join(',')}`} stroke="#d73520" strokeWidth="1.8"/>
            </g>;
          })}
          {Array.from({length:kind==='week'?7:kind==='day'?7:kind==='year'?12:Math.ceil(data.bins.length/Math.max(1,Math.ceil(data.bins.length/7)))},(_,i)=>{
            const at=kind==='week'?i*6+2.5:kind==='day'?Math.min(23,i*4):kind==='year'?i:i*Math.max(1,Math.ceil(data.bins.length/7));
            const angle=-Math.PI+(at+.5)*Math.PI/data.bins.length, [x,y]=point(164,angle);
            const text=kind==='week'?['一','二','三','四','五','六','日'][i]:kind==='day'?Math.min(23,i*4):kind==='year'?i+1:kind==='range'?dateAt(data.first,at).slice(5):at+1;
            return <text key={i} x={x} y={y} textAnchor="middle" dominantBaseline="middle" className="dial-label">{text}</text>;
          })}
        </svg>
        <div className="dial-total"><div className="dial-days"><strong>{data.days}</strong><span>天</span></div><p>累计学习 <b>{Math.floor(data.seconds/60)}</b> 分钟{data.seconds%60>=1&&<small> · {Math.floor(data.seconds%60)} 秒</small>}</p></div>
      </div>
      <p className="stat-range">{data.first} — {dateAt(data.last,-1)}{(kind==='month'||kind==='year'||kind==='range')&&maxBin>0&&` · 外缘 ${timeText(scale)}`}</p>
      {data.seconds===0 && <p className="stat-empty">这段时间还没有已结束的计时。</p>}
      {selected!==null && <section className="stat-breakdown" aria-label="时长明细"><h3>{label(data,selected)} <small>{timeText(data.bins[selected].seconds)}</small></h3>
        {(kind==='month'||kind==='year'||kind==='range') && <button onClick={()=>{setAnchor(kind==='year'?`${data.first.slice(0,4)}-${String(selected+1).padStart(2,'0')}-01`:dateAt(data.first,selected));setKind(kind==='year'?'month':'day');}}>查看{kind==='year'?'本月':'当天'}</button>}
        {!data.bins[selected].segments.length ? <p>没有已结束的计时。</p> : <ul>{data.bins[selected].segments.map((s,i)=><li key={i}><time>{s.start.replace('T',' ')}</time><br/>至 <time>{s.end.replace('T',' ')}</time><span> · {timeText(s.seconds)} · 主动计时</span></li>)}</ul>}
      </section>}
    </>}
  </div>;
}
