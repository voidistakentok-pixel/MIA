import { api } from '../lib/api';
import { int, dt, label, type Row } from '../lib/format';
import { useLoad } from '../lib/useLoad';
import { Card, DataTable, GapNotices, Async, type Col } from '../components/ui';

const cols: Col<Row>[] = [
  { label: 'Source', get: (x) => `${x.name} (${x.code})` },
  { label: 'Integration', key: 'integration_status', fmt: label },
  { label: 'Licence', key: 'license_status', fmt: label },
  { label: 'Series', key: 'series_count', num: true, fmt: int },
  { label: 'Last run', get: (x) => (x.last_run ? `${x.last_run.status} · ${dt(x.last_run.started_at)}` : 'never') },
];

export default function News() {
  const load = useLoad(() => api<Row>('/api/dashboard/status'), []);
  return (
    <Async load={load}>
      {(st) => (
        <>
          <Card title="Source status">
            <DataTable cols={cols} rows={st.sources} />
          </Card>
          <Card title="News feed">
            <GapNotices
              status={st}
              pattern={/News/}
              fallbackTitle="News feed"
              fallbackBody="No news source is connected. News intelligence needs a feed whose licence permits this use."
            />
          </Card>
        </>
      )}
    </Async>
  );
}
