import { useState, type FormEvent } from 'react';
import { api, apiPost, errorText, settle, failed, qs } from '../lib/api';
import { int, dt, label, fmtAny, type Row } from '../lib/format';
import { useLoad } from '../lib/useLoad';
import { Card, Sub, Empty, Notice, DataTable, PartError, Pill, statusTone, Async, type Col } from '../components/ui';
import { ListOf } from './shared';

const memCols: Col<Row>[] = [
  { label: 'Question', key: 'question' },
  { label: 'Known at', key: 'known_at', fmt: dt },
  { label: 'Shared terms', key: 'shared_terms', num: true, fmt: int },
];

const rosterCols: Col<Row>[] = [
  { label: 'Agent', key: 'name' },
  { label: 'Responsibility', key: 'responsibility' },
  { label: 'Reads', key: 'data_access', fmt: fmtAny },
  { label: 'Tools', key: 'tools', fmt: fmtAny },
];

const runCols: Col<Row>[] = [
  { label: 'Question', key: 'question' },
  { label: 'Started', key: 'started_at', fmt: dt },
  { label: 'Status', key: 'status', fmt: (v) => <Pill text={v} tone={statusTone(v)} /> },
  { label: 'Rounds', key: 'rounds', num: true, fmt: int },
];

const reviewCols: Col<Row>[] = [
  { label: 'Agent', key: 'agent', fmt: label },
  { label: 'Claim', get: (r) => (r.claim ? r.claim.text : null) },
  { label: 'Confidence', get: (r) => (r.claim ? r.claim.confidence : null), fmt: label },
  { label: 'Verdict', key: 'verdict', fmt: (v) => <Pill text={v} tone={v === 'accepted' ? 'good' : v === 'rejected' ? 'bad' : 'warn'} /> },
  { label: 'Reasons', get: (r) => (r.reasons && r.reasons.length ? r.reasons.join('; ') : null) },
];

const agentCols: Col<Row>[] = [
  { label: 'Agent', key: 'agent', fmt: label },
  { label: 'Round', key: 'round', num: true, fmt: int },
  { label: 'Status', key: 'status', fmt: (v) => <Pill text={v} tone={statusTone(v)} /> },
  { label: 'Claims', key: 'claims', num: true, fmt: int },
  { label: 'Error', key: 'error' },
];

function AgentRun({ run }: { run: Row }) {
  const rep = run.report || {};
  const body = rep.body || {};
  const reviews = (run.trace && run.trace.reviews) || [];
  return (
    <>
      <Card title="Answer">
        <Sub>{`Run ${String(run.run_id).slice(0, 8)} · ${label(run.status)} · ${int(run.rounds)} round(s) · known at ${dt(run.known_at)}`}</Sub>
        {run.error ? <Notice kind="error" title="The run failed" body={run.error} /> : null}
        <pre className="answer">{rep.answer || 'No answer was stored.'}</pre>
      </Card>
      <Card title="Claims and validation">
        <DataTable cols={reviewCols} rows={reviews} empty="No claims were reviewed." />
      </Card>
      <Card title="Agents">
        <DataTable cols={agentCols} rows={body.agents || []} empty="No agent results." />
        <h4>Gaps</h4>
        <ListOf items={body.gaps} empty="No gaps recorded." />
      </Card>
    </>
  );
}

function RunById({ id }: { id: string }) {
  const load = useLoad(() => api<Row>(`/api/agents/runs/${encodeURIComponent(id)}`), [id]);
  return <Async load={load}>{(run) => <AgentRun run={run} />}</Async>;
}

export default function Agents() {
  const [question, setQuestion] = useState('');
  const [askError, setAskError] = useState<{ title: string; body: string } | null>(null);
  const [asking, setAsking] = useState(false);
  const [runId, setRunId] = useState<string | null>(null);
  const [term, setTerm] = useState('');
  const [termError, setTermError] = useState<string | null>(null);
  const [memPick, setMemPick] = useState<Row | null>(null);
  const [runPick, setRunPick] = useState<string | null>(null);

  const memory = useLoad(
    () => (term ? api<Row[]>(`/api/agents/memory${qs({ q: term, limit: 20 })}`) : Promise.resolve([] as Row[])),
    [term]
  );
  const page = useLoad(async () => {
    const r = await settle({ roster: api<Row[]>('/api/agents/roster'), runs: api<Row[]>('/api/agents/runs?limit=20') });
    return r;
  }, []);

  const ask = async (e: FormEvent) => {
    e.preventDefault();
    const text = question.trim();
    if (text.length < 3) {
      setAskError({ title: 'Question too short', body: 'Enter at least three characters.' });
      return;
    }
    setAskError(null);
    setAsking(true);
    try {
      const res = await apiPost<Row>('/api/agents/ask', { question: text });
      setMemPick(null);
      setRunId(res.run_id);
    } catch (err) {
      setAskError({ title: 'The question failed', body: errorText(err) });
    } finally {
      setAsking(false);
    }
  };

  const search = (e: FormEvent) => {
    e.preventDefault();
    const t = term.trim();
    if (t.length < 3) {
      setTermError('Enter at least three characters.');
      return;
    }
    setTermError(null);
    setTerm(t);
  };

  return (
    <>
      <Card title="Ask the agents">
        <form className="row" onSubmit={ask}>
          <input
            type="text"
            maxLength={1000}
            required
            aria-label="Question"
            placeholder="Ask about the stored data"
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
          />
          <button type="submit" disabled={asking}>
            Ask
          </button>
        </form>
        {askError ? <Notice kind="error" title={askError.title} body={askError.body} /> : null}
        <div className="stack" aria-live="polite">
          {asking ? <Sub>Agents are working. A question can take up to two minutes.</Sub> : null}
          {!asking && runId ? <RunById key={runId} id={runId} /> : null}
        </div>
      </Card>

      <Card title="Search past answers">
        <form className="row" onSubmit={search}>
          <input
            type="text"
            maxLength={200}
            aria-label="Search past answers"
            placeholder="Search past answers (three or more characters)"
            value={term}
            onChange={(e) => setTerm(e.target.value)}
          />
          <button type="submit">Search</button>
        </form>
        {termError ? <Notice kind="error" title="Search term too short" body={termError} /> : null}
        {term ? (
          <Async load={memory}>
            {(rows) => (
              <DataTable
                cols={memCols}
                rows={rows}
                empty="No past answers match."
                onRow={(x) => {
                  setMemPick(x);
                  setRunId(null);
                }}
                selected={(x) => x === memPick}
              />
            )}
          </Async>
        ) : (
          <Empty text="Search past answers by a term of at least three characters." />
        )}
      </Card>

      {page.status === 'loading' ? <p className="loading" role="status">Loading…</p> : null}
      {page.status === 'error' ? <Notice kind="error" title="Agents could not load" body={page.error} /> : null}
      {page.status === 'ready' ? (
        <>
          {failed(page.data.roster) ? (
            <PartError failure={page.data.roster} title="Roster could not load" />
          ) : (
            <Card title="Roster">
              <DataTable cols={rosterCols} rows={page.data.roster} empty="No agents are registered." />
            </Card>
          )}
          {failed(page.data.runs) ? (
            <PartError failure={page.data.runs} title="Runs could not load" />
          ) : (
            <Card title="Recent runs">
              <DataTable
                cols={runCols}
                rows={page.data.runs}
                empty="No runs yet."
                onRow={(x) => {
                  setRunPick(x.run_id);
                  setRunId(null);
                  setMemPick(null);
                }}
                selected={(x) => x.run_id === runPick}
                rowKey={(x) => x.run_id}
              />
            </Card>
          )}
        </>
      ) : null}

      <Card title="Run detail">
        <div className="stack" aria-live="polite">
          {memPick ? (
            <Card title={memPick.question}>
              <Sub>{`Known at ${dt(memPick.known_at)} · ${int(memPick.shared_terms)} shared term(s)`}</Sub>
              <pre className="answer">{memPick.answer || 'No answer text.'}</pre>
              {memPick.note ? <Sub>{memPick.note}</Sub> : null}
            </Card>
          ) : runPick ? (
            <RunById key={runPick} id={runPick} />
          ) : (
            <Empty text="Choose a row to see its detail." />
          )}
        </div>
      </Card>
    </>
  );
}
