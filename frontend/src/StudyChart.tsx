import { useEffect, useRef, useState } from 'react';
import type { Chart as ChartInstance } from 'chart.js';

export type StudyChartData = {
  type: 'line' | 'bar' | 'scatter'; title: string; x_axis: string; y_axis: string;
  x_unit?: string; y_unit?: string; labels?: string[];
  series: { name: string; values: number[]; x_values?: number[] }[];
};
const colors = ['#285675', '#c44732', '#497b7e', '#815775', '#976626', '#536595', '#795e54', '#495d40'];
const axis = (name: string, unit?: string) => unit ? name + '（' + unit + '）' : name;
export default function StudyChart({ data }: { data: StudyChartData }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const [failed, setFailed] = useState(false);
  // Process snapshots also refresh unrelated events. Keep a finished plot mounted.
  const receipt = JSON.stringify(data);
  useEffect(() => {
    let live = true;
    let chart: ChartInstance | undefined;
    setFailed(false);
    void import('chart.js/auto').then(({ Chart }) => {
      if (!live || !canvas.current) return;
      const d: StudyChartData = JSON.parse(receipt);
      chart = new Chart(canvas.current, {type: d.type, data:{
        labels:d.labels,
        datasets:d.series.map((s,i) => ({
          label:s.name, data:s.x_values ? s.values.map((y,j) => ({x:s.x_values![j], y})) : s.values,
          borderColor:colors[i%colors.length], backgroundColor:colors[i%colors.length], borderWidth:2,
          pointRadius:d.type === 'scatter' ? 3 : 2
        }))
      }, options:{animation:false, responsive:true, maintainAspectRatio:false,
        scales:{ x:{type:d.labels?'category':'linear', title:{display:true,text:axis(d.x_axis,d.x_unit)}},
          y:{beginAtZero:d.type==='bar',title:{display:true,text:axis(d.y_axis,d.y_unit)}} },
        plugins:{legend:{display:d.series.length>1}}
      }});
    }).catch(() => { if (live) setFailed(true); });
    return () => { live = false; chart?.destroy(); };
  }, [receipt]);
  return <figure className="study-chart"><figcaption>{data.title}</figcaption>
    {!failed && <div className="study-chart-canvas"><canvas ref={canvas} role="img" aria-label={data.title}/></div>}
    <details open={failed || undefined}><summary>查看图表数据</summary>
      {data.series.map((s,i) => <table key={i}><caption>{s.name}</caption><thead><tr>
        <th>{axis(data.x_axis,data.x_unit)}</th><th>{axis(data.y_axis,data.y_unit)}</th></tr></thead>
        <tbody>{s.values.map((v,j) => <tr key={j}><td>{data.labels?.[j] ?? s.x_values?.[j]}</td><td>{v}</td></tr>)}</tbody></table>)}
    </details></figure>;
}
