import { api } from '../lib/api';
import { dt, label, type Row } from '../lib/format';
import { useLoad } from '../lib/useLoad';
import { Card, Notice, DataTable, GapNotices, Async, Pill, statusTone, type Col } from '../components/ui';

const RE = /geopol|conflict|sanction|war|election|treaty|tariff/i;

const cols: Col<Row>[] = [
  { label: 'When', key: 'occurred_at', fmt: dt },
  { label: 'Title', key: 'title' },
  { label: 'Status', key: 'status', fmt: (v) => <Pill text={v} tone={statusTone(v)} /> },
];

export default function Geopolitics() {
  const load = useLoad(async () => {
    const st = await api<Row>('/api/dashboard/status');
    const rows = await api<Row[]>('/api/events?limit=1000');
    const hits = rows.filter((x) => RE.test(`${x.event_type} ${x.title} ${x.category || ''}`));
    const types = [...new Set(rows.map((x) => label(x.event_type)))].sort();
    return { st, hits, types };
  }, []);
  return (
    <Async load={load}>
      {({ st, hits, types }) => (
        <>
          <Card title="Geopolitical events stored">
            {hits.length ? (
              <DataTable cols={cols} rows={hits} />
            ) : (
              <Notice
                kind="blocked"
                title="No geopolitical events are stored"
                body={`No geopolitical source is connected. Event types present: ${types.join(', ')}.`}
              />
            )}
          </Card>
          <Card title="Geopolitical risk source">
            <GapNotices status={st} pattern={/Geopolitical/} fallbackTitle="Geopolitical risk" fallbackBody="No geopolitical source is connected." />
          </Card>
        </>
      )}
    </Async>
  );
}
