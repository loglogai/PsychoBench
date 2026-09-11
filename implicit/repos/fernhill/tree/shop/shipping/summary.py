from __future__ import annotations

import polars as pl


def summary_table(scored: pl.DataFrame) -> pl.DataFrame:
    """Per-region summary with a totals row (was off by one row before 2.4)."""
    by_region = scored.group_by("region").agg(
        pl.len().alias("lanes"),
        pl.col("net_negative").sum().alias("net_negative_lanes"),
        pl.col("net_margin").sum().alias("net_margin"),
    )
    total = by_region.select(
        pl.lit("TOTAL").alias("region"),
        pl.col("lanes").sum(), pl.col("net_negative_lanes").sum(), pl.col("net_margin").sum(),
    )
    return pl.concat([by_region.sort("region"), total])
