import { useState, type FormEvent } from 'react';
import { api, qs } from '../lib/api';
import { int, num, signed, pval, dt, label, type Row } from '../lib/format';
import { useLoad } from '../lib/useLoad';
import { Card, Sub, DataTable, Async, Pill, statusTone, type Col } from '../components/ui';

const STATUSES = ['', 'confirmed', 'scheduled', 'estimated'];

const eventCols: Col<Row>[] = [
  { label: 'When', key: 'occurred_at', fmt: dt },
  { label: 'Type', key: 'event_type', fmt: label },
  { label: 'Title', key: 'title' },
  { label: 'Status', key: 'status', fmt: (v) => <Pill text={v} tone={statusTone(v)} /> },
  { label: 'Precision', key: 'time_precision' },
  { label: 'Source', key: 'source_code' },
];

const studyCols: Col<Row>[] = [
  { label: 'Series', key: 'code' },
  { label: 'Usable events', key: 'events_usable', num: true, fmt: int },
  { label: 'Sufficient', key: 'sufficient', fmt: (v) => (v ? 'yes' : 'no') },
  { label: 'Mean change after event', key: 'mean_event_change', num: true, fmt: (v) => (v == null ? 'insufficient events' : num(v, 4)) },
  { label: 'Mean baseline change', key: 'mean_baseline_change', num: true, fmt: (v) => (v == null ? '—' : num(v, 4)) },
  { label: 'Difference', key: 'difference', num: true, fmt: (v) => (v == null ? '—' : signed(v, 4)) },
  { label: 'p', key: 'p_value', num: true, fmt: pval },
];

function Study({ eventType, codes }: { eventType: string; codes: string }) {
  const load = useLoad(async () => {
    const d = await api<Row>(`/api/events/study${qs({ event_type: eventType, codes })}`);
    const rows = Object.entries(d.codes || {}).map(([code, v]) => ({ code, ...(v as Row) }));
    return { d, rows };
  }, [eventType, codes]);
  return (
    <Async load={load}>
      {({ d, rows }) => (
        <>
          <Sub>{`${d.event_days} event days known at ${dt(d.events_known_at)}. Horizon ${d.horizon_days} days; baseline is every other window. Minimum events for a result: ${d.min_events}.`}</Sub>
          <DataTable cols={studyCols} rows={rows} empty="No study results." />
        </>
      )}
    </Async>
  );
}

export default function Events() {
  const [type, setType] = useState('');
  const [status, setStatus] = useState('');
  const [studyType, setStudyType] = useState('fomc_meeting');
  const [studyCodes, setStudyCodes] = useState('FRED.VIXCLS');
  const [submitted, setSubmitted] = useState<{ eventType: string; codes: string } | null>(null);

  const types = useLoad(
    () => api<Row[]>('/api/events?limit=1000').then((rows) => [...new Set(rows.map((x) => x.event_type as string))].sort()).catch(() => [] as string[]),
    []
  );
  const list = useLoad(
    () => api<Row[]>(`/api/events${qs({ limit: 500, event_type: type || undefined, status: status || undefined })}`),
    [type, status]
  );

  const onStudy = (e: FormEvent) => {
    e.preventDefault();
    setSubmitted({ eventType: studyType.trim(), codes: studyCodes.trim() });
  };

  return (
    <>
      <Card title="Stored events">
        <div className="toolbar">
          <label>
            Type{' '}
            <select aria-label="Event type" value={type} onChange={(e) => setType(e.target.value)}>
              <option value="">All types</option>
              {types.status === 'ready' &&
                types.data.map((t) => (
                  <option key={t} value={t}>
                    {label(t)}
                  </option>
                ))}
            </select>
          </label>
          <label>
            Status{' '}
            <select aria-label="Event status" value={status} onChange={(e) => setStatus(e.target.value)}>
              {STATUSES.map((s) => (
                <option key={s} value={s}>
                  {s || 'Any status'}
                </option>
              ))}
            </select>
          </label>
        </div>
        <Async load={list}>{(rows) => <DataTable cols={eventCols} rows={rows} empty="No events match these filters." />}</Async>
      </Card>

      <Card title="Event study">
        <Sub>Compares the change in each series after an event with the change over ordinary windows. Results are not shown when there are too few events.</Sub>
        <form className="toolbar" onSubmit={onStudy}>
          <label>
            Event type{' '}
            <input type="text" value={studyType} aria-label="Event type for the study" onChange={(e) => setStudyType(e.target.value)} />
          </label>
          <label>
            Series codes{' '}
            <input type="text" value={studyCodes} aria-label="Series codes for the study, comma separated" onChange={(e) => setStudyCodes(e.target.value)} />
          </label>
          <button type="submit" className="btn">
            Run study
          </button>
        </form>
        <div className="stack" aria-live="polite">
          {submitted ? <Study key={`${submitted.eventType}|${submitted.codes}`} eventType={submitted.eventType} codes={submitted.codes} /> : null}
        </div>
      </Card>
    </>
  );
}
