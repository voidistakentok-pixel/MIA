import { useState, type FormEvent } from 'react';
import { api, apiPost, errorText } from '../lib/api';
import { date, dt, fmtAny, int, money, num, pct, signed, type Row } from '../lib/format';
import { useLoad } from '../lib/useLoad';
import { Card, Sub, Notice, ErrorNotice, Kpis, Async, DataTable, Pill, type Col, type Kpi, type Tone } from '../components/ui';

const NOTE =
  'Simulated only. Orders are recorded here and never sent to a broker. Fills use the newest stored closing price, so they are hypothetical and not live prices. Corporate actions are not applied to positions.';

const statusTone = (s: unknown): Tone => (s === 'filled' ? 'good' : s === 'rejected' ? 'bad' : 'neutral');

const orderCols: Col<Row>[] = [
  { label: 'Time', get: (o) => o.created_at, fmt: dt },
  { label: 'Symbol', key: 'symbol' },
  { label: 'Side', key: 'side' },
  { label: 'Quantity', key: 'quantity', num: true, fmt: (v) => num(v, 6) },
  { label: 'Status', key: 'status', fmt: (v) => <Pill text={v} tone={statusTone(v)} /> },
  { label: 'Price', key: 'price', num: true, fmt: money },
  { label: 'Price date', key: 'price_date', fmt: date },
  { label: 'Notional', key: 'notional', num: true, fmt: money },
  { label: 'Fee', key: 'fee', num: true, fmt: money },
  { label: 'Realised P&L', key: 'realized_pnl', num: true, fmt: money },
  { label: 'Reason', key: 'reject_reason', fmt: (v) => v || '—' },
];

const positionCols: Col<Row>[] = [
  { label: 'Symbol', key: 'symbol' },
  { label: 'Quantity', key: 'quantity', num: true, fmt: (v) => num(v, 6) },
  { label: 'Average cost', key: 'avg_cost', num: true, fmt: money },
  { label: 'Price', key: 'price', num: true, fmt: money },
  { label: 'Price date', key: 'price_date', fmt: date },
  { label: 'Market value', key: 'market_value', num: true, fmt: money },
  { label: 'Unrealised P&L', key: 'unrealized_pnl', num: true, fmt: (v) => (v == null ? '—' : signed(v, 2)) },
  { label: 'Weight', key: 'weight', num: true, fmt: (v) => pct(v, 1) },
];

const eventCols: Col<Row>[] = [
  { label: 'Time', get: (e) => e.created_at, fmt: dt },
  { label: 'Event', key: 'kind' },
  { label: 'Detail', key: 'detail', fmt: fmtAny },
];

export default function PaperTrading() {
  const [version, setVersion] = useState(0);
  const [selected, setSelected] = useState<string | null>(null);
  const accounts = useLoad(() => api<{ accounts: Row[] }>('/api/paper/accounts'), [version]);
  const changed = () => setVersion((n) => n + 1);
  return (
    <>
      <Notice kind="warn" title="Paper trading" body={NOTE} />
      <Async load={accounts}>
        {({ accounts: list }) => (
          <>
            <CreateAccount onCreated={(id) => { setSelected(id); changed(); }} />
            {list.length ? (
              <>
                <Card>
                  <div className="row">
                    <label>
                      Account{' '}
                      <select aria-label="Paper account" value={selected ?? list[0].id} onChange={(e) => setSelected(e.target.value)}>
                        {list.map((a) => (
                          <option key={a.id} value={a.id}>
                            {a.name}
                          </option>
                        ))}
                      </select>
                    </label>
                  </div>
                </Card>
                <AccountView key={selected ?? list[0].id} id={selected ?? list[0].id} version={version} onChange={changed} />
              </>
            ) : (
              <Notice kind="info" title="No paper accounts" body="Create an account above to place simulated orders." />
            )}
          </>
        )}
      </Async>
    </>
  );
}

function CreateAccount({ onCreated }: { onCreated: (id: string) => void }) {
  const [name, setName] = useState('');
  const [cash, setCash] = useState('100000');
  const [fee, setFee] = useState('5');
  const [maxPos, setMaxPos] = useState('0.25');
  const [maxDd, setMaxDd] = useState('0.2');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = (ev: FormEvent) => {
    ev.preventDefault();
    setBusy(true);
    setError(null);
    apiPost<Row>('/api/paper/accounts', {
      name,
      starting_cash: Number(cash),
      fee_bps: Number(fee),
      max_position_fraction: Number(maxPos),
      max_drawdown_fraction: Number(maxDd),
    }).then(
      (a) => {
        setBusy(false);
        setName('');
        onCreated(a.id);
      },
      (e) => {
        setBusy(false);
        setError(errorText(e));
      }
    );
  };

  return (
    <Card title="New paper account">
      <form className="row" onSubmit={submit} aria-label="New paper account">
        <label>
          Name{' '}
          <input type="text" required maxLength={80} value={name} onChange={(e) => setName(e.target.value)} />
        </label>
        <label>
          Starting cash{' '}
          <input type="number" min={1} step="any" value={cash} onChange={(e) => setCash(e.target.value)} style={{ width: 120 }} />
        </label>
        <label>
          Fee (bps){' '}
          <input type="number" min={0} max={100} step="any" value={fee} onChange={(e) => setFee(e.target.value)} style={{ width: 80 }} />
        </label>
        <label>
          Max position{' '}
          <input type="number" min={0.01} max={1} step="any" value={maxPos} onChange={(e) => setMaxPos(e.target.value)} style={{ width: 80 }} />
        </label>
        <label>
          Max drawdown{' '}
          <input type="number" min={0.01} max={0.99} step="any" value={maxDd} onChange={(e) => setMaxDd(e.target.value)} style={{ width: 80 }} />
        </label>
        <button className="btn" type="submit" disabled={busy}>
          {busy ? 'Creating…' : 'Create account'}
        </button>
      </form>
      {error ? <ErrorNotice error={error} title="Account not created" /> : null}
      <Sub>Max position is the largest share of equity one holding may reach. Max drawdown is the loss from peak equity at which buying stops.</Sub>
    </Card>
  );
}

function AccountView({ id, version, onChange }: { id: string; version: number; onChange: () => void }) {
  const load = useLoad(() => api<Row>(`/api/paper/accounts/${id}`), [id, version]);
  return (
    <Async load={load}>
      {(a) => <Account a={a} onChange={onChange} />}
    </Async>
  );
}

function Account({ a, onChange }: { a: Row; onChange: () => void }) {
  const [symbol, setSymbol] = useState('');
  const [side, setSide] = useState<'buy' | 'sell'>('buy');
  const [qty, setQty] = useState('1');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [outcome, setOutcome] = useState<Row | null>(null);

  const submitOrder = (ev: FormEvent) => {
    ev.preventDefault();
    setBusy(true);
    setError(null);
    setOutcome(null);
    apiPost<Row>(`/api/paper/accounts/${a.id}/orders`, { symbol: symbol.trim().toUpperCase(), side, quantity: Number(qty) }).then(
      (o) => {
        setBusy(false);
        setOutcome(o);
        onChange();
      },
      (e) => {
        setBusy(false);
        setError(errorText(e));
      }
    );
  };

  const toggleKill = () => {
    setBusy(true);
    setError(null);
    apiPost(`/api/paper/accounts/${a.id}/kill-switch`, { enabled: !a.kill_switch }).then(
      () => {
        setBusy(false);
        onChange();
      },
      (e) => {
        setBusy(false);
        setError(errorText(e));
      }
    );
  };

  const kpis: Kpi[] = [
    { label: 'Equity', value: money(a.equity), note: `starting cash ${money(a.starting_cash)}` },
    { label: 'Cash', value: money(a.cash) },
    { label: 'Realised P&L', value: signed(a.realized_pnl, 2) },
    { label: 'Drawdown', value: pct(a.drawdown), note: `peak equity ${money(a.peak_equity)}` },
    { label: 'Positions', value: int(a.positions) },
    { label: 'Kill switch', value: <Pill text={a.kill_switch ? 'on' : 'off'} tone={a.kill_switch ? 'bad' : 'good'} />, note: a.kill_switch ? 'all orders refused' : 'orders allowed' },
  ];
  const lim = a.limits || {};

  return (
    <>
      <Card title={a.name}>
        <Kpis items={kpis} />
        <Sub>
          Fee {num(lim.fee_bps, 1)} bps. Max position {pct(lim.max_position_fraction, 0)} of equity. Buying stops past a{' '}
          {pct(lim.max_drawdown_fraction, 0)} drawdown from peak. No shorting. Prices older than five days are refused.
        </Sub>
        <div className="row">
          <button className="btn" type="button" onClick={toggleKill} disabled={busy}>
            {a.kill_switch ? 'Turn kill switch off' : 'Turn kill switch on'}
          </button>
        </div>
      </Card>

      <Card title="Place a simulated order">
        <form className="row" onSubmit={submitOrder} aria-label="Simulated order">
          <label>
            Symbol{' '}
            <input type="text" required maxLength={16} value={symbol} onChange={(e) => setSymbol(e.target.value)} style={{ width: 100 }} />
          </label>
          <select aria-label="Side" value={side} onChange={(e) => setSide(e.target.value as 'buy' | 'sell')}>
            <option value="buy">Buy</option>
            <option value="sell">Sell</option>
          </select>
          <label>
            Quantity{' '}
            <input type="number" required min={0.000001} step="any" value={qty} onChange={(e) => setQty(e.target.value)} style={{ width: 110 }} />
          </label>
          <button className="btn" type="submit" disabled={busy}>
            {busy ? 'Recording…' : 'Record order'}
          </button>
        </form>
        {error ? <ErrorNotice error={error} title="Order not recorded" /> : null}
        {outcome ? <OutcomeNotice o={outcome} /> : null}
      </Card>

      <Card title="Positions">
        <DataTable cols={positionCols} rows={a.positions} rowKey={(p) => p.symbol} empty="No open positions." />
      </Card>
      <Card title="Orders">
        <DataTable cols={orderCols} rows={a.orders} rowKey={(o) => o.id} empty="No orders yet." />
        <Sub>Refused orders are kept with their reason, so the record shows what was tried as well as what filled.</Sub>
      </Card>
      <Card title="Audit events">
        <DataTable cols={eventCols} rows={a.events} rowKey={(e, i) => `${e.created_at}-${i}`} empty="No events." />
      </Card>
    </>
  );
}

function OutcomeNotice({ o }: { o: Row }) {
  if (o.status === 'rejected') {
    return <Notice kind="blocked" title={`${o.side} ${o.symbol} refused`} body={o.reject_reason} />;
  }
  return (
    <Notice
      kind="good"
      title={`${o.side} ${num(o.quantity, 6)} ${o.symbol} filled at ${money(o.price)}`}
      body={`Price from ${date(o.price_date)} (${o.price_source}). Fee ${money(o.fee)}. Cash after ${money(o.cash_after)}.`}
    />
  );
}
