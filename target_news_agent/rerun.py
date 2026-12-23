"""Spot old stories that a site has listed again under a new date.

Aggregators (LINE TODAY, TradingView, ...) sometimes re-date articles that are months or years old, and Google News
passes the new date on. Each headline is searched again: the same headline published well before is the giveaway.
Measured on November-December 2026 reports: about one story in ten was such a rerun. The one kind of false alarm was
recurring notices ("銅建値、5万円上げ"), whose old copies lie on many different dates.
"""

from __future__ import annotations

import logging
import re
import time
from datetime import timedelta
from difflib import SequenceMatcher
from typing import Callable
from urllib.parse import quote_plus

from .excerpt import headline
from .models import NewsItem
from .processing import normalize_title
from .sources import http_fetch, parse_feed

log = logging.getLogger(__name__)

MIN_GAP = timedelta(days=30)
LONG_GAP = timedelta(days=180)      # so far back that a looser match is still convincing
SAME, SIMILAR = 0.88, 0.80
RECURRING_SPREAD = timedelta(days=14)
_METAL_QUOTES = "行情綜合"           # price headlines repeat by nature
_ROUTINE_RE = re.compile("建値")      # JX's copper price notices: the same few headlines over and over
_OPPOSITES = [("上げ", "下げ"), ("漲", "跌"), ("涨", "跌"), ("升", "降"), ("增", "減"), ("增", "减"), ("買", "賣"), ("买", "卖"),
              ("rise", "fall"), ("up", "down"), ("gain", "loss")]


# Reporting periods: this quarter's results read just like last quarter's.
_PERIOD_RE = re.compile(r"first|second|third|fourth|half|full.?year|annual|january|february|march|april|may|june|july|august|september"
                        r"|october|november|december|[一二三四]季|[上下]半年|半年|前三季|年度|年報|年报|全年|[一二三四五六七八九十]+月")


def _turned(a: str, b: str) -> bool:
    """One headline says up where the other says down."""
    return any((x in a) != (x in b) and (y in a) != (y in b) for x, y in _OPPOSITES)


def _old_copy(title: str, old: str, gap: timedelta) -> bool:
    a, b = normalize_title(headline(title)), normalize_title(headline(old))
    if min(len(a), len(b)) < 8:
        return False
    if a == b:
        return True
    if _turned(a, b) or set(_PERIOD_RE.findall(a)) != set(_PERIOD_RE.findall(b)):
        return False
    if not set(re.findall(r"\d+", a)) <= set(re.findall(r"\d+", b)):
        return False
    return SequenceMatcher(None, a, b).ratio() >= (SIMILAR if gap >= LONG_GAP else SAME)


def earlier_copy(item: NewsItem, edition: dict[str, str], fetch: Callable) -> str:
    """"2025-01-16 中華日報" when the story ran at least MIN_GAP earlier, else ""."""
    title, cutoff = headline(item.title), item.published - MIN_GAP
    found = []
    # Neither search is complete: the dated one misses some old copies, the plain one is crowded by new ones.
    for query in (title, f"{title} before:{cutoff:%Y-%m-%d}"):
        url = (f"https://news.google.com/rss/search?q={quote_plus(query)}"
               f"&hl={edition['hl']}&gl={edition['gl']}&ceid={quote_plus(edition['ceid'])}")
        found += [h for h in parse_feed(fetch(url)) if h.published and h.published < cutoff
                  and _old_copy(item.title, h.title, item.published - h.published)]
    if not found:
        return ""
    found.sort(key=lambda h: h.published)
    if found[-1].published - found[0].published > RECURRING_SPREAD:
        return ""
    return f"{found[0].published:%Y-%m-%d} {found[0].source}".strip()


def flag_reruns(items: list[NewsItem], editions: dict[str, dict[str, str]], *, fetch: Callable = http_fetch,
                sleep: Callable[[float], None] = time.sleep, budget: float = 240, delay: float = 0.8) -> int:
    """Set ``rerun_of`` on re-listed old stories; returns how many.

    Google throttles bursts, so a failure waits and is tried once more at the end; three in a row end the check.
    What could not be checked is logged, never silently passed as new.
    """
    fallback = next(iter(editions.values()), None)
    todo = [i for i in items if i.edition != "official" and i.published and not i.rerun_of
            and not _ROUTINE_RE.search(i.title) and (editions.get(i.edition) or fallback)
            and not (i.entities and all(e.startswith(_METAL_QUOTES) for e in i.entities))]
    started, in_a_row, flagged = time.monotonic(), 0, []
    for last_try in (False, True):
        missed = []
        for n, item in enumerate(todo):
            if in_a_row >= 3 or time.monotonic() - started > budget:
                missed += todo[n:]
                break
            try:
                item.rerun_of = earlier_copy(item, editions.get(item.edition) or fallback, fetch)
                in_a_row = 0
            except Exception as exc:
                in_a_row += 1
                missed.append(item)
                log.info("rerun check failed: %s", exc)
                sleep(15)
            if item.rerun_of:
                flagged.append(item)
            sleep(delay)
        todo = missed
    if todo:
        log.warning("reruns: %d stories could not be checked  e.g. %s", len(todo), " | ".join(i.title[:30] for i in todo[:3]))
    if flagged:
        log.warning("reruns: %d old stories listed again  e.g. %s", len(flagged),
                    " | ".join(f"{i.title[:30]} ({i.rerun_of})" for i in flagged[:5]))
    return len(flagged)


def demote(items: list[NewsItem]) -> None:
    """Old stories never rank as news, whoever rated them."""
    for i in items:
        if i.rerun_of:
            i.importance, i.reason = 1, ""
