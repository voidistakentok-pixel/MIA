# Data providers

Each provider has an adapter in `mia/ingestion/sources/` and a row in `data_source_registry`. `_sync_registry`
in `mia/cli.py` writes the rows from the adapters. Nothing here is a confirmed licence.
Every "verify" item must be checked against the provider's current terms before commercial use.
No subscription has been purchased, and none is assumed.

Status meanings:
- `implemented`: the adapter exists and passes tests on recorded fixtures.
- **Run live** means `ingestion_runs` holds a succeeded live run for the source (checked at the time of writing).
- **Not run live** means no live run is recorded. The reason is in the row: a missing credential, or no data loaded yet.

Credentials go in `.env.example`, never into code. Public sources need no key.

| # | Provider (registry code) | Used for | Docs | Credentials | Licence / redistribution | Status |
|---|---|---|---|---|---|---|
| 1 | SEC EDGAR XBRL (`SEC`) | Company facts, curated us-gaap concepts | https://www.sec.gov/edgar/sec-api-documentation | None. Requires a descriptive User-Agent | US government work. Fair-access rate limit (about 10 req/s, verify) | implemented. Run live |
| 2 | SEC EDGAR 8-K (`SEC_8K`) | Current reports and earnings-date estimates | same as above | None. User-Agent required | As above | implemented. Not run live (no 8-K events stored yet) |
| 3 | FRED (`FRED`) | US and some international macro series, with ALFRED vintages | https://fred.stlouisfed.org/docs/api/fred/ | `MIA_FRED_API_KEY` (free account, not provided) | Series-level rights vary. Verify per series | implemented. Run live. Keyed series (`DEFAULT_SERIES`): DGS2, DGS10, DFF, T10YIE, DFII10, CPIAUCSL, UNRATE. Vintages are fetched in windows under FRED's 2,000-vintage limit. The CLI default window is 365 days, so use `--start 1990-01-01` for history |
| 4 | FRED public CSV (`FRED_CSV`) | Market-level series without a key | https://fred.stlouisfed.org/ | None | As above. Publication lag is assumed, not published | implemented. Run live |
| 5 | Alpaca (`ALPACA`) | US equity daily bars, IEX feed, raw prices. Market data only, no order endpoints | https://docs.alpaca.markets/ | `MIA_ALPACA_KEY_ID`, `MIA_ALPACA_SECRET_KEY` (not provided) | Free tier has limited history and feed coverage. Verify depth and redistribution | implemented. Run live for SPY, AAPL, MSFT (K9). Credentials authenticate (K16 closed). Keys were pasted in chat and must be rotated (K5) |
| 6 | CFTC TFF (`CFTC`) | Traders in Financial Futures positioning (futures only) | https://www.cftc.gov/MarketReports/CommitmentsofTraders/index.htm | None | US government work. Yearly files `fut_fin_txt_YYYY.zip` | implemented. Run live |
| 7 | US Treasury Fiscal Data (`UST`) | Daily par yield curve rates | https://home.treasury.gov/ | None | US government work. Verify API limits | implemented. Run live |
| 8 | BLS Public Data API v2 (`BLS`) | Official statistical series | https://www.bls.gov/developers/ | Optional registration key | US government work. Verify API limits | implemented. Run live |
| 9 | Federal Reserve FOMC calendar (`FED_FOMC`) | Meeting dates | https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm | None | US government work | implemented. Run live |
| 10 | Federal Reserve press releases (`FED_PRESS`) | Yearly announcement list, used for event timestamps | https://www.federalreserve.gov/newsevents/pressreleases.htm | None | US government work | implemented. Run live |
| 11 | User CSV: prices, corporate actions, index membership (`MANUAL_PRICES`, `MANUAL_ACTIONS`, `MANUAL_MEMBERSHIP`) | Operator-supplied data | n/a | None | Depends on the source the operator uses (`unknown` in the registry) | implemented. Not run (no CSV supplied) |
| 12 | Nasdaq Data Link | Premium and free datasets | https://data.nasdaq.com/ | `MIA_NASDAQ_DATA_LINK_API_KEY` (not provided) | Per dataset. Many are paid. Verify | **not integrated**. No adapter or registry row |
| 13 | OCC | Options volume, open interest | https://www.theocc.com/ | To verify. No API assumed | Verify whether any bulk data is redistributable | **not integrated**. No adapter or registry row |
| 14 | GoldAPI (`GOLDAPI`) | Daily spot gold, XAU/USD (`GOLDAPI.XAU_USD`) | https://www.goldapi.io/ | `MIA_GOLDAPI_KEY` (in `.env`, git-ignored) | Plan-dependent terms. Free plan has a monthly request quota. Verify the licence and redistribution before commercial use | implemented. Run live: 2016-01-01 to 2026-12-11, 3,998 observations. Explicit targets only (`--targets XAU/USD`), so the unattended scheduler never calls it. Each call covers up to 90 days. About 90 of 150 monthly requests were used by the first backfill, which ran twice (K17) |

The registry holds 14 codes. Rows 1 to 11 and row 14 cover them (row 11 covers the three `MANUAL_*` codes).
Rows 12 and 13 are not in the registry. Ingestion calls only the registered sources.

## Investigation list (not integrated; evaluation required)

The directive asks for licensed historical sources for the following. No vendor has been evaluated yet, and
no purchase is proposed before a written evaluation under the criteria below.

- US equities from 2000 and delisted equities (survivorship-bias-free universe)
- International exchanges
- Historical options data
- Futures contracts and continuous roll data
- Historical FX
- Bond market data (government and corporate)
- Financial news archives
- Historical analyst estimates

Evaluation criteria: historical depth, data quality, coverage, API reliability, licence, price, rate limits and
redistribution rights. The report must be written before any purchase is recommended.

## Coverage gaps to expect

- SEC EDGAR fundamentals start around 2009 for XBRL data. Earlier filings are text and need parsing. Verify.
- Free market-price sources rarely provide delisted securities or point-in-time index membership.
- OCC and CFTC data are not tick-level and do not give complete option chains.
- Free news sources do not cover 2000-era history.

These gaps are shown in data coverage reports and never filled with synthetic values.
