# Data providers

Each provider has its own adapter (Phase 2 onward) and a row in `data_source_registry`. No provider has been
called yet. Nothing here is a confirmed licence. Every "verify" item must be checked against the provider's
current terms before integration. No subscription has been purchased, and none is assumed.

Integration rule: a provider is marked `implemented` only after its adapter passes tests on recorded fixtures.
Providers without credentials are added as `planned` and documented here. Credentials go in `.env.example`,
never into code.

| # | Provider | Used for | Docs | Credentials | Licence / redistribution | Status |
|---|---|---|---|---|---|---|
| 1 | SEC EDGAR | Filings, company facts, financial statements, CIK mapping | https://www.sec.gov/edgar/sec-api-documentation | None. Requires a descriptive User-Agent (contact email) | US government work. Fair-access rate limit (≈10 req/s, verify). Verify terms | planned (Phase 2) |
| 2 | FRED | US and some international macro series | https://fred.stlouisfed.org/docs/api/fred/ | `MIA_FRED_API_KEY` (free account, not provided) | Series-level rights vary. Verify per series | planned (Phase 2) |
| 3 | ALFRED | Vintage (revised) macro observations, point-in-time history | https://fred.stlouisfed.org/docs/api/fred/ (ALFRED endpoints) | Same as FRED | Same as FRED. Verify | planned (Phase 2) |
| 4 | Alpaca | US equity and ETF bars and quotes (market data only, no order endpoints used) | https://docs.alpaca.markets/ | `MIA_ALPACA_KEY_ID`, `MIA_ALPACA_SECRET_KEY` (not provided) | Free tier has limited history and feed coverage. Verify depth from 2000 and redistribution | planned (Phase 2) |
| 5 | Nasdaq Data Link | Premium and free datasets (futures, some equity history) | https://data.nasdaq.com/ | `MIA_NASDAQ_DATA_LINK_API_KEY` (not provided) | Per dataset. Many are paid. Verify | planned (Phase 2) |
| 6 | CFTC | Commitments of Traders reports (positioning) | https://www.cftc.gov/MarketReports/CommitmentsofTraders/index.htm | None | US government work. Verify report-format changes | planned (Phase 2) |
| 7 | US Treasury Fiscal Data | Treasury yields, debt, interest rates, auction data | https://fiscaldata.treasury.gov/ | None | US government work. Verify API limits | planned (Phase 2) |
| 8 | OCC | Options volume, open interest and listed-contract data | https://www.theocc.com/ | To verify. Free public statistics only, no API assumed | Verify whether any bulk data is redistributable | planned (Phase 3) |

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
