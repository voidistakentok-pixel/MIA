# ES trial log (sealed holdout 2020–2026)

Protocol: search on validate (2015–2019) only. DSR and RAS charge every trial. The holdout is
read once, and only if `passes_gate` clears (validate Sharpe > 0, DSR ≥ 0.95, RAS > 0).
Costs: 0.125 pt half-spread plus 0.5 bp slippage per side.

| Round | Commit | Family | Trials | Best candidate (validate Sharpe) | Gate |
|---|---|---|---|---|---|
| Daily | `e404800` | daily ridge, HGB, trend200 | 12 | all fail validation | fail |
| 1 | `2415985` | 1m bar mom/rev/ridge | 6 | `mom_16h`, net Sharpe −0.65 | fail |
| 2 | `68f7d36` | session-level mom/rev | 10 | `sess_mom_1d` 0.31 (buy-and-hold 0.74) | DSR fails |
| 3 | `2c13b01` | overnight vs intraday (pre-registered) | 4 (charged 32 total) | `on_after_down` 0.38, DSR 0.341, RAS −0.369 | fail |

Round 3 detail (validate): `on_always` 0.17, `on_after_down` 0.38, `on_after_up` −0.20,
`id_always` −0.14, buy-and-hold 0.74. Gate threshold DSR 0.95; observed 0.341.

Holdout status: **not read**. No sealed file exists for ES.
Spec hash `e118b040d63c347a`.
