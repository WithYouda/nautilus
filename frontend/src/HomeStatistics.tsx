import { useEffect, useRef, useState } from 'react';
import StudyClock from './StudyClock';
import { getStatistics, localDate, timeText, type Period, type Statistics } from './home-api';
const periods: { id: Period; label: string }[] = [{ id: 'day', label: '日' }, { id: 'week', label: '周' }, { id: 'month', label: '月' }, { id: 'year', label: '年' }];
const dateAt = (first: string, day: number) => { const d = new Date(`${first}T12:00:00Z`); d.setUTCDate(d.getUTCDate()+day); return d.toISOString().slice(0, 10); };
function label(data: Statistics, index: number) {
  if (data.kind === 'day') return `${String(index).padStart(2, '0')}:00–${String(index+1).padStart(2, '0')}:00`;
  if (data.kind === 'week') return `${dateAt(data.first, Math.floor(index/6)).slice(5)} ${index%6*4}:00–${(index%6+1)*4}:00`;
  if (data.kind === 'month') return dateAt(data.first, index);
  return `${data.first.slice(0,4)}-${String(index+1).padStart(2,'0')}`;
}
export default function HomeStatistics({ timezone, onTimezone, initial }: { timezone: string; onTimezone: (zone: string) => void; initial?: Statistics | null }) {
  const [kind, setKind] = useState<Period>('week'), [anchor, setAnchor] = useState(() => localDate(timezone)), [zoneInput, setZoneInput] = useState(timezone);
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
  const positive = data?.bins.filter(b=>b.seconds>0).map(b=>b.seconds) ?? [];
  const min = positive.length ? Math.min(...positive) : 0, max = positive.length ? Math.max(...positive) : 0;
  const scale = kind === 'day' ? 3600 : kind === 'week' ? 14400 : max || 1;
  const today = localDate(timezone);
  return <div className="home-statistics">
    <div className="stat-periods" aria-label="统计范围">{periods.map(p=><button key={p.id} aria-pressed={kind===p.id} onClick={()=>setKind(p.id)}>{p.label}</button>)}</div>
    <div className="stat-date"><button aria-label="上一时段" onClick={()=>shift(-1)}>←</button><label><span className="sr-only">统计日期</span><input aria-label="统计日期" type="date" value={anchor} onChange={e=>{if(e.target.value)setAnchor(e.target.value);}} /></label><button aria-label="下一时段" onClick={()=>shift(1)}>→</button><button onClick={()=>setAnchor(localDate(timezone))}>今天</button></div>
    {loading ? <p role="status">正在读取记录…</p> : error ? <p role="alert">{error} <button onClick={()=>setReload(n=>n+1)}>重试</button></p> : data && <>
      <div className="stat-total"><strong>{Math.floor(data.seconds/60)}</strong><span>分钟</span><small>学习 {data.days} 天{data.seconds%60>0 ? ` · 另 ${Math.floor(data.seconds%60)} 秒` : ''}</small></div>
      <div className={`stat-chart stat-chart--${kind}`} role="group" aria-label={kind==='week'?'每周42个时段，每天6个4小时时段':'学习时长图'}>
        {data.bins.map((bin,i)=>{
          const key = label(data,i), hot = kind==='week' ? dateAt(data.first,Math.floor(i/6))===today : kind==='month'?key===today:kind==='year'?key===today.slice(0,7):false;
          const strength = max===min ? .3 : .3+.7*(bin.seconds-min)/(max-min);
          return <button key={i} className={selected===i?'is-selected':''} aria-label={`${key}，${timeText(bin.seconds)}`} aria-pressed={selected===i} title={`${key} · ${timeText(bin.seconds)}`} onClick={()=>setSelected(i)}><span style={{ height: `${bin.seconds ? Math.max(3, Math.min(100, bin.seconds/Math.max(scale,max)*100)) : 2}%`, background: bin.seconds ? hot?`rgba(209,54,32,${strength})`:`rgba(48,99,124,${strength})`:'#e6ddd4' }} />{(kind==='week'?i%6===0:kind==='day'?i%4===0:kind==='month'?i%5===0:true) && <small>{kind==='week'?['一','二','三','四','五','六','日'][i/6]:kind==='day'?i: i+1}</small>}</button>;
        })}
      </div>
      <p className="stat-range">{data.first} — {dateAt(data.last,-1)} · {kind==='week'?'每柱4小时':kind==='day'?'每柱1小时':kind==='month'?'每柱1天':'每柱1月'}</p>
      {data.seconds===0 && <p className="stat-empty">这段时间还没有已结束的计时。</p>}
      {selected!==null && <section className="stat-breakdown" aria-label="时长明细"><h3>{label(data,selected)} <small>{timeText(data.bins[selected].seconds)}</small></h3>
        {(kind==='month'||kind==='year') && <button onClick={()=>{setAnchor(kind==='year'?`${data.first.slice(0,4)}-${String(selected+1).padStart(2,'0')}-01`:dateAt(data.first,selected));setKind(kind==='year'?'month':'day');}}>查看{kind==='year'?'本月':'当天'}</button>}
        {!data.bins[selected].segments.length ? <p>没有已结束的计时。</p> : <ul>{data.bins[selected].segments.map((s,i)=><li key={i}><time>{s.start.replace('T',' ')}</time><br/>至 <time>{s.end.replace('T',' ')}</time><span> · {timeText(s.seconds)} · 主动计时</span></li>)}</ul>}
      </section>}
    </>}
    <StudyClock />
    <details className="stat-options"><summary>时区与统计说明</summary><form onSubmit={e=>{e.preventDefault();try{new Intl.DateTimeFormat('en',{timeZone:zoneInput});onTimezone(zoneInput);setError('');}catch{setError('请输入有效时区，如 Asia/Shanghai。');}}}><label>查看时区 <input list="home-timezones" value={zoneInput} onChange={e=>setZoneInput(e.target.value)} /></label><datalist id="home-timezones">{['Asia/Shanghai','Asia/Tokyo','Europe/London','America/New_York','Australia/Lord_Howe','UTC'].map(z=><option key={z} value={z}/>)}</datalist><button>应用</button></form><p>有效区间按所选时区汇总；跨时段分开计入，重叠时间只计一次。正在计时的时长单独显示，结束后入图。过去没有有效计时区间的学习记录仍保留，但不补算时长。夏令时重复时段合并，明细保留时区偏移。</p></details>
  </div>;
}
