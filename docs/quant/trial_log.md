# Quant trial log (sealed holdouts 2020–2026)

Protocol: search on validate (2015–2019) only. DSR and RAS charge every trial. The holdout is
read once, and only if `passes_gate` clears (validate Sharpe > 0, DSR ≥ 0.95, RAS > 0).
Costs: 0.125 pt half-spread plus 0.5 bp slippage per side.

| Round | Commit | Family | Trials | Best candidate (validate Sharpe) | Gate |
|---|---|---|---|---|---|
| Daily | `e404800` | daily ridge, HGB, trend200 | 12 | all fail validation | fail |
| 1 | `2415985` | 1m bar mom/rev/ridge | 6 | `mom_16h`, net Sharpe −0.65 | fail |
| 2 | `68f7d36` | session-level mom/rev | 10 | `sess_mom_1d` 0.31 (buy-and-hold 0.74) | DSR fails |
| 3 | `2c13b01` | overnight vs intraday (pre-registered) | 4 (charged 32 total) | `on_after_down` 0.38, DSR 0.341, RAS −0.369 | fail |
| 4 | `a8fcd65` | SPY overnight vs intraday, same 4 candidates on SPY daily | 4 (charged 16 total) | `on_always` 1.17 (buy-and-hold 0.82), DSR 0.405, RAS −0.526 | fail |
| 5 | `743c4d6` | SPY intraday 15m (ARCX 1m, RTH), same 10 candidates | 10 (charged 26 total) | `sess_mom_5d` 0.61 (buy-and-hold −0.02), DSR 0.010, RAS −10.47 (annual) | fail |

Round 3 detail (validate): `on_always` 0.17, `on_after_down` 0.38, `on_after_up` −0.20,
`id_always` −0.14, buy-and-hold 0.74. Gate threshold DSR 0.95; observed 0.341.

Holdout status: **not read**. No sealed file exists for ES.
Spec hash `e118b040d63c347a`.

SPY round 4 (pre-registered before any SPY overnight run): validate 2018–2019 only, daily adjusted
open and close, same four candidates. Costs: 0.01 USD half-spread (one full cent, conservative for a
1-cent quote) plus 0.5 bp slippage per side. DSR charged 12 prior SPY trials plus 4 = 16.
Gate as above. Round 4 result (validate, 503 sessions): `on_always` 1.17, `on_after_down` 0.91,
`on_after_up` 0.75, `id_always` −0.51. DSR 0.405 < 0.95, RAS −0.526. Gate fails; SPY holdout NOT read.

SPY round 5 (pre-registered before any SPY intraday run, 2026-12-17): the 10-candidate intraday
grid from ES rounds 1–2 (`ALL_CANDIDATES`, unchanged), run on SPY 15-minute bars aggregated from
NYSE Arca (ARCX.PILLAR) 1-minute, regular session only (09:30–15:59 ET; 09:30–12:59 on early
closes). Unadjusted prices. Validate window 2018-05-01 to 2019-12-31 (the 1-minute archive starts
2018-05-01, so the validate window is shorter than the 2018–2019 SPY window in the protocol). Holdout
2020–2026. Costs: 0.01 USD half-spread plus 0.5 bp slippage per side. DSR charges 16 prior SPY trials
plus 10 = 26. Volume is single-venue (about 3.6× below consolidated), so the ridge volume feature
uses ARCX volume; the z-score is scale-free but not identical to consolidated. Gate as above.

Round 5 result (validate 2018-05-01 to 2019-12-31, 10,874 15-minute bars). Code commit `1fd5adc`.
Grid Sharpes: `sess_mom_5d` 0.61, `mom_4h` 0.11, `sess_mom_1d` 0.10, `mom_16h` 0.00, `ridge_multi`
0.00, `sess_mom_20d` −0.19, `sess_rev_1d` −0.64, `rev_1h` −1.64, `mom_1h` −1.78, `rev_15m` −3.26.
Buy-and-hold validate Sharpe −0.02 (max drawdown −24%). DSR 0.010 < 0.95 (benchmark Sharpe 0.030 at
26 trials); RAS −0.130 per period. Gate fails; SPY holdout NOT read. Caveat: the validate window is
about 1.6 years, shorter than the protocol's 2018–2019, and volume is single-venue.
