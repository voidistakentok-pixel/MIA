"""Purged expanding-window walk-forward forecasting.

Test origins are visited in consecutive blocks. Before each block, every model is refitted on the
rows whose target was realised strictly before the block's first origin (``j + h < first``), so
no training target overlaps the test period. Predictions are made only for rows of the block.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from mia.forecasting.features import Dataset
from mia.forecasting.models import Model


@dataclass(frozen=True)
class WalkConfig:
    block: int
    min_train: int


def config_for(frequency: str) -> WalkConfig:
    """Daily: 63-day blocks after 3 years of training. Monthly: quarterly blocks after 3 years."""
    if frequency == "D":
        return WalkConfig(block=63, min_train=756)
    return WalkConfig(block=12, min_train=36)


def run_walk_forward(ds: Dataset, models: list[Model], cfg: WalkConfig) -> dict[str, np.ndarray]:
    n = len(ds.y)
    preds = {m.code: np.full(n, np.nan) for m in models}
    E = ds.rows()
    if E.size == 0:
        return preds
    h = ds.spec.horizon
    # Number of eligible rows whose target is realised strictly before each candidate origin.
    trained = np.searchsorted(E + h, E, side="left")
    starts = np.flatnonzero(trained >= cfg.min_train)
    if starts.size == 0:
        return preds
    for k in range(int(starts[0]), len(E), cfg.block):
        test = E[k : k + cfg.block]
        train = E[: trained[k]]
        cut = int(E[k])
        for model in models:
            model.fit(ds, train, cut)
            preds[model.code][test] = model.predict(ds, test)
    return preds
