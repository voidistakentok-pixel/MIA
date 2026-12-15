import { useEffect, useMemo, useState } from 'react';
import type { Data, Layout } from 'plotly.js-dist-min';
import { api, errorText } from '../lib/api';
import { int, num, pct, pval, signed, type Row } from '../lib/format';
import { useLoad } from '../lib/useLoad';
import { Plot } from '../components/charts';
import { Card, Sub, Notice, ErrorNotice, Kpis, Async, DataTable, type Kpi } from '../components/ui';

/* Candle colours follow the TradingView convention (green up, red down) on both themes. */
const UP = '#26a69a';
const DOWN = '#ef5350';
const FORECAST = '#2962ff';
const GRID = 'rgba(138, 148, 163, 0.2)';
const MUTED = '#8a94a3';
const QUOTE_MS = 15000;
const BARS_MS = 60000;
const RANGES: [string, number | null][] = [
  ['3M', 63],
  ['6M', 126],
  ['1Y', 252],
  ['All', null],
];

type Poll<T> = { data: T | null; error: string | null; at: number | null };

/* Polls an endpoint. A failed refresh keeps the last good data and reports the error beside it. */
function usePoll<T>(path: string, ms: number): Poll<T> {
  const [state, setState] = useState<Poll<T>>({ data: null, error: null, at: null });
  useEffect(() => {
    let current = true;
    setState({ data: null, error: null, at: null });
    const tick = () => {
      api<T>(path).then(
        (data) => current && setState({ data, error: null, at: Date.now() }),
        (e) => current && setState((prev) => ({ ...prev, error: errorText(e) }))
      );
    };
    tick();
    const id = window.setInterval(tick, ms);
    return () => {
      current = false;
      window.clearInterval(id);
    };
  }, [path, ms]);
  return state;
}

const pad = (n: number) => String(n).padStart(2, '0');

/* Timestamps are shown in the viewer's local time zone, as TradingView does. */
function localStamp(iso: string): string {
  const d = new Date(iso);
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

const clock = (ms: number | null) => (ms ? new Date(ms).toLocaleTimeString() : '—');

export default function Stocks() {
  const symbols = useLoad(() => api<{ symbols: Row[] }>('/api/stocks/symbols'), []);
  return (
    <Async load={symbols}>
      {(s) =>
        s.symbols.length ? (
          <StockView symbols={s.symbols} />
        ) : (
          <Notice kind="blocked" title="No equity listings" body="No equity prices are stored, so there is nothing to chart." />
        )
      }
    </Async>
  );
}

function StockView({ symbols }: { symbols: Row[] }) {
  const [symbol, setSymbol] = useState<string>(symbols[0].symbol);
  const [tab, setTab] = useState<'live' | 'daily'>('live');
  const listing = symbols.find((s) => s.symbol === symbol);
  return (
    <>
      <Card>
        <div className="row">
          <select aria-label="Symbol" value={symbol} onChange={(e) => setSymbol(e.target.value)}>
            {symbols.map((s) => (
              <option key={s.symbol} value={s.symbol}>
                {s.symbol} — {s.name}
              </option>
            ))}
          </select>
          <button type="button" className="btn" aria-pressed={tab === 'live'} onClick={() => setTab('live')}>
            Live
          </button>
          <button type="button" className="btn" aria-pressed={tab === 'daily'} onClick={() => setTab('daily')}>
            Daily and forecast
          </button>
        </div>
        <Sub>
          {listing?.name} · stored prices {listing?.first_date} to {listing?.last_date}. Prices are adjusted for splits and dividends
          in the daily view.
        </Sub>
      </Card>
      {tab === 'live' ? <LivePanel symbol={symbol} /> : <DailyPanel symbol={symbol} />}
    </>
  );
}

/* Five-minute candles with volume, a live last-price line and a quote strip. */
function LivePanel({ symbol }: { symbol: string }) {
  const quote = usePoll<Row>(`/api/stocks/${symbol}/live`, QUOTE_MS);
  const bars = usePoll<Row>(`/api/stocks/${symbol}/intraday`, BARS_MS);
  const price = quote.data?.price ?? null;
  const rows = bars.data?.bars ?? [];
  const chart = useMemo(() => intradayChart(rows, price), [rows, price]);
  const q = quote.data;
  const kpis: Kpi[] = q
    ? [
        { label: 'Last trade', value: num(q.price), note: q.trade_time ? localStamp(q.trade_time) : undefined },
        {
          label: 'Change',
          value: `${signed(q.change)} (${q.change_pct == null ? '—' : `${signed(q.change_pct)}%`})`,
          note: `previous close ${num(q.prev_close)}`,
        },
        { label: 'Bid / ask', value: `${num(q.bid)} / ${num(q.ask)}` },
        { label: 'Session open / high / low', value: `${num(q.day.open)} / ${num(q.day.high)} / ${num(q.day.low)}` },
        { label: 'Session volume', value: int(q.day.volume) },
      ]
    : [];
  return (
    <>
      {quote.error && !q ? <ErrorNotice error={quote.error} title="Quote unavailable" /> : null}
      {quote.error && q ? <Notice kind="warn" title="Quote refresh failed" body={`${quote.error}. Showing the last quote.`} /> : null}
      {kpis.length ? <Kpis items={kpis} /> : null}
      <Card title={bars.data ? `5-minute bars · session ${bars.data.session_date}` : '5-minute bars'}>
        {bars.error && !bars.data ? <ErrorNotice error={bars.error} title="Intraday bars unavailable" /> : null}
        {bars.data && rows.length === 0 ? <Notice kind="info" title="No bars yet" body="The latest session has no 5-minute bars." /> : null}
        {chart ? <Plot data={chart.data} layout={chart.layout} height={460} label={`${symbol} 5-minute candles`} /> : null}
        <Sub>
          Refreshed {clock(bars.at)}. Quote refreshed {clock(quote.at)}, every 15 seconds. Times are in your local time zone.
          Feed: {q?.feed ?? bars.data?.feed ?? '—'}, which covers trades on the IEX exchange only, so prices and volume can differ
          from the consolidated quotes TradingView shows.
        </Sub>
      </Card>
    </>
  );
}

/* Candles and volume for any set of bars. x holds the labels for each bar. */
function candleTraces(rows: Row[], x: string[]): Data[] {
  return [
    {
      type: 'candlestick',
      name: 'Price',
      x,
      open: rows.map((r) => r.open),
      high: rows.map((r) => r.high),
      low: rows.map((r) => r.low),
      close: rows.map((r) => r.close),
      increasing: { line: { color: UP }, fillcolor: UP },
      decreasing: { line: { color: DOWN }, fillcolor: DOWN },
      xaxis: 'x',
      yaxis: 'y',
    } as Data,
    {
      type: 'bar',
      name: 'Volume',
      x,
      y: rows.map((r) => r.volume),
      marker: { color: rows.map((r) => (r.close >= r.open ? UP : DOWN)) },
      opacity: 0.45,
      xaxis: 'x',
      yaxis: 'y2',
    } as Data,
  ];
}

/* Price pane above, volume pane below, both on the right-hand axis as on TradingView. */
function paneLayout(range?: [string, string], shapes: Row[] = [], annotations: Row[] = []): Partial<Layout> {
  return {
    margin: { l: 16, r: 64, t: 8, b: 32 },
    paper_bgcolor: 'rgba(0,0,0,0)',
    plot_bgcolor: 'rgba(0,0,0,0)',
    font: { color: MUTED, family: 'system-ui, -apple-system, Segoe UI, sans-serif', size: 12 },
    showlegend: false,
    dragmode: 'pan',
    hovermode: 'x unified',
    xaxis: { type: 'date', rangeslider: { visible: false }, showgrid: false, zeroline: false, range, linecolor: GRID },
    yaxis: { domain: [0.28, 1], side: 'right', gridcolor: GRID, zeroline: false, tickformat: ',.2f', fixedrange: false },
    yaxis2: { domain: [0, 0.2], side: 'right', showgrid: false, zeroline: false, tickformat: '.2s' },
    shapes,
    annotations,
  } as Partial<Layout>;
}

function intradayChart(rows: Row[], price: number | null): { data: Data[]; layout: Partial<Layout> } | null {
  if (!rows.length) return null;
  const x = rows.map((r) => localStamp(r.time));
  const shapes: Row[] = [];
  const annotations: Row[] = [];
  if (price != null) {
    shapes.push({ type: 'line', xref: 'paper', x0: 0, x1: 1, yref: 'y', y0: price, y1: price, line: { color: FORECAST, width: 1, dash: 'dot' } });
    annotations.push({
      xref: 'paper',
      x: 1,
      xanchor: 'left',
      yref: 'y',
      y: price,
      text: num(price),
      showarrow: false,
      font: { color: '#ffffff', size: 11 },
      bgcolor: FORECAST,
    });
  }
  const layout = paneLayout(undefined, shapes, annotations);
  return { data: candleTraces(rows, x), layout: { ...layout, xaxis: { ...(layout.xaxis as object), tickformat: '%H:%M' } } as Partial<Layout> };
}

/* Daily candles with the forecast: a median line and 50, 80 and 95 percent bands. */
function DailyPanel({ symbol }: { symbol: string }) {
  const load = useLoad(
    async () => {
      const [history, forecast] = await Promise.all([
        api<Row>(`/api/stocks/${symbol}/history`),
        api<Row>(`/api/stocks/${symbol}/forecast`),
      ]);
      return { history, forecast };
    },
    [symbol]
  );
  return (
    <Async load={load}>{({ history, forecast }) => <DailyView history={history} forecast={forecast} />}</Async>
  );
}

function DailyView({ history, forecast }: { history: Row; forecast: Row }) {
  const [range, setRange] = useState('1Y');
  const bars: Row[] = history.bars ?? [];
  const count = RANGES.find(([name]) => name === range)?.[1] ?? null;
  const shown = count ? bars.slice(-count) : bars;
  const ok = forecast.status === 'ok';
  const chart = useMemo(() => dailyChart(shown, ok ? forecast : null), [shown, ok, forecast]);
  return (
    <>
      <Card title={`${history.symbol} · ${history.name}`}>
        <div className="row">
          {RANGES.map(([name]) => (
            <button key={name} type="button" className="btn" aria-pressed={range === name} onClick={() => setRange(name)}>
              {name}
            </button>
          ))}
        </div>
        {bars.length ? (
          <Plot data={chart.data} layout={chart.layout} height={460} label={`${history.symbol} daily candles and forecast`} />
        ) : (
          <Notice kind="info" title="No daily bars" body="No adjusted daily prices are stored for this symbol." />
        )}
        <Sub>
          Daily adjusted prices through {bars.length ? bars[bars.length - 1].price_date : '—'}. Source {history.source}.
          {ok ? ' The shaded areas are the forecast bands; the dashed line is the median.' : ''}
        </Sub>
      </Card>
      <ForecastCard forecast={forecast} />
    </>
  );
}

function dailyChart(bars: Row[], forecast: Row | null): { data: Data[]; layout: Partial<Layout> } {
  const x = bars.map((b) => String(b.price_date));
  const data = candleTraces(bars, x);
  const shapes: Row[] = [];
  let range: [string, string] | undefined;
  if (forecast) {
    const lastDate = String(forecast.last_date);
    const dates = [lastDate, ...(forecast.dates as string[])];
    const levels: [string, string][] = [
      ['95', 'rgba(41, 98, 255, 0.07)'],
      ['80', 'rgba(41, 98, 255, 0.13)'],
      ['50', 'rgba(41, 98, 255, 0.22)'],
    ];
    for (const [level, fill] of levels) {
      const band = forecast.bands[level];
      if (!band) continue;
      const low = [forecast.last_close, ...band.low];
      const high = [forecast.last_close, ...band.high];
      data.push({ type: 'scatter', mode: 'lines', x: dates, y: low, line: { width: 0 }, hoverinfo: 'skip', showlegend: false } as Data);
      data.push({
        type: 'scatter',
        mode: 'lines',
        x: dates,
        y: high,
        line: { width: 0 },
        fill: 'tonexty',
        fillcolor: fill,
        name: `${level}% band`,
        hoverinfo: 'skip',
      } as Data);
    }
    data.push({
      type: 'scatter',
      mode: 'lines',
      x: dates,
      y: [forecast.last_close, ...forecast.median],
      line: { color: FORECAST, width: 2, dash: 'dash' },
      name: 'Median forecast',
      hovertemplate: '%{y:.2f}',
    } as Data);
    shapes.push({ type: 'line', xref: 'x', x0: lastDate, x1: lastDate, yref: 'paper', y0: 0, y1: 1, line: { color: MUTED, width: 1, dash: 'dash' } });
    const first = bars.length ? x[0] : lastDate;
    range = [first, String(dates[dates.length - 1])];
  }
  return { data, layout: paneLayout(range, shapes) };
}

function ForecastCard({ forecast }: { forecast: Row }) {
  if (forecast.status !== 'ok') {
    return (
      <Card title="Price forecast">
        <Notice kind="blocked" title="No forecast" body={forecast.message ?? 'Not enough history for a forecast.'} />
      </Card>
    );
  }
  const h = forecast.horizon as number;
  const end = h - 1;
  const median = forecast.median[end] as number;
  const band80 = forecast.bands['80'];
  const dir = forecast.direction ?? {};
  const e = forecast.evidence ?? {};
  const cov = e.holdout_coverage ?? {};
  const nominal = e.nominal_coverage ?? {};
  const test = e.directional_test ?? {};
  const kpis: Kpi[] = [
    {
      label: `Median on ${forecast.dates[end]}`,
      value: num(median),
      note: `${signed(((median / forecast.last_close) - 1) * 100)}% from ${num(forecast.last_close)} on ${forecast.last_date}`,
    },
    {
      label: '80% range at end of horizon',
      value: `${num(band80.low[end])} to ${num(band80.high[end])}`,
      note: `${h} sessions ahead`,
    },
    {
      label: 'Daily volatility',
      value: pct(forecast.daily_volatility),
      note: `${pct(forecast.annualised_volatility, 1)} annualised`,
    },
    {
      label: 'Directional call',
      value: dir.status === 'call' ? (dir.direction === 'up' ? 'Up' : 'Down') : 'None',
      note: dir.status === 'call' ? 'passed the holdout gate' : 'did not pass the holdout gate',
    },
  ];
  const rows: Row[] = [
    { check: 'Holdout forecast origins', result: `${int(e.holdout_origins)} of ${int(e.origins_total)} (${int(e.train_origins)} used for training)` },
    { check: 'Holdout error reduction vs random walk', result: pct(e.skill_vs_random_walk) },
    ...['50', '80', '95'].map((level) => ({
      check: `${level}% band coverage on holdout`,
      result: `${pct(cov[level])} observed vs ${pct(nominal[level])} nominal`,
    })),
    {
      check: 'Direction hit rate (non-overlapping, full horizon)',
      result: test.n ? `${pct(test.hit_rate)} over ${int(test.n)} forecasts, p ${pval(test.p_value)}` : 'not enough forecasts',
    },
  ];
  return (
    <Card title="Price forecast">
      <Kpis items={kpis} />
      <Sub>
        Method: {forecast.method}. Drift model in use: {forecast.drift_model}. {dir.reason ?? ''}
      </Sub>
      <Sub>
        This is a statistical projection from the stored price history alone. The bands show the spread the model expects; they are
        not guarantees, and the forecast is not investment advice.
      </Sub>
      <DataTable
        cols={[
          { label: 'Check', get: (r: Row) => r.check },
          { label: 'Result', get: (r: Row) => r.result },
        ]}
        rows={rows}
        rowKey={(r: Row) => r.check}
      />
    </Card>
  );
}
