import { api, settle, failed } from '../lib/api';
import { int, date, dt, label, toMs, type Row } from '../lib/format';
import { useLoad } from '../lib/useLoad';
import { LineChart } from '../components/charts';
import { anomalyCols } from './shared';
import { Card, Sub, Kpis, DataTable, GapNotices, PartError, Async, Pill, statusTone, type Col } from '../components/ui';

const eventCols: Col<Row>[] = [
  { label: 'When', key: 'occurred_at', fmt: dt },
  { label: 'Type', key: 'event_type', fmt: label },
  { label: 'Title', key: 'title' },
  { label: 'Status', key: 'status', fmt: (v) => <Pill text={v} tone={statusTone(v)} /> },
];

const validatedCols: Col<Row>[] = [
  { label: 'Hypothesis', key: 'hypothesis_key' },
  { label: 'Lag (days)', key: 'lag_days', num: true, fmt: int },
  { label: 'Status', key: 'status', fmt: (v) => <Pill text={v} tone={statusTone(v)} /> },
  { label: 'Reason', key: 'status_reason' },
];

async function load() {
  const r = await settle({
    status: api<Row>('/api/dashboard/status'),
    curve: api<Row>('/api/macro/yield-curve/history?limit=750'),
    anomalies: api<Row>('/api/dashboard/anomalies'),
    events: api<Row[]>('/api/events/upcoming?days=45'),
    validated: api<Row[]>('/api/autonomous/hypotheses?status=Validated&limit=10'),
    runs: api<Row[]>('/api/autonomous/runs?limit=1'),
  });
  if (failed(r.status)) throw new Error(r.status.__error);
  return r as Record<string, any>;
}

export default function Overview() {
  const r = useLoad(load, []);
  return (
    <Async load={r}>
      {(d) => {
        const st = d.status;
        const c = st.counts;
        const hs = st.hypotheses_by_status || {};
        const run = !failed(d.runs) && d.runs[0];
        return (
          <>
            <Kpis
              items={[
                { label: 'Economic series', value: int(c.economic_series) },
                { label: 'Observations', value: int(c.economic_observations) },
                { label: 'Market events', value: int(c.market_events) },
                { label: 'Equity prices stored', value: int(c.market_prices), note: c.market_prices ? 'rows' : 'blocked: no price source' },
                { label: 'Validated hypotheses', value: int(hs.Validated || 0), note: `of ${int(c.research_hypotheses)} candidates` },
                { label: 'Quality warnings, 7 days', value: int((st.quality_last_7_days || {}).warn || 0) },
              ]}
            />

            {!failed(d.curve) && d.curve.rows && d.curve.rows.length ? (
              <Card title="Yield-curve spreads (percentage points)">
                <LineChart
                  label="Yield-curve spreads, 10 year minus 2 year and 10 year minus 3 month"
                  series={[
                    { name: '10y − 2y', points: d.curve.rows.slice().reverse().map((x: Row) => ({ t: toMs(x.date), y: x['10y_2y'] })) },
                    { name: '10y − 3m', points: d.curve.rows.slice().reverse().map((x: Row) => ({ t: toMs(x.date), y: x['10y_3m'] })) },
                  ]}
                  empty="No spread history."
                />
                <Sub>Below zero means the curve is inverted. Computed from the newest known vintage.</Sub>
              </Card>
            ) : failed(d.curve) ? (
              <PartError failure={d.curve} title="Yield-curve history could not load" />
            ) : null}

            {!failed(d.anomalies) ? (
              <Card title="Attention: data anomalies">
                <Sub>
                  {`${d.anomalies.rows.filter((x: Row) => x.flagged).length} flagged of ${d.anomalies.rows.length} scanned series. Flags are robust z-score ≥ ${d.anomalies.thresholds.anomaly_z} or data older than ${d.anomalies.thresholds.stale_days} days.`}
                </Sub>
                <DataTable
                  cols={anomalyCols}
                  rows={d.anomalies.rows.filter((x: Row) => x.flagged)}
                  empty="No series is flagged as of the panel end."
                />
              </Card>
            ) : null}

            {!failed(d.events) ? (
              <Card title="Upcoming events (next 45 days)">
                <DataTable cols={eventCols} rows={d.events.slice(0, 8)} empty="No stored events fall in the next 45 days." />
              </Card>
            ) : null}

            {!failed(d.validated) ? (
              <Card title="Validated findings">
                <Sub>
                  A finding is validated only after it passes the holdout test with the same rules. Failed and inconclusive candidates are kept in Patterns.
                </Sub>
                <DataTable cols={validatedCols} rows={d.validated} empty="No validated findings in the latest autonomous run." />
              </Card>
            ) : null}

            {run ? (
              <Card title="Latest autonomous run">
                <Kpis
                  items={[
                    { label: 'Candidates', value: int(run.candidate_count) },
                    { label: 'Tested', value: int(run.tested_count) },
                    { label: 'Validated', value: int(run.validated_count) },
                    { label: 'Panel', value: `${date(run.panel_start)} → ${date(run.panel_end)}` },
                    { label: 'Holdout from', value: date(run.split_date) },
                    { label: 'Data mode', value: label(run.data_mode) },
                  ]}
                />
              </Card>
            ) : null}

            <Card title="Blocked and missing areas">
              <GapNotices status={st} pattern={/./} fallbackTitle="No gaps reported." fallbackBody="" />
            </Card>
          </>
        );
      }}
    </Async>
  );
}
