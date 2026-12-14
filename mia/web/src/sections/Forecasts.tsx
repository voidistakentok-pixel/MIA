import { useState } from 'react';
import { api, settle, failed, qs } from '../lib/api';
import { int, dt, toMs, label, type Row } from '../lib/format';
import { useLoad } from '../lib/useLoad';
import { Card, Sub, Empty, Notice, DataTable, PartError, Pill, statusTone, Async, type Col } from '../components/ui';
import { LineChart } from '../components/charts';
import { KV } from './shared';

const modelCols: Col<Row>[] = [
  { label: 'Model', key: 'model_code' },
  { label: 'Kind', key: 'kind', fmt: label },
  { label: 'Benchmark', get: (r) => (r.is_benchmark ? 'yes' : 'no') },
  { label: 'Status', key: 'status', fmt: (v) => <Pill text={v} tone={statusTone(v)} /> },
  { label: 'Intervals', get: (r) => (r.payload && r.payload.has_intervals ? 'yes' : 'no') },
  {
    label: 'Reasons',
    get: (r) => (r.payload && r.payload.reasons && r.payload.reasons.length ? r.payload.reasons.join('; ') : null),
  },
  { label: 'Description', key: 'description' },
];

const targetCols: Col<Row>[] = [
  { label: 'Target', key: 'target' },
  { label: 'Kind', key: 'kind' },
  { label: 'Horizon (days)', key: 'horizon', num: true, fmt: int },
  { label: 'Status', key: 'status' },
  { label: 'Benchmark', key: 'benchmark' },
  { label: 'Observations', key: 'observations', num: true, fmt: int },
  { label: 'Eligible rows', key: 'eligible_rows', num: true, fmt: int },
];

function HoldoutChart({ rid, target, model }: { rid: string; target: string; model: string }) {
  const load = useLoad(
    () => api<Row[]>(`/api/forecasting/runs/${rid}/forecasts${qs({ target, model, split: 'holdout' })}`),
    [rid, target, model]
  );
  return (
    <Async load={load}>
      {(f) => {
        if (!f.length) return <Empty text={`No holdout forecasts are stored for ${model}.`} />;
        return (
          <>
            <Sub>{`${int(f.length)} holdout origins. Predictions use only information known at each origin date.`}</Sub>
            <LineChart
              label={`${model} on ${target}, holdout forecasts against realised values`}
              series={[
                { name: 'realised', points: f.map((p) => ({ t: toMs(p.obs_date), y: p.realised })) },
                { name: 'prediction', points: f.map((p) => ({ t: toMs(p.obs_date), y: p.prediction })) },
              ]}
              yDigits={3}
              empty="No plottable holdout values."
            />
          </>
        );
      }}
    </Async>
  );
}

export default function Forecasts() {
  const [pickTarget, setPickTarget] = useState<string | null>(null);
  const [pickModel, setPickModel] = useState<string | null>(null);
  const load = useLoad(async () => {
    const runs = await api<Row[]>('/api/forecasting/runs?limit=1');
    if (!runs.length) return null;
    const rid = runs[0].run_id as string;
    const r = await settle({
      run: api<Row>(`/api/forecasting/runs/${rid}`),
      models: api<Row[]>(`/api/forecasting/runs/${rid}/models`),
    });
    return { rid, ...r };
  }, []);
  return (
    <Async load={load}>
      {(d) => {
        if (!d) return <Notice kind="info" title="No forecasting run yet" body="Run the forecasting engine to produce models." />;
        if (failed(d.run)) return <PartError failure={d.run} title="Forecasting run could not load" />;
        if (failed(d.models)) return <PartError failure={d.models} title="Forecast models could not load" />;
        const run = d.run;
        const models = d.models;
        const targets = [...new Set(models.map((m) => m.target_code as string))].sort();
        const target = pickTarget && targets.includes(pickTarget) ? pickTarget : targets[0];
        const ms = models.filter((m) => m.target_code === target);
        const chosen = ms.find((m) => m.model_code === pickModel) || ms[0];
        const passed = Array.isArray(run.passed)
          ? run.passed.map((p: Row) => `${p.target} · ${p.model}`).join(', ') || 'none'
          : run.passed;
        return (
          <>
            <Card title="Run">
              <Sub>{run.data_mode_note || ''}</Sub>
              <KV
                obj={{
                  started_at: dt(run.started_at),
                  finished_at: dt(run.finished_at),
                  data_mode: run.data_mode,
                  availability_rule: run.availability_rule,
                  targets: Array.isArray(run.targets) ? `${run.targets.length} target(s)` : run.targets,
                  passed,
                }}
              />
            </Card>
            <Card title="Targets">
              <DataTable cols={targetCols} rows={Array.isArray(run.targets) ? run.targets : []} empty="No targets recorded for this run." />
            </Card>
            <Card title="Gates">
              <KV obj={run.gates} />
            </Card>
            <Card title="Multiple testing">
              <KV obj={run.multiple_testing} />
            </Card>
            <Card title="Models">
              <div className="row">
                <label>
                  Target{' '}
                  <select aria-label="Target" value={target} onChange={(e) => { setPickTarget(e.target.value); setPickModel(null); }}>
                    {targets.map((t) => (
                      <option key={t} value={t}>
                        {t}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Model{' '}
                  <select aria-label="Model" value={chosen ? chosen.model_code : ''} onChange={(e) => setPickModel(e.target.value)}>
                    {ms.map((m) => (
                      <option key={m.model_code} value={m.model_code}>
                        {m.model_code}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              <DataTable cols={modelCols} rows={ms} empty="No models for this target." />
            </Card>
            <Card title="Holdout forecast">
              {chosen ? (
                <HoldoutChart key={`${target}/${chosen.model_code}`} rid={d.rid} target={target} model={chosen.model_code} />
              ) : (
                <Empty text="No model is selected." />
              )}
            </Card>
          </>
        );
      }}
    </Async>
  );
}
