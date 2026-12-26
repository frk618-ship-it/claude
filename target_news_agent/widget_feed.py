"""Small, always-present feed for the Android home screen widget: ``reports/widget/latest.json``.

The widget must not ask for a dated report: before the morning run that address answers 404, and the
phone refuses to install a widget whose request fails. This file sits at a fixed address and holds only
what the widget shows, from the newest report whose stories are already rated.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

KEY = 4             # importance of the day's key stories; each has a reason "影響面:原因"
MATTERS = 3         # fills up a day with few key stories
FEW = 6
QUIET = 3
LONG_TITLE = 34
SHORT_TITLE = 21    # a filler has no reason to stand for it, so its title must fit a phone row
MAX_NEWS = 20
_REASON_RE = re.compile(r"^([^:：]{2,6})[:：]\s*(.+)$")
_OUTLET_RE = re.compile(r"\s+[|｜–—-]\s+[^|｜]{1,30}$")


def _story(item: dict) -> dict:
    """A short headline in our own words (the reason) where there is one, else the title without its outlet."""
    title = _OUTLET_RE.sub("", item.get("title_zh") or item["title"]).strip()
    reason = _REASON_RE.match(item.get("reason") or "")
    side, head = reason.groups() if reason else ("", title)
    return {"id": item["id"], "head": head, "side": side, "title": title, "source": item.get("source") or "",
            "importance": item["importance"], "url": item["link"]}


def widget_feed(report: dict, day: str) -> dict:
    news = [i for i in report.get("items", []) if (i.get("importance") or 0) >= MATTERS]
    news.sort(key=lambda i: -i["importance"])
    stories = [_story(i) for i in news]
    key = [n for n in stories if n["importance"] >= KEY]
    rest = [n for n in stories if n["importance"] < KEY]
    fillers = [n for n in rest if len(n["head"]) <= SHORT_TITLE]
    if len(key) + len(fillers) < QUIET:     # a quiet weekend: longer titles beat an empty widget
        fillers = [n for n in rest if len(n["head"]) <= LONG_TITLE]
    return {
        "date": day,
        "news": (key + fillers[:max(0, FEW - len(key))])[:MAX_NEWS],
        "metals": [{k: m.get(k) for k in ("code", "name", "price", "change_pct", "date")} for m in report.get("metals") or []],
        "trends": list((report.get("digest") or {}).get("key_trends") or []),
    }


def write_widget_feed(out_dir: str | Path) -> Path | None:
    """Write the feed from the newest rated report; leave the file as it is when there is none."""
    for path in sorted(Path(out_dir).glob("????-??-??.json"), reverse=True)[:7]:
        feed = widget_feed(json.loads(path.read_text(encoding="utf-8")), path.stem)
        if feed["news"]:
            target = Path(out_dir) / "widget" / "latest.json"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(feed, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            return target
    return None
