"""Source adapters. Importing this package registers every adapter with ``registry``."""

from mia.ingestion.sources import (
    alpaca,
    bls,
    cftc,
    fed,
    fred,
    fred_public,
    goldapi,
    manual,
    sec,
    sec_events,
    treasury,
)

__all__ = [
    "alpaca",
    "bls",
    "cftc",
    "fed",
    "fred",
    "fred_public",
    "goldapi",
    "manual",
    "sec",
    "sec_events",
    "treasury",
]
