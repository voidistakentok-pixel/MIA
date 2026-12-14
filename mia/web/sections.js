/* Market Intelligence AI: dashboard sections. Each section reads only the API.
 * Blocked areas show the reason the API gives; nothing is estimated or filled in. */
(function () {
  'use strict';

  const M = window.MIA;
  const h = M.h;
  const { api, settle, failed, errorNote, fill, num, int, pct, signed, pval, money, date, dt, label, toMs } = M;
  const { card, sub, table, kpis, notice, pill, qs, lineChart, barChart, gapNotices } = M;
  const S = (def) => M.sections.push(def);

  const ASSET_CLASSES = ['Volatility', 'Rates', 'Credit', 'Commodities', 'FX', 'Macro', 'Positioning', 'Equities', 'Other'];

  /* Heuristic from series codes only. It is a label for filtering, not a licensed classification. */
  function assetClass(code) {
    const c = String(code || '').toUpperCase();
    if (/VIX/.test(c)) return 'Volatility';
    if (/DCOIL|OIL|GOLD|COPPER|NATGAS|DHHNG/.test(c)) return 'Commodities';
    if (/DTWEX|DEXUS|EXCH|FX/.test(c)) return 'FX';
    if (/BAML|OAS|CREDIT|SPREAD/.test(c)) return 'Credit';
    if (/DGS|DFII|DFF|TB3MS|MORTG|YC\.|T10Y|T2Y/.test(c)) return 'Rates';
    if (/CFTC/.test(c)) return 'Positioning';
    if (/EQUITY|SPX|NDX|ETF|PRICE/.test(c)) return 'Equities';
    if (/CPI|PCE|UNRATE|PAYEMS|INDPRO|UMCSENT|GDP|ICSA|BLS|FRED/.test(c)) return 'Macro';
    return 'Other';
  }

  const ASSET_NOTE = 'Asset class is a heuristic label from series codes, not a licensed classification.';

  function fmtAny(v) {
    if (v === null || v === undefined || v === '') return '—';
    if (typeof v === 'number') return Number.isInteger(v) ? int(v) : num(v, Math.abs(v) < 1 ? 4 : 2);
    if (typeof v === 'boolean') return v ? 'yes' : 'no';
    if (Array.isArray(v)) return v.length ? v.map((x) => (typeof x === 'object' ? JSON.stringify(x) : fmtAny(x))).join(', ') : '—';
    if (typeof v === 'object') return JSON.stringify(v);
    return String(v);
  }

  /* Definition list for an object. Keys are labelled, values are shown as stored. */
  function kv(obj, skip) {
    const rows = Object.entries(obj || {}).filter(([k]) => !(skip || []).includes(k));
    if (!rows.length) return M.empty('No details.');
    return h(
      'dl',
      { class: 'kv' },
      rows.map(([k, v]) => h('div', null, h('dt', null, label(k)), h('dd', null, fmtAny(v))))
    );
  }

  /* A series panel: metadata, a line chart and the newest observations. Used by several sections. */
  async function seriesPanel(code, asOf) {
    const d = await api(`/api/dashboard/series/${encodeURIComponent(code)}${qs({ limit: 5000, as_of: asOf })}`);
    const s = d.series;
    const pts = d.points.map((p) => ({ t: toMs(p.obs_date), y: p.value }));
    return [
      card(
        s.name,
        sub(`${s.code} · source ${s.source_code} · unit ${s.unit} · ${s.frequency}`),
        kv({
          availability_rule: s.availability_rule,
          lag_days: s.lag_days,
          total_points: d.total_points,
          returned_points: d.returned_points,
          truncated: d.truncated,
          revised_points: d.revised_points,
          known_as_of: dt(d.as_of),
        }),
        s.description ? sub(s.description) : null
      ),
      card(
        'Value over time',
        lineChart([{ name: s.code, points: pts }], {
          yFmt: (v) => num(v, 2),
          empty: 'No observations are known at this as-of time.',
        })
      ),
      card(
        'Newest observations',
        table(
          [
            { label: 'Obs date', key: 'obs_date', fmt: date },
            { label: 'Value', key: 'value', num: true, fmt: (v) => num(v, 4) },
            { label: 'First available', key: 'first_available', fmt: dt },
            { label: 'Vintage', key: 'vintage', fmt: (v) => v || 'not recorded' },
            { label: 'Revised', key: 'revised', fmt: (v) => (v ? 'yes' : 'no') },
          ],
          d.points.slice(-25).reverse(),
          { empty: 'No observations.' }
        )
      ),
    ];
  }

  /* A detail area that a list can fill when a row is chosen. */
  function detailArea() {
    return h('div', { class: 'stack', 'aria-live': 'polite' }, M.empty('Choose a row to see its detail.'));
  }

  const anomalyCols = [
    { label: 'Series', get: (r) => `${r.name} (${r.code})` },
    { label: 'Latest date', key: 'latest_date', fmt: date },
    { label: 'Latest x', key: 'latest_x', num: true, fmt: (v) => num(v, 3) },
    { label: 'Robust z', key: 'robust_z', num: true, fmt: (v) => num(v, 2) },
    { label: 'Stale days', key: 'stale_days', num: true, fmt: (v) => int(v) },
    { label: 'Flag', get: (r) => (r.flagged ? 'flagged' : 'ok'), fmt: (v) => pill(v, v === 'ok' ? 'good' : 'warn') },
    { label: 'Reason', key: 'reason' },
  ];

  /* ---------- Overview ---------- */
  S({
    id: 'overview',
    group: 'Overview',
    title: 'Global Overview',
    blurb: 'Data freshness, validated findings, blocked areas and attention items. Every figure is read from the API when the view opens.',
    render: (root) =>
      fill(root, async () => {
        const r = await settle({
          status: api('/api/dashboard/status'),
          curve: api('/api/macro/yield-curve/history?limit=750'),
          anomalies: api('/api/dashboard/anomalies'),
          events: api('/api/events/upcoming?days=45'),
          validated: api('/api/autonomous/hypotheses?status=Validated&limit=10'),
          runs: api('/api/autonomous/runs?limit=1'),
        });
        if (failed(r.status)) throw new Error(r.status.__error);
        const st = r.status;
        const c = st.counts;
        const hs = st.hypotheses_by_status || {};
        const out = [
          kpis([
            { label: 'Economic series', value: int(c.economic_series) },
            { label: 'Observations', value: int(c.economic_observations) },
            { label: 'Market events', value: int(c.market_events) },
            { label: 'Equity prices stored', value: int(c.market_prices), note: c.market_prices ? 'rows' : 'blocked: no price source' },
            { label: 'Validated hypotheses', value: int(hs.Validated || 0), note: `of ${int(c.research_hypotheses)} candidates` },
            { label: 'Quality warnings, 7 days', value: int((st.quality_last_7_days || {}).warn || 0) },
          ]),
        ];

        if (!failed(r.curve) && r.curve.rows && r.curve.rows.length) {
          const rows = r.curve.rows.slice().reverse();
          out.push(
            card(
              'Yield-curve spreads (percentage points)',
              lineChart(
                [
                  { name: '10y − 2y', points: rows.map((x) => ({ t: toMs(x.date), y: x['10y_2y'] })) },
                  { name: '10y − 3m', points: rows.map((x) => ({ t: toMs(x.date), y: x['10y_3m'] })) },
                ],
                { yFmt: (v) => num(v, 2), empty: 'No spread history.' }
              ),
              sub('Below zero means the curve is inverted. Computed from the newest known vintage.')
            )
          );
        } else if (failed(r.curve)) {
          out.push(errorNote(r.curve, 'Yield-curve history could not load'));
        }

        if (!failed(r.anomalies)) {
          const flagged = r.anomalies.rows.filter((x) => x.flagged);
          out.push(
            card(
              'Attention: data anomalies',
              sub(
                `${flagged.length} flagged of ${r.anomalies.rows.length} scanned series. Flags are robust z-score ≥ ${r.anomalies.thresholds.anomaly_z} or data older than ${r.anomalies.thresholds.stale_days} days.`
              ),
              table(anomalyCols, flagged, { empty: 'No series is flagged as of the panel end.' })
            )
          );
        }

        if (!failed(r.events)) {
          out.push(
            card(
              'Upcoming events (next 45 days)',
              table(
                [
                  { label: 'When', key: 'occurred_at', fmt: dt },
                  { label: 'Type', key: 'event_type', fmt: label },
                  { label: 'Title', key: 'title' },
                  { label: 'Status', key: 'status', fmt: (v) => pill(v, M.statusTone(v)) },
                ],
                r.events.slice(0, 8),
                { empty: 'No stored events fall in the next 45 days.' }
              )
            )
          );
        }

        if (!failed(r.validated)) {
          out.push(
            card(
              'Validated findings',
              sub('A finding is validated only after it passes the holdout test with the same rules. Failed and inconclusive candidates are kept in Patterns.'),
              table(
                [
                  { label: 'Hypothesis', key: 'hypothesis_key' },
                  { label: 'Lag (days)', key: 'lag_days', num: true, fmt: int },
                  { label: 'Status', key: 'status', fmt: (v) => pill(v, M.statusTone(v)) },
                  { label: 'Reason', key: 'status_reason' },
                ],
                r.validated,
                { empty: 'No validated findings in the latest autonomous run.' }
              )
            )
          );
        }

        const run = !failed(r.runs) && r.runs[0];
        if (run) {
          out.push(
            card(
              'Latest autonomous run',
              kpis([
                { label: 'Candidates', value: int(run.candidate_count) },
                { label: 'Tested', value: int(run.tested_count) },
                { label: 'Validated', value: int(run.validated_count) },
                { label: 'Panel', value: `${date(run.panel_start)} → ${date(run.panel_end)}` },
                { label: 'Holdout from', value: date(run.split_date) },
                { label: 'Data mode', value: label(run.data_mode) },
              ])
            )
          );
        }

        out.push(card('Blocked and missing areas', ...gapNotices(st, '.', 'No gaps reported.', '')));
        return out;
      }),
  });

  /* ---------- Data Explorer ---------- */
  S({
    id: 'explorer',
    group: 'Market data',
    title: 'Data Explorer',
    blurb: 'Search stored economic series and read them as they were known on a chosen date. Listings are looked up in the instrument master.',
    render(root) {
      const q = h('input', { type: 'search', placeholder: 'e.g. VIX, CPI, DGS10', 'aria-label': 'Search series' });
      const asOf = h('input', { type: 'date', 'aria-label': 'View as known on this date (optional)' });
      const results = h('div', { class: 'stack' });
      const detail = detailArea();
      const search = () => {
        const term = q.value.trim();
        return fill(results, async () => {
          const rows = (await api(`/api/dashboard/series${qs({ q: term || undefined })}`)).series;
          return [
            sub(`${rows.length} series match. Select a row to read it.`),
            table(
              [
                { label: 'Code', key: 'code' },
                { label: 'Name', key: 'name' },
                { label: 'Class', get: (x) => assetClass(x.code), fmt: (v) => v },
                { label: 'Source', key: 'source_code' },
                { label: 'Unit', key: 'unit' },
                { label: 'Freq', key: 'frequency' },
                { label: 'Obs', key: 'observations', num: true, fmt: int },
                { label: 'From', key: 'first_obs_date', fmt: date },
                { label: 'To', key: 'last_obs_date', fmt: date },
              ],
              rows,
              {
                empty: 'No stored series match.',
                onRow: (x) => fill(detail, () => seriesPanel(x.code, asOf.value ? `${asOf.value}T23:59:59Z` : undefined)),
              }
            ),
          ];
        });
      };
      const listing = h('input', { type: 'search', placeholder: 'e.g. AAPL', 'aria-label': 'Listing symbol' });
      const listingOut = h('div', { class: 'stack' });
      const form = h(
        'form',
        {
          class: 'toolbar',
          onsubmit: (e) => {
            e.preventDefault();
            search();
          },
        },
        h('label', null, 'Search ', q),
        h('label', null, 'View as known on ', asOf),
        h('button', { type: 'submit', class: 'btn' }, 'Search')
      );
      const lookup = h(
        'form',
        {
          class: 'toolbar',
          onsubmit: (e) => {
            e.preventDefault();
            const sym = listing.value.trim();
            if (!sym) return;
            fill(listingOut, async () => {
              const d = await api(`/api/explorer/listings${qs({ symbol: sym })}`);
              if (!d.listings.length) {
                return notice(
                  'blocked',
                  `No listing for ${sym}`,
                  'The instrument master has no rows, so no listing or price can be shown. See Equity and ETF prices in Overview.'
                );
              }
              return table(
                [
                  { label: 'Symbol', key: 'symbol' },
                  { label: 'Name', key: 'name' },
                  { label: 'Exchange', key: 'exchange' },
                ],
                d.listings
              );
            });
          },
        },
        h('label', null, 'Listing symbol ', listing),
        h('button', { type: 'submit', class: 'btn' }, 'Look up')
      );
      search();
      return [
        card('Economic series', form, results),
        card('Series detail', detail),
        card('Listing lookup', lookup, listingOut),
      ];
    },
  });

  /* ---------- Macro ---------- */
  S({
    id: 'macro',
    group: 'Market data',
    title: 'Macro Overview',
    blurb: 'Latest known macro readings, the Treasury yield curve and revision history. Days behind is measured to the as-of date.',
    render: (root) =>
      fill(root, async () => {
        const r = await settle({
          overview: api('/api/macro/overview'),
          curve: api('/api/macro/yield-curve'),
          hist: api('/api/macro/yield-curve/history?limit=750'),
          rev: api('/api/macro/revisions'),
        });
        const out = [];
        if (failed(r.overview)) out.push(errorNote(r.overview, 'Macro indicators could not load'));
        else
          out.push(
            card(
              'Economic indicators',
              sub('Latest value per series, with change from the previous observation and year-on-year change where a year is available. Vintage status shows whether revisions were recorded.'),
              table(
                [
                  { label: 'Series', get: (x) => `${x.name} (${x.code})` },
                  { label: 'Obs date', key: 'obs_date', fmt: date },
                  { label: 'Value', key: 'value', num: true, fmt: (v) => num(v, 3) },
                  { label: 'Change', key: 'change', num: true, fmt: (v) => signed(v, 3) },
                  { label: 'YoY change', key: 'yoy_change', num: true, fmt: (v) => (v == null ? 'no year-ago value' : signed(v, 3)) },
                  { label: 'Days behind', key: 'days_behind_as_of', num: true, fmt: int },
                  { label: 'Vintage', key: 'vintage_status', fmt: label },
                ],
                r.overview.series,
                { empty: 'No macro series are stored.' }
              )
            )
          );

        if (failed(r.curve)) out.push(errorNote(r.curve, 'Yield curve could not load'));
        else {
          const c = r.curve;
          out.push(
            card(
              `Treasury yield curve on ${date(c.date)}`,
              c.status === 'ok'
                ? table(
                    [
                      { label: 'Tenor', key: 'tenor' },
                      { label: 'Months', key: 'months', num: true, fmt: int },
                      { label: 'Yield %', key: 'value', num: true, fmt: (v) => num(v, 2) },
                    ],
                    c.points,
                    { empty: 'No points.' }
                  )
                : notice('blocked', 'Curve not available', c.status),
              c.missing_tenors && c.missing_tenors.length ? notice('blocked', 'Missing tenors', c.missing_tenors.join(', ')) : null,
              h(
                'div',
                { class: 'grid-2' },
                Object.entries(c.spreads || {}).map(([k, v]) =>
                  h('div', { class: 'mini' }, h('h4', null, `${label(k)} spread`), kv(v))
                )
              )
            )
          );
        }

        if (!failed(r.hist) && r.hist.rows && r.hist.rows.length) {
          const rows = r.hist.rows.slice().reverse();
          out.push(
            card(
              'Spread history (percentage points)',
              lineChart(
                ['10y_2y', '10y_3m', '2y_3m', '30y_10y'].map((k) => ({
                  name: label(k),
                  points: rows.map((x) => ({ t: toMs(x.date), y: x[k] })),
                })),
                { yFmt: (v) => num(v, 2), empty: 'No spread history.' }
              )
            )
          );
        }

        if (failed(r.rev)) out.push(errorNote(r.rev, 'Revision history could not load'));
        else
          out.push(
            card(
              'Revision history',
              sub('Series with recorded vintages. Series without vintages cannot show revisions, and the table says so.'),
              table(
                [
                  { label: 'Series', get: (x) => `${x.name} (${x.code})` },
                  { label: 'Observation dates', key: 'observation_dates', num: true, fmt: int },
                  { label: 'Revised dates', key: 'revised_dates', num: true, fmt: int },
                  { label: 'Max versions', key: 'max_versions', num: true, fmt: int },
                  { label: 'Vintage rows', key: 'vintage_rows', num: true, fmt: int },
                  { label: 'Status', key: 'status', fmt: (v) => pill(v, M.statusTone(v)) },
                ],
                r.rev.series,
                { empty: 'No revision data.' }
              )
            )
          );
        return out;
      }),
  });

  /* ---------- Cross-Asset Relations ---------- */
  S({
    id: 'cross-asset',
    group: 'Relations',
    title: 'Cross-Asset Relations',
    blurb: 'Pair relationships from the latest research run. Blocked pairs state what data is missing.',
    render: (root) =>
      fill(root, async () => {
        const st = await api('/api/dashboard/status');
        const runs = await api('/api/research/runs?limit=1');
        if (!runs.length) return notice('info', 'No research run yet', 'Run the research pipeline to compute pair relationships.');
        const rid = runs[0].run_id;
        const rel = await api(`/api/research/runs/${rid}/relationships?kind=pair`);
        const computed = rel.filter((x) => x.status === 'computed');
        const blocked = rel.filter((x) => x.status !== 'computed');
        return [
          card(
            'Pearson correlation with 95% interval',
            sub(`Run ${rid.slice(0, 8)} · ${computed.length} computed, ${blocked.length} blocked. Lag is in days; correlation is on changes, not levels.`),
            barChart(
              computed.map((x) => ({
                label: x.payload.name || x.relation_key,
                sub: `${label(x.left_code)} vs ${label(x.right_code)} · lag ${x.lag_days}`,
                value: x.correlation,
                lo: x.payload.pearson ? x.payload.pearson.ci_low : null,
                hi: x.payload.pearson ? x.payload.pearson.ci_high : null,
              })),
              { empty: 'No pair was computed in this run.' }
            )
          ),
          card(
            'Computed pairs',
            table(
              [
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
              ],
              computed,
              { empty: 'No computed pairs.' }
            ),
            sub(ASSET_NOTE)
          ),
          card(
            'Blocked pairs',
            ...blocked.map((x) => notice('blocked', x.payload.name || x.relation_key, x.payload.reason || 'Blocked by missing data.')),
            blocked.length ? null : M.empty('No blocked pairs.')
          ),
          card('Data gaps', ...gapNotices(st, 'Equity|Index|Corporate', 'No gaps reported.', '')),
        ];
      }),
  });

  /* ---------- Futures Positioning ---------- */
  S({
    id: 'futures',
    group: 'Markets',
    title: 'Futures Positioning',
    blurb: 'CFTC Traders in Financial Futures positioning series. Futures prices are not stored, so only positioning is shown.',
    render: (root) =>
      fill(root, async () => {
        const st = await api('/api/dashboard/status');
        const rows = (await api('/api/dashboard/series?source=CFTC')).series;
        const detail = detailArea();
        const list = table(
          [
            { label: 'Code', key: 'code' },
            { label: 'Name', key: 'name' },
            { label: 'Obs', key: 'observations', num: true, fmt: int },
            { label: 'To', key: 'last_obs_date', fmt: date },
          ],
          rows,
          {
            empty: 'No CFTC series are stored.',
            onRow: (x) => fill(detail, () => seriesPanel(x.code)),
          }
        );
        return [
          card('Positioning series', sub(`${rows.length} CFTC series. Source: CFTC TFF futures-only report.`), list),
          card('Series detail', detail),
          card('Futures prices', ...gapNotices(st, 'Futures|Derivative', 'Futures prices', 'No futures price source is stored. Only CFTC positioning is shown.')),
        ];
      }),
  });

  /* ---------- Options ---------- */
  S({
    id: 'options',
    group: 'Markets',
    title: 'Options',
    blurb: 'Options data status. No options chain is stored in this release.',
    render: (root) =>
      fill(root, async () => {
        const st = await api('/api/dashboard/status');
        return [
          card('Options data', ...gapNotices(st, 'Option', 'Options chain', 'No options data is stored. Volatility is shown through the VIX series in Cross-Asset Relations and Macro.')),
          card(
            'Volatility proxy in use',
            sub('The VIX close (FRED.VIXCLS) is the only volatility series stored. It is a market-implied S&P 500 measure, not an options-chain analysis.')
          ),
        ];
      }),
  });

  /* ---------- Companies ---------- */
  S({
    id: 'companies',
    group: 'Fundamentals',
    title: 'Company Fundamentals',
    blurb: 'SEC filings by CIK. The API returns CIK identifiers and their stored series; it does not return company names.',
    render(root) {
      const detail = detailArea();
      return fill(root, async () => {
        const d = await api('/api/companies');
        const list = table(
          [
            { label: 'CIK', key: 'cik' },
            { label: 'Stored series', key: 'series', num: true, fmt: int },
          ],
          d.companies,
          {
            empty: 'No companies are stored.',
            onRow: (x) => fill(detail, () => companyPanel(x.cik)),
          }
        );
        return [card('Companies', sub(`${d.count} CIKs with stored filings.`), list), card('Company detail', detail)];
      });
    },
  });

  async function companyPanel(cik) {
    const r = await settle({
      statements: api(`/api/companies/${cik}/statements`),
      valuation: api(`/api/companies/${cik}/valuation`),
      research: api(`/api/companies/${cik}/research`),
    });
    const out = [];
    if (failed(r.statements)) out.push(errorNote(r.statements, 'Statements could not load'));
    else {
      const q = (r.statements.quarterly || []).slice(-8).reverse();
      out.push(
        card(
          `Quarterly statements, CIK ${cik}`,
          table(
            [
              { label: 'Period end', get: (x) => x.end || x.period_end || x.fiscal_period || '—' },
              { label: 'Revenue', get: (x) => money((x.values || {}).revenue) },
              { label: 'Net income', get: (x) => money((x.values || {}).net_income) },
              { label: 'Operating cash flow', get: (x) => money((x.values || {}).operating_cash_flow) },
              { label: 'Assets', get: (x) => money((x.values || {}).assets) },
              { label: 'Equity', get: (x) => money((x.values || {}).equity) },
            ],
            q,
            { empty: 'No quarterly statements stored for this CIK.' }
          ),
          sub('Values in reporting currency units, shown in millions, billions or trillions.')
        )
      );
    }
    if (failed(r.valuation)) out.push(errorNote(r.valuation, 'Valuation could not load'));
    else out.push(card('Valuation', notice(r.valuation.status === 'ok' ? 'info' : 'blocked', label(r.valuation.status), r.valuation.message || r.valuation.reason || 'No valuation is computed. A price series is required.')));
    if (failed(r.research)) out.push(errorNote(r.research, 'Research summary could not load'));
    else out.push(card('Research summary', kv(r.research, ['values'])));
    return out;
  }

  /* ---------- Events ---------- */
  S({
    id: 'events',
    group: 'Events',
    title: 'Event Calendar',
    blurb: 'Stored events with their status and time precision, and an event study on any stored series. Estimated events are excluded unless asked for.',
    render(root) {
      const typeSel = h('select', { 'aria-label': 'Event type' }, h('option', { value: '' }, 'All types'));
      const statusSel = h(
        'select',
        { 'aria-label': 'Event status' },
        ['', 'confirmed', 'scheduled', 'estimated'].map((s) => h('option', { value: s }, s || 'Any status'))
      );
      const out = h('div', { class: 'stack' });
      const run = () =>
        fill(out, async () => {
          const rows = await api(`/api/events${qs({ limit: 500, event_type: typeSel.value || undefined, status: statusSel.value || undefined })}`);
          return table(
            [
              { label: 'When', key: 'occurred_at', fmt: dt },
              { label: 'Type', key: 'event_type', fmt: label },
              { label: 'Title', key: 'title' },
              { label: 'Status', key: 'status', fmt: (v) => pill(v, M.statusTone(v)) },
              { label: 'Precision', key: 'time_precision' },
              { label: 'Source', key: 'source_code' },
            ],
            rows,
            { empty: 'No events match these filters.' }
          );
        });
      typeSel.addEventListener('change', run);
      statusSel.addEventListener('change', run);
      const studyCodes = h('input', { type: 'text', value: 'FRED.VIXCLS', 'aria-label': 'Series codes for the study, comma separated' });
      const studyType = h('input', { type: 'text', value: 'fomc_meeting', 'aria-label': 'Event type for the study' });
      const studyOut = h('div', { class: 'stack' });
      const studyForm = h(
        'form',
        {
          class: 'toolbar',
          onsubmit: (e) => {
            e.preventDefault();
            fill(studyOut, async () => {
              const d = await api(`/api/events/study${qs({ event_type: studyType.value.trim(), codes: studyCodes.value.trim() })}`);
              const rows = Object.entries(d.codes || {}).map(([code, v]) => ({ code, ...v }));
              return [
                sub(`${d.event_days} event days known at ${dt(d.events_known_at)}. Horizon ${d.horizon_days} days; baseline is every other window. Minimum events for a result: ${d.min_events}.`),
                table(
                  [
                    { label: 'Series', key: 'code' },
                    { label: 'Usable events', key: 'events_usable', num: true, fmt: int },
                    { label: 'Sufficient', key: 'sufficient', fmt: (v) => (v ? 'yes' : 'no') },
                    { label: 'Mean change after event', key: 'mean_event_change', num: true, fmt: (v) => (v == null ? 'insufficient events' : num(v, 4)) },
                    { label: 'Mean baseline change', key: 'mean_baseline_change', num: true, fmt: (v) => (v == null ? '—' : num(v, 4)) },
                    { label: 'Difference', key: 'difference', num: true, fmt: (v) => (v == null ? '—' : signed(v, 4)) },
                    { label: 'p', key: 'p_value', num: true, fmt: pval },
                  ],
                  rows,
                  { empty: 'No study results.' }
                ),
              ];
            });
          },
        },
        h('label', null, 'Event type ', studyType),
        h('label', null, 'Series codes ', studyCodes),
        h('button', { type: 'submit', class: 'btn' }, 'Run study')
      );
      api('/api/events?limit=1000')
        .then((rows) => {
          [...new Set(rows.map((x) => x.event_type))].sort().forEach((t) => typeSel.appendChild(h('option', { value: t }, label(t))));
        })
        .catch(() => {});
      run();
      return [
        card('Stored events', h('div', { class: 'toolbar' }, h('label', null, 'Type ', typeSel), h('label', null, 'Status ', statusSel)), out),
        card('Event study', sub('Compares the change in each series after an event with the change over ordinary windows. Results are not shown when there are too few events.'), studyForm, studyOut),
      ];
    },
  });

  /* ---------- Geopolitics ---------- */
  S({
    id: 'geopolitics',
    group: 'Events',
    title: 'Geopolitical Risk',
    blurb: 'Geopolitical event records. Shows only what is stored; no geopolitical feed is connected.',
    render: (root) =>
      fill(root, async () => {
        const st = await api('/api/dashboard/status');
        const rows = await api('/api/events?limit=1000');
        const re = /geopol|conflict|sanction|war|election|treaty|tariff/i;
        const hits = rows.filter((x) => re.test(`${x.event_type} ${x.title} ${x.category || ''}`));
        const types = [...new Set(rows.map((x) => label(x.event_type)))].sort();
        return [
          card(
            'Geopolitical events stored',
            hits.length
              ? table(
                  [
                    { label: 'When', key: 'occurred_at', fmt: dt },
                    { label: 'Title', key: 'title' },
                    { label: 'Status', key: 'status', fmt: (v) => pill(v, M.statusTone(v)) },
                  ],
                  hits
                )
              : notice('blocked', 'No geopolitical events are stored', 'No geopolitical source is connected. Event types present: ' + types.join(', ') + '.')
          ),
          card('Geopolitical risk source', ...gapNotices(st, 'Geopolitical', 'Geopolitical risk', 'No geopolitical source is connected.')),
        ];
      }),
  });

  /* ---------- News ---------- */
  S({
    id: 'news',
    group: 'Events',
    title: 'News Intelligence',
    blurb: 'News is not ingested. This page lists sources and their status so the gap is explicit.',
    render: (root) =>
      fill(root, async () => {
        const st = await api('/api/dashboard/status');
        return [
          card('Source status', table(
            [
              { label: 'Source', get: (x) => `${x.name} (${x.code})` },
              { label: 'Integration', key: 'integration_status', fmt: label },
              { label: 'Licence', key: 'license_status', fmt: label },
              { label: 'Series', key: 'series_count', num: true, fmt: int },
              { label: 'Last run', get: (x) => (x.last_run ? `${x.last_run.status} · ${dt(x.last_run.started_at)}` : 'never') },
            ],
            st.sources
          )),
          card('News feed', ...gapNotices(st, 'News', 'News feed', 'No news source is connected. News intelligence needs a feed whose licence permits this use.')),
        ];
      }),
  });

  /* ---------- Research Runs ---------- */
  S({
    id: 'research',
    group: 'Research',
    title: 'Research Runs',
    blurb: 'Deterministic research runs: the panel used, the pairs tested and the coverage of each run.',
    render(root) {
      const detail = detailArea();
      return fill(root, async () => {
        const runs = await api('/api/research/runs?limit=20');
        const list = table(
          [
            { label: 'Run', key: 'run_id', fmt: (v) => String(v).slice(0, 8) },
            { label: 'Created', key: 'created_at', fmt: dt },
            { label: 'Relationship rows', key: 'relationship_rows', num: true, fmt: int },
          ],
          runs,
          {
            empty: 'No research runs yet.',
            onRow: (x) => fill(detail, () => researchPanel(x.run_id)),
          }
        );
        return [card('Runs', list), card('Run detail', detail)];
      });
    },
  });

  async function researchPanel(rid) {
    const r = await settle({
      run: api(`/api/research/runs/${rid}`),
      rel: api(`/api/research/runs/${rid}/relationships`),
    });
    if (failed(r.run)) return errorNote(r.run, 'Run could not load');
    const run = r.run;
    const panelSeries = Object.entries((run.panel && run.panel.series) || {}).map(([code, v]) => ({ code, ...v }));
    const out = [
      card(
        `Run ${rid.slice(0, 8)}`,
        sub(run.data_mode_note || ''),
        kv({
          started_at: dt(run.started_at),
          finished_at: dt(run.finished_at),
          data_mode: run.data_mode,
          codes_missing: run.codes_missing || [],
          rows_persisted: run.rows_persisted,
          equity_price_assets: run.equity_price_assets,
        })
      ),
      card(
        'Panel series used',
        table(
          [
            { label: 'Series', key: 'code' },
            { label: 'Source', key: 'source_code' },
            { label: 'Freq', key: 'frequency' },
            { label: 'Availability', key: 'availability_rule', fmt: label },
            { label: 'Obs', key: 'observations', num: true, fmt: int },
            { label: 'From', key: 'first_obs_date', fmt: date },
            { label: 'To', key: 'last_obs_date', fmt: date },
          ],
          panelSeries,
          { empty: 'No panel series recorded.' }
        )
      ),
    ];
    if (failed(r.rel)) out.push(errorNote(r.rel, 'Relationships could not load'));
    else {
      const counts = {};
      r.rel.forEach((x) => (counts[x.status] = (counts[x.status] || 0) + 1));
      out.push(card('Relationship coverage', kpis(Object.entries(counts).map(([k, v]) => ({ label: label(k), value: int(v) })))));
    }
    return out;
  }

  M.sectionsReady = true;
  /* Null-safe percentage for table cells. */
  const pc = (v) => (v == null ? null : pct(v, 1));

  function ul(items, empty) {
    const list = (items || []).map((x) => h('li', null, fmtAny(x)));
    return list.length ? h('ul', { class: 'plain' }, list) : M.empty(empty || 'None recorded.');
  }

  function issueText(d) {
    const x = d || {};
    if (x.reason) return x.count != null ? `${x.reason} (${int(x.count)})` : x.reason;
    return Object.keys(x).length ? fmtAny(x) : null;
  }

  /* ---------- Monitoring ---------- */
  S({
    id: 'anomalies',
    group: 'Monitoring',
    title: 'Anomalies and Staleness',
    blurb: 'Robust z-scores of the latest transformed value for each panel series, and how many days each series is behind the panel end.',
    render(root) {
      const detail = detailArea();
      return fill(root, async () => {
        const d = await api('/api/dashboard/anomalies');
        const only = h('input', { type: 'checkbox', id: 'anom-only' });
        const host = h('div', { class: 'stack' });
        const draw = () => {
          const rows = d.rows.filter((r) => !only.checked || r.flagged);
          host.replaceChildren(
            table(anomalyCols, rows, {
              empty: 'No series match this filter.',
              onRow: (x) => fill(detail, () => seriesPanel(x.code)),
            })
          );
        };
        only.addEventListener('change', draw);
        draw();
        return [
          kpis([
            { label: 'Series checked', value: int(d.rows.length) },
            { label: 'Flagged', value: int(d.flagged) },
            { label: 'Panel end', value: date(d.panel_end) },
            { label: 'As of', value: dt(d.as_of) },
          ]),
          card('Thresholds', sub('Values the flags are measured against.'), kv(d.thresholds)),
          card('Series', h('label', { class: 'row' }, only, ' Show flagged only'), host),
          card('Series detail', detail),
        ];
      });
    },
  });

  /* ---------- Research: hypotheses and regimes ---------- */
  const hypCols = [
    { label: 'Rank', key: 'rank', num: true, fmt: int },
    { label: 'Left', key: 'left_code' },
    { label: 'Right', key: 'right_code' },
    { label: 'Lag (days)', key: 'lag_days', num: true, fmt: int },
    { label: 'Status', key: 'status', fmt: (v) => pill(label(v), M.statusTone(v)) },
    { label: 'Reason', key: 'status_reason' },
  ];

  const resultCols = [
    { label: 'Stage', key: 'stage', fmt: label },
    { label: 'n', key: 'n', num: true, fmt: int },
    { label: 'r', key: 'r', num: true, fmt: (v) => signed(v, 3) },
    { label: 'p', key: 'p_value', num: true, fmt: pval },
    { label: 'q', key: 'q_value', num: true, fmt: pval },
    { label: '95% CI', get: (r) => (r.ci_low == null ? null : `${num(r.ci_low, 3)} to ${num(r.ci_high, 3)}`) },
    { label: 'Passed', get: (r) => (r.passed ? 'yes' : 'no'), fmt: (v) => pill(v, v === 'yes' ? 'good' : 'bad') },
  ];

  S({
    id: 'patterns',
    group: 'Research',
    title: 'Hypotheses',
    blurb: 'Autonomous hypotheses from the latest run, each with its pair, lag and status. Validated means the pair passed the controlled holdout test. It is a research finding, not a trading signal.',
    render(root) {
      const detail = detailArea();
      return fill(root, async () => {
        const runs = await api('/api/autonomous/runs?limit=1');
        if (!runs.length) return [notice('info', 'No autonomous run yet', 'Run the autonomous engine to produce hypotheses.')];
        const run = runs[0];
        const sel = h(
          'select',
          { 'aria-label': 'Filter by status' },
          ['', 'Validated', 'Inconclusive', 'Failed'].map((v) => h('option', { value: v }, v || 'All statuses'))
        );
        const host = h('div', { class: 'stack' });
        const load = () =>
          fill(host, async () => {
            const rows = await api(`/api/autonomous/hypotheses${qs({ run_id: run.run_id, status: sel.value, limit: 200 })}`);
            return table(hypCols, rows, {
              empty: 'No hypotheses match this filter.',
              onRow: (x) => fill(detail, () => hypothesisPanel(x.hypothesis_id)),
            });
          });
        sel.addEventListener('change', load);
        load();
        return [
          card(
            'Latest run',
            sub(`Run ${String(run.run_id).slice(0, 8)} · data ${label(run.data_mode)}`),
            kv({
              started_at: dt(run.started_at),
              panel_start: date(run.panel_start),
              panel_end: date(run.panel_end),
              split_date: date(run.split_date),
              holdout_end: date(run.holdout_end),
              candidates: run.candidate_count,
              tested: run.tested_count,
              validated: run.validated_count,
              status_counts: run.status_counts,
              error: run.error,
            })
          ),
          card('Hypotheses', h('label', { class: 'row' }, 'Status ', sel), host),
          card('Hypothesis detail', detail),
        ];
      });
    },
  });

  async function hypothesisPanel(id) {
    const x = await api(`/api/autonomous/hypotheses/${encodeURIComponent(id)}`);
    const p = x.payload || {};
    const e = x.experiment || {};
    const design = e.design || {};
    const scores = x.scores || {};
    return [
      card(
        `${x.left_code} ~ ${x.right_code}, lag ${x.lag_days} day(s)`,
        pill(label(x.status), M.statusTone(x.status)),
        sub(x.status_reason || 'No status reason recorded.'),
        kv({
          hypothesis_key: x.hypothesis_key,
          rank: x.rank,
          rank_score: scores.rank_score,
          novelty: scores.novelty,
          importance: scores.importance,
          testability: scores.testability,
          estimator: design.estimator,
          min_abs_r: design.min_abs_r,
          split_date: design.split_date,
          fdr_threshold: design.fdr_threshold,
          data_hash: e.data_hash,
        })
      ),
      card('Test results', table(resultCols, x.results || [], { empty: 'No test results recorded.' })),
      card(
        'Input series checks',
        table(anomalyCols, p.scan_flags || [], { empty: 'No input checks recorded.' })
      ),
      card('Monitoring', ul(x.monitor_checks, 'No monitor checks recorded.')),
      card(
        'Lifecycle',
        table(
          [
            { label: 'Seq', key: 'seq', num: true, fmt: int },
            { label: 'Status', key: 'status', fmt: (v) => pill(label(v), M.statusTone(v)) },
            { label: 'Reason', key: 'reason' },
            { label: 'Recorded', key: 'created_at', fmt: dt },
          ],
          x.events || [],
          { empty: 'No lifecycle events.' }
        )
      ),
    ];
  }

  S({
    id: 'regimes',
    group: 'Research',
    title: 'Market Regimes',
    blurb: 'Regime labels from the latest research run, one per model per day, with the model probability of the assigned label. Labels describe the state of the stored data; they are not forecasts.',
    render(root) {
      return fill(root, async () => {
        const runs = await api('/api/research/runs?limit=1');
        if (!runs.length) return [notice('info', 'No research run yet', 'Run the research engine to produce regime labels.')];
        const rid = runs[0].run_id;
        const rows = await api(`/api/research/runs/${rid}/regimes`);
        if (!rows.length) return [M.empty('No regime labels in the latest run.')];
        const models = [...new Set(rows.map((r) => r.model_code))].sort();
        const sel = h('select', { 'aria-label': 'Regime model' }, models.map((m) => h('option', { value: m }, m)));
        const host = h('div', { class: 'stack' });
        const draw = () => {
          const mine = rows
            .filter((r) => r.model_code === sel.value)
            .sort((a, b) => (a.obs_date < b.obs_date ? -1 : a.obs_date > b.obs_date ? 1 : 0));
          const counts = new Map();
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
          host.replaceChildren(
            kpis([
              { label: 'Current label', value: label(last.label) },
              { label: 'Probability', value: last.probability == null ? null : pct(last.probability, 1) },
              { label: 'As of', value: date(last.obs_date) },
              { label: 'Days labelled', value: int(mine.length) },
            ]),
            card(
              'Probability of the assigned label',
              lineChart(
                [
                  {
                    name: sel.value,
                    points: mine
                      .filter((r) => r.probability != null)
                      .map((r) => ({ t: toMs(r.obs_date), y: r.probability })),
                  },
                ],
                { yFmt: (v) => pct(v, 0), empty: 'This model stores no probabilities.' }
              )
            ),
            card(
              'Labels',
              table(
                [
                  { label: 'Label', key: 'label', fmt: label },
                  { label: 'Days', key: 'days', num: true, fmt: int },
                  { label: 'Share of days', get: (r) => r.days / mine.length, num: true, fmt: pc },
                  { label: 'Mean probability', get: (r) => (r.probN ? r.probSum / r.probN : null), num: true, fmt: pc },
                ],
                stats,
                { empty: 'No labels.' }
              )
            )
          );
        };
        sel.addEventListener('change', draw);
        draw();
        return [
          card('Model', h('label', { class: 'row' }, 'Model ', sel), sub(`Research run ${String(rid).slice(0, 8)}. Each model is shown separately.`)),
          host,
        ];
      });
    },
  });

  /* ---------- Forecasting ---------- */
  const modelCols = [
    { label: 'Model', key: 'model_code' },
    { label: 'Kind', key: 'kind', fmt: label },
    { label: 'Benchmark', get: (r) => (r.is_benchmark ? 'yes' : 'no') },
    { label: 'Status', key: 'status', fmt: (v) => pill(label(v), M.statusTone(v)) },
    { label: 'Intervals', get: (r) => (r.payload && r.payload.has_intervals ? 'yes' : 'no') },
    {
      label: 'Reasons',
      get: (r) => (r.payload && r.payload.reasons && r.payload.reasons.length ? r.payload.reasons.join('; ') : null),
    },
    { label: 'Description', key: 'description' },
  ];

  S({
    id: 'forecasts',
    group: 'Forecasting',
    title: 'Forecasts',
    blurb: 'Forecast models from the latest run, by target. The chart compares holdout predictions with realised values. Models that failed their gates are listed with the reasons.',
    render(root) {
      return fill(root, async () => {
        const runs = await api('/api/forecasting/runs?limit=1');
        if (!runs.length) return [notice('info', 'No forecasting run yet', 'Run the forecasting engine to produce models.')];
        const rid = runs[0].run_id;
        const r = await settle({
          run: api(`/api/forecasting/runs/${rid}`),
          models: api(`/api/forecasting/runs/${rid}/models`),
        });
        if (failed(r.run)) return [errorNote(r.run, 'Forecasting run could not load')];
        if (failed(r.models)) return [errorNote(r.models, 'Forecast models could not load')];
        const run = r.run;
        const models = r.models;
        const targets = [...new Set(models.map((m) => m.target_code))].sort();
        const tSel = h('select', { 'aria-label': 'Target' }, targets.map((t) => h('option', { value: t }, t)));
        const mSel = h('select', { 'aria-label': 'Model' });
        const tableHost = h('div', { class: 'stack' });
        const chartHost = h('div', { class: 'stack' });
        const modelsFor = () => models.filter((m) => m.target_code === tSel.value);
        const drawChart = () =>
          fill(chartHost, async () => {
            const m = modelsFor().find((x) => x.model_code === mSel.value);
            if (!m) return M.empty('No model is selected.');
            const f = await api(
              `/api/forecasting/runs/${rid}/forecasts${qs({ target: m.target_code, model: m.model_code, split: 'holdout' })}`
            );
            if (!f.length) return M.empty(`No holdout forecasts are stored for ${m.model_code}.`);
            return card(
              `${m.model_code} on ${m.target_code}, holdout`,
              sub(`${int(f.length)} holdout origins. Predictions use only information known at each origin date.`),
              lineChart(
                [
                  { name: 'realised', points: f.map((p) => ({ t: toMs(p.obs_date), y: p.realised })) },
                  { name: 'prediction', points: f.map((p) => ({ t: toMs(p.obs_date), y: p.prediction })) },
                ],
                { yFmt: (v) => num(v, 3), empty: 'No plottable holdout values.' }
              )
            );
          });
        const drawModels = () => {
          const ms = modelsFor();
          mSel.replaceChildren(...ms.map((m) => h('option', { value: m.model_code }, m.model_code)));
          tableHost.replaceChildren(table(modelCols, ms, { empty: 'No models for this target.' }));
          drawChart();
        };
        tSel.addEventListener('change', drawModels);
        mSel.addEventListener('change', drawChart);
        drawModels();
        return [
          card(
            'Run',
            sub(run.data_mode_note || ''),
            kv({
              started_at: dt(run.started_at),
              finished_at: dt(run.finished_at),
              data_mode: run.data_mode,
              availability_rule: run.availability_rule,
              targets: Array.isArray(run.targets) ? `${run.targets.length} target(s)` : run.targets,
              passed: Array.isArray(run.passed)
                ? run.passed.map((p) => `${p.target} · ${p.model}`).join(', ') || 'none'
                : run.passed,
            })
          ),
          card(
            'Targets',
            table(
              [
                { label: 'Target', key: 'target' },
                { label: 'Kind', key: 'kind' },
                { label: 'Horizon (days)', key: 'horizon', num: true, fmt: int },
                { label: 'Status', key: 'status' },
                { label: 'Benchmark', key: 'benchmark' },
                { label: 'Observations', key: 'observations', num: true, fmt: int },
                { label: 'Eligible rows', key: 'eligible_rows', num: true, fmt: int },
              ],
              Array.isArray(run.targets) ? run.targets : [],
              { empty: 'No targets recorded for this run.' }
            )
          ),
          card('Gates', kv(run.gates)),
          card('Multiple testing', kv(run.multiple_testing)),
          card(
            'Models',
            h('div', { class: 'row' }, h('label', null, 'Target ', tSel), h('label', null, 'Model ', mSel)),
            tableHost
          ),
          card('Holdout forecast', chartHost),
        ];
      });
    },
  });

  const evalCols = [
    { label: 'Model', key: 'model_code' },
    { label: 'n', key: 'n', num: true, fmt: int },
    { label: 'MSE', key: 'mse', num: true, fmt: (v) => num(v, 5) },
    { label: 'MAE', key: 'mae', num: true, fmt: (v) => num(v, 5) },
    { label: 'Benchmark MSE', key: 'benchmark_mse', num: true, fmt: (v) => num(v, 5) },
    { label: 'Skill', key: 'skill', num: true, fmt: (v) => signed(v, 3) },
    { label: 'DM p', key: 'dm_p', num: true, fmt: pval },
    { label: 'q (BH)', key: 'q_value', num: true, fmt: pval },
  ];

  S({
    id: 'forecast-accuracy',
    group: 'Forecasting',
    title: 'Forecast Accuracy',
    blurb: 'Holdout scores for each model against its target benchmark. Skill is 1 minus the model MSE divided by the benchmark MSE, so above zero means lower error than the benchmark. The Diebold-Mariano p-value tests whether that difference is distinguishable from noise; q is adjusted for multiple testing.',
    render(root) {
      return fill(root, async () => {
        const runs = await api('/api/forecasting/runs?limit=1');
        if (!runs.length) return [notice('info', 'No forecasting run yet', 'Run the forecasting engine to produce models.')];
        const rid = runs[0].run_id;
        const ev = await api(`/api/forecasting/runs/${rid}/evaluations?split=holdout`);
        if (!ev.length) return [M.empty('No holdout evaluations in the latest run.')];
        const targets = [...new Set(ev.map((e) => e.target_code))].sort();
        const tSel = h('select', { 'aria-label': 'Target' }, targets.map((t) => h('option', { value: t }, t)));
        const host = h('div', { class: 'stack' });
        const sk = (e) => (e.skill == null ? -Infinity : e.skill);
        const draw = () => {
          const rows = ev
            .filter((e) => e.target_code === tSel.value)
            .sort((a, b) => (sk(a) < sk(b) ? 1 : sk(a) > sk(b) ? -1 : 0));
          host.replaceChildren(
            card(
              'Skill against benchmark',
              barChart(rows.map((e) => ({ label: e.model_code, value: e.skill })), {
                label: 'Skill by model',
                fmt: (v) => signed(v, 3),
                empty: 'No skill values for this target.',
              })
            ),
            card('Scores', table(evalCols, rows, { empty: 'No evaluations for this target.' }))
          );
        };
        tSel.addEventListener('change', draw);
        draw();
        return [card('Target', h('label', { class: 'row' }, 'Target ', tSel)), host];
      });
    },
  });

  /* ---------- Agents ---------- */
  function agentRunPanel(run) {
    const rep = run.report || {};
    const body = rep.body || {};
    const trace = run.trace || {};
    const reviews = trace.reviews || [];
    return [
      card(
        'Answer',
        sub(`Run ${String(run.run_id).slice(0, 8)} · ${label(run.status)} · ${int(run.rounds)} round(s) · known at ${dt(run.known_at)}`),
        run.error ? notice('error', 'The run failed', run.error) : null,
        h('pre', { class: 'answer' }, rep.answer || 'No answer was stored.')
      ),
      card(
        'Claims and validation',
        table(
          [
            { label: 'Agent', key: 'agent', fmt: label },
            { label: 'Claim', get: (r) => (r.claim ? r.claim.text : null) },
            { label: 'Confidence', get: (r) => (r.claim ? r.claim.confidence : null), fmt: label },
            { label: 'Verdict', key: 'verdict', fmt: (v) => pill(label(v), v === 'accepted' ? 'good' : v === 'rejected' ? 'bad' : 'warn') },
            { label: 'Reasons', get: (r) => (r.reasons && r.reasons.length ? r.reasons.join('; ') : null) },
          ],
          reviews,
          { empty: 'No claims were reviewed.' }
        )
      ),
      card(
        'Agents',
        table(
          [
            { label: 'Agent', key: 'agent', fmt: label },
            { label: 'Round', key: 'round', num: true, fmt: int },
            { label: 'Status', key: 'status', fmt: (v) => pill(label(v), M.statusTone(v)) },
            { label: 'Claims', key: 'claims', num: true, fmt: int },
            { label: 'Error', key: 'error' },
          ],
          body.agents || [],
          { empty: 'No agent results.' }
        ),
        h('h4', null, 'Gaps'),
        ul(body.gaps, 'No gaps recorded.')
      ),
    ];
  }

  const memCols = [
    { label: 'Question', key: 'question' },
    { label: 'Known at', key: 'known_at', fmt: dt },
    { label: 'Shared terms', key: 'shared_terms', num: true, fmt: int },
  ];

  S({
    id: 'agents',
    group: 'Agents',
    title: 'Agent Desk',
    blurb: 'Ask a question. Agents answer only from stored, dated evidence and list what they could not establish. Each question is saved as a run with its report.',
    render(root) {
      const detail = detailArea();
      const q = h('input', { type: 'text', maxlength: '1000', required: '', 'aria-label': 'Question', placeholder: 'Ask about the stored data' });
      const answer = h('div', { class: 'stack', 'aria-live': 'polite' });
      const askForm = h('form', { class: 'row' }, q, h('button', { type: 'submit' }, 'Ask'));
      askForm.addEventListener('submit', (e) => {
        e.preventDefault();
        const text = q.value.trim();
        if (text.length < 3) {
          answer.replaceChildren(notice('error', 'Question too short', 'Enter at least three characters.'));
          return;
        }
        answer.replaceChildren(sub('Agents are working. A question can take up to two minutes.'));
        fill(answer, async () => {
          const res = await api('/api/agents/ask', { method: 'POST', body: { question: text } });
          return agentRunPanel(await api(`/api/agents/runs/${encodeURIComponent(res.run_id)}`));
        });
      });
      const mq = h('input', { type: 'text', maxlength: '200', 'aria-label': 'Search past answers', placeholder: 'Search past answers (three or more characters)' });
      const mHost = h('div', { class: 'stack' }, M.empty('Search past answers by a term of at least three characters.'));
      const memForm = h('form', { class: 'row' }, mq, h('button', { type: 'submit' }, 'Search'));
      memForm.addEventListener('submit', (e) => {
        e.preventDefault();
        const t = mq.value.trim();
        if (t.length < 3) {
          mHost.replaceChildren(notice('error', 'Search term too short', 'Enter at least three characters.'));
          return;
        }
        fill(mHost, async () => {
          const rows = await api(`/api/agents/memory${qs({ q: t, limit: 20 })}`);
          return table(memCols, rows, {
            empty: 'No past answers match.',
            onRow: (x) =>
              fill(detail, async () => [
                card(
                  x.question,
                  sub(`Known at ${dt(x.known_at)} · ${int(x.shared_terms)} shared term(s)`),
                  h('pre', { class: 'answer' }, x.answer || 'No answer text.'),
                  x.note ? sub(x.note) : null
                ),
              ]),
          });
        });
      });
      return fill(root, async () => {
        const r = await settle({ roster: api('/api/agents/roster'), runs: api('/api/agents/runs?limit=20') });
        const out = [card('Ask the agents', askForm, answer), card('Search past answers', memForm, mHost)];
        if (failed(r.roster)) out.push(errorNote(r.roster, 'Roster could not load'));
        else
          out.push(
            card(
              'Roster',
              table(
                [
                  { label: 'Agent', key: 'name' },
                  { label: 'Responsibility', key: 'responsibility' },
                  { label: 'Reads', key: 'data_access', fmt: fmtAny },
                  { label: 'Tools', key: 'tools', fmt: fmtAny },
                ],
                r.roster,
                { empty: 'No agents are registered.' }
              )
            )
          );
        if (failed(r.runs)) out.push(errorNote(r.runs, 'Runs could not load'));
        else
          out.push(
            card(
              'Recent runs',
              table(
                [
                  { label: 'Question', key: 'question' },
                  { label: 'Started', key: 'started_at', fmt: dt },
                  { label: 'Status', key: 'status', fmt: (v) => pill(label(v), M.statusTone(v)) },
                  { label: 'Rounds', key: 'rounds', num: true, fmt: int },
                ],
                r.runs,
                {
                  empty: 'No runs yet.',
                  onRow: (x) => fill(detail, async () => agentRunPanel(await api(`/api/agents/runs/${encodeURIComponent(x.run_id)}`))),
                }
              )
            )
          );
        out.push(card('Run detail', detail));
        return out;
      });
    },
  });

  /* ---------- Reports ---------- */
  S({
    id: 'reports',
    group: 'Agents',
    title: 'Reports',
    blurb: 'Stored reports from agent questions and runs. Each shows the answer it was given.',
    render(root) {
      const detail = detailArea();
      return fill(root, async () => {
        const d = await api('/api/dashboard/reports?limit=200');
        const kinds = [...new Set(d.reports.map((r) => r.kind))].sort();
        const sel = h(
          'select',
          { 'aria-label': 'Report kind' },
          [h('option', { value: '' }, 'All kinds'), ...kinds.map((k) => h('option', { value: k }, label(k)))]
        );
        const host = h('div', { class: 'stack' });
        const draw = () => {
          const rows = d.reports.filter((r) => !sel.value || r.kind === sel.value);
          host.replaceChildren(
            table(
              [
                { label: 'Created', key: 'created_at', fmt: dt },
                { label: 'Kind', key: 'kind', fmt: label },
                { label: 'Title', key: 'title' },
                { label: 'Run', key: 'run_id', fmt: (v) => (v ? String(v).slice(0, 8) : null) },
              ],
              rows,
              {
                empty: 'No reports match.',
                onRow: (x) =>
                  fill(detail, async () => [
                    card(
                      x.title || 'Report',
                      sub(`${label(x.kind)} · ${dt(x.created_at)}`),
                      h('pre', { class: 'answer' }, x.answer || 'No answer text.')
                    ),
                  ]),
              }
            )
          );
        };
        sel.addEventListener('change', draw);
        draw();
        return [
          card(
            'Reports',
            sub(`${int(d.count)} stored report(s). The list shows up to 200.`),
            h('label', { class: 'row' }, 'Kind ', sel),
            host
          ),
          card('Report', detail),
        ];
      });
    },
  });

  /* ---------- System ---------- */
  S({
    id: 'data-quality',
    group: 'System',
    title: 'Data Quality',
    blurb: 'Quality checks, the issues they raised and recent ingestion runs. Counts are as stored; nothing here is corrected.',
    render(root) {
      return fill(root, async () => {
        const d = await api('/api/dashboard/data-quality');
        return [
          card(
            'Checks',
            sub(`Window: last ${int(d.window_days)} days`),
            table(
              [
                { label: 'Check', key: 'check', fmt: label },
                { label: 'Status', key: 'status', fmt: (v) => pill(label(v), M.statusTone(v)) },
                { label: 'Count', key: 'count', num: true, fmt: int },
              ],
              d.by_check,
              { empty: 'No checks in this window.' }
            )
          ),
          card(
            'Issues',
            table(
              [
                { label: 'Checked', key: 'checked_at', fmt: dt },
                { label: 'Check', key: 'check', fmt: label },
                { label: 'Status', key: 'status', fmt: (v) => pill(label(v), M.statusTone(v)) },
                { label: 'Series', key: 'series_code' },
                { label: 'Detail', get: (r) => issueText(r.detail) },
              ],
              d.issues,
              { empty: 'No issues in this window.' }
            )
          ),
          card(
            'Ingestion runs',
            table(
              [
                { label: 'Source', key: 'source_code' },
                { label: 'Mode', key: 'mode', fmt: label },
                { label: 'Status', key: 'status', fmt: (v) => pill(label(v), M.statusTone(v)) },
                { label: 'Started', key: 'started_at', fmt: dt },
                { label: 'Parsed', key: 'parsed_count', num: true, fmt: int },
                { label: 'Inserted', key: 'inserted_count', num: true, fmt: int },
                { label: 'Unchanged', key: 'unchanged_count', num: true, fmt: int },
                { label: 'Revised', key: 'revision_count', num: true, fmt: int },
                { label: 'Conflicts', key: 'conflict_count', num: true, fmt: int },
                { label: 'Error', key: 'error_message' },
              ],
              d.runs,
              { empty: 'No ingestion runs in this window.' }
            )
          ),
        ];
      });
    },
  });

  const providerCols = [
    { label: 'Provider', key: 'name' },
    { label: 'Integration', key: 'integration_status', fmt: label },
    { label: 'Licence', key: 'license_status', fmt: label },
    { label: 'Credentials', key: 'credentials_present', fmt: (v) => (v ? 'present' : 'absent') },
    { label: 'Base URL', key: 'base_url' },
  ];

  S({
    id: 'settings',
    group: 'System',
    title: 'Settings',
    blurb: 'Configuration in use. Credentials appear only as present or absent; values are never shown.',
    render(root) {
      return fill(root, async () => {
        const s = await api('/api/dashboard/settings');
        return [
          card('Application', kv(s.app)),
          card('Database', kv(s.database)),
          card('Storage', kv({ data_dir: s.data_dir })),
          card('Logging', kv(s.logging)),
          card('Credentials', sub('Presence only. Values are never returned.'), kv(s.credentials)),
          card('Research parameters', kv(s.research_parameters)),
          card('Providers', table(providerCols, s.providers, { empty: 'No providers are registered.' })),
          card('Notes', ul(s.notes, 'No notes.')),
        ];
      });
    },
  });
})();
