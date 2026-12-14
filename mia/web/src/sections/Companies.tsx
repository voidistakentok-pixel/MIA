import { useState } from 'react';
import { api, settle, failed } from '../lib/api';
import { int, money, label, type Row } from '../lib/format';
import { useLoad } from '../lib/useLoad';
import { Card, Sub, Notice, Empty, DataTable, PartError, Async, type Col } from '../components/ui';
import { KV } from './shared';

const listCols: Col<Row>[] = [
  { label: 'CIK', key: 'cik' },
  { label: 'Stored series', key: 'series', num: true, fmt: int },
];

const valueOf = (x: Row, k: string) => money((x.values || {})[k]);

const quarterCols: Col<Row>[] = [
  { label: 'Period end', get: (x) => x.end || x.period_end || x.fiscal_period || '—' },
  { label: 'Revenue', get: (x) => valueOf(x, 'revenue') },
  { label: 'Net income', get: (x) => valueOf(x, 'net_income') },
  { label: 'Operating cash flow', get: (x) => valueOf(x, 'operating_cash_flow') },
  { label: 'Assets', get: (x) => valueOf(x, 'assets') },
  { label: 'Equity', get: (x) => valueOf(x, 'equity') },
];

function CompanyPanel({ cik }: { cik: string }) {
  const load = useLoad(
    () =>
      settle({
        statements: api<Row>(`/api/companies/${cik}/statements`),
        valuation: api<Row>(`/api/companies/${cik}/valuation`),
        research: api<Row>(`/api/companies/${cik}/research`),
      }),
    [cik]
  );
  return (
    <Async load={load}>
      {(r) => (
        <>
          {failed(r.statements) ? (
            <PartError failure={r.statements} title="Statements could not load" />
          ) : (
            <Card title={`Quarterly statements, CIK ${cik}`}>
              <DataTable cols={quarterCols} rows={(r.statements.quarterly || []).slice(-8).reverse()} empty="No quarterly statements stored for this CIK." />
              <Sub>Values in reporting currency units, shown in millions, billions or trillions.</Sub>
            </Card>
          )}
          {failed(r.valuation) ? (
            <PartError failure={r.valuation} title="Valuation could not load" />
          ) : (
            <Card title="Valuation">
              <Notice
                kind={r.valuation.status === 'ok' ? 'info' : 'blocked'}
                title={label(r.valuation.status)}
                body={r.valuation.message || r.valuation.reason || 'No valuation is computed. A price series is required.'}
              />
            </Card>
          )}
          {failed(r.research) ? (
            <PartError failure={r.research} title="Research summary could not load" />
          ) : (
            <Card title="Research summary">
              <KV obj={r.research} skip={['values']} />
            </Card>
          )}
        </>
      )}
    </Async>
  );
}

export default function Companies() {
  const [picked, setPicked] = useState<string | null>(null);
  const load = useLoad(() => api<{ companies: Row[]; count: number }>('/api/companies'), []);
  return (
    <Async load={load}>
      {(d) => (
        <>
          <Card title="Companies">
            <Sub>{`${d.count} CIKs with stored filings.`}</Sub>
            <DataTable
              cols={listCols}
              rows={d.companies}
              empty="No companies are stored."
              onRow={(x) => setPicked(x.cik)}
              selected={(x) => x.cik === picked}
              rowKey={(x) => x.cik}
            />
          </Card>
          <Card title="Company detail">
            <div className="stack" aria-live="polite">
              {picked ? <CompanyPanel key={picked} cik={picked} /> : <Empty text="Choose a company to see its detail." />}
            </div>
          </Card>
        </>
      )}
    </Async>
  );
}
