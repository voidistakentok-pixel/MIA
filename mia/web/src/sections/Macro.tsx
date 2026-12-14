import { api, settle, failed } from '../lib/api';
import { int, num, date, label, signed, toMs, type Row } from '../lib/format';
import { useLoad } from '../lib/useLoad';
import { LineChart } from '../components/charts';
import { Card, Sub, Notice, DataTable, PartError, Async, Pill, statusTone, type Col } from '../components/ui';
import { KV } from './shared';

const indicatorCols: Col<Row>[] = [
  { label: 'Series', get: (x) => `${x.name} (${x.code})` },
  { label: 'Obs date', key: 'obs_date', fmt: date },
  { label: 'Value', key: 'value', num: true, fmt: (v) => num(v, 3) },
  { label: 'Change', key: 'change', num: true, fmt: (v) => signed(v, 3) },
  { label: 'YoY change', key: 'yoy_change', num: true, fmt: (v) => (v == null ? 'no year-ago value' : signed(v, 3)) },
  { label: 'Days behind', key: 'days_behind_as_of', num: true, fmt: int },
  { label: 'Vintage', key: 'vintage_status', fmt: label },
];

const tenorCols: Col<Row>[] = [
  { label: 'Tenor', key: 'tenor' },
  { label: 'Months', key: 'months', num: true, fmt: int },
  { label: 'Yield %', key: 'value', num: true, fmt: (v) => num(v, 2) },
];

const revisionCols: Col<Row>[] = [
  { label: 'Series', get: (x) => `${x.name} (${x.code})` },
  { label: 'Observation dates', key: 'observation_dates', num: true, fmt: int },
  { label: 'Revised dates', key: 'revised_dates', num: true, fmt: int },
  { label: 'Max versions', key: 'max_versions', num: true, fmt: int },
  { label: 'Vintage rows', key: 'vintage_rows', num: true, fmt: int },
  { label: 'Status', key: 'status', fmt: (v) => <Pill text={v} tone={statusTone(v)} /> },
];

export default function Macro() {
  const load = useLoad(
    () =>
      settle({
        overview: api<Row>('/api/macro/overview'),
        curve: api<Row>('/api/macro/yield-curve'),
        hist: api<Row>('/api/macro/yield-curve/history?limit=750'),
        rev: api<Row>('/api/macro/revisions'),
      }),
    []
  );
  return (
    <Async load={load}>
      {(r) => {
        const histRows: Row[] = !failed(r.hist) && r.hist.rows ? r.hist.rows : [];
        return (
        <>
          {failed(r.overview) ? (
            <PartError failure={r.overview} title="Macro indicators could not load" />
          ) : (
            <Card title="Economic indicators">
              <Sub>
                Latest value per series, with change from the previous observation and year-on-year change where a year is available. Vintage status shows
                whether revisions were recorded.
              </Sub>
              <DataTable cols={indicatorCols} rows={r.overview.series} empty="No macro series are stored." />
            </Card>
          )}

          {failed(r.curve) ? (
            <PartError failure={r.curve} title="Yield curve could not load" />
          ) : (
            <Card title={`Treasury yield curve on ${date(r.curve.date)}`}>
              {r.curve.status === 'ok' ? (
                <DataTable cols={tenorCols} rows={r.curve.points} empty="No points." />
              ) : (
                <Notice kind="blocked" title="Curve not available" body={r.curve.status} />
              )}
              {r.curve.missing_tenors && r.curve.missing_tenors.length ? (
                <Notice kind="blocked" title="Missing tenors" body={r.curve.missing_tenors.join(', ')} />
              ) : null}
              <div className="grid-2">
                {Object.entries(r.curve.spreads || {}).map(([k, v]) => (
                  <div className="mini" key={k}>
                    <h4>{`${label(k)} spread`}</h4>
                    <KV obj={v as Row} />
                  </div>
                ))}
              </div>
            </Card>
          )}

          {histRows.length ? (
            <Card title="Spread history (percentage points)">
              <LineChart
                label="Treasury spread history in percentage points"
                series={['10y_2y', '10y_3m', '2y_3m', '30y_10y'].map((k) => ({
                  name: label(k),
                  points: histRows.slice().reverse().map((x: Row) => ({ t: toMs(x.date), y: x[k] })),
                }))}
                yDigits={2}
                empty="No spread history."
              />
            </Card>
          ) : null}

          {failed(r.rev) ? (
            <PartError failure={r.rev} title="Revision history could not load" />
          ) : (
            <Card title="Revision history">
              <Sub>Series with recorded vintages. Series without vintages cannot show revisions, and the table says so.</Sub>
              <DataTable cols={revisionCols} rows={r.rev.series} empty="No revision data." />
            </Card>
          )}
        </>
        );
      }}
    </Async>
  );
}
