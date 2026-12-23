"""One-week (5 trading days) price forecast for each metal, from daily closes.

Model, kept deliberately small because a week of a metal price is mostly noise:

* volatility: EWMA (RiskMetrics, lambda 0.94) of daily log returns -> sigma per day;
* expected move: ridge regression of the next 5-day return, in units of 5-day sigma, on four
  standardized factors -- 20-day and 60-day momentum, 5-day reversal and the distance from the
  50-day average -- fitted on that metal's own history, heavily shrunk and capped at +/-0.5 sigma;
* spread: empirical quantiles of the fitted residuals (fat tails included), scaled by sigma*sqrt(k)
  for day k, around a drift that grows linearly to the 5-day expectation;
* calibration (horizons longer than 5 days only): the in-sample quantiles proved too narrow out of
  sample for 20-day moves (silver's 80% band held ~65% of outcomes in the last year), so the band is
  widened -- never narrowed -- by the smallest factor that puts 85% of the last 250 out-of-sample
  errors known at the time inside it (a split-conformal step; 85% rather than 80% because the
  overlapping 20-day errors lag the regime by a month, chosen on 2023-2026 data so it is in-sample).

A walk-forward backtest over the last year (refit every day, only past data) reports the hit rate of
the predicted direction, the median-forecast error against a no-change forecast (random walk) and how
often the 80% range held the actual price, so the page can say plainly how much the model is worth.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import numpy as np

from .market_days import next_trading_days

HORIZON = 5
LAMBDA = 0.94
RIDGE = 8.0          # penalty relative to the sample size; large = predictions close to zero
CAP = 0.5            # |expected 5-day move| <= CAP * 5-day sigma
QUANTILES = (0.10, 0.25, 0.50, 0.75, 0.90)
MIN_TRAIN = 250
BACKTEST_DAYS = 250
CAL_WINDOW = 250     # out-of-sample errors used to widen the band of longer horizons
CAL_LEVEL = 0.85
FACTORS = (
    ("mom20", "20 日動能"),
    ("mom60", "60 日動能"),
    ("rev5", "5 日短線(反轉)"),
    ("ma50", "與 50 日均線距離"),
)
NY = ZoneInfo("America/New_York")


def ewma_sigma(r: np.ndarray, lam: float = LAMBDA) -> np.ndarray:
    """sigma[t] uses returns up to and including t."""
    out = np.empty(len(r))
    var = float(np.var(r[:20])) if len(r) >= 20 else float(np.var(r) or 1e-6)
    for t, x in enumerate(r):
        var = lam * var + (1 - lam) * x * x
        out[t] = math.sqrt(var)
    return out


def features(closes: np.ndarray, horizon: int = HORIZON) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(X [n, 4] with NaN where undefined, sigma per day [n], target y [n] = next-`horizon`-day z, NaN at the end)."""
    lc = np.log(closes)
    r = np.diff(lc, prepend=lc[0])
    sig = ewma_sigma(r)
    n = len(closes)
    X = np.full((n, len(FACTORS)), np.nan)
    y = np.full(n, np.nan)
    for t in range(60, n):
        s = sig[t] or 1e-9
        ma50 = lc[t - 49:t + 1].mean()
        X[t] = [
            (lc[t] - lc[t - 20]) / (s * math.sqrt(20)),
            (lc[t] - lc[t - 60]) / (s * math.sqrt(60)),
            (lc[t] - lc[t - 5]) / (s * math.sqrt(5)),
            (lc[t] - ma50) / (s * math.sqrt(50)),
        ]
        if t + horizon < n:
            y[t] = (lc[t + horizon] - lc[t]) / (s * math.sqrt(horizon))
    return X, sig, y


def fit(X: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Ridge coefficients (no intercept: a week's drift is not estimable) and the residuals."""
    lam = RIDGE * len(y)
    beta = np.linalg.solve(X.T @ X + lam * np.eye(X.shape[1]), X.T @ y)
    return beta, y - X @ beta


def _rows(X: np.ndarray, y: np.ndarray, upto: int, horizon: int = HORIZON) -> tuple[np.ndarray, np.ndarray]:
    """Training rows whose `horizon`-day outcome is known by day `upto` (no look-ahead)."""
    idx = np.arange(upto - horizon + 1)
    ok = idx[~np.isnan(X[idx]).any(axis=1) & ~np.isnan(y[idx])]
    return X[ok], y[ok]


def predict_z(X: np.ndarray, y: np.ndarray, t: int, horizon: int = HORIZON) -> tuple[float, np.ndarray, np.ndarray] | None:
    Xt, yt = _rows(X, y, t, horizon)
    if len(yt) < MIN_TRAIN or np.isnan(X[t]).any():
        return None
    beta, resid = fit(Xt, yt)
    z = float(np.clip(X[t] @ beta, -CAP, CAP))
    return z, beta, resid


def oos_errors(closes: np.ndarray, X: np.ndarray, sig: np.ndarray, y: np.ndarray, start: int,
               horizon: int = HORIZON) -> dict[int, tuple[float, float, np.ndarray]]:
    """t -> (actual `horizon`-day move in sigma units minus the prediction z made at t, z, residuals used at t),
    for every t >= start whose outcome is known (walk-forward: each fit uses only data up to t)."""
    out = {}
    for t in range(max(start, 0), len(closes) - horizon):
        p = predict_z(X, y, t, horizon)
        if p is None:
            continue
        z, _, resid = p
        out[t] = (math.log(closes[t + horizon] / closes[t]) / (sig[t] * math.sqrt(horizon)) - z, z, resid)
    return out


def band_scale(errors: dict[int, tuple[float, float, np.ndarray]], t: int, resid: np.ndarray,
               horizon: int = HORIZON) -> float:
    """Factor (>= 1) to widen the residual band at t so CAL_LEVEL of the recent out-of-sample errors
    known by t fall inside it; 1 for horizons up to 5 days or without enough history."""
    if horizon <= HORIZON:
        return 1.0
    known = [errors[u][0] for u in range(t - horizon - CAL_WINDOW + 1, t - horizon + 1) if u in errors]
    if len(known) < CAL_WINDOW // 2:
        return 1.0
    q10, q50, q90 = (float(np.quantile(resid, q)) for q in (0.10, 0.50, 0.90))
    e = np.array(known) - q50
    need = np.maximum(-e / max(q50 - q10, 1e-9), e / max(q90 - q50, 1e-9))
    return max(1.0, float(np.quantile(need, CAL_LEVEL)))


def _cal_start(n: int, horizon: int, days: int) -> int:
    first = n - horizon - days
    return first - (horizon + CAL_WINDOW if horizon > HORIZON else 0)


def backtest(closes: np.ndarray, X: np.ndarray, sig: np.ndarray, y: np.ndarray, days: int = BACKTEST_DAYS,
             horizon: int = HORIZON, errors: dict | None = None) -> dict | None:
    n = len(closes)
    if errors is None:
        errors = oos_errors(closes, X, sig, y, _cal_start(n, horizon, days), horizon)
    hits = total = covered = 0
    err_model, err_rw = [], []
    for t in range(max(MIN_TRAIN + horizon + 60, n - horizon - days), n - horizon):
        if t not in errors:
            continue
        _, z, resid = errors[t]
        s5 = sig[t] * math.sqrt(horizon)
        actual = math.log(closes[t + horizon] / closes[t])
        c = band_scale(errors, t, resid, horizon)
        q10, med, q90 = (float(np.quantile(resid, q)) for q in (0.10, 0.50, 0.90))
        lo, hi, med = z + med - c * (med - q10), z + med + c * (q90 - med), z + med
        if z != 0 and actual != 0:
            total += 1
            hits += int((z > 0) == (actual > 0))
        covered += int(lo * s5 <= actual <= hi * s5)
        err_model.append(abs(math.exp(med * s5) - math.exp(actual)))
        err_rw.append(abs(1 - math.exp(actual)))
    if not err_model:
        return None
    mae_m, mae_rw = float(np.mean(err_model)) * 100, float(np.mean(err_rw)) * 100
    return {
        "n": len(err_model),
        "hit_rate": round(hits / total * 100, 1) if total else None,
        "mae_model_pct": round(mae_m, 2),
        "mae_rw_pct": round(mae_rw, 2),
        "skill_pct": round((1 - mae_m / mae_rw) * 100, 1) if mae_rw else None,
        "coverage80": round(float(covered) / len(err_model) * 100, 1),
    }


def next_weekdays(last_ts: int, k: int = HORIZON) -> list[str]:
    """The k US trading days after the bar at ``last_ts`` (weekends and exchange holidays skipped)."""
    d = datetime.fromtimestamp(last_ts, timezone.utc).astimezone(NY).date()
    return [x.isoformat() for x in next_trading_days(d, k)]


LONG_RUN_DAYS = 252      # long-run volatility: realized over the past year
VOL_HALF_LIFE = 10       # trading days for an outside volatility to drift halfway back to the long-run level


def long_run_sigma(closes, days: int = LONG_RUN_DAYS) -> float | None:
    """Daily realized volatility (log-return RMS) of the last ``days`` returns."""
    c = np.asarray(closes, dtype=float)[-(days + 1):]
    c = c[c > 0]
    if len(c) < 30:
        return None
    r = np.diff(np.log(c))
    return float(np.sqrt(np.mean(r * r)))


def blend_sigma(ai: float, ai_days: int, long_run: float | None, horizon: int,
                half_life: float = VOL_HALF_LIFE) -> list[float]:
    """Daily volatility for each forecast day: the outside forecast for its own ``ai_days``, then the variance
    decays back to the long-run level with the given half-life (a GARCH-style term structure)."""
    out = []
    phi = 0.5 ** (1 / half_life)
    for k in range(1, int(horizon) + 1):
        if long_run is None or k <= ai_days:
            out.append(float(ai))
        else:
            v = long_run ** 2 + (ai ** 2 - long_run ** 2) * phi ** (k - ai_days)
            out.append(math.sqrt(max(v, 0.0)))
    return out


def _cal_level(k: int) -> float:
    """80% for horizons up to 5 days, rising to CAL_LEVEL at 20: long, overlapping errors arrive late."""
    return 0.80 + (CAL_LEVEL - 0.80) * min(max(k - 5, 0), 15) / 15


def vol_scales(closes, sig, fits: dict[int, tuple[float, np.ndarray]], preds: dict[int, float], ai_days: int,
               horizon: int, t: int) -> list[float] | None:
    """Per-day factors (>= 1) that widen the band drawn from an outside volatility forecast.

    ``preds``: row -> daily volatility predicted at that row's close, without looking ahead; ``fits``: row ->
    (z, residuals) of the statistical model at that row. For each day k the band that would have been drawn at
    each past row is compared with what happened k days later, using only outcomes known at t. None: too few."""
    lc = np.log(closes)
    past = []
    for u in sorted(u for u in preds if u in fits and u < t):
        z, resid = fits[u]
        q10, q50, q90 = (float(np.quantile(resid, q)) for q in (0.10, 0.50, 0.90))
        cum = np.sqrt(np.cumsum(np.square(blend_sigma(preds[u], ai_days, long_run_sigma(closes[:u + 1]), horizon))))
        past.append((u, z * sig[u] * math.sqrt(horizon), q50 - q10, q90 - q50, cum))
    out = []
    for k in range(1, horizon + 1):
        known = [r for r in past if r[0] + k <= t][-CAL_WINDOW:]
        if len(known) < CAL_WINDOW // 2:
            return None
        need = []
        for u, move, lo, hi, cum in known:
            e = (lc[u + k] - lc[u] - move * k / horizon) / cum[k - 1]
            need.append(max(-e / max(lo, 1e-9), e / max(hi, 1e-9)))
        out.append(max(1.0, float(np.quantile(need, _cal_level(k)))))
    return out


def forecast(daily, run_backtest: bool = True, center: dict[str, float] | None = None,
             horizon: int = HORIZON, sigma: float | list[float] | None = None,
             vol_history: dict[str, float] | None = None, ai_days: int = HORIZON) -> dict | None:
    """Forecast ``horizon`` trading days ahead from daily bars (oldest first); None when the history is too short.

    ``center`` (date -> price) replaces the statistical centre line with an outside model's
    day-by-day prediction (the silver AI champion, see ``silver_ai.py``). The bands keep this
    model's volatility and residual quantiles around the new centre; days the outside model does
    not cover fall back to the statistical drift.

    ``sigma`` (daily log-return volatility) replaces this model's EWMA volatility with an outside
    forecast (the silver AI volatility model): the bands use it directly, without the calibration
    stretch that corrects the EWMA estimate, and the expected move stays the statistical one. A list gives
    one daily volatility per forecast day (see ``blend_sigma``); the band on day k uses their summed variance.
    With ``vol_history`` (date -> the outside model's earlier forecasts, each made without looking ahead) the
    band is widened by that model's own past misses (``vol_scales``); ``ai_days`` is its forecast horizon.
    """
    closes = np.array([b.close for b in daily], dtype=float)
    if len(closes) < MIN_TRAIN + 80:
        return None
    H = int(horizon)
    X, sig, y = features(closes, H)
    t = len(closes) - 1
    p = predict_z(X, y, t, H)
    if p is None:
        return None
    z, beta, resid = p
    s = float(sig[t])
    qs = {q: float(np.quantile(resid, q)) for q in QUANTILES}
    errors = None
    scale = 1.0
    if H > HORIZON:   # walk-forward errors for the calibration (shared with the backtest)
        errors = oos_errors(closes, X, sig, y, _cal_start(len(closes), H, BACKTEST_DAYS if run_backtest else 0), H)
        scale = band_scale(errors, t, resid, H)
    base = float(closes[t])
    days = next_weekdays(daily[-1].ts, H)
    stat_s, stat_scale = s, scale
    cum = [s * math.sqrt(k) for k in range(1, H + 1)]      # k-day sigma
    scales = None
    if isinstance(sigma, (int, float)):
        sigma = [float(sigma)] * H if sigma > 0 else None
    if sigma and len(sigma) >= H and all(v > 0 for v in sigma[:H]):
        move = z * s * math.sqrt(H)              # expected H-day log move, kept as is
        cum = list(np.sqrt(np.cumsum(np.square(np.asarray(sigma[:H], dtype=float)))))
        rows = {datetime.fromtimestamp(b.ts, timezone.utc).astimezone(NY).date().isoformat(): i for i, b in enumerate(daily)}
        preds = {rows[d]: float(v) for d, v in (vol_history or {}).items() if d in rows and rows[d] < t and v > 0}
        preds = {u: preds[u] for u in sorted(preds)[-(CAL_WINDOW + H):]}
        if preds:
            fits = {u: (errors[u][1], errors[u][2]) if errors and u in errors else predict_z(X, y, u, H) for u in preds}
            scales = vol_scales(closes, sig, {u: f[:1] + f[-1:] for u, f in fits.items() if f}, preds, ai_days, H, t)
            if scales:
                cum = [float(c) * k for c, k in zip(cum, scales)]
        s, scale = cum[-1] / math.sqrt(H), 1.0   # s: the average daily sigma over the H days, widening included
        z = move / cum[-1]
    else:
        sigma = None
    stat_z = z
    if center:
        last_day = days[-1]
        if last_day in center and center[last_day] > 0:
            # the outside model's H-day move, in the same sigma units the bands and p_up use
            z = math.log(center[last_day] / base) / (s * math.sqrt(H))
    path = []
    for k, day in enumerate(days, start=1):
        sk = cum[k - 1]
        if center and center.get(day, 0) > 0:
            drift = math.log(center[day] / base)
        else:
            drift = stat_z * s * math.sqrt(H) * k / H
        row = {"date": day}
        for q, v in qs.items():
            row[f"p{int(q * 100)}"] = round(base * math.exp(drift + (v - qs[0.5]) * scale * sk), 2)
        path.append(row)
    s5 = s * math.sqrt(H)
    # P(H-day return > 0) from the residual distribution shifted by the expectation
    p_up = float(np.mean(z + (resid - qs[0.5]) * scale > 0)) * 100
    contrib = X[t] * beta
    drivers = [{"key": key, "name": name, "value": round(float(X[t][i]), 2), "effect": round(float(contrib[i]), 3)}
               for i, (key, name) in enumerate(FACTORS)]
    last = path[-1]
    stat = None
    if center:   # what the statistical model alone would have said, for comparison on the page
        stat = {"expected_pct": round((math.exp(stat_z * s5) - 1) * 100, 2),
                "p_up": round(float(np.mean(stat_z + (resid - qs[0.5]) * scale > 0)) * 100, 1)}
    return {
        "horizon_days": H,
        "base_price": round(base, 2),
        "base_date": datetime.fromtimestamp(daily[-1].ts, timezone.utc).astimezone(NY).date().isoformat(),
        "path": path,
        "expected_pct": round((last["p50"] / base - 1) * 100, 2) if center else round((math.exp(z * s5) - 1) * 100, 2),
        "median": last["p50"],
        "range50": [last["p25"], last["p75"]],
        "range80": [last["p10"], last["p90"]],
        "p_up": round(p_up, 1),
        "sigma_week_pct": round(s5 * 100, 2),
        # with an outside volatility: what the statistical model's (calibrated) H-day sigma would have been
        "stat_sigma_pct": round(stat_s * stat_scale * math.sqrt(H) * 100, 2) if sigma else None,
        "band_scale": round(scale, 2),
        # widening of the outside volatility's band on the last day, from its past misses; None: not calibrated
        "vol_scale": round(scales[-1], 2) if scales else None,
        "z": round(z, 3),
        "drivers": drivers,
        "history": [{"date": datetime.fromtimestamp(b.ts, timezone.utc).astimezone(NY).date().isoformat(), "close": round(b.close, 2)}
                    for b in daily[-60:]],
        "backtest": backtest(closes, X, sig, y, horizon=H, errors=errors) if run_backtest else None,
        "stat": stat,
    }
