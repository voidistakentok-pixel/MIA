import { useState, type FormEvent } from 'react';
import { api, qs } from '../lib/api';
import { date, int, type Row } from '../lib/format';
import { useLoad } from '../lib/useLoad';
import { Card, Sub, DataTable, Async, Empty, Notice, type Col } from '../components/ui';
import { assetClass, SeriesPanel } from './shared';

type Picked = { code: string; asOf?: string };

const resultCols: Col<Row>[] = [
  { label: 'Code', key: 'code' },
  { label: 'Name', key: 'name' },
  { label: 'Class', get: (x) => assetClass(x.code), fmt: (v) => v },
  { label: 'Source', key: 'source_code' },
  { label: 'Unit', key: 'unit' },
  { label: 'Freq', key: 'frequency' },
  { label: 'Obs', key: 'observations', num: true, fmt: int },
  { label: 'From', key: 'first_obs_date', fmt: date },
  { label: 'To', key: 'last_obs_date', fmt: date },
];

function SeriesResults({ q, onPick, asOf }: { q: string; asOf: string; onPick: (p: Picked) => void }) {
  const load = useLoad(async () => (await api<{ series: Row[] }>(`/api/dashboard/series${qs({ q: q || undefined })}`)).series, [q]);
  return (
    <Async load={load}>
      {(rows) => (
        <>
          <Sub>{`${rows.length} series match. Select a row to read it.`}</Sub>
          <DataTable
            cols={resultCols}
            rows={rows}
            empty="No stored series match."
            onRow={(x) => onPick({ code: x.code, asOf: asOf ? `${asOf}T23:59:59Z` : undefined })}
          />
        </>
      )}
    </Async>
  );
}

const listingCols: Col<Row>[] = [
  { label: 'Symbol', key: 'symbol' },
  { label: 'Name', key: 'name' },
  { label: 'Exchange', key: 'exchange' },
];

function ListingResult({ symbol }: { symbol: string }) {
  const load = useLoad(() => api<{ listings: Row[] }>(`/api/explorer/listings${qs({ symbol })}`), [symbol]);
  return (
    <Async load={load}>
      {(d) =>
        d.listings.length ? (
          <DataTable cols={listingCols} rows={d.listings} />
        ) : (
          <Notice
            kind="blocked"
            title={`No listing for ${symbol}`}
            body="The instrument master has no rows, so no listing or price can be shown. See Equity and ETF prices in Overview."
          />
        )
      }
    </Async>
  );
}

export default function Explorer() {
  const [term, setTerm] = useState('');
  const [asOf, setAsOf] = useState('');
  const [search, setSearch] = useState({ q: '', n: 0 });
  const [picked, setPicked] = useState<Picked | null>(null);
  const [listingDraft, setListingDraft] = useState('');
  const [listing, setListing] = useState({ symbol: '', n: 0 });

  const onSearch = (e: FormEvent) => {
    e.preventDefault();
    setSearch((s) => ({ q: term.trim(), n: s.n + 1 }));
  };
  const onLookup = (e: FormEvent) => {
    e.preventDefault();
    const sym = listingDraft.trim();
    if (!sym) return;
    setListing((s) => ({ symbol: sym, n: s.n + 1 }));
  };

  return (
    <>
      <Card title="Economic series">
        <form className="toolbar" onSubmit={onSearch}>
          <label>
            Search{' '}
            <input type="search" placeholder="e.g. VIX, CPI, DGS10" aria-label="Search series" value={term} onChange={(e) => setTerm(e.target.value)} />
          </label>
          <label>
            View as known on{' '}
            <input type="date" aria-label="View as known on this date (optional)" value={asOf} onChange={(e) => setAsOf(e.target.value)} />
          </label>
          <button type="submit" className="btn">
            Search
          </button>
        </form>
        <div className="stack">
          <SeriesResults key={search.n} q={search.q} asOf={asOf} onPick={setPicked} />
        </div>
      </Card>

      <Card title="Series detail">
        <div className="stack" aria-live="polite">
          {picked ? <SeriesPanel key={`${picked.code}|${picked.asOf || ''}`} code={picked.code} asOf={picked.asOf} /> : <Empty text="Choose a row to see its detail." />}
        </div>
      </Card>

      <Card title="Listing lookup">
        <form className="toolbar" onSubmit={onLookup}>
          <label>
            Listing symbol{' '}
            <input type="search" placeholder="e.g. AAPL" aria-label="Listing symbol" value={listingDraft} onChange={(e) => setListingDraft(e.target.value)} />
          </label>
          <button type="submit" className="btn">
            Look up
          </button>
        </form>
        <div className="stack">{listing.symbol ? <ListingResult key={listing.n} symbol={listing.symbol} /> : null}</div>
      </Card>
    </>
  );
}
