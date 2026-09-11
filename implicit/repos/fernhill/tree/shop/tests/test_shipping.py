import polars as pl

from shop.shipping.estimator import OVERSIZE_CAP, accessorial_total, score_lanes


def test_net_negative_flag():
    df = pl.DataFrame({
        "lane": ["CHI-DET", "CHI-MSP"], "ship_rev": [12.0, 9.0], "carrier_cost": [10.0, 9.5],
        "fuel_lag": [0.5, 0.2], "residential": [1.0, 0.0], "oversize": [0.8, 0.0], "reweigh": [0.0, 0.0],
    })
    assert score_lanes(df)["net_negative"].to_list() == [True, True]


def test_oversize_capped():
    df = pl.DataFrame({"fuel_lag": [0.0], "residential": [0.0], "oversize": [90.0], "reweigh": [0.0]})
    assert accessorial_total(df)[0] == OVERSIZE_CAP


def test_midwest_actuals_within_10pct():
    df = pl.read_csv("shop/shipping/data/midwest_accessorials_aug.csv")
    err = ((df["oversize_model"] - df["oversize_actual"]).abs() / df["oversize_actual"]).mean()
    assert err < 0.10
