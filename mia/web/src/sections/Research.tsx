import { useState } from 'react';
import { api, settle, failed } from '../lib/api';
import { int, date, dt, label, type Row } from '../lib/format';
import { useLoad } from '../lib/useLoad';
import { Card, Sub, Empty, Kpis, DataTable, PartError, Async, type Col } from '../components/ui';
import { KV } from './shared';

const runCols: Col<Row>[] = [
  { label: 'Run', key: 'run_id', fmt: (v) => String(v).slice(0, 8) },
  { label: 'Created', key: 'created_at', fmt: dt },
  { label: 'Relationship rows', key: 'relationship_rows', num: true, fmt: int },
];

const panelCols: Col<Row>[] = [
  { label: 'Series', key: 'code' },
  { label: 'Source', key: 'source_code' },
  { label: 'Freq', key: 'frequency' },
  { label: 'Availability', key: 'availability_rule', fmt: label },
  { label: 'Obs', key: 'observations', num: true, fmt: int },
  { label: 'From', key: 'first_obs_date', fmt: date },
  { label: 'To', key: 'last_obs_date', fmt: date },
];

function RunPanel({ rid }: { rid: string }) {
  const load = useLoad(
    () => settle({ run: api<Row>(`/api/research/runs/${rid}`), rel: api<Row[]>(`/api/research/runs/${rid}/relationships`) }),
    [rid]
  );
  return (
    <Async load={load}>
      {(r) => {
        if (failed(r.run)) return <PartError failure={r.run} title="Run could not load" />;
        const run = r.run;
        const panelSeries = Object.entries((run.panel && run.panel.series) || {}).map(([code, v]) => ({ code, ...(v as Row) }));
        let coverage: { label: string; value: string }[] | null = null;
        if (!failed(r.rel)) {
          const counts: Record<string, number> = {};
          r.rel.forEach((x) => (counts[x.status] = (counts[x.status] || 0) + 1));
          coverage = Object.entries(counts).map(([k, v]) => ({ label: label(k), value: int(v) }));
        }
        return (
          <>
            <Card title={`Run ${rid.slice(0, 8)}`}>
              <Sub>{run.data_mode_note || ''}</Sub>
              <KV
                obj={{
                  started_at: dt(run.started_at),
                  finished_at: dt(run.finished_at),
                  data_mode: run.data_mode,
                  codes_missing: run.codes_missing || [],
                  rows_persisted: run.rows_persisted,
                  equity_price_assets: run.equity_price_assets,
                }}
              />
            </Card>
            <Card title="Panel series used">
              <DataTable cols={panelCols} rows={panelSeries} empty="No panel series recorded." />
            </Card>
            {failed(r.rel) ? (
              <PartError failure={r.rel} title="Relationships could not load" />
            ) : (
              <Card title="Relationship coverage">
                <Kpis items={coverage || []} />
              </Card>
            )}
          </>
        );
      }}
    </Async>
  );
}

export default function Research() {
  const [picked, setPicked] = useState<string | null>(null);
  const load = useLoad(() => api<Row[]>('/api/research/runs?limit=20'), []);
  return (
    <Async load={load}>
      {(runs) => (
        <>
          <Card title="Runs">
            <DataTable
              cols={runCols}
              rows={runs}
              empty="No research runs yet."
              onRow={(x) => setPicked(x.run_id)}
              selected={(x) => x.run_id === picked}
              rowKey={(x) => x.run_id}
            />
          </Card>
          <Card title="Run detail">
            <div className="stack" aria-live="polite">
              {picked ? <RunPanel key={picked} rid={picked} /> : <Empty text="Choose a run to see its detail." />}
            </div>
          </Card>
        </>
      )}
    </Async>
  );
}
