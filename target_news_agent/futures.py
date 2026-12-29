"""Find which dated contract a Yahoo continuous futures symbol is following.

``GC=F`` style symbols are stitched: after a roll the newest bars are the new contract while the
older ones stay on the expiring contract, which trades about 1% away. A change measured across
that seam is not a market move, so the price before must come from the same dated contract. The
contract is recognised by its bars: they equal those of the continuous symbol.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Callable
from zoneinfo import ZoneInfo

log = logging.getLogger(__name__)

Fetcher = Callable[[str], bytes]
Closes = dict[int, float]        # bar start (unix seconds) -> close
NY = ZoneInfo("America/New_York")
MONTH_CODES = "FGHJKMNQUVXZ"
# root, Yahoo exchange suffix, months that become the active contract
CONTRACTS = {
    "GC=F": ("GC", "CMX", "GJMQVZ"),
    "SI=F": ("SI", "CMX", "HKNUZ"),
    "PL=F": ("PL", "NYM", "FJNV"),
    "PA=F": ("PA", "NYM", "HMUZ"),
}
MONTHS_AHEAD = 7
MIN_RUN = 2                      # newest shared bars that must agree
TOLERANCE = 2e-4                 # Yahoo rounds the two series slightly differently


def candidates(symbol: str, when: datetime) -> list[str]:
    """Dated contracts the symbol may be following, nearest first; empty for other symbols."""
    if symbol not in CONTRACTS:
        return []
    root, exchange, active = CONTRACTS[symbol]
    start = when.astimezone(NY)
    months = [divmod(start.year * 12 + start.month - 1 + k, 12) for k in range(MONTHS_AHEAD)]
    return [f"{root}{MONTH_CODES[m]}{y % 100:02d}.{exchange}" for y, m in months if MONTH_CODES[m] in active]


def chart_url(contract: str, interval: str, range_: str) -> str:
    return f"https://query1.finance.yahoo.com/v8/finance/chart/{contract}?interval={interval}&range={range_}"


def closes(data: bytes) -> Closes:
    result = json.loads(data)["chart"]["result"][0]
    pairs = zip(result.get("timestamp") or [], result["indicators"]["quote"][0]["close"])
    return {int(ts): float(c) for ts, c in pairs if c is not None}


def agreement(continuous: Closes, contract: Closes) -> int:
    """How many of the newest shared bars in a row carry the same price. The very newest may still be
    trading, so a difference there does not end the run."""
    shared = sorted(continuous.keys() & contract.keys(), reverse=True)
    run = 0
    for i, t in enumerate(shared):
        if abs(continuous[t] / contract[t] - 1) <= TOLERANCE:
            run += 1
        elif i:
            break
    return run


def followed_contract(symbol: str, continuous: Closes, interval: str, range_: str,
                      fetch: Fetcher) -> tuple[str, bytes] | None:
    """(contract, its chart JSON) that has agreed longest with the newest bars of the continuous symbol.
    Two contracts can touch for a few bars, so every candidate is compared."""
    if not continuous:
        return None
    newest = max(continuous)
    best: tuple[int, str, bytes] | None = None
    for contract in candidates(symbol, datetime.fromtimestamp(newest, tz=NY)):
        try:
            data = fetch(chart_url(contract, interval, range_))
            run = agreement(continuous, closes(data))
        except Exception as exc:  # not listed on Yahoo, or a network error
            log.debug("futures %s: %s", contract, exc)
            continue
        if run >= MIN_RUN and (best is None or run > best[0]):
            best = (run, contract, data)
    if best is None:
        return None
    log.info("futures %s follows %s", symbol, best[1])
    return best[1], best[2]
