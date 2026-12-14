import { api } from '../lib/api';
import { label, type Row } from '../lib/format';
import { useLoad } from '../lib/useLoad';
import { Card, Sub, DataTable, Async, type Col } from '../components/ui';
import { KV, ListOf } from './shared';

const providerCols: Col<Row>[] = [
  { label: 'Provider', key: 'name' },
  { label: 'Integration', key: 'integration_status', fmt: label },
  { label: 'Licence', key: 'license_status', fmt: label },
  { label: 'Credentials', key: 'credentials_present', fmt: (v) => (v ? 'present' : 'absent') },
  { label: 'Base URL', key: 'base_url' },
];

export default function Settings() {
  const load = useLoad(() => api<Row>('/api/dashboard/settings'), []);
  return (
    <Async load={load}>
      {(s) => (
        <>
          <Card title="Application">
            <KV obj={s.app} />
          </Card>
          <Card title="Database">
            <KV obj={s.database} />
          </Card>
          <Card title="Storage">
            <KV obj={{ data_dir: s.data_dir }} />
          </Card>
          <Card title="Logging">
            <KV obj={s.logging} />
          </Card>
          <Card title="Credentials">
            <Sub>Presence only. Values are never returned.</Sub>
            <KV obj={s.credentials} />
          </Card>
          <Card title="Research parameters">
            <KV obj={s.research_parameters} />
          </Card>
          <Card title="Providers">
            <DataTable cols={providerCols} rows={s.providers} empty="No providers are registered." />
          </Card>
          <Card title="Notes">
            <ListOf items={s.notes} empty="No notes." />
          </Card>
        </>
      )}
    </Async>
  );
}
