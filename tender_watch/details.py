"""Full notice details (every field of every notice) for the tenders worth a close look,
e.g. the Central Mint's silver purchases: item quantities, award lines, bidders and prices."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path

log = logging.getLogger(__name__)


def wanted(tender: dict, rules: list[dict]) -> bool:
    return any(r.get("unit", "") in tender["unit_name"] and r.get("title", "") in tender["title"]
               and not any(x in tender["title"] for x in r.get("exclude") or []) for r in rules)


def detail_path(out_dir: str | Path, tender: dict) -> Path:
    safe = re.sub(r"[^\w.-]", "_", f"{tender['unit_id']}_{tender['job_number']}")
    return Path(out_dir) / f"{safe}.json"


def fetch_details(report: dict, rules: list[dict], out_dir: str | Path, client) -> list[Path]:
    """Fetch /api/tender for matching tenders whose stored copy is missing or older than their latest notice."""
    written = []
    for t in report.get("tenders", []):
        if not wanted(t, rules):
            continue
        p = detail_path(out_dir, t)
        if p.exists():
            old = json.loads(p.read_text(encoding="utf-8"))
            if old.get("latest_date") == t["latest_date"]:
                continue
        try:
            data = client.get("tender", {"unit_id": t["unit_id"], "job_number": t["job_number"]}, columns=False)
        except Exception as e:  # one failure shouldn't stop the rest
            log.warning("%s %s 明細失敗:%s", t["job_number"], t["title"], e)
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"latest_date": t["latest_date"], "title": t["title"], "unit_name": t["unit_name"],
                                 "job_number": t["job_number"], "api": data}, ensure_ascii=False, indent=1), encoding="utf-8")
        log.info("明細:%s %s", t["job_number"], t["title"])
        written.append(p)
    return written
