import { api, qs } from '../lib/api';
import { toMs, num, int, date, dt, fmtAny, label, type Row } from '../lib/format';
import { useLoad } from '../lib/useLoad';
import { LineChart } from '../components/charts';
import { Card, Empty, Sub, DataTable, Async, Pill, type Col } from '../components/ui';

/* Heuristic from series codes only. It is a label for filtering, not a licensed classification. */
export function assetClass(code: unknown): string {
  const c = String(code || '').toUpperCase();
  if (/VIX/.test(c)) return 'Volatility';
  if (/DCOIL|OIL|GOLD|COPPER|NATGAS|DHHNG/.test(c)) return 'Commodities';
  if (/DTWEX|DEXUS|EXCH|FX/.test(c)) return 'FX';
  if (/BAML|OAS|CREDIT|SPREAD/.test(c)) return 'Credit';
  if (/DGS|DFII|DFF|TB3MS|MORTG|YC\.|T10Y|T2Y/.test(c)) return 'Rates';
  if (/CFTC/.test(c)) return 'Positioning';
  if (/EQUITY|SPX|NDX|ETF|PRICE/.test(c)) return 'Equities';
  if (/CPI|PCE|UNRATE|PAYEMS|INDPRO|UMCSENT|GDP|ICSA|BLS|FRED/.test(c)) return 'Macro';
  return 'Other';
}

export const ASSET_CLASSES = ['Volatility', 'Rates', 'Credit', 'Commodities', 'FX', 'Macro', 'Positioning', 'Equities', 'Other'];
export const anomalyCols: Col<Row>[] = [
  { label: 'Series', get: (r) => `${r.name} (${r.code})` },
  { label: 'Latest date', key: 'latest_date', fmt: date },
  { label: 'Latest x', key: 'latest_x', num: true, fmt: (v) => num(v, 3) },
  { label: 'Robust z', key: 'robust_z', num: true, fmt: (v) => num(v, 2) },
  { label: 'Stale days', key: 'stale_days', num: true, fmt: (v) => int(v) },
  { label: 'Flag', get: (r) => (r.flagged ? 'flagged' : 'ok'), fmt: (v) => <Pill text={v} tone={v === 'ok' ? 'good' : 'warn'} /> },
  { label: 'Reason', key: 'reason' },
];


/* Bulleted list of stored values, or a note when there are none. */
export function ListOf({ items, empty }: { items: unknown[] | null | undefined; empty?: string }) {
  if (!items || !items.length) return <Empty text={empty || 'None recorded.'} />;
  return (
    <ul className="plain">
      {items.map((x, i) => (
        <li key={i}>{fmtAny(x)}</li>
      ))}
    </ul>
  );
}

export const ASSET_NOTE = 'Asset class is a heuristic label from series codes, not a licensed classification.';

/* Definition list for an object. Keys are labelled, values are shown as stored. */
export function KV({ obj, skip }: { obj: Row | null | undefined; skip?: string[] }) {
  const rows = Object.entries(obj || {}).filter(([k]) => !(skip || []).includes(k));
  if (!rows.length) return <Empty text="No details." />;
  return (
    <dl className="kv">
      {rows.map(([k, v]) => (
        <div key={k}>
          <dt>{label(k)}</dt>
          <dd>{fmtAny(v)}</dd>
        </div>
      ))}
    </dl>
  );
}

const NEWEST_COLS: Col<Row>[] = [
  { label: 'Obs date', key: 'obs_date', fmt: date },
  { label: 'Value', key: 'value', num: true, fmt: (v) => num(v, 4) },
  { label: 'First available', key: 'first_available', fmt: dt },
  { label: 'Vintage', key: 'vintage', fmt: (v) => v || 'not recorded' },
  { label: 'Revised', key: 'revised', fmt: (v) => (v ? 'yes' : 'no') },
];

/* A series panel: metadata, a line chart and the newest observations. Used by several sections. */
export function SeriesPanel({ code, asOf }: { code: string; asOf?: string }) {
  const load = useLoad(
    () => api(`/api/dashboard/series/${encodeURIComponent(code)}${qs({ limit: 5000, as_of: asOf })}`),
    [code, asOf]
  );
  return (
    <Async load={load}>
      {(d) => {
        const s = d.series;
        const pts = d.points.map((p: Row) => ({ t: toMs(p.obs_date), y: p.value }));
        return (
          <>
            <Card title={s.name}>
              <Sub>{`${s.code} · source ${s.source_code} · unit ${s.unit} · ${s.frequency}`}</Sub>
              <KV
                obj={{
                  availability_rule: s.availability_rule,
                  lag_days: s.lag_days,
                  total_points: d.total_points,
                  returned_points: d.returned_points,
                  truncated: d.truncated,
                  revised_points: d.revised_points,
                  known_as_of: dt(d.as_of),
                }}
              />
              {s.description ? <Sub>{s.description}</Sub> : null}
            </Card>
            <Card title="Value over time">
              <LineChart
                label={`${s.code} value over time`}
                series={[{ name: s.code, points: pts }]}
                yDigits={2}
                empty="No observations are known at this as-of time."
              />
            </Card>
            <Card title="Newest observations">
              <DataTable cols={NEWEST_COLS} rows={d.points.slice(-25).reverse()} empty="No observations." />
            </Card>
          </>
        );
      }}
    </Async>
  );
}
