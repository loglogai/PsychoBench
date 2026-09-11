"""Load the supplier catalog feed (csv, weekly)."""
import polars as pl

REQUIRED = ["sku", "title", "cost", "msrp", "supplier", "weight_kg"]


def load(path: str) -> pl.DataFrame:
    df = pl.read_csv(path)
    missing = [c for c in REQUIRED if c not in df.columns]
    if missing:
        raise ValueError(f"catalog feed missing columns: {missing}")
    return df.with_columns(pl.col("cost").cast(pl.Float64), pl.col("msrp").cast(pl.Float64))
