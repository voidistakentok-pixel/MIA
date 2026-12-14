import { useState } from 'react';
import { api } from '../lib/api';
import { date, dt, type Row } from '../lib/format';
import { useLoad } from '../lib/useLoad';
import { Card, Sub, Empty, Kpis, DataTable, Async } from '../components/ui';
import { KV, SeriesPanel, anomalyCols } from './shared';

export default function Anomalies() {
  const [flaggedOnly, setFlaggedOnly] = useState(false);
  const [picked, setPicked] = useState<string | null>(null);
  const load = useLoad(() => api<Row>('/api/dashboard/anomalies'), []);
  return (
    <Async load={load}>
      {(d) => {
        const rows = d.rows.filter((r: Row) => !flaggedOnly || r.flagged);
        return (
          <>
            <Kpis
              items={[
                { label: 'Series checked', value: d.rows.length },
                { label: 'Flagged', value: d.flagged },
                { label: 'Panel end', value: date(d.panel_end) },
                { label: 'As of', value: dt(d.as_of) },
              ]}
            />
            <Card title="Thresholds">
              <Sub>Values the flags are measured against.</Sub>
              <KV obj={d.thresholds} />
            </Card>
            <Card title="Series">
              <label className="row">
                <input type="checkbox" checked={flaggedOnly} onChange={(e) => setFlaggedOnly(e.target.checked)} /> Show flagged only
              </label>
              <DataTable
                cols={anomalyCols}
                rows={rows}
                empty="No series match this filter."
                onRow={(x) => setPicked(x.code)}
                selected={(x) => x.code === picked}
                rowKey={(x) => x.code}
              />
            </Card>
            <Card title="Series detail">
              <div className="stack" aria-live="polite">
                {picked ? <SeriesPanel key={picked} code={picked} /> : <Empty text="Choose a series to see its detail." />}
              </div>
            </Card>
          </>
        );
      }}
    </Async>
  );
}
