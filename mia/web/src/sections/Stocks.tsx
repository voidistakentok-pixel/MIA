import { useMemo, useState, useEffect } from 'react';
import type { Time } from 'lightweight-charts';
import { api, errorText } from '../lib/api';
import { int, num, pct, pval, signed, type Row } from '../lib/format';
import { useLoad } from '../lib/useLoad';
import { TradingChart, type Candle, type Point, type Volume } from '../components/TradingChart';
import { Card, Sub, Notice, ErrorNotice, Kpis, Async, DataTable, type Kpi } from '../components/ui';

const QUOTE_MS = 15000;
/* The live feed is polled every two seconds; each poll redraws the candles. */
const TAPE_MS = 2000;
/* Seconds of forecast drawn ahead of the last trade. */
const HORIZON = 60;
/* Minute bars are refreshed every minute; the forecast covers the next MINUTE_HORIZON minutes. */
const MINUTE_MS = 60000;
const MINUTE_HORIZON = 30;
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
  const [tab, setTab] = useState<'live' | 'minute' | 'daily'>('live');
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
          <button type="button" className="btn" aria-pressed={tab === 'minute'} onClick={() => setTab('minute')}>
            Minute bars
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
      {tab === 'live' ? <LivePanel symbol={symbol} /> : null}
      {tab === 'minute' ? <MinutePanel symbol={symbol} /> : null}
      {tab === 'daily' ? <DailyPanel symbol={symbol} /> : null}
    </>
  );
}

type Band = { low: number[]; high: number[] };

/* One forecast candle per step. The body runs from the previous median to this step's median; the wick reaches the 80% band. */
function forecastCandles(times: Time[], lastClose: number, median: number[], band: Band): Candle[] {
  return times.map((time, k) => {
    const open = k === 0 ? lastClose : median[k - 1];
    const close = median[k];
    return {
      time,
      open,
      close,
      high: Math.max(open, close, band.high[k]),
      low: Math.min(open, close, band.low[k]),
    };
  });
}

/* Dotted lines for the 95% band, joined to the last actual price. */
function bandLines(start: Time, lastClose: number, times: Time[], band: Band): Point[][] {
  const head = { time: start, value: lastClose };
  return [
    [head, ...times.map((time, k) => ({ time, value: band.low[k] }))],
    [head, ...times.map((time, k) => ({ time, value: band.high[k] }))],
  ];
}

const EMPTY = { candles: [] as Candle[], volume: [] as Volume[], forecast: [] as Candle[], guides: [] as Point[][] };

/* Intraday bars (per-second from the trade stream, or per-minute from storage), with the forecast after the last bar. */
function intradaySeries(tape: Row | null) {
  const bars: Row[] = tape?.bars ?? [];
  const candles: Candle[] = bars.map((b) => ({ time: b.time as Time, open: b.open, high: b.high, low: b.low, close: b.close }));
  const volume: Volume[] = bars.map((b) => ({ time: b.time as Time, value: b.volume, up: b.close >= b.open }));
  const fc: Row | null = tape?.forecast?.status === 'ok' ? tape.forecast : null;
  if (!fc) return { ...EMPTY, candles, volume };
  const times = (fc.times as number[]).map((t) => t as Time);
  return {
    candles,
    volume,
    forecast: forecastCandles(times, fc.last_close, fc.median, fc.bands['80']),
    guides: bandLines(fc.start_time as Time, fc.last_close, times, fc.bands['95']),
  };
}

/* Daily candles with the forecast drawn over them. */
function dailySeries(bars: Row[], fc: Row | null) {
  const candles: Candle[] = bars.map((b) => ({ time: String(b.price_date), open: b.open, high: b.high, low: b.low, close: b.close }));
  const volume: Volume[] = bars.map((b) => ({ time: String(b.price_date), value: b.volume, up: b.close >= b.open }));
  if (!fc) return { ...EMPTY, candles, volume };
  const times = (fc.dates as string[]).map((d) => d as Time);
  return {
    candles,
    volume,
    forecast: forecastCandles(times, fc.last_close, fc.median, fc.bands['80']),
    guides: bandLines(String(fc.last_date), fc.last_close, times, fc.bands['95']),
  };
}

/* Live per-second candles, in the TradingView layout, with the forecast drawn as candles over the last trades. */
function LivePanel({ symbol }: { symbol: string }) {
  const quote = usePoll<Row>(`/api/stocks/${symbol}/live`, QUOTE_MS);
  const tape = usePoll<Row>(`/api/stocks/${symbol}/seconds?horizon=${HORIZON}`, TAPE_MS);
  const q = quote.data;
  const t = tape.data;
  const chart = useMemo(() => intradaySeries(t), [t]);
  const fc: Row | null = t?.forecast?.status === 'ok' ? t.forecast : null;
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
  const forecastKpis: Kpi[] = fc
    ? [
        {
          label: `Forecast in ${HORIZON} s`,
          value: num(fc.median[fc.median.length - 1]),
          note: `80% range ${num(fc.bands['80'].low[fc.median.length - 1])} to ${num(fc.bands['80'].high[fc.median.length - 1])}`,
        },
        {
          label: 'Direction call',
          value: fc.direction?.status === 'call' ? (fc.direction.direction === 'up' ? 'Up' : 'Down') : 'None',
          note: fc.direction?.status === 'call' ? 'backed by a holdout test' : 'not supported by the holdout test',
        },
      ]
    : [];
  return (
    <>
      {quote.error && !q ? <ErrorNotice error={quote.error} title="Quote unavailable" /> : null}
      {quote.error && q ? <Notice kind="warn" title="Quote refresh failed" body={`${quote.error}. Showing the last quote.`} /> : null}
      {kpis.length ? <Kpis items={[...kpis, ...forecastKpis]} /> : null}
      <Card title={`${symbol} · per-second candles and forecast`}>
        {tape.error && !t ? <ErrorNotice error={tape.error} title="Live candles unavailable" /> : null}
        {t && t.forecast?.status === 'warming_up' ? (
          <Notice
            kind="info"
            title="Forecast warming up"
            body={`The forecast starts after ${t.forecast.seconds_needed} seconds of trades; there are ${t.forecast.seconds} so far.`}
          />
        ) : null}
        {t && t.forecast?.status === 'no_trades' ? (
          <Notice kind="info" title="No trades yet" body="The stream has not delivered a trade for this symbol yet." />
        ) : null}
        {t?.last_error ? <Notice kind="warn" title="Stream error" body={t.last_error} /> : null}
        <TradingChart
          label={`${symbol} per-second candles and forecast`}
          height={520}
          seconds
          fitKey={symbol}
          candles={chart.candles}
          volume={chart.volume}
          forecast={chart.forecast}
          guides={chart.guides}
        />
        <Sub>
          Per-second candles from the Alpaca IEX trade stream, in your local time zone. Blue candles are the forecast for the next{' '}
          {HORIZON} seconds: each body is the median move and each wick reaches the 80% range; the dotted lines are the 95% range.
          The stream runs while the server is awake, so the chart refills after a restart. Refreshed {clock(tape.at)}, quote{' '}
          {clock(quote.at)}. Feed: {q?.feed ?? t?.feed ?? '—'}, which covers IEX trades only, so prices and volume can differ from the
          consolidated quotes TradingView shows.
        </Sub>
      </Card>
    </>
  );
}

/* One-minute candles from the stored IEX history, refreshed every minute, with the forecast for the next MINUTE_HORIZON minutes. */
function MinutePanel({ symbol }: { symbol: string }) {
  const data = usePoll<Row>(`/api/stocks/${symbol}/minutes?horizon=${MINUTE_HORIZON}`, MINUTE_MS);
  const d = data.data;
  const chart = useMemo(() => intradaySeries(d), [d]);
  const bars: Row[] = d?.bars ?? [];
  const last = bars[bars.length - 1];
  const fc: Row | null = d?.forecast?.status === 'ok' ? d.forecast : null;
  const kpis: Kpi[] = [];
  if (last) {
    kpis.push({
      label: 'Last minute close',
      value: num(last.close),
      note: localStamp(new Date(last.time * 1000).toISOString()),
    });
  }
  if (fc) {
    const end = fc.median.length - 1;
    const median = fc.median[end] as number;
    const band80 = fc.bands['80'];
    kpis.push(
      {
        label: `Median in ${fc.horizon} minutes`,
        value: num(median),
        note: `${signed(((median / fc.last_close) - 1) * 100)}% from ${num(fc.last_close)}`,
      },
      {
        label: '80% range at end of horizon',
        value: `${num(band80.low[end])} to ${num(band80.high[end])}`,
        note: `${fc.horizon} minutes ahead`,
      },
      {
        label: 'Minute volatility',
        value: pct(fc.minute_volatility, 3),
        note: 'standard deviation of one-minute returns',
      }
    );
  }
  return (
    <>
      {data.error && !d ? <ErrorNotice error={data.error} title="Minute bars unavailable" /> : null}
      {data.error && d ? <Notice kind="warn" title="Refresh failed" body={`${data.error}. Showing the last bars.`} /> : null}
      {kpis.length ? <Kpis items={kpis} /> : null}
      <Card title={`${symbol} · minute candles and forecast`}>
        {d && d.forecast?.status === 'warming_up' ? (
          <Notice
            kind="info"
            title="Forecast warming up"
            body={`The forecast starts after ${d.forecast.minutes_needed} stored minutes; there are ${d.forecast.minutes} so far.`}
          />
        ) : null}
        <TradingChart
          label={`${symbol} minute candles and forecast`}
          height={520}
          seconds={false}
          minutes
          fitKey={symbol}
          candles={chart.candles}
          volume={chart.volume}
          forecast={chart.forecast}
          guides={chart.guides}
        />
        <Sub>
          Finished one-minute candles from the stored Alpaca IEX history, regular session only (9:30 to 16:00 New York), for{' '}
          {d?.sessions?.length ? d.sessions.join(', ') : '—'}, in your local time zone. Stored through {d?.stored_to ? localStamp(d.stored_to) : '—'}. Blue candles are the forecast for the
          next {MINUTE_HORIZON} minutes: each body is the median move and each wick reaches the 80% range; the dotted lines are the 95%
          range. Refreshed {clock(data.at)}. Feed: {d?.feed ?? '—'}, which covers IEX trades only, so prices and volume can differ from
          the consolidated quotes TradingView shows.
        </Sub>
      </Card>
    </>
  );
}

/* Daily candles with the forecast: 50, 80 and 95 percent bands. */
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
  const shown = useMemo(() => (count ? bars.slice(-count) : bars), [bars, count]);
  const ok = forecast.status === 'ok';
  const chart = useMemo(() => dailySeries(shown, ok ? forecast : null), [shown, ok, forecast]);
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
          <TradingChart
            label={`${history.symbol} daily candles and forecast`}
            height={480}
            seconds={false}
            fitKey={`${history.symbol}:${range}:${ok}`}
            candles={chart.candles}
            volume={chart.volume}
            forecast={chart.forecast}
            guides={chart.guides}
          />
        ) : (
          <Notice kind="info" title="No daily bars" body="No adjusted daily prices are stored for this symbol." />
        )}
        <Sub>
          Daily adjusted prices through {bars.length ? bars[bars.length - 1].price_date : '—'}. Source {history.source}.
          {ok ? ' Blue candles are the forecast: each body is the median move and each wick reaches the 80% range; the dotted lines mark the 95% range.' : ''}
        </Sub>
      </Card>
      <ForecastCard forecast={forecast} />
    </>
  );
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
