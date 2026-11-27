import { useEffect, useId, Fragment, useMemo, useState, type ReactNode } from 'react';
import StatisticsCalendar, { type DateRange } from './StatisticsCalendar';
import { getStatistics, localDate, timeText, type Period, type Statistics } from './home-api';
const periods: { id: Period; label: string }[] = [
  { id: 'day', label: '日' },
  { id: 'week', label: '周' },
  { id: 'month', label: '月' },
  { id: 'year', label: '年' },
];
// Compact angular numerals matching the approved C composition, including every digit.
const numeralPaths = [
  'M8 0H33L41 8V48L33 56H8L0 48V8Z M12 10V46H29V10Z',
  'M16 0H29V46H40V56H4V46H16V14L3 20V9Z',
  'M0 0H33L41 8V23L12 44V46H41V56H0V37L29 17V10H0Z',
  'M0 0H33L41 8V48L33 56H0V46H29V33H10V23H29V10H0Z',
  'M0 0H12V23H28V0H40V56H28V33H0Z',
  'M0 0H41V10H12V23H33L41 31V48L33 56H0V46H29V33H0Z',
  'M8 0H41V10H12V23H33L41 31V48L33 56H8L0 48V8Z M12 33V46H29V33Z',
  'M0 0H41V10L21 56H8L28 10H0Z',
  'M8 0H33L41 8V48L33 56H8L0 48V8Z M12 10V23H29V10Z M12 33V46H29V33Z',
  'M8 0H33L41 8V48L33 56H0V46H29V33H8L0 25V8Z M12 10V23H29V10Z',
];
const dateAt = (first: string, day: number) => {
  const d = new Date(`${first}T12:00:00Z`);
  d.setUTCDate(d.getUTCDate() + day);
  return d.toISOString().slice(0, 10);
};
function label(data: Statistics, index: number) {
  if (data.kind === 'day')
    return `${String(index).padStart(2, '0')}:00–${String(index + 1).padStart(2, '0')}:00`;
  if (data.kind === 'week')
    return `${dateAt(data.first, Math.floor(index / 6)).slice(5)} ${(index % 6) * 4}:00–${((index % 6) + 1) * 4}:00`;
  if (data.kind === 'month' || data.kind === 'range') return dateAt(data.first, index);
  return `${data.first.slice(0, 4)}-${String(index + 1).padStart(2, '0')}`;
}
type Mode = 'dial' | 'bar' | 'heat';
type Cell = { title: string; seconds: number };
const weekdays = ['一', '二', '三', '四', '五', '六', '日'];
const modes = [
  {
    id: 'dial',
    title: '半圆雷达盘',
    icon: (
      <svg width="20" height="20" viewBox="0 0 24 24" aria-hidden="true">
        <path d="M4 17a8 8 0 0 1 16 0" />
        <path d="M8 17a4 4 0 0 1 8 0" />
        <path d="M12 9V5" />
      </svg>
    ),
  },
  {
    id: 'bar',
    title: '柱状图',
    icon: (
      <svg width="20" height="20" viewBox="0 0 24 24" aria-hidden="true">
        <path d="M5 19V11M10 19V6M15 19V13M20 19V9" />
      </svg>
    ),
  },
  {
    id: 'heat',
    title: '热力图',
    icon: (
      <svg width="20" height="20" viewBox="0 0 24 24" aria-hidden="true">
        <rect x="4" y="5" width="4" height="4" />
        <rect x="10" y="5" width="4" height="4" />
        <rect x="16" y="5" width="4" height="4" />
        <rect x="4" y="11" width="4" height="4" />
        <rect x="10" y="11" width="4" height="4" />
        <rect x="16" y="11" width="4" height="4" />
        <rect x="4" y="17" width="4" height="4" />
        <rect x="10" y="17" width="4" height="4" />
      </svg>
    ),
  },
] as const;
const positiveText = (seconds: number) =>
  seconds ? (seconds < 60 ? `${Math.floor(seconds)} 秒` : `${Math.floor(seconds / 60)} 分钟`) : '无计时';

function heatCells(data: Statistics, half: 'h1' | 'h2'): Cell[] {
  if (data.kind !== 'year')
    return data.bins.map((bin, index) => ({ title: label(data, index), seconds: bin.seconds }));
  // Each server segment is bounded by local hour and date boundaries.
  const totals = new Map<string, number>();
  for (const bin of data.bins)
    for (const segment of bin.segments) {
      const day = segment.start.slice(0, 10);
      totals.set(day, (totals.get(day) ?? 0) + segment.seconds);
    }
  const july = data.first.slice(0, 4) + '-07-01',
    start = half === 'h1' ? data.first : july,
    end = half === 'h1' ? july : data.last;
  const count = (Date.parse(end) - Date.parse(start)) / 86400000;
  return Array.from({ length: count }, (_, i) => {
    const title = dateAt(start, i);
    return { title, seconds: totals.get(title) ?? 0 };
  });
}

function Heatmap({
  data,
  selected,
  select,
  half,
  setHalf,
}: {
  data: Statistics;
  selected: number | null;
  select: (i: number) => void;
  half: 'h1' | 'h2';
  setHalf: (half: 'h1' | 'h2') => void;
}) {
  const cells = useMemo(() => heatCells(data, half), [data, half]);
  const peak = cells.reduce((best, cell, i) => (cell.seconds > (cells[best]?.seconds ?? 0) ? i : best), 0);
  const max = cells[peak]?.seconds ?? 0,
    detail = cells[selected ?? peak],
    day = data.kind === 'day',
    week = data.kind === 'week';
  const today = localDate(data.timezone);
  const value = (i: number) => {
    const cell = cells[i];
    const isHot = day
      ? i === peak
      : week
        ? dateAt(data.first, Math.floor(i / 6)) === today
        : cell.title === today;
    const level =
      cell.seconds <= 0 ? 0 : isHot ? 4 : cell.seconds / max >= 0.72 ? 3 : cell.seconds / max >= 0.4 ? 2 : 1;
    return (
      <button
        key={i}
        data-viz-stop
        data-viz-hit={i}
        className={`hm-sq lv-${level}${selected === i ? ' is-sel' : ''}`}
        aria-label={cell.title + '，' + positiveText(cell.seconds)}
        aria-pressed={selected === i}
        onClick={() => select(i)}
      />
    );
  };
  const readout = (
    <>
      <strong>{selected !== null || max > 0 ? detail?.title : '这段时间暂无计时'}</strong>
      {detail?.seconds ? (
        <em>
          {detail.seconds < 60 ? Math.floor(detail.seconds) : Math.floor(detail.seconds / 60)}
          <small>{detail.seconds < 60 ? '秒' : '分钟'}</small>
        </em>
      ) : (
        <em className="is-zero">无计时</em>
      )}
    </>
  );
  const dayCount = (Date.parse(data.last) - Date.parse(data.first)) / 86400000;
  const dayTotals = new Map<string, number>();
  for (const bin of data.bins)
    for (const segment of bin.segments) {
      const key = segment.start.slice(0, 10);
      dayTotals.set(key, (dayTotals.get(key) ?? 0) + segment.seconds);
    }
  const dayPeak = Array.from(dayTotals.values()).reduce((a, b) => Math.max(a, b), 0);
  const daysOrHours = day ? cells.filter((c) => c.seconds > 0).length : data.days;
  return (
    <div className="viz-heat-wrap hm-scheme-hm1a" data-year-half-cur={half}>
      <div className="hm-head-row">
        <span className="hm-head-stat">
          <strong>{data.days}</strong>天 <span className="hm-slash">/</span> 累计{' '}
          <b>{Math.floor(data.seconds / 60)}</b> 分钟
        </span>
        <span className="hm-legend" aria-hidden="true">
          少
          {[0, 1, 2, 3, 4].map((i) => (
            <i key={i} className={'hm-legend-sq hm-sq lv-' + i} />
          ))}
          多
        </span>
      </div>
      {data.kind === 'year' ? (
        <div className="hma-year-wrap">
          <div className="hm-year-bar">
            <div className="hm-year-months">
              {Array.from({ length: 6 }, (_, i) => (
                <span key={i}>{(half === 'h1' ? 1 : 7) + i}月</span>
              ))}
            </div>
            <div className="hm-half-seg">
              {(['h1', 'h2'] as const).map((h) => (
                <button
                  key={h}
                  data-year-half-btn={h}
                  className={h === half ? 'active' : ''}
                  aria-pressed={h === half}
                  onClick={() => setHalf(h)}
                >
                  {h === 'h1' ? '上半年' : '下半年'}
                </button>
              ))}
            </div>
          </div>
          <div
            className="hma-year-wall"
            style={{
              gridTemplateRows: 'repeat(7,auto)',
              gridAutoFlow: 'column',
              gridTemplateColumns: `repeat(${Math.ceil(cells.length / 7)},minmax(0,1fr))`,
            }}
          >
            {cells.map((_, i) => value(i))}
          </div>
          <div className="hma-hairline-foot" aria-live="polite">
            {readout}
          </div>
        </div>
      ) : (
        <div className="hma-split">
          {day || week ? (
            <div className={day ? 'hma-day-mat' : 'hma-week-mat'}>
              {Array.from({ length: day ? 4 : 6 }, (_, row) => (
                <Fragment key={row}>
                  <span className="hm-y-lbl">
                    {day ? ['00', '06', '12', '18'][row] : ['00', '', '08', '', '16', ''][row]}
                  </span>
                  {Array.from({ length: day ? 6 : 7 }, (_, col) =>
                    value(day ? row * 6 + col : col * 6 + row),
                  )}
                </Fragment>
              ))}
              <span />
              {(day ? ['+0', '+1', '+2', '+3', '+4', '+5h'] : weekdays).map((text) => (
                <span className="hm-axis-x" key={text}>
                  {text}
                </span>
              ))}
            </div>
          ) : (
            <div className="heat-month-scroll">
              <div className="hma-month-head">
                {weekdays.map((text) => (
                  <span className="hm-axis-x" key={text}>
                    {text}
                  </span>
                ))}
              </div>
              <div className="hma-month-mat">
                {Array.from({ length: (new Date(data.first + 'T12:00:00Z').getUTCDay() + 6) % 7 }, (_, i) => (
                  <i className="hm-sq is-pad" key={'pad' + i} />
                ))}
                {cells.map((_, i) => value(i))}
              </div>
            </div>
          )}
          <div className={'hma-side-open' + (selected === null ? '' : ' has-sel')}>
            <div className="hma-kicker">
              <span>
                {selected === null ? (day ? '今日聚焦' : week ? '本周聚焦' : '时长概览') : '已选时段'}
              </span>
              {(max > 0 || selected !== null) && <i>{selected === null ? '峰值' : '已选'}</i>}
            </div>
            <div className="hma-focus-val" aria-live="polite">
              {readout}
            </div>
            <div className="hma-kpi-pair">
              <div>
                <span>{day ? '活跃时段' : '活跃天数'}</span>
                <b>
                  {daysOrHours}/{day ? 24 : dayCount} {day ? '小时' : '天'}
                </b>
              </div>
              <div className="is-hot">
                <span>{day ? '时段峰值' : '单日峰值'}</span>
                <b>{Math.floor((day ? max : dayPeak) / 60)} 分钟</b>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export default function HomeStatistics({
  timezone,
  initial,
  expanded,
  toggle,
  projection,
  action,
  errorMessage,
  retry,
}: {
  timezone: string;
  initial: Statistics | null;
  expanded: boolean;
  toggle: () => void;
  projection: ReactNode;
  action: ReactNode;
  errorMessage?: string;
  retry: () => void;
}) {
  const [kind, setKind] = useState<Period>('week'),
    [mode, setMode] = useState<Mode>('heat');
  const [range, setRange] = useState<DateRange | null>(null),
    [selected, setSelected] = useState<number | null>(null);
  const today = localDate(timezone),
    anchor = range?.start ?? today;
  const [half, setHalf] = useState<'h1' | 'h2'>(() => (today.slice(5, 7) < '07' ? 'h1' : 'h2'));
  const [other, setOther] = useState<Statistics | null>(null),
    [error, setError] = useState(''),
    [reload, setReload] = useState(0);
  const useInitial = kind === 'week' && !range;
  const data = useInitial ? initial : other;
  const progressClip = useId();
  useEffect(() => {
    let current = true;
    setError('');
    setSelected(null);
    if (useInitial) return;
    void getStatistics(kind, anchor, timezone, range?.end)
      .then((result) => {
        if (current) setOther(result);
      })
      .catch((reason) => {
        if (current) setError(reason.message);
      });
    return () => {
      current = false;
    };
  }, [kind, anchor, timezone, range, initial, reload, useInitial]);
  function choosePeriod(period: Period, custom: DateRange | null = null) {
    if (period !== kind || custom !== range) {
      setSelected(null);
      setOther(null);
      setError('');
      setRange(custom);
      setKind(period);
    }
  }
  const values = data
    ? data.kind === 'week'
      ? Array.from({ length: 7 }, (_, d) =>
          data.bins.slice(d * 6, d * 6 + 6).reduce((sum, b) => sum + b.seconds, 0),
        )
      : data.bins.map((b) => b.seconds)
    : [];
  const positive = values.filter((v) => v > 0);
  const max = positive.reduce((v, n) => Math.max(v, n), 0),
    min = positive.reduce((v, n) => Math.min(v, n), max);
  const maxBin = data?.bins.reduce((v, b) => Math.max(v, b.seconds), 0) ?? 0,
    scale = Math.max(1, maxBin, kind === 'day' ? 3600 : kind === 'week' ? 14400 : 0);
  const totalDays = data ? (Date.parse(data.last) - Date.parse(data.first)) / 86400000 : 0;
  const ratio = data
    ? Math.min(
        1,
        kind === 'day' ? data.seconds / Math.max(1, data.span_seconds) : data.days / Math.max(1, totalDays),
      )
    : 0;
  const point = (r: number, a: number) => [180 + r * Math.cos(a), 172 + r * Math.sin(a)];
  const wedge = (angle: number, half: number, r: number) =>
    [point(92, angle - half), point(r, angle - half), point(r, angle + half), point(92, angle + half)]
      .map((p) => p.join(','))
      .join(' ');
  const count = data?.bins.length ?? 0;
  const axis =
    kind === 'week'
      ? weekdays.map((text, i) => ({ text, index: i * 6 + 2.5 }))
      : Array.from({ length: Math.min(count, kind === 'year' ? 12 : 7) }, (_, i) => {
          const index = Math.round(
            (i * (count - 1)) / Math.max(1, Math.min(count, kind === 'year' ? 12 : 7) - 1),
          );
          return {
            index,
            text:
              kind === 'day'
                ? index
                : kind === 'year'
                  ? index + 1 + '月'
                  : data
                    ? dateAt(data.first, index).slice(5)
                    : '',
          };
        });
  const segments = useMemo(
    () =>
      data?.bins.flatMap((b) => b.segments).sort((a, b) => Date.parse(b.start) - Date.parse(a.start)) ?? [],
    [data],
  );
  const selectedText =
    data && selected !== null
      ? mode === 'bar' && kind === 'week'
        ? dateAt(data.first, selected)
        : label(data, selected)
      : '';
  const selectedSeconds =
    selected !== null ? (mode === 'bar' ? values[selected] : data?.bins[selected]?.seconds) : 0;
  const failure = useInitial ? errorMessage : error;
  return (
    <>
      <header className="rec-head">
        <div className="rec-title-block">
          <h2>
            <button onClick={toggle} aria-expanded={expanded}>
              学习记录
            </button>
          </h2>
          <small>STUDY RECORD</small>
        </div>
        <div className="rec-controls-row">
          <div className="chart-mode-seg" role="group" aria-label="图表样式">
            {modes.map(({ id, icon, title }) => (
              <button
                key={id}
                className={mode === id ? 'active' : ''}
                aria-pressed={mode === id}
                aria-label={title}
                title={title}
                onClick={() => {
                  setMode(id);
                  setSelected(null);
                }}
              >
                {icon}
              </button>
            ))}
          </div>
          <div className="ak-periods" role="group" aria-label="统计周期">
            {periods.map((p) => (
              <button
                key={p.id}
                className={kind === p.id ? 'active' : ''}
                aria-pressed={kind === p.id}
                onClick={() => choosePeriod(p.id)}
              >
                {p.label}
              </button>
            ))}
          </div>
        </div>
      </header>
      <div className="rec-viz-stage">
        {failure && (
          <p role="alert">
            {failure} <button onClick={useInitial ? retry : () => setReload((n) => n + 1)}>重试</button>
          </p>
        )}
        {!data && !failure && <p role="status">正在读取记录…</p>}
        {data &&
          (mode === 'heat' ? (
            <Heatmap
              data={data}
              half={half}
              selected={selected}
              select={setSelected}
              setHalf={(h) => {
                setSelected(null);
                setHalf(h);
              }}
            />
          ) : (
            <>
              {mode === 'dial' ? (
                <>
                  <div className="stat-dial">
                    <svg
                      viewBox="0 0 360 198"
                      role="group"
                      aria-label={data.kind === 'week' ? '每周42个时段，每天6个4小时时段' : '学习时长图'}
                    >
                      {data.bins.map((bin, i) => {
                        const key = label(data, i),
                          day = Math.floor(i / 6),
                          angle = -Math.PI + ((i + 0.5) * Math.PI) / data.bins.length,
                          half = Math.min((Math.PI / data.bins.length) * 0.32, 0.09);
                        const hot =
                          data.kind === 'week'
                            ? dateAt(data.first, day) === today
                            : data.kind === 'month' || data.kind === 'range'
                              ? key === today
                              : data.kind === 'year'
                                ? key === today.slice(0, 7)
                                : false;
                        const amount = values[data.kind === 'week' ? day : i],
                          strength = max === min ? 0.3 : 0.3 + (0.7 * (amount - min)) / (max - min);
                        const colour = hot ? `rgba(209,54,32,${strength})` : `rgba(48,99,124,${strength})`;
                        return (
                          <g
                            className={selected === i ? 'dial-slot is-sel' : 'dial-slot'}
                            data-viz-stop
                            key={i}
                            role="button"
                            tabIndex={0}
                            aria-label={`${key}，${timeText(bin.seconds)}`}
                            aria-pressed={selected === i}
                            onClick={() => setSelected(i)}
                            onKeyDown={(e) => {
                              if (e.key === 'Enter' || e.key === ' ') {
                                e.preventDefault();
                                setSelected(i);
                              }
                            }}
                          >
                            <title>
                              {key} · {timeText(bin.seconds)}
                            </title>
                            <polygon
                              className="dial-track"
                              points={wedge(angle, half, 146)}
                              fill="#e7eaeb"
                              stroke={selected === i ? '#222025' : 'none'}
                              strokeWidth="1.2"
                            />
                            {bin.seconds > 0 && (
                              <polygon
                                points={wedge(angle, half, 92 + Math.max(2, (54 * bin.seconds) / scale))}
                                fill={colour}
                              />
                            )}
                          </g>
                        );
                      })}
                      {axis.map(({ index, text }) => {
                        const angle = -Math.PI + ((index + 0.5) * Math.PI) / data.bins.length,
                          [x, y] = point(163, angle);
                        return (
                          <text
                            key={index}
                            x={x}
                            y={y}
                            textAnchor="middle"
                            dominantBaseline="middle"
                            className="dial-label"
                          >
                            {text}
                          </text>
                        );
                      })}
                    </svg>
                    <div className="dial-total">
                      <div className="dial-days">
                        <strong className="angular-day-count">
                          <span className="sr-only">{data.days}</span>
                          <svg
                            viewBox={`0 0 ${String(data.days).length * 49 - 8} 56`}
                            aria-hidden="true"
                            style={{ width: `${(String(data.days).length * 49 - 8) / 56}em` }}
                          >
                            {Array.from(String(data.days)).map((digit, i) => (
                              <path
                                key={i}
                                d={numeralPaths[Number(digit)]}
                                transform={`translate(${i * 49} 0)`}
                                fill="currentColor"
                                fillRule="evenodd"
                              />
                            ))}
                          </svg>
                        </strong>
                        <span>天</span>
                      </div>
                      <p>
                        累计学习 <b>{Math.floor(data.seconds / 60)}</b> 分钟
                        {data.seconds % 60 >= 1 && <small> · {Math.floor(data.seconds % 60)} 秒</small>}
                      </p>
                    </div>
                  </div>
                </>
              ) : (
                <div className="viz-bar-wrap">
                  <div className="viz-inline-stat">
                    <span className="big">
                      <strong>{data.days}</strong>天
                    </span>
                    <small>累计学习 {Math.floor(data.seconds / 60)} 分钟</small>
                  </div>
                  <div className="bar-plot">
                    <div className="bar-grid-lines" aria-hidden="true">
                      <i />
                      <i />
                      <i />
                    </div>
                    <div className={'bar-cols' + (values.length > 14 ? ' is-dense' : '')}>
                      {values.map((v, i) => {
                        const title = kind === 'week' ? dateAt(data.first, i) : label(data, i);
                        return (
                          <button
                            key={i}
                            className={'bar-col-btn' + (selected === i ? ' is-sel' : '')}
                            aria-pressed={selected === i}
                            aria-label={title + '，' + positiveText(v)}
                            onClick={() => setSelected(i)}
                          >
                            <i
                              className={today.startsWith(title) ? 'hot' : v > 0 ? 'on' : ''}
                              style={{ height: (v ? Math.max(8, (v / max) * 100) : 5) + '%' }}
                            />
                          </button>
                        );
                      })}
                    </div>
                    <div className="bar-xlabels">
                      {axis.map((a) => (
                        <span key={a.index}>{a.text}</span>
                      ))}
                    </div>
                  </div>
                </div>
              )}
              <div className="learning-coverage-wrap">
                <svg
                  className="learning-coverage-svg"
                  viewBox="0 0 200 12"
                  role="progressbar"
                  aria-label={data.kind === 'day' ? '当天学习时长占比' : '学习天数占比'}
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-valuenow={Number((ratio * 100).toFixed(2))}
                  aria-valuetext={
                    data.kind === 'day'
                      ? `${timeText(data.seconds)} / ${timeText(data.span_seconds)}`
                      : `${data.days} / ${totalDays} 天`
                  }
                >
                  <defs>
                    <clipPath id={progressClip}>
                      <path d="M8 2H200L192 10H0Z" />
                    </clipPath>
                  </defs>
                  <path d="M8 2H200L192 10H0Z" className="cov-track" />
                  <g clipPath={`url(#${progressClip})`}>
                    {ratio > 0 && (
                      <path
                        d={
                          ratio === 1 ? 'M0 0H200V12H0Z' : `M0 0H${ratio * 200 + 5}L${ratio * 200 - 7} 12H0Z`
                        }
                        className="cov-fill"
                      />
                    )}
                    {ratio > 0 && ratio < 1 && (
                      <path
                        d={`M${ratio * 200 + 5} 0L${ratio * 200 - 7} 12`}
                        className="cov-sep"
                        strokeWidth="2.5"
                      />
                    )}
                  </g>
                </svg>
              </div>
              <div className="slot-readout" aria-live="polite">
                <strong>{selectedText || data.first + ' — ' + dateAt(data.last, -1)}</strong>
                <em>{selected !== null ? positiveText(selectedSeconds ?? 0) : ''}</em>
              </div>
            </>
          ))}
      </div>
      {expanded && (
        <div className="rec-float-drawer" data-rec-drawer>
          <div className="rec-drawer-bg" />
          {projection}
          <div className="rec-drawer-content">
            <div className="drawer-top-bar">
              <span className="rec-sessions-head">
                <b>//</b> 近期计时明细
              </span>
              <StatisticsCalendar
                value={range ?? { start: data?.first ?? anchor, end: data ? dateAt(data.last, -1) : anchor }}
                today={today}
                onChange={(value) => choosePeriod('range', value)}
              />
            </div>
            {segments.length ? (
              <ul className="rec-session-list">
                {segments.slice(0, 3).map((s) => (
                  <li key={s.start + '-' + s.end}>
                    <div>
                      <strong>{s.start.slice(0, 10)}</strong>
                      <small>
                        {s.start.slice(11, 16)} — {s.end.slice(11, 16)}
                      </small>
                    </div>
                    <em>{positiveText(s.seconds)}</em>
                  </li>
                ))}
              </ul>
            ) : (
              data && <p className="rec-empty">这段时间还没有已结束的计时。</p>
            )}
            <div className="rec-drawer-foot">
              <small>{data && `累计学习 ${Math.floor(data.seconds / 60)} 分钟`}</small>
              {action}
            </div>
          </div>
        </div>
      )}
    </>
  );
}
