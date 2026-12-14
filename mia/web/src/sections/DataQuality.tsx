import { api } from '../lib/api';
import { int, dt, label, fmtAny, type Row } from '../lib/format';
import { useLoad } from '../lib/useLoad';
import { Card, Sub, DataTable, Pill, statusTone, Async, type Col } from '../components/ui';

/* Issue detail is a short reason with an optional count; anything else is shown as key/value text. */
function issueText(d: Row | null | undefined): string | null {
  const x = d || {};
  if (x.reason) return x.count != null ? `${x.reason} (${int(x.count)})` : x.reason;
  return Object.keys(x).length ? fmtAny(x) : null;
}

const statusCol = (key: string): Col<Row> => ({
  label: 'Status',
  key,
  fmt: (v) => <Pill text={v} tone={statusTone(v)} />,
});

export default function DataQuality() {
  const load = useLoad(() => api<Row>('/api/dashboard/data-quality'), []);
  return (
    <Async load={load}>
      {(d) => (
        <>
          <Card title="Checks">
            <Sub>{`Window: last ${int(d.window_days)} days`}</Sub>
            <DataTable
              cols={[{ label: 'Check', key: 'check', fmt: label }, statusCol('status'), { label: 'Count', key: 'count', num: true, fmt: int }]}
              rows={d.by_check}
              empty="No checks in this window."
            />
          </Card>
          <Card title="Issues">
            <DataTable
              cols={[
                { label: 'Checked', key: 'checked_at', fmt: dt },
                { label: 'Check', key: 'check', fmt: label },
                statusCol('status'),
                { label: 'Series', key: 'series_code' },
                { label: 'Detail', get: (r) => issueText(r.detail) },
              ]}
              rows={d.issues}
              empty="No issues in this window."
            />
          </Card>
          <Card title="Ingestion runs">
            <DataTable
              cols={[
                { label: 'Source', key: 'source_code' },
                { label: 'Mode', key: 'mode', fmt: label },
                statusCol('status'),
                { label: 'Started', key: 'started_at', fmt: dt },
                { label: 'Parsed', key: 'parsed_count', num: true, fmt: int },
                { label: 'Inserted', key: 'inserted_count', num: true, fmt: int },
                { label: 'Unchanged', key: 'unchanged_count', num: true, fmt: int },
                { label: 'Revised', key: 'revision_count', num: true, fmt: int },
                { label: 'Conflicts', key: 'conflict_count', num: true, fmt: int },
                { label: 'Error', key: 'error_message' },
              ]}
              rows={d.runs}
              empty="No ingestion runs in this window."
            />
          </Card>
        </>
      )}
    </Async>
  );
}
