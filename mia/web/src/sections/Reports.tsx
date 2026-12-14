import { useState } from 'react';
import { api } from '../lib/api';
import { int, dt, label, type Row } from '../lib/format';
import { useLoad } from '../lib/useLoad';
import { Card, Sub, Async, DataTable, type Col } from '../components/ui';

const cols: Col<Row>[] = [
  { label: 'Created', key: 'created_at', fmt: dt },
  { label: 'Kind', key: 'kind', fmt: label },
  { label: 'Title', key: 'title' },
  { label: 'Run', key: 'run_id', fmt: (v) => (v ? String(v).slice(0, 8) : null) },
];

export default function Reports() {
  const [kind, setKind] = useState('');
  const [pick, setPick] = useState<Row | null>(null);
  const load = useLoad(() => api<{ reports: Row[]; count: number }>('/api/dashboard/reports?limit=200'), []);
  return (
    <Async load={load}>
      {(d) => {
        const kinds = [...new Set(d.reports.map((r) => r.kind as string))].sort();
        const rows = d.reports.filter((r) => !kind || r.kind === kind);
        return (
          <>
            <Card title="Reports">
              <Sub>{`${int(d.count)} stored report(s). The list shows up to 200.`}</Sub>
              <label className="row">
                Kind{' '}
                <select aria-label="Report kind" value={kind} onChange={(e) => setKind(e.target.value)}>
                  <option value="">All kinds</option>
                  {kinds.map((k) => (
                    <option key={k} value={k}>
                      {label(k)}
                    </option>
                  ))}
                </select>
              </label>
              <DataTable cols={cols} rows={rows} empty="No reports match." onRow={(x) => setPick(x)} selected={(x) => x === pick} />
            </Card>
            <Card title="Report">
              {pick ? (
                <>
                  <h3>{pick.title || 'Report'}</h3>
                  <Sub>{`${label(pick.kind)} · ${dt(pick.created_at)}`}</Sub>
                  <pre className="answer">{pick.answer || 'No answer text.'}</pre>
                </>
              ) : (
                <p className="empty">Choose a row to see its detail.</p>
              )}
            </Card>
          </>
        );
      }}
    </Async>
  );
}
