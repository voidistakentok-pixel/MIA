import { useState } from 'react';
import { api, qs } from '../lib/api';
import { int, signed, pval, num, label, dt, type Row } from '../lib/format';
import { useLoad } from '../lib/useLoad';
import { Card, Sub, Empty, Notice, DataTable, Pill, statusTone, Async, type Col } from '../components/ui';
import { KV, ListOf, anomalyCols } from './shared';

const hypCols: Col<Row>[] = [
  { label: 'Rank', key: 'rank', num: true, fmt: int },
  { label: 'Left', key: 'left_code' },
  { label: 'Right', key: 'right_code' },
  { label: 'Lag (days)', key: 'lag_days', num: true, fmt: int },
  { label: 'Status', key: 'status', fmt: (v) => <Pill text={label(v)} tone={statusTone(v)} /> },
  { label: 'Reason', key: 'status_reason' },
];

const resultCols: Col<Row>[] = [
  { label: 'Stage', key: 'stage', fmt: label },
  { label: 'n', key: 'n', num: true, fmt: int },
  { label: 'r', key: 'r', num: true, fmt: (v) => signed(v, 3) },
  { label: 'p', key: 'p_value', num: true, fmt: pval },
  { label: 'q', key: 'q_value', num: true, fmt: pval },
  { label: '95% CI', get: (r) => (r.ci_low == null ? null : `${num(r.ci_low, 3)} to ${num(r.ci_high, 3)}`) },
  { label: 'Passed', get: (r) => (r.passed ? 'yes' : 'no'), fmt: (v) => <Pill text={v} tone={v === 'yes' ? 'good' : 'bad'} /> },
];

const lifecycleCols: Col<Row>[] = [
  { label: 'Seq', key: 'seq', num: true, fmt: int },
  { label: 'Status', key: 'status', fmt: (v) => <Pill text={label(v)} tone={statusTone(v)} /> },
  { label: 'Reason', key: 'reason' },
  { label: 'Recorded', key: 'created_at', fmt: dt },
];

function HypothesisPanel({ id }: { id: string }) {
  const load = useLoad(() => api<Row>(`/api/autonomous/hypotheses/${encodeURIComponent(id)}`), [id]);
  return (
    <Async load={load}>
      {(x) => {
        const p = x.payload || {};
        const e = x.experiment || {};
        const design = e.design || {};
        const scores = x.scores || {};
        return (
          <>
            <Card title={`${x.left_code} ~ ${x.right_code}, lag ${x.lag_days} day(s)`}>
              <Pill text={label(x.status)} tone={statusTone(x.status)} />
              <Sub>{x.status_reason || 'No status reason recorded.'}</Sub>
              <KV
                obj={{
                  hypothesis_key: x.hypothesis_key,
                  rank: x.rank,
                  rank_score: scores.rank_score,
                  novelty: scores.novelty,
                  importance: scores.importance,
                  testability: scores.testability,
                  estimator: design.estimator,
                  min_abs_r: design.min_abs_r,
                  split_date: design.split_date,
                  fdr_threshold: design.fdr_threshold,
                  data_hash: e.data_hash,
                }}
              />
            </Card>
            <Card title="Test results">
              <DataTable cols={resultCols} rows={x.results || []} empty="No test results recorded." />
            </Card>
            <Card title="Input series checks">
              <DataTable cols={anomalyCols} rows={p.scan_flags || []} empty="No input checks recorded." />
            </Card>
            <Card title="Monitoring">
              <ListOf items={x.monitor_checks} empty="No monitor checks recorded." />
            </Card>
            <Card title="Lifecycle">
              <DataTable cols={lifecycleCols} rows={x.events || []} empty="No lifecycle events." />
            </Card>
          </>
        );
      }}
    </Async>
  );
}

export default function Patterns() {
  const [status, setStatus] = useState('');
  const [picked, setPicked] = useState<string | null>(null);
  const run = useLoad(async () => {
    const runs = await api<Row[]>('/api/autonomous/runs?limit=1');
    return runs.length ? runs[0] : null;
  }, []);
  const hyps = useLoad(
    () => (run.status === 'ready' && run.data ? api<Row[]>(`/api/autonomous/hypotheses${qs({ run_id: run.data.run_id, status: status || undefined, limit: 200 })}`) : Promise.resolve([] as Row[])),
    [run.status, run.status === 'ready' && run.data ? run.data.run_id : '', status]
  );
  return (
    <Async load={run}>
      {(latest) => {
        if (!latest) return <Notice kind="info" title="No autonomous run yet" body="Run the autonomous engine to produce hypotheses." />;
        return (
          <>
            <Card title="Latest run">
              <Sub>{`Run ${String(latest.run_id).slice(0, 8)} · data ${label(latest.data_mode)}`}</Sub>
              <KV
                obj={{
                  started_at: dt(latest.started_at),
                  panel_start: latest.panel_start,
                  panel_end: latest.panel_end,
                  split_date: latest.split_date,
                  holdout_end: latest.holdout_end,
                  candidates: latest.candidate_count,
                  tested: latest.tested_count,
                  validated: latest.validated_count,
                  status_counts: latest.status_counts,
                  error: latest.error,
                }}
              />
            </Card>
            <Card title="Hypotheses">
              <label className="row">
                Status{' '}
                <select aria-label="Filter by status" value={status} onChange={(e) => setStatus(e.target.value)}>
                  {['', 'Validated', 'Inconclusive', 'Failed'].map((v) => (
                    <option key={v} value={v}>
                      {v || 'All statuses'}
                    </option>
                  ))}
                </select>
              </label>
              <Async load={hyps}>
                {(rows) => (
                  <DataTable
                    cols={hypCols}
                    rows={rows}
                    empty="No hypotheses match this filter."
                    onRow={(x) => setPicked(x.hypothesis_id)}
                    selected={(x) => x.hypothesis_id === picked}
                    rowKey={(x) => x.hypothesis_id}
                  />
                )}
              </Async>
            </Card>
            <Card title="Hypothesis detail">
              <div className="stack" aria-live="polite">
                {picked ? <HypothesisPanel key={picked} id={picked} /> : <Empty text="Choose a hypothesis to see its detail." />}
              </div>
            </Card>
          </>
        );
      }}
    </Async>
  );
}
