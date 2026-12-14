import { api } from '../lib/api';
import { date, int, num, pval, label, type Row } from '../lib/format';
import { useLoad } from '../lib/useLoad';
import { BarChart } from '../components/charts';
import { Card, Sub, Notice, Empty, DataTable, GapNotices, Async, type Col } from '../components/ui';
import { ASSET_NOTE } from './shared';

const pairCols: Col<Row>[] = [
  { label: 'Pair', get: (x) => x.payload.name || x.relation_key },
  { label: 'Left', key: 'left_code' },
  { label: 'Right', key: 'right_code' },
  { label: 'Lag', key: 'lag_days', num: true, fmt: int },
  { label: 'n', key: 'obs_count', num: true, fmt: int },
  { label: 'Window', get: (x) => `${date(x.window_start)} → ${date(x.window_end)}` },
  { label: 'r', key: 'correlation', num: true, fmt: (v) => num(v, 3) },
  { label: '95% CI', get: (x) => (x.payload.pearson ? `${num(x.payload.pearson.ci_low, 3)} to ${num(x.payload.pearson.ci_high, 3)}` : '—') },
  { label: 'p', key: 'p_value', num: true, fmt: pval },
  { label: 'q', key: 'q_value', num: true, fmt: pval },
  { label: 'Verdict', key: 'verdict', fmt: label },
];

export default function CrossAsset() {
  const load = useLoad(async () => {
    const st = await api<Row>('/api/dashboard/status');
    const runs = await api<Row[]>('/api/research/runs?limit=1');
    if (!runs.length) return { st, none: true as const };
    const rid: string = runs[0].run_id;
    const rel = await api<Row[]>(`/api/research/runs/${rid}/relationships?kind=pair`);
    return { st, rid, computed: rel.filter((x) => x.status === 'computed'), blocked: rel.filter((x) => x.status !== 'computed') };
  }, []);
  return (
    <Async load={load}>
      {(d) => {
        if ('none' in d) {
          return <Notice kind="info" title="No research run yet" body="Run the research pipeline to compute pair relationships." />;
        }
        const { rid, computed, blocked, st } = d;
        return (
          <>
            <Card title="Pearson correlation with 95% interval">
              <Sub>
                {`Run ${rid.slice(0, 8)} · ${computed.length} computed, ${blocked.length} blocked. Lag is in days; correlation is on changes, not levels.`}
              </Sub>
              <BarChart
                label="Pearson correlation of computed pairs with 95% interval"
                empty="No pair was computed in this run."
                fmt={(v) => num(v, 3)}
                items={computed.map((x: Row) => ({
                  label: x.payload.name || x.relation_key,
                  sub: `${label(x.left_code)} vs ${label(x.right_code)} · lag ${x.lag_days}`,
                  value: x.correlation,
                  lo: x.payload.pearson ? x.payload.pearson.ci_low : null,
                  hi: x.payload.pearson ? x.payload.pearson.ci_high : null,
                }))}
              />
            </Card>
            <Card title="Computed pairs">
              <DataTable cols={pairCols} rows={computed} empty="No computed pairs." />
              <Sub>{ASSET_NOTE}</Sub>
            </Card>
            <Card title="Blocked pairs">
              {blocked.map((x: Row) => (
                <Notice key={x.relation_key} kind="blocked" title={x.payload.name || x.relation_key} body={x.payload.reason || 'Blocked by missing data.'} />
              ))}
              {blocked.length ? null : <Empty text="No blocked pairs." />}
            </Card>
            <Card title="Data gaps">
              <GapNotices status={st} pattern={/Equity|Index|Corporate/} fallbackTitle="No gaps reported." fallbackBody="" />
            </Card>
          </>
        );
      }}
    </Async>
  );
}
