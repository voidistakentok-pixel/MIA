import math
from datetime import date

import polars as pl

from mia.research.cross_asset import PAIRS, _leg

GOLD = next(p for p in PAIRS if p.key == "gold_vs_real_rates")


def test_gold_leg_drops_weekend_carry_forward_rows():
    # GoldAPI repeats Friday's price on Saturday and Sunday; those rows must not reach the returns.
    frame = pl.DataFrame(
        {
            "obs_date": [
                date(2024, 8, 16),
                date(2024, 8, 17),
                date(2024, 8, 18),
                date(2024, 8, 19),
            ],
            GOLD.left: [2462.15, 2462.15, 2462.15, 2500.05],
        }
    )
    leg = _leg(frame, GOLD.left, GOLD.transform, GOLD.weekdays_only)
    # Only Monday's return remains, measured from Friday's close, not from a zero-return weekend.
    assert leg["date"].to_list() == [date(2024, 8, 19)]
    assert math.isclose(leg["x"][0], math.log(2500.05 / 2462.15))
