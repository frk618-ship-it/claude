"""Daily precious-metal quotes (gold, silver, platinum, palladium) for the report.

Free sources, no API key. With a ``settle`` time (New York), the quote is the price of the
active contract at the last COMEX / NYMEX settlement and its change from the settlement before,
read from Yahoo's 5-minute bars. Yahoo's daily bars cannot give that: the newest one holds the
live after-hours price until the next day, and older ones follow the expiring contract, which
settles at a different level. Stooq and Yahoo daily closes are the fallbacks.
A failure only leaves that metal out; it never stops the news run.
"""

from __future__ import annotations

import csv
import io
import json
import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path
from datetime import datetime, time, timedelta, timezone
from typing import Callable
from zoneinfo import ZoneInfo

from .futures import closes, followed_contract

log = logging.getLogger(__name__)

Fetcher = Callable[[str], bytes]
NY = ZoneInfo("America/New_York")
BAR = timedelta(minutes=5)
SETTLE_WINDOW = timedelta(minutes=30)   # accept a slightly earlier bar when the last one has no trade


@dataclass
class MetalSpec:
    name: str            # 顯示名稱,例如 黃金
    code: str            # 元素符號,例如 Au
    stooq: str = ""      # Stooq 代號,例如 xauusd
    yahoo: str = ""      # Yahoo Finance 代號,例如 GC=F
    unit: str = "USD/oz"
    settle: str = ""     # 結算時刻(紐約時間 HH:MM),例如 13:25;空白 = 用日線收盤


@dataclass
class Quote:
    name: str
    code: str
    price: float
    prev: float | None
    date: str           # YYYY-MM-DD of the latest close
    unit: str
    source: str
    contract: str = ""  # dated futures contract the price belongs to, when known
    settlements: list[tuple[str, float]] = field(default_factory=list, repr=False)  # that contract's recent ones

    @property
    def change_pct(self) -> float | None:
        return (self.price / self.prev - 1) * 100 if self.prev else None

    def to_dict(self) -> dict:
        base = {k: v for k, v in asdict(self).items() if k not in ("contract", "settlements")}
        return {**base, "change_pct": None if self.change_pct is None else round(self.change_pct, 2)}


def stooq_url(symbol: str) -> str:
    return f"https://stooq.com/q/d/l/?s={symbol}&i=d"


def yahoo_url(symbol: str) -> str:
    return f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range=10d&interval=1d"


def parse_stooq(data: bytes) -> list[tuple[str, float]]:
    """Daily CSV (Date,Open,High,Low,Close,...) -> [(date, close)] oldest first."""
    rows = []
    for row in csv.DictReader(io.StringIO(data.decode("utf-8", "replace"))):
        try:
            rows.append((row["Date"], float(row["Close"])))
        except (KeyError, TypeError, ValueError):
            continue
    return rows


def parse_yahoo(data: bytes) -> list[tuple[str, float]]:
    result = json.loads(data)["chart"]["result"][0]
    closes = result["indicators"]["quote"][0]["close"]
    out = []
    for ts, close in zip(result["timestamp"], closes):
        if close is not None:
            out.append((datetime.fromtimestamp(ts, tz=timezone.utc).date().isoformat(), float(close)))
    return out


def yahoo_intraday_url(symbol: str) -> str:
    return f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range=10d&interval=5m"


def parse_settlements(data: bytes, settle: str) -> list[tuple[str, float]]:
    """5-minute bars -> [(New York date, price at the settlement time)] oldest first; a session that has
    not settled yet is left out."""
    result = json.loads(data)["chart"]["result"][0]
    at = time.fromisoformat(settle)
    out: dict[str, float] = {}
    for ts, close in zip(result["timestamp"], result["indicators"]["quote"][0]["close"]):
        if close is None:
            continue
        end = datetime.fromtimestamp(ts, tz=NY) + BAR
        due = datetime.combine(end.date(), at, tzinfo=NY)
        if due - SETTLE_WINDOW < end <= due:
            out[end.date().isoformat()] = float(close)
    # The newest bar may still be trading: it counts only once the market has traded past the settlement.
    # On half days (Christmas Eve) the bars stop at 13:00 while the last trade, in ``meta``, comes later.
    last = max(result["timestamp"][-1], result.get("meta", {}).get("regularMarketTime") or 0) if result["timestamp"] else None
    newest = datetime.fromtimestamp(last, tz=NY) if last else None
    if newest and newest < datetime.combine(newest.date(), at, tzinfo=NY):
        out.pop(newest.date().isoformat(), None)
    return sorted(out.items())


def own_settlements(spec: MetalSpec, data: bytes, series: list[tuple[str, float]],
                    fetch: Fetcher) -> tuple[str, list[tuple[str, float]]]:
    """(contract, its settlements up to the newest one) for the contract the newest settlement belongs to.

    On the day the continuous symbol rolls, its previous settlement is still the old contract's.
    """
    day = series[-1][0]
    due = datetime.combine(datetime.fromisoformat(day), time.fromisoformat(spec.settle), tzinfo=NY)
    until = {t: c for t, c in closes(data).items() if datetime.fromtimestamp(t, tz=NY) + BAR <= due}
    found = followed_contract(spec.yahoo, until, "5m", "10d", fetch)
    if not found:
        log.warning("metal quote %s: contract of %s unknown, change may cross a roll", spec.name, spec.yahoo)
        return "", []
    return found[0].split(".")[0], [(d, p) for d, p in parse_settlements(found[1], spec.settle) if d <= day]


def fetch_quote(spec: MetalSpec, fetch: Fetcher) -> Quote | None:
    sources = []
    if spec.settle and spec.yahoo:
        sources.append(("Yahoo Finance", yahoo_intraday_url(spec.yahoo), lambda data: parse_settlements(data, spec.settle)))
    if spec.stooq:
        sources.append(("Stooq", stooq_url(spec.stooq), parse_stooq))
    if spec.yahoo:
        sources.append(("Yahoo Finance", yahoo_url(spec.yahoo), parse_yahoo))
    for label, url, parse in sources:
        try:
            data = fetch(url)
            series = parse(data)
        except Exception as exc:  # try the next source
            log.warning("metal quote %s from %s failed: %s", spec.name, label, exc)
            continue
        if not series:
            log.warning("metal quote %s from %s: no data", spec.name, label)
            continue
        date, price = series[-1]
        prev = series[-2][1] if len(series) > 1 else None
        contract, own = "", []
        if prev and spec.settle and "interval=5m" in url:
            try:
                contract, own = own_settlements(spec, data, series, fetch)
                prev = dict(own).get(series[-2][0], prev)
            except Exception as exc:  # keep the continuous symbol's own settlement
                log.warning("metal quote %s: contract lookup failed: %s", spec.name, exc)
        return Quote(spec.name, spec.code, round(price, 2), prev and round(prev, 2), date, spec.unit, label, contract, own)
    return None


def fetch_quotes(specs: list[MetalSpec], fetch: Fetcher) -> list[Quote]:
    quotes = []
    for spec in specs:
        q = fetch_quote(spec, fetch)
        if q:
            log.info("metal %-4s %10.2f %s (%s, %s)", spec.code, q.price, spec.unit, q.date, q.source)
            quotes.append(q)
    return quotes


def settlements_file(reports_dir: str | Path) -> Path:
    return Path(reports_dir) / "market" / "settlements.json"


def load_settlements(reports_dir: str | Path) -> dict[str, dict[str, dict]]:
    """{metal code: {date: {contract, price, prev, prev_date}}}, where ``prev`` is the same contract's
    settlement before, so chaining price / prev gives a change that no contract roll distorts."""
    try:
        data = json.loads(settlements_file(reports_dir).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        log.warning("settlement history unreadable: %s", exc)
        return {}
    return data if isinstance(data, dict) else {}


def record_settlements(reports_dir: str | Path, quotes: list[Quote]) -> None:
    """Add the sessions not recorded yet; the ten-day window also fills days a run missed."""
    data = load_settlements(reports_dir)
    added = 0
    for q in quotes:
        days = data.setdefault(q.code, {}) if q.contract else {}
        for (prev_date, prev), (day, price) in zip(q.settlements, q.settlements[1:]):
            if day not in days:
                days[day] = {"contract": q.contract, "price": round(price, 2), "prev": round(prev, 2), "prev_date": prev_date}
                added += 1
    if added:
        path = settlements_file(reports_dir)
        path.parent.mkdir(parents=True, exist_ok=True)
        body = {code: dict(sorted(days.items())) for code, days in data.items()}
        path.write_text(json.dumps(body, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
