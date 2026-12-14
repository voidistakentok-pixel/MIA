import { useState } from 'react';
import { api } from '../lib/api';
import { int, num, pval, signed, type Row } from '../lib/format';
import { useLoad } from '../lib/useLoad';
import { Card, Empty, Notice, DataTable, Async, type Col } from '../components/ui';
import { BarChart } from '../components/charts';

const evalCols: Col<Row>[] = [
  { label: 'Model', key: 'model_code' },
  { label: 'n', key: 'n', num: true, fmt: int },
  { label: 'MSE', key: 'mse', num: true, fmt: (v) => num(v, 5) },
  { label: 'MAE', key: 'mae', num: true, fmt: (v) => num(v, 5) },
  { label: 'Benchmark MSE', key: 'benchmark_mse', num: true, fmt: (v) => num(v, 5) },
  { label: 'Skill', key: 'skill', num: true, fmt: (v) => signed(v, 3) },
  { label: 'DM p', key: 'dm_p', num: true, fmt: pval },
  { label: 'q (BH)', key: 'q_value', num: true, fmt: pval },
];

const skillOf = (e: Row) => (e.skill == null ? -Infinity : e.skill);

export default function ForecastAccuracy() {
  const [pick, setPick] = useState<string | null>(null);
  const load = useLoad(async () => {
    const runs = await api<Row[]>('/api/forecasting/runs?limit=1');
    if (!runs.length) return null;
    const ev = await api<Row[]>(`/api/forecasting/runs/${runs[0].run_id}/evaluations?split=holdout`);
    return ev;
  }, []);
  return (
    <Async load={load}>
      {(ev) => {
        if (!ev) return <Notice kind="info" title="No forecasting run yet" body="Run the forecasting engine to produce models." />;
        if (!ev.length) return <Empty text="No holdout evaluations in the latest run." />;
        const targets = [...new Set(ev.map((e) => e.target_code as string))].sort();
        const target = pick && targets.includes(pick) ? pick : targets[0];
        const rows = ev.filter((e) => e.target_code === target).sort((a, b) => (skillOf(a) < skillOf(b) ? 1 : skillOf(a) > skillOf(b) ? -1 : 0));
        return (
          <>
            <Card title="Target">
              <label className="row">
                Target{' '}
                <select aria-label="Target" value={target} onChange={(e) => setPick(e.target.value)}>
                  {targets.map((t) => (
                    <option key={t} value={t}>
                      {t}
                    </option>
                  ))}
                </select>
              </label>
            </Card>
            <Card title="Skill against benchmark">
              <BarChart
                label="Skill by model"
                items={rows.map((e) => ({ label: e.model_code, value: e.skill }))}
                fmt={(v) => signed(v, 3)}
                empty="No skill values for this target."
              />
            </Card>
            <Card title="Scores">
              <DataTable cols={evalCols} rows={rows} empty="No evaluations for this target." />
            </Card>
          </>
        );
      }}
    </Async>
  );
}
