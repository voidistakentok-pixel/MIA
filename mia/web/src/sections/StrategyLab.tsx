import { useRef, useState, type FormEvent } from 'react';
import { api, errorText, qs } from '../lib/api';
import { int, num, pct, toMs, type Row } from '../lib/format';
import { useLoad } from '../lib/useLoad';
import { LineChart } from '../components/charts';
import { Card, Sub, Notice, ErrorNotice, Kpis, Async, DataTable, type Col, type Kpi } from '../components/ui';

type Window = { total_return: number; cagr: number; sharpe: number; max_drawdown: number; exposure: number; entries: number; days: number };
type Result = {
  symbol: string;
  name: string | null;
  rule: string;
  label: string;
  params: Record<string, number>;
  cost_bps: number;
  oos_fraction: number;
  bars: number;
  configs_tried: number;
  split_date: string;
  start: string;
  end: string;
  in_sample: { start: string; end: string; strategy: Window; benchmark: Window };
  out_of_sample: { start: string; end: string; strategy: Window; benchmark: Window };
  equity: { dates: string[]; strategy: number[]; benchmark: number[] };
  sweep: { params: Record<string, number>; in_sample_sharpe: number; out_of_sample_sharpe: number; in_sample_cagr: number; out_of_sample_cagr: number }[];
};
type Catalog = {
  min_bars: number;
  oos_fraction: { default: number; min: number; max: number };
  cost_bps: { default: number; max: number };
  rules: { name: string; label: string; description: string; settings: Record<string, number>[] }[];
};

const paramText = (p: Record<string, number> | null | undefined) =>
  p ? Object.entries(p).map(([k, v]) => `${k} ${v}`).join(', ') : '—';
const sameParams = (a: Record<string, number>, b: Record<string, number>) => paramText(a) === paramText(b);

export default function StrategyLab() {
  const load = useLoad(
    async () => {
      const [catalog, listing] = await Promise.all([
        api<Catalog>('/api/strategy/rules'),
        api<{ symbols: Row[] }>('/api/stocks/symbols'),
      ]);
      return { catalog, symbols: listing.symbols };
    },
    []
  );
  return (
    <Async load={load}>
      {(d) =>
        d.symbols.length ? (
          <Lab catalog={d.catalog} symbols={d.symbols.map((s) => s.symbol as string)} />
        ) : (
          <Notice kind="blocked" title="No equity listings" body="No equity prices are stored, so no backtest can run." />
        )
      }
    </Async>
  );
}

function Lab({ catalog, symbols }: { catalog: Catalog; symbols: string[] }) {
  const [symbol, setSymbol] = useState(symbols[0]);
  const [rule, setRule] = useState(catalog.rules[0]?.name ?? '');
  const [cost, setCost] = useState(String(catalog.cost_bps.default));
  const [oos, setOos] = useState(String(catalog.oos_fraction.default));
  const [result, setResult] = useState<Result | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const runId = useRef(0);

  const spec = catalog.rules.find((r) => r.name === rule);

  const run = (ev: FormEvent) => {
    ev.preventDefault();
    const id = ++runId.current;
    setBusy(true);
    setError(null);
    const query = qs({ rule, cost_bps: Number(cost), oos_fraction: Number(oos) });
    api<Result>(`/api/strategy/${encodeURIComponent(symbol)}/backtest${query}`).then(
      (r) => {
        if (id !== runId.current) return;
        setResult(r);
        setBusy(false);
      },
      (e) => {
        if (id !== runId.current) return;
        setResult(null);
        setError(errorText(e));
        setBusy(false);
      }
    );
  };

  return (
    <>
      <Card>
        <form className="row" onSubmit={run} aria-label="Backtest settings">
          <select aria-label="Symbol" value={symbol} onChange={(e) => setSymbol(e.target.value)}>
            {symbols.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
          <select aria-label="Rule" value={rule} onChange={(e) => setRule(e.target.value)}>
            {catalog.rules.map((r) => (
              <option key={r.name} value={r.name}>
                {r.label}
              </option>
            ))}
          </select>
          <label>
            Cost (bps){' '}
            <input type="number" min={0} max={catalog.cost_bps.max} step={0.5} value={cost} onChange={(e) => setCost(e.target.value)} style={{ width: 90 }} />
          </label>
          <label>
            Holdout fraction{' '}
            <input
              type="number"
              min={catalog.oos_fraction.min}
              max={catalog.oos_fraction.max}
              step={0.05}
              value={oos}
              onChange={(e) => setOos(e.target.value)}
              style={{ width: 90 }}
            />
          </label>
          <button className="btn" type="submit" disabled={busy}>
            {busy ? 'Running…' : 'Run backtest'}
          </button>
        </form>
        {spec ? <Sub>{spec.description} Settings swept in-sample: {spec.settings.length}.</Sub> : null}
      </Card>

      <Notice
        kind="warn"
        title="Hypothetical results"
        body="Daily adjusted bars, decisions at the close, fills at the next open, with the cost in basis points charged on each change of position. The setting is chosen on the in-sample period only; the holdout is reported and was not used for selection. Past results do not predict future returns, and nothing here places an order."
      />

      {error ? <ErrorNotice error={error} title="Backtest refused" /> : null}

      {result ? <ResultView r={result} spec={spec?.label ?? result.label} /> : null}
    </>
  );
}

function ResultView({ r, spec }: { r: Result; spec: string }) {
  const oos = r.out_of_sample;
  const kpis: Kpi[] = [
    { label: 'Holdout return', value: pct(oos.strategy.total_return), note: `buy and hold ${pct(oos.benchmark.total_return)}` },
    { label: 'Holdout CAGR', value: pct(oos.strategy.cagr), note: `buy and hold ${pct(oos.benchmark.cagr)}` },
    { label: 'Holdout Sharpe', value: num(oos.strategy.sharpe, 2), note: `buy and hold ${num(oos.benchmark.sharpe, 2)}` },
    { label: 'Max drawdown', value: pct(oos.strategy.max_drawdown), note: `buy and hold ${pct(oos.benchmark.max_drawdown)}` },
    { label: 'Exposure', value: pct(oos.strategy.exposure, 0), note: `${int(oos.strategy.entries)} entries` },
    { label: 'Holdout days', value: int(oos.strategy.days), note: `${oos.start} to ${oos.end}` },
  ];
  const sweepCols: Col<Result['sweep'][number]>[] = [
    { label: 'Settings', get: (s) => paramText(s.params), fmt: (v) => v },
    { label: 'In-sample Sharpe', key: 'in_sample_sharpe', num: true, fmt: (v) => num(v, 2) },
    { label: 'In-sample CAGR', key: 'in_sample_cagr', num: true, fmt: (v) => pct(v) },
    { label: 'Holdout Sharpe', key: 'out_of_sample_sharpe', num: true, fmt: (v) => num(v, 2) },
    { label: 'Holdout CAGR', key: 'out_of_sample_cagr', num: true, fmt: (v) => pct(v) },
  ];
  return (
    <>
      <Card title={`${spec} on ${r.symbol}${r.name ? ` · ${r.name}` : ''}`}>
        <Sub>
          {int(r.bars)} daily bars from {r.start} to {r.end}. Chosen settings: {paramText(r.params)} (best of {r.configs_tried} on the
          in-sample period {r.in_sample.start} to {r.in_sample.end}). Costs {num(r.cost_bps, 1)} bps per change of position. Holdout starts{' '}
          {r.split_date}.
        </Sub>
        <Kpis items={kpis} />
      </Card>
      <Card title="Growth of one unit, strategy against buy and hold">
        <LineChart
          label={`${spec} on ${r.symbol}, growth of one unit over the full period, strategy and buy and hold`}
          yDigits={2}
          height={320}
          series={[
            { name: 'strategy', points: r.equity.dates.map((d, i) => ({ t: toMs(d), y: r.equity.strategy[i] })) },
            { name: 'buy and hold', points: r.equity.dates.map((d, i) => ({ t: toMs(d), y: r.equity.benchmark[i] })) },
          ]}
        />
        <Sub>The holdout begins on {r.split_date}. Earlier dates were used to choose the settings.</Sub>
      </Card>
      <Card title="Settings swept in-sample">
        <DataTable
          cols={sweepCols}
          rows={r.sweep}
          rowKey={(s) => paramText(s.params)}
          selected={(s) => sameParams(s.params, r.params)}
          empty="No settings were swept."
        />
        <Sub>
          Holdout values are shown for every setting so the gap between in-sample and holdout is visible. The highlighted row is the
          setting the backtest used.
        </Sub>
      </Card>
    </>
  );
}
