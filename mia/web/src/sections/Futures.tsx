import { useState } from 'react';
import { api } from '../lib/api';
import { int, date, type Row } from '../lib/format';
import { useLoad } from '../lib/useLoad';
import { Card, Sub, Empty, DataTable, GapNotices, Async, type Col } from '../components/ui';
import { SeriesPanel } from './shared';

const cols: Col<Row>[] = [
  { label: 'Code', key: 'code' },
  { label: 'Name', key: 'name' },
  { label: 'Obs', key: 'observations', num: true, fmt: int },
  { label: 'To', key: 'last_obs_date', fmt: date },
];

export default function Futures() {
  const [picked, setPicked] = useState<string | null>(null);
  const load = useLoad(async () => {
    const st = await api<Row>('/api/dashboard/status');
    const rows = (await api<{ series: Row[] }>('/api/dashboard/series?source=CFTC')).series;
    return { st, rows };
  }, []);
  return (
    <Async load={load}>
      {({ st, rows }) => (
        <>
          <Card title="Positioning series">
            <Sub>{`${rows.length} CFTC series. Source: CFTC TFF futures-only report.`}</Sub>
            <DataTable
              cols={cols}
              rows={rows}
              empty="No CFTC series are stored."
              onRow={(x) => setPicked(x.code)}
              selected={(x) => x.code === picked}
              rowKey={(x) => x.code}
            />
          </Card>
          <Card title="Series detail">
            <div className="stack" aria-live="polite">
              {picked ? <SeriesPanel key={picked} code={picked} /> : <Empty text="Choose a row to see its detail." />}
            </div>
          </Card>
          <Card title="Futures prices">
            <GapNotices status={st} pattern={/Futures|Derivative/} fallbackTitle="Futures prices" fallbackBody="No futures price source is stored. Only CFTC positioning is shown." />
          </Card>
        </>
      )}
    </Async>
  );
}
