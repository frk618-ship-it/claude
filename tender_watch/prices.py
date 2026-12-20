"""Per-kg prices of the Central Mint's silver purchases against the market at bid time.

For each awarded silver tender we take the quantity from the title (白銀3,000公斤), the award and
reserve price, bidder count and award date from the stored notice details, and compare the price
per kg with COMEX silver × USD/TWD at 13:00 Taipei on the award date — bids close at 13:00, so
that is the market the bidders priced against. Hourly bars only go back about two years; older
awards fall back to the last daily close before the award date (marked in `market_basis`).
"-1" follow-up awards on the same contract are converted to kg at the original contract's unit price.
For tenders still open, the latest 13:00 Taipei price and the past premium range give a trial bid.
"""

from __future__ import annotations

import bisect
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .details import detail_path

log = logging.getLogger(__name__)

OZ_PER_KG = 32.1507466
TPE = timezone(timedelta(hours=8))
BID_HOUR = 13            # bids close at 13:00 Taipei
MAX_STALE = 3 * 3600     # an hourly price older than this at 13:00 doesn't count
Series = dict[str, float]               # ISO date -> daily close
Hourly = list[tuple[int, float, float]] # (bar start unix seconds, open, close), oldest first


@dataclass
class Market:
    """Daily and hourly closes for COMEX silver (SI=F) and USD/TWD (TWD=X)."""
    daily: dict[str, Series] = field(default_factory=dict)
    hourly: dict[str, Hourly] = field(default_factory=dict)

    @classmethod
    def from_yahoo(cls) -> "Market":
        from metal_alert.yahoo import fetch_bars

        m = cls()
        for sym in ("SI=F", "TWD=X"):
            try:
                bars, meta = fetch_bars(sym, "1d", "10y")
                off = int(meta.get("gmtoffset") or 0)
                m.daily[sym] = {datetime.fromtimestamp(b.ts + off, timezone.utc).date().isoformat(): b.close for b in bars}
                m.hourly[sym] = [(b.ts, b.open, b.close) for b in fetch_bars(sym, "1h", "730d")[0]]
            except Exception as e:  # the page simply leaves the market columns empty
                log.warning("%s 行情抓取失敗:%s", sym, e)
        return m

    def at(self, sym: str, when: datetime) -> float | None:
        """Price at `when`: the open of the hourly bar starting then (e.g. a reopening after a US holiday),
        else the close of the last bar that ended by then, if that is recent."""
        bars = self.hourly.get(sym) or []
        t = int(when.timestamp())
        starts = [b[0] for b in bars]
        i = bisect.bisect_left(starts, t)
        if i < len(bars) and bars[i][0] == t:
            return bars[i][1]
        j = bisect.bisect_right(starts, t - 3600) - 1
        if j < 0 or t - (bars[j][0] + 3600) > MAX_STALE:
            return None
        return bars[j][2]

    def close_before(self, sym: str, day: str) -> tuple[str, float] | None:
        s = self.daily.get(sym) or {}
        days = sorted(s)
        i = bisect.bisect_left(days, day) - 1
        return (days[i], s[days[i]]) if i >= 0 else None

    def per_kg(self, day: str) -> tuple[str | None, float | None, str | None]:
        """(label, NT$ per kg, basis) at 13:00 Taipei on `day`, else the last daily close before it."""
        when = datetime.fromisoformat(day).replace(hour=BID_HOUR, tzinfo=TPE)
        s, f = self.at("SI=F", when), self.at("TWD=X", when)
        if s and f:
            return f"{day} 13:00", s * OZ_PER_KG * f, "13:00"
        s2, f2 = self.close_before("SI=F", day), self.close_before("TWD=X", day)
        if s2 and f2:
            return f"{s2[0]} 收盤", s2[1] * OZ_PER_KG * f2[1], "close"
        return None, None, None

    def latest_bid_time(self, now: datetime) -> datetime | None:
        """The most recent 13:00 Taipei (today's once it has passed) that has hourly prices."""
        day = now.astimezone(TPE).date()
        for back in range(0, 10):
            d = day - timedelta(days=back)
            when = datetime(d.year, d.month, d.day, BID_HOUR, tzinfo=TPE)
            if when <= now and self.at("SI=F", when) and self.at("TWD=X", when):
                return when
        return None


def roc_date(v) -> str | None:
    m = re.search(r"(\d{2,3})/(\d{1,2})/(\d{1,2})", str(v or ""))
    return f"{int(m.group(1)) + 1911:04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}" if m else None


def kg_in(title: str) -> float | None:
    m = re.search(r"([\d,.]+)\s*公斤", title)
    return float(m.group(1).replace(",", "")) if m else None


def _amount(v) -> int | None:
    m = re.search(r"[\d,]+", str(v or ""))
    return int(m.group().replace(",", "")) if m else None


def award_facts(detail_file: Path) -> dict | None:
    """Award date, reserve price, bidder count and tender method from the latest award notice."""
    if not detail_file.exists():
        return None
    data = json.loads(detail_file.read_text(encoding="utf-8"))
    recs = [r for r in (data.get("api") or {}).get("records", []) if (r.get("brief") or {}).get("type") == "決標公告"]
    if not recs:
        return None
    d = max(recs, key=lambda r: str(r.get("date")))["detail"] or {}
    return {
        "award_date": roc_date(d.get("決標資料:決標日期")),
        "reserve": _amount(d.get("決標資料:底價金額")),
        "award": _amount(d.get("決標資料:總決標金額")),
        "bidders": int(d.get("投標廠商:投標廠商家數") or 0) or None,
    }


def mint_silver(report: dict, details_dir: str | Path, market: Market | None = None, now: datetime | None = None) -> dict:
    """Rows for the page: one per awarded batch (supplements folded in), plus a trial bid for open tenders."""
    details_dir = Path(details_dir)
    ts = [t for t in report.get("tenders", []) if "造幣" in t["unit_name"] and "白銀" in t["title"] and kg_in(t["title"])]
    if not ts:
        return {}
    market = market or Market.from_yahoo()
    now = now or datetime.now(TPE)

    rows, by_job = [], {}
    for t in sorted(ts, key=lambda t: t["latest_date"]):
        if t["status"] != "已決標" or t.get("supplement_of"):
            continue
        facts = award_facts(detail_path(details_dir, t)) or {}
        kg = kg_in(t["title"])
        award = facts.get("award") or t["award"]
        day = facts.get("award_date") or (t["deadline"] or "")[:10] or t["latest_date"]
        label, mkt, basis = market.per_kg(day)
        per_kg = award / kg if award and kg else None
        row = {
            "job_number": t["job_number"], "award_date": day, "kg": kg, "winner": "、".join(t["winners"]),
            "bidders": facts.get("bidders") or len(t["bidders"]) or None, "losers": [b for b in t["bidders"] if b not in t["winners"]],
            "award": award, "reserve": facts.get("reserve"), "per_kg": round(per_kg) if per_kg else None,
            "reserve_per_kg": round(facts["reserve"] / kg) if facts.get("reserve") and kg else None,
            "market_at": label, "market_basis": basis, "market_per_kg": round(mkt) if mkt else None,
            "premium_pct": round((per_kg / mkt - 1) * 100, 1) if per_kg and mkt else None,
            "supplements": [], "url": t["url"],
        }
        rows.append(row)
        by_job[t["job_number"]] = row
    for t in ts:
        parent = by_job.get(t.get("supplement_of") or "")
        if parent and t["award"]:
            parent["supplements"].append({"job_number": t["job_number"], "award": t["award"],
                                          "kg": round(t["award"] / parent["per_kg"], 2) if parent["per_kg"] else None})

    prem = [r["premium_pct"] for r in rows if r["premium_pct"] is not None]
    open_ = []
    for t in ts:
        if t["status"] != "招標中":
            continue
        kg = kg_in(t["title"])
        when = market.latest_bid_time(now)
        label, mkt, _ = market.per_kg(when.date().isoformat()) if when else (None, None, None)
        trial = {}
        if mkt and prem:
            for name, p in (("low", min(prem)), ("avg", sum(prem) / len(prem)), ("high", max(prem))):
                trial[name] = {"premium_pct": round(p, 1), "per_kg": round(mkt * (1 + p / 100)),
                               "total": round(mkt * (1 + p / 100) * kg) if kg else None}
        open_.append({"job_number": t["job_number"], "title": t["title"], "kg": kg, "deadline": t["deadline"], "url": t["url"],
                      "market_at": label, "market_per_kg": round(mkt) if mkt else None,
                      "market_total": round(mkt * kg) if mkt and kg else None, "trial": trial})
    rows.sort(key=lambda r: r["award_date"] or "", reverse=True)
    return {"awards": rows, "open": open_, "computed_at": now.astimezone(TPE).isoformat(timespec="minutes")}


def summary_lines(ms: dict) -> list[str]:
    """Plain-text lines for the Monday report."""
    out = []
    for o in ms.get("open") or []:
        tr = o.get("trial") or {}
        line = f"招標中 {o['title']}(案號 {o['job_number']},截止 {o['deadline'] or '—'}):"
        if o.get("market_per_kg"):
            line += f"{o['market_at']} 國際盤每公斤 {o['market_per_kg']:,} 元(總值 {o['market_total'] / 1e8:.2f} 億)"
            if tr:
                line += (f";依過去溢價 {tr['low']['premium_pct']}%~{tr['high']['premium_pct']}% 試算,每公斤 {tr['low']['per_kg']:,}~{tr['high']['per_kg']:,} 元,"
                         f"總價 {tr['low']['total'] / 1e8:.2f}~{tr['high']['total'] / 1e8:.2f} 億(平均溢價 {tr['avg']['premium_pct']}% 為 {tr['avg']['total'] / 1e8:.2f} 億)")
        else:
            line += "沒有可用的 13:00 國際盤價"
        out.append(line)
    for r in (ms.get("awards") or [])[:4]:
        out.append(f"{r['award_date']} {r['kg']:,.0f} kg {r['winner']}:每公斤 {r['per_kg']:,} 元,"
                   f"{r['market_at'] or '—'} 國際盤 {r['market_per_kg'] or 0:,} 元,溢價 {r['premium_pct']}%")
    return out
