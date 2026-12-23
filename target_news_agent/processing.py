"""Filtering, entity matching, classification, de-duplication and ranking."""

from __future__ import annotations

import hashlib
import logging
import re
import unicodedata
from collections import Counter
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher

from opencc import OpenCC

from .config import Config, Entity
from .models import NewsItem

log = logging.getLogger(__name__)

GENERAL_CATEGORY = "產業動態"
TITLE_SIMILARITY = 0.88
_T2S = OpenCC("t2s")

# Automated posts nobody acts on. Written against the November 2026 ratings and checked on December's: about half
# of all 1-star stories match and almost nothing rated 3 or more. Check new patterns against reports/ the same way.
# Matched on the Simplified form of the title, so Traditional reprints are caught too.
_NOISE_RE = re.compile("|".join([
    # A-share money flow, margin, block-trade, holder-count and price-move bots
    r"主力(?:资金|研究)|股[东東](?:户|人)数|融资(?:买入|融券|净)|龙虎榜|大宗交易|重仓该股|股票行情快报|异动快报",
    r"[早晚]评[::]|快速(?:上涨|下跌|回调|反弹)|触及[涨跌]停|热门股整理|券商[卖买]超|盘中[涨跌]幅",
    # quote, chart and profile pages
    r"seasonal returns|interactive (?:stock )?chart|options chain|stock price, news|research & ratings|company & people",
    r"price to book|enterprise value to|short interest|ex-dividend|gf (?:value|score)|stock [–-] price target",
    r"stock forecast, price|market cap [–-]|现货\|价格",
    r"保有銘柄一覧|リアルタイム相場|graphique interactif|汇率, 走势图|尚未实施回购|即时行情$",
    # Tokyo market round-ups that only name the stock
    r"日経平均は|前日に動いた銘柄|寄り付き概況|マイナスカイ離率",
    # daily retail gold / silver price posts
    r"(?:gold|silver) (?:price|rate)s? today|(?:gold|silver) price update",
]), re.I)
_NOISE_SOURCES = {"财富号", "財富號", "雪球", "Laodong.vn", "Vietnam.vn", "ThinkPool"}


def is_noise(item: NewsItem) -> bool:
    if item.edition == "official":
        return False
    return item.source in _NOISE_SOURCES or any(_NOISE_RE.search(t) for t in (item.title, _T2S.convert(item.title)))


def _contains(text_lower: str, term: str) -> bool:
    """Case-insensitive containment; ASCII words need word boundaries ("ITO" ≠ "Toyota")."""
    t = term.lower()
    if t.isascii() and re.fullmatch(r"[\w .&-]+", t):
        return re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", text_lower) is not None
    return t in text_lower


def has_any(text: str, terms: list[str]) -> bool:
    low = text.lower()
    return any(_contains(low, t) for t in terms)


def normalize_title(title: str) -> str:
    # Simplified-Chinese form so zh-TW and zh-CN reprints of one story compare equal.
    t = _T2S.convert(unicodedata.normalize("NFKC", title)).lower()
    return re.sub(r"[\W_]+", "", t)


def item_id(item: NewsItem) -> str:
    return hashlib.sha1(normalize_title(item.title).encode("utf-8")).hexdigest()[:16]


def match_entities(item: NewsItem, entities: list[Entity], context_terms: list[str]) -> list[str]:
    low = item.text.lower()

    def has_ctx(e: Entity) -> bool:
        return any(_contains(low, t) for t in (e.context_terms or context_terms))

    matched = []
    # Company filings (extra_sources) belong to their company whatever words they use.
    if item.edition == "official" and any(e.name == item.query_entity for e in entities):
        matched.append(item.query_entity)
    for e in entities:
        if e.is_topic or e.name in matched:
            continue
        if any(_contains(low, a) for a in e.aliases) and (not e.require_context or has_ctx(e)):
            matched.append(e.name)
    if not matched:
        topic = next((e for e in entities if e.name == item.query_entity and e.is_topic), None)
        if topic is not None and has_ctx(topic) and (
            not topic.also_terms or any(_contains(low, t) for t in topic.also_terms)
        ):
            matched.append(topic.name)
    return matched


def classify(item: NewsItem, categories: dict[str, list[str]]) -> list[str]:
    cats = [name for name, kws in categories.items() if has_any(item.text, kws)]
    return cats or [GENERAL_CATEGORY]


def dedupe(items: list[NewsItem]) -> list[NewsItem]:
    """Drop exact and near-duplicate headlines, merging entity tags into the kept item."""
    kept: list[NewsItem] = []
    by_link: dict[str, NewsItem] = {}
    norms: list[str] = []
    for item in sorted(items, key=lambda i: i.published or datetime.min.replace(tzinfo=timezone.utc)):
        norm = normalize_title(item.title)
        dup = by_link.get(item.link)
        if dup is None:
            for k, n in zip(kept, norms):
                if n == norm or (
                    min(len(n), len(norm)) >= 8 and SequenceMatcher(None, n, norm).ratio() >= TITLE_SIMILARITY
                ):
                    dup = k
                    break
        if dup is not None:
            for e in item.entities:
                if e not in dup.entities:
                    dup.entities.append(e)
            continue
        kept.append(item)
        norms.append(norm)
        by_link[item.link] = item
    return kept


CATEGORY_WEIGHTS = {
    "擴產與投資": 1.5,
    "併購與合作": 1.5,
    "營收與財報": 1.0,
    "客戶與供應鏈": 1.0,
    "政策與貿易": 1.0,
    "原物料與價格": 0.8,
    "技術與新產品": 0.8,
}


def score(item: NewsItem, entity_index: dict[str, Entity], now: datetime) -> float:
    s = 1.0
    s += sum(0.5 if entity_index.get(e) and entity_index[e].is_topic else 1.0 for e in item.entities)
    s += sum(CATEGORY_WEIGHTS.get(c, 0.0) for c in item.categories)
    if item.published:
        age_days = max((now - item.published).total_seconds() / 86400, 0)
        s += max(0.0, 1.0 - age_days / 7)
    return s


def process(items: list[NewsItem], config: Config, now: datetime | None = None) -> list[NewsItem]:
    now = now or datetime.now(timezone.utc)
    s = config.settings
    cutoff = now - timedelta(days=s.days)
    index = {e.name: e for e in config.entities}

    relevant = []
    kept: Counter[str] = Counter()
    dropped: dict[str, list[str]] = {}
    too_old: Counter[str] = Counter()
    for item in items:
        if item.published and item.published < cutoff:
            too_old[item.query_entity] += 1
            continue
        item.entities = match_entities(item, config.entities, s.context_terms)
        if not item.entities:
            dropped.setdefault(item.query_entity, []).append(item.title)
            continue
        kept[item.query_entity] += 1
        relevant.append(item)
    # Per-search tuning aid: how much each search keeps, and what the context check throws away.
    for name, titles in dropped.items():
        log.info("filter %-30s kept %3d, dropped %3d  e.g. %s", name, kept[name], len(titles), " | ".join(titles[:3]))
    for name, n in too_old.items():
        log.info("filter %-30s %3d items older than %d days skipped", name, n, s.days)

    unique = dedupe(relevant)
    for item in unique:
        item.id = item_id(item)
        item.categories = classify(item, s.categories)
        item.score = score(item, index, now)
    unique.sort(key=lambda i: (i.score, i.published or now), reverse=True)
    # Busy topics (e.g. gold price news) keep only their newest max_items items.
    caps = {e.name: e.max_items for e in config.entities if e.max_items}
    if caps:
        newest = sorted(unique, key=lambda i: i.published or now, reverse=True)
        taken: Counter[str] = Counter()
        drop = set()
        for item in newest:
            # Items merged from two capped searches (same headline in zh-TW and zh-CN) count against the first.
            if item.entities and all(e in caps for e in item.entities):
                name = item.entities[0]
                taken[name] += 1
                if taken[name] > caps[name]:
                    drop.add(id(item))
        unique = [i for i in unique if id(i) not in drop]
    noise = [i for i in unique if is_noise(i)]
    if noise:
        log.warning("noise filter: %d dropped  e.g. %s", len(noise), " | ".join(i.title[:40] for i in noise[:5]))
    return [i for i in unique if not is_noise(i)]


def hot_keywords(items: list[NewsItem], terms: list[str], top: int = 15) -> list[tuple[str, int]]:
    counts: Counter[str] = Counter()
    for item in items:
        low = item.text.lower()
        for t in terms:
            if _contains(low, t):
                counts[t] += 1
    return counts.most_common(top)
