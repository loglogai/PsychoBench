"""Shipping-cost estimator: net margin per lane after accessorials.

Net margin per lane = shipping revenue - (carrier cost + accessorials), where
accessorials include fuel surcharge lag, residential delivery, oversize and reweigh fees.
Fuel lag uses the 2-week-old DOE index (carrier contracts reprice biweekly).
"""
from __future__ import annotations

import polars as pl

ACCESSORIAL_COLS = ["fuel_lag", "residential", "oversize", "reweigh"]
OVERSIZE_CAP = 45.0  # per contract, USD


def accessorial_total(df: pl.DataFrame) -> pl.Series:
    over = df["oversize"].fill_null(0.0).clip(upper_bound=OVERSIZE_CAP)
    others = sum(df[c].fill_null(0.0) for c in ACCESSORIAL_COLS if c != "oversize")
    return over + others


def score_lanes(df: pl.DataFrame) -> pl.DataFrame:
    """Return lanes with net margin and a net-negative flag."""
    acc = accessorial_total(df)
    out = df.with_columns((pl.col("ship_rev") - pl.col("carrier_cost") - acc).alias("net_margin"))
    return out.with_columns((pl.col("net_margin") < 0).alias("net_negative"))
