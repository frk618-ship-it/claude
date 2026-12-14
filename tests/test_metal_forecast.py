import math
import random

from metal_alert import forecast as F
from metal_alert.yahoo import Bar


def _bars(n=1300, seed=1, drift=0.0):
    rnd = random.Random(seed)
    p, out = 1000.0, []
    for i in range(n):
        p *= math.exp(drift + rnd.gauss(0, 0.012))
        out.append(Bar(1_600_000_000 + i * 86400, p, p, p, p))
    return out


def test_forecast_shape_and_ordering():
    f = F.forecast(_bars())
    assert f["horizon_days"] == 5 and len(f["path"]) == 5 and len(f["history"]) == 60
    for r in f["path"]:
        assert r["p10"] < r["p25"] < r["p50"] < r["p75"] < r["p90"]
    # the spread widens with the horizon
    w = [r["p90"] - r["p10"] for r in f["path"]]
    assert w == sorted(w)
    assert abs(f["z"]) <= F.CAP
    assert 0 <= f["p_up"] <= 100
    assert f["range80"] == [f["path"][-1]["p10"], f["path"][-1]["p90"]]


def test_random_walk_backtest_is_calibrated_and_skill_free():
    bt = F.forecast(_bars(seed=7))["backtest"]
    assert bt["n"] >= 200
    assert 65 <= bt["coverage80"] <= 92          # the 80% band holds about 80% of outcomes
    assert abs(bt["skill_pct"]) < 5               # no edge on pure noise, and no harm either


def test_short_history_gives_no_forecast():
    assert F.forecast(_bars(n=200)) is None


def test_next_weekdays_skip_weekends():
    friday = 1_764_342_000  # 2025-11-28 (Fri) 15:00 UTC
    assert F.next_weekdays(friday, 3) == ["2025-12-01", "2025-12-02", "2025-12-03"]


def _regime_bars(n=1300, seed=3):
    """Calm for most of the history, then volatility triples: in-sample quantiles are too narrow."""
    rnd = random.Random(seed)
    p, out = 1000.0, []
    for i in range(n):
        p *= math.exp(rnd.gauss(0, 0.008 if i < n - 400 else 0.024) + (0.004 if i >= n - 400 and (i // 60) % 2 else 0))
        out.append(Bar(1_600_000_000 + i * 86400, p, p, p, p))
    return out


def test_short_horizon_bands_are_not_recalibrated():
    f = F.forecast(_regime_bars())
    assert f["band_scale"] == 1.0


def test_long_horizon_bands_widen_after_a_regime_change():
    bars = _regime_bars()
    f = F.forecast(bars, horizon=20)
    assert f["band_scale"] > 1.0
    saved = F.CAL_WINDOW
    try:
        F.CAL_WINDOW = 10**6                     # no calibration history -> raw residual quantiles
        raw = F.forecast(bars, horizon=20)
    finally:
        F.CAL_WINDOW = saved
    assert raw["band_scale"] == 1.0
    assert f["backtest"]["coverage80"] > raw["backtest"]["coverage80"]
    w = lambda x: x["range80"][1] - x["range80"][0]
    assert w(f) > w(raw) and f["median"] == raw["median"]   # wider band, same centre


def test_band_scale_never_narrows():
    errors = {t: (0.0, 0.0, None) for t in range(400)}  # every recent error sits on the median
    resid = [-1.0, -0.5, 0.0, 0.5, 1.0] * 20
    assert F.band_scale(errors, 399, resid, horizon=20) == 1.0
    assert F.band_scale(errors, 399, resid, horizon=5) == 1.0
