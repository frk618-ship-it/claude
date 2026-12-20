"""Search Taiwan's government procurement notices (g0v PCC API) by title and group them into tenders.

The API (https://pcc-api.openfun.app, data from web.pcc.gov.tw) returns one record per notice:
a tender usually has several (tender notice, corrections, award notice). We merge them by
(unit_id, job_number) and keep the facts a sales team needs: status, budget / award amount,
bid deadline, winners and bidders.
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests
import yaml

log = logging.getLogger(__name__)

API = "https://pcc-api.openfun.app/api"
SITE = "https://pcc.g0v.ronny.tw"
# Guests may ask for at most 3 detail columns per request.
COLUMNS = ["採購資料:預算金額", "決標資料:總決標金額", "領投開標:截止投標"]
TPE = timezone(timedelta(hours=8))


@dataclass
class Category:
    key: str
    label: str
    keywords: list[str]
    exclude: list[str] = field(default_factory=list)


@dataclass
class Config:
    categories: list[Category]
    years: int = 3
    max_pages: int = 5
    details: list[dict] = field(default_factory=list)


def load_config(path: str | Path = "config/tenders.yaml") -> Config:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    cats = [Category(c["key"], c["label"], [str(k) for k in c["keywords"]], [str(x) for x in c.get("exclude") or []])
            for c in raw.get("categories", [])]
    return Config(cats, int(raw.get("years", 3)), int(raw.get("max_pages", 5)), list(raw.get("details") or []))


class Client:
    """Polite API client: a pause between requests and backoff on HTTP 429."""

    def __init__(self, pause: float = 2.0, retries: int = 4, session: requests.Session | None = None):
        self.pause, self.retries = pause, retries
        self.s = session or requests.Session()
        self.s.headers["User-Agent"] = "tender-watch/1.0 (+https://github.com)"
        self._last = 0.0
        self.columns = True

    def get(self, path: str, params: dict, columns: bool = True) -> dict:
        for attempt in range(self.retries + 1):
            wait = self._last + self.pause - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            q = dict(params)
            if columns and self.columns:
                q["columns[]"] = COLUMNS
            r = self.s.get(f"{API}/{path}", params=q, timeout=60)
            self._last = time.monotonic()
            if r.status_code == 400 and columns and self.columns:
                log.warning("API 不接受詳細欄位(%s),改成不帶欄位", r.text[:200])
                self.columns = False
                continue
            if r.status_code == 429 or r.status_code >= 500:
                delay = min(30 * 2 ** attempt, 300)
                log.warning("HTTP %s,%s 秒後重試", r.status_code, delay)
                time.sleep(delay)
                continue
            r.raise_for_status()
            return r.json()
        raise RuntimeError(f"{path} {params}: 重試 {self.retries} 次仍失敗")


def search_title(client: Client, keyword: str, since: int, max_pages: int) -> list[dict]:
    """Notices whose title contains `keyword`, newest first, back to `since` (YYYYMMDD)."""
    out: list[dict] = []
    for page in range(1, max_pages + 1):
        data = client.get("searchbytitle", {"query": keyword, "page": page})
        recs = data.get("records") or []
        out += [r for r in recs if int(r.get("date") or 0) >= since]
        if not recs or int(recs[-1].get("date") or 0) < since or page >= int(data.get("total_pages") or 0):
            break
    return out


_AMOUNT = re.compile(r"[\d,]+(?:\.\d+)?")


def parse_amount(v) -> int | None:
    """'1,234,567元' -> 1234567 (None when there is no number)."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return int(v)
    m = _AMOUNT.search(str(v))
    if not m:
        return None
    try:
        return int(float(m.group().replace(",", "")))
    except ValueError:
        return None


def parse_deadline(v) -> str | None:
    """Deadline like '114/12/31 17:00' (ROC year) or '2025/12/31 17:00' -> '2025-12-31 17:00'."""
    if not v:
        return None
    m = re.search(r"(\d{2,4})/(\d{1,2})/(\d{1,2})(?:\s+(\d{1,2}:\d{2}))?", str(v))
    if not m:
        return None
    y = int(m.group(1))
    y = y + 1911 if y < 1911 else y
    s = f"{y:04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    return f"{s} {m.group(4)}" if m.group(4) else s


def companies(brief: dict) -> tuple[list[str], list[str]]:
    """(winners, bidders) from a notice's brief."""
    c = brief.get("companies") or {}
    keys = c.get("name_key") or {}
    if isinstance(keys, list):  # the API sometimes wraps the mapping in a list
        merged: dict = {}
        for k in keys:
            if isinstance(k, dict):
                merged.update(k)
        keys = merged
    winners, bidders = [], []
    for name in c.get("names") or list(keys):
        # e.g. "決標品項:第1品項:得標廠商1:得標廠商" vs "決標品項:第1品項:未得標廠商1:未得標廠商"
        if any(":得標廠商" in r for r in keys.get(name) or []):
            winners.append(name)
        bidders.append(name)
    return list(dict.fromkeys(winners)), list(dict.fromkeys(bidders))


def classify(title: str, cfg: Config) -> list[str]:
    """Category keys whose keywords appear in the title (and no exclude word does)."""
    t = title.lower()
    keys = []
    for c in cfg.categories:
        if any(x.lower() in t for x in c.exclude):
            continue
        if any(k.lower() in t for k in c.keywords):
            keys.append(c.key)
    return keys


def status_of(types: list[str]) -> str:
    if any("決標" in t and "無法決標" not in t for t in types):
        return "已決標"
    if any("無法決標" in t for t in types):
        return "無法決標"
    return "招標中"


def merge(records: list[dict], cfg: Config, today: date | None = None) -> list[dict]:
    """Group notices into tenders, newest first."""
    today = today or datetime.now(TPE).date()
    groups: dict[tuple[str, str], list[dict]] = {}
    for r in records:
        key = (str(r.get("unit_id") or ""), str(r.get("job_number") or ""))
        if not key[1]:
            key = (key[0], str(r.get("filename")))
        g = groups.setdefault(key, [])
        if not any(x.get("filename") == r.get("filename") and x.get("date") == r.get("date") for x in g):
            g.append(r)
    tenders = []
    for (unit_id, job), notes in groups.items():
        notes.sort(key=lambda r: (int(r.get("date") or 0), str(r.get("filename"))))
        latest = notes[-1]
        title = next((n["brief"].get("title") for n in reversed(notes) if (n.get("brief") or {}).get("title")), "")
        cats = classify(title, cfg)
        if not cats:
            continue
        budget = award = None
        deadline = None
        winners: list[str] = []
        bidders: list[str] = []
        category = None
        for n in notes:
            d = n.get("detail") or {}
            budget = parse_amount(d.get(COLUMNS[0])) or budget
            award = parse_amount(d.get(COLUMNS[1])) or award
            deadline = parse_deadline(d.get(COLUMNS[2])) or deadline
            b = n.get("brief") or {}
            category = b.get("category") or category
            w, bd = companies(b)
            winners += w
            bidders += bd
        types = [str((n.get("brief") or {}).get("type") or "") for n in notes]
        status = status_of(types)
        if status != "已決標" and deadline:
            # a failed tender is often re-tendered under the same job number: an open deadline wins
            status = "招標中" if deadline[:10] >= today.isoformat() else ("無法決標" if status == "無法決標" else "已截止")
        elif status == "招標中" and _iso(latest.get("date")) < (today - timedelta(days=45)).isoformat():
            status = "未見決標"  # no deadline in the data and no award notice for weeks: don't call it open
        tenders.append({
            "id": f"{unit_id}|{job}",
            "title": title,
            "unit_id": unit_id,
            "unit_name": latest.get("unit_name") or "",
            "job_number": job,
            "categories": cats,
            "subject": category,
            "status": status,
            "first_date": _iso(notes[0].get("date")),
            "latest_date": _iso(latest.get("date")),
            "deadline": deadline,
            "budget": budget,
            "award": award,
            "winners": list(dict.fromkeys(winners)),
            "bidders": list(dict.fromkeys(bidders)),
            "notices": [{"date": _iso(n.get("date")), "type": (n.get("brief") or {}).get("type") or "",
                         "url": _url(n)} for n in reversed(notes)],
            "url": _url(latest),
        })
    # "<job>-1" under the same agency is a small follow-up award on the original contract (e.g. the Mint
    # paying for the extra weight delivered, under 採購法 22-1-4): tag it so its tiny amount isn't read as a price
    jobs = {(t["unit_id"], t["job_number"]) for t in tenders}
    for t in tenders:
        m = re.match(r"^(.+)-\d+$", t["job_number"])
        t["supplement_of"] = m.group(1) if m and (t["unit_id"], m.group(1)) in jobs else None
    tenders.sort(key=lambda t: (t["latest_date"], t["title"]), reverse=True)
    return tenders


def _iso(d) -> str:
    s = str(d or "")
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}" if len(s) == 8 else s


def _url(r: dict) -> str:
    if r.get("source_url"):
        return r["source_url"]
    u = r.get("url") or ""
    return u if u.startswith("http") else SITE + u


def summarize(tenders: list[dict], cfg: Config) -> dict:
    stats = []
    for c in cfg.categories:
        ts = [t for t in tenders if c.key in t["categories"]]
        stats.append({
            "key": c.key, "label": c.label, "count": len(ts),
            "open": sum(t["status"] == "招標中" for t in ts),
            "awarded": sum(t["status"] == "已決標" for t in ts),
            "award_total": sum(t["award"] or 0 for t in ts),
        })
    agencies: dict[str, int] = {}
    winners: dict[str, dict] = {}
    for t in tenders:
        agencies[t["unit_name"]] = agencies.get(t["unit_name"], 0) + 1
        for w in t["winners"]:
            e = winners.setdefault(w, {"name": w, "count": 0, "award": 0, "categories": set()})
            e["count"] += 1
            e["award"] += t["award"] or 0
            e["categories"].update(t["categories"])
    top_w = sorted(winners.values(), key=lambda e: (e["count"], e["award"]), reverse=True)[:20]
    for e in top_w:
        e["categories"] = sorted(e["categories"])
    return {
        "categories": stats,
        "top_agencies": [{"name": k, "count": v} for k, v in sorted(agencies.items(), key=lambda kv: -kv[1])[:20]],
        "top_winners": top_w,
    }


def run(cfg: Config, out: str | Path, client: Client | None = None, today: date | None = None, search: bool = True) -> dict:
    """Search every keyword, merge with the previous file (so a partial run keeps older finds) and write it.
    search=False only re-groups the stored notices (e.g. after changing keywords or exclude words)."""
    client = client or Client()
    today = today or datetime.now(TPE).date()
    since = int((today - timedelta(days=365 * cfg.years)).strftime("%Y%m%d"))
    out = Path(out)
    old = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
    records: list[dict] = list(old.get("records") or [])
    failed = []
    for c in cfg.categories if search else []:
        for kw in c.keywords:
            try:
                got = search_title(client, kw, since, cfg.max_pages)
                log.info("%s / %s:%d 筆公告", c.label, kw, len(got))
                records += got
            except Exception as e:  # keep going: one keyword failing shouldn't lose the rest
                log.warning("%s / %s 失敗:%s", c.label, kw, e)
                failed.append(kw)
    seen, uniq = set(), []
    for r in records:
        k = (r.get("date"), r.get("filename"))
        if k in seen or int(r.get("date") or 0) < since:
            continue
        seen.add(k)
        uniq.append(_slim(r))
    tenders = merge(uniq, cfg, today)
    report = {
        "generated_at": datetime.now(TPE).isoformat(timespec="minutes"),
        "since": _iso(since),
        "source": "政府電子採購網(經 g0v 標案 API,pcc-api.openfun.app)",
        "config": [{"key": c.key, "label": c.label, "keywords": c.keywords} for c in cfg.categories],
        "failed_keywords": failed,
        "summary": summarize(tenders, cfg),
        "tenders": tenders,
        "records": uniq,
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    return report


def _slim(r: dict) -> dict:
    """Only the fields merge() needs, so the stored file stays small."""
    b = r.get("brief") or {}
    c = b.get("companies") or {}
    return {
        "date": r.get("date"), "filename": r.get("filename"), "job_number": r.get("job_number"),
        "unit_id": r.get("unit_id"), "unit_name": r.get("unit_name"),
        "source_url": r.get("source_url"), "url": r.get("url"),
        "brief": {"type": b.get("type"), "title": b.get("title"), "category": b.get("category"),
                  "companies": {"names": c.get("names"), "name_key": c.get("name_key")}},
        "detail": {k: v for k, v in (r.get("detail") or {}).items() if k in COLUMNS},
    }
