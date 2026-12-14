"""Source adapters. Importing this package registers every adapter with ``registry``."""

from mia.ingestion.sources import alpaca, bls, cftc, fred, fred_public, manual, sec, treasury

__all__ = ["alpaca", "bls", "cftc", "fred", "fred_public", "manual", "sec", "treasury"]
