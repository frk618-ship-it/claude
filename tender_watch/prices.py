"""Per-kg prices of the Central Mint's silver purchases against the market at bid time.

For each awarded silver tender we take the quantity from the title (白銀3,000公斤), the award and
reserve price, bidder count and award date from the stored notice details, and compare the price
per kg with COMEX silver × USD/TWD at the last close before the award date (bids close at 13:00
Taipei, before that day's US session). "-1" follow-up awards on the same contract are converted to
kg at the original contract's unit price.
"""

from __future__ import annotations

import bisect
import json
import logging
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from .details import detail_path

log = logging.getLogger(__name__)

OZ_PER_KG = 32.1507466
Series = dict[str, float]  # ISO date -> close
History = Callable[[str], Series]


def yahoo_history(symbol: str) -> Series:
    from metal_alert.yahoo import fetch_bars

    bars, meta = fetch_bars(symbol, "1d", "10y")
    off = int(meta.get("gmtoffset") or 0)
    return {datetime.fromtimestamp(b.ts + off, timezone.utc).date().isoformat(): b.close for b in bars}


def close_before(series: Series, day: str) -> tuple[str, float] | None:
    days = sorted(series)
    i = bisect.bisect_left(days, day) - 1
    return (days[i], series[days[i]]) if i >= 0 else None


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
    method = d.get("採購資料:招標方式") or d.get("已公告資料:招標方式") or ""
    return {
        "award_date": roc_date(d.get("決標資料:決標日期")),
        "reserve": _amount(d.get("決標資料:底價金額")),
        "award": _amount(d.get("決標資料:總決標金額")),
        "bidders": int(d.get("投標廠商:投標廠商家數") or 0) or None,
        "method": method,
    }


def mint_silver(report: dict, details_dir: str | Path, history: History = yahoo_history, today: date | None = None) -> dict:
    """Rows for the page: one per awarded batch (supplements folded in), plus the open tenders."""
    details_dir = Path(details_dir)
    ts = [t for t in report.get("tenders", []) if "造幣" in t["unit_name"] and "白銀" in t["title"] and kg_in(t["title"])]
    if not ts:
        return {}
    try:
        silver, fx = history("SI=F"), history("TWD=X")
    except Exception as e:  # the page simply leaves the market columns empty
        log.warning("行情抓取失敗:%s", e)
        silver, fx = {}, {}

    def market(day: str | None) -> tuple[str | None, float | None]:
        if not day:
            return None, None
        s, f = close_before(silver, day), close_before(fx, day)
        if not s or not f:
            return None, None
        return s[0], s[1] * OZ_PER_KG * f[1]

    rows, by_job = [], {}
    for t in sorted(ts, key=lambda t: t["latest_date"]):
        if t["status"] != "已決標" or t.get("supplement_of"):
            continue
        facts = award_facts(detail_path(details_dir, t)) or {}
        kg = kg_in(t["title"])
        award = facts.get("award") or t["award"]
        day = facts.get("award_date") or (t["deadline"] or "")[:10] or t["latest_date"]
        mday, mkt = market(day)
        per_kg = award / kg if award and kg else None
        row = {
            "job_number": t["job_number"], "award_date": day, "kg": kg, "winner": "、".join(t["winners"]),
            "bidders": facts.get("bidders") or len(t["bidders"]) or None, "losers": [b for b in t["bidders"] if b not in t["winners"]],
            "award": award, "reserve": facts.get("reserve"), "per_kg": round(per_kg) if per_kg else None,
            "reserve_per_kg": round(facts["reserve"] / kg) if facts.get("reserve") and kg else None,
            "market_date": mday, "market_per_kg": round(mkt) if mkt else None,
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

    today = today or date.today()
    open_ = []
    for t in ts:
        if t["status"] != "招標中":
            continue
        mday, mkt = market((today + timedelta(days=1)).isoformat())
        kg = kg_in(t["title"])
        open_.append({"job_number": t["job_number"], "title": t["title"], "kg": kg, "deadline": t["deadline"], "url": t["url"],
                      "market_date": mday, "market_per_kg": round(mkt) if mkt else None,
                      "market_total": round(mkt * kg) if mkt and kg else None})
    rows.sort(key=lambda r: r["award_date"] or "", reverse=True)
    return {"awards": rows, "open": open_}
