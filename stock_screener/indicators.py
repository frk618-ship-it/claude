"""Technical indicators on pandas Series (daily closes / highs / lows)."""

from __future__ import annotations

import pandas as pd


def sma(s: pd.Series, n: int) -> pd.Series:
    return s.rolling(n, min_periods=n).mean()


def ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False, min_periods=n).mean()


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    """Wilder's RSI."""
    d = close.diff()
    gain = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    loss = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    out = 100 - 100 / (1 + gain / loss)
    return out.where(loss != 0, 100.0).where(gain.notna())


def macd(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9) -> tuple[pd.Series, pd.Series, pd.Series]:
    line = ema(close, fast) - ema(close, slow)
    sig = line.ewm(span=signal, adjust=False, min_periods=signal).mean()
    return line, sig, line - sig


def kd(high: pd.Series, low: pd.Series, close: pd.Series, n: int = 9) -> tuple[pd.Series, pd.Series]:
    """Taiwan-style stochastic KD(9,3,3): K = 2/3 K' + 1/3 RSV, D = 2/3 D' + 1/3 K, seeded at 50."""
    lo, hi = low.rolling(n, min_periods=n).min(), high.rolling(n, min_periods=n).max()
    rng = (hi - lo).where(hi != lo)
    rsv = ((close - lo) / rng * 100).fillna(50.0).where(lo.notna())
    k_vals, d_vals, k, d = [], [], 50.0, 50.0
    for v in rsv:
        if pd.isna(v):
            k_vals.append(float("nan"))
            d_vals.append(float("nan"))
            continue
        k = k * 2 / 3 + v / 3
        d = d * 2 / 3 + k / 3
        k_vals.append(k)
        d_vals.append(d)
    return pd.Series(k_vals, index=close.index), pd.Series(d_vals, index=close.index)


def crossed_up(a: pd.Series, b: pd.Series, within: int) -> bool:
    """True if ``a`` crossed above ``b`` in the last ``within`` bars (and is still above)."""
    diff = (a - b).dropna()
    if len(diff) < within + 1 or diff.iloc[-1] <= 0:
        return False
    tail = diff.iloc[-(within + 1):]
    return bool((tail.iloc[:-1] <= 0).any())
