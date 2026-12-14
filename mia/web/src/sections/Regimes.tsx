import { useState } from 'react';
import { api } from '../lib/api';
import { int, date, label, pct, toMs, type Row } from '../lib/format';
import { useLoad } from '../lib/useLoad';
import { Card, Sub, Empty, Notice, Kpis, DataTable, Async, type Col } from '../components/ui';
import { LineChart } from '../components/charts';

type Stat = { label: string; days: number; probSum: number; probN: number };

export default function Regimes() {
  const [pick, setPick] = useState<string | null>(null);
  const load = useLoad(async () => {
    const runs = await api<Row[]>('/api/research/runs?limit=1');
    if (!runs.length) return null;
    const rid = runs[0].run_id;
    const rows = await api<Row[]>(`/api/research/runs/${rid}/regimes`);
    return { rid, rows };
  }, []);
  return (
    <Async load={load}>
      {(d) => {
        if (!d) return <Notice kind="info" title="No research run yet" body="Run the research engine to produce regime labels." />;
        if (!d.rows.length) return <Empty text="No regime labels in the latest run." />;
        const models = [...new Set(d.rows.map((r) => r.model_code as string))].sort();
        const model = pick && models.includes(pick) ? pick : models[0];
        const mine = d.rows
          .filter((r) => r.model_code === model)
          .sort((a, b) => (a.obs_date < b.obs_date ? -1 : a.obs_date > b.obs_date ? 1 : 0));
        const counts = new Map<string, Stat>();
        for (const r of mine) {
          const acc = counts.get(r.label) || { label: r.label, days: 0, probSum: 0, probN: 0 };
          acc.days += 1;
          if (r.probability != null) {
            acc.probSum += r.probability;
            acc.probN += 1;
          }
          counts.set(r.label, acc);
        }
        const stats = [...counts.values()].sort((a, b) => b.days - a.days);
        const last = mine[mine.length - 1];
        const shareCols: Col<Stat>[] = [
          { label: 'Label', key: 'label', fmt: label },
          { label: 'Days', key: 'days', num: true, fmt: int },
          { label: 'Share of days', get: (r: Stat) => r.days / mine.length, num: true, fmt: (v) => pct(v, 1) },
          { label: 'Mean probability', get: (r: Stat) => (r.probN ? r.probSum / r.probN : null), num: true, fmt: (v) => pct(v, 1) },
        ];
        return (
          <>
            <Card title="Model">
              <label className="row">
                Model{' '}
                <select aria-label="Regime model" value={model} onChange={(e) => setPick(e.target.value)}>
                  {models.map((m) => (
                    <option key={m} value={m}>
                      {m}
                    </option>
                  ))}
                </select>
              </label>
              <Sub>{`Research run ${String(d.rid).slice(0, 8)}. Each model is shown separately.`}</Sub>
            </Card>
            <Kpis
              items={[
                { label: 'Current label', value: label(last.label) },
                { label: 'Probability', value: last.probability == null ? null : pct(last.probability, 1) },
                { label: 'As of', value: date(last.obs_date) },
                { label: 'Days labelled', value: int(mine.length) },
              ]}
            />
            <Card title="Probability of the assigned label (%)">
              <LineChart
                label="Probability of the assigned label by day"
                series={[
                  {
                    name: model,
                    points: mine
                      .filter((r) => r.probability != null)
                      .map((r) => ({ t: toMs(r.obs_date), y: r.probability * 100 })),
                  },
                ]}
                yDigits={1}
                empty="This model stores no probabilities."
              />
            </Card>
            <Card title="Labels">
              <DataTable cols={shareCols} rows={stats} empty="No labels." />
            </Card>
          </>
        );
      }}
    </Async>
  );
}
