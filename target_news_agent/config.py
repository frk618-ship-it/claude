"""Load the watchlist / settings YAML into typed objects."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

ROLE_LABELS = {
    "producer": "生產商",
    "distributor": "銷售商",
    "equipment": "濺鍍設備商",
    "process": "製程相關(PVD 半導體廠)",
    "packaging": "封裝廠(PVD)",
    "topic": "產業主題",
    "metals": "貴金屬行情",
    "recycling": "靶材回收循環",
}


@dataclass
class Entity:
    name: str
    role: str
    aliases: list[str]
    region: str = ""
    ticker: str = ""
    require_context: bool = False
    editions: list[str] = field(default_factory=list)
    # Own context words (e.g. sputtering / PVD for equipment makers); empty = the global ones.
    context_terms: list[str] = field(default_factory=list)
    # False = search by name only and leave the context check to the local filter
    # (a long OR clause can make Google ignore the date limit and return old articles).
    query_context: bool = True
    # Keep at most this many items from this search per run (0 = no limit); for very busy topics.
    max_items: int = 0
    # Topic searches only: the item must ALSO mention one of these (on top of context_terms),
    # e.g. recycling news must mention targets / sputtering, not just recycling.
    also_terms: list[str] = field(default_factory=list)

    @property
    def role_label(self) -> str:
        return ROLE_LABELS.get(self.role, self.role)

    @property
    def is_topic(self) -> bool:
        return self.role in ("topic", "metals", "recycling")


@dataclass
class Settings:
    days: int = 3
    request_delay: float = 0.6
    default_editions: list[str] = field(default_factory=lambda: ["zh-TW", "en"])
    editions: dict[str, dict[str, str]] = field(default_factory=dict)
    google_news: bool = True
    bing_news: bool = False
    gdelt: bool = False         # GDELT DOC 2.0 API (free, no key): multilingual global news
    announcements: bool = False  # company filings: MOPS 重大訊息 (TWSE/TPEx open data) and cninfo 公告
    excerpts: bool = False      # look up each story's opening lines (excerpt.py)
    rerun_check: bool = False   # look for older copies of each headline (rerun.py)
    feeds: list[dict[str, str]] = field(default_factory=list)
    context_terms: list[str] = field(default_factory=list)
    query_context_terms: list[str] = field(default_factory=list)
    categories: dict[str, list[str]] = field(default_factory=dict)
    hot_terms: list[str] = field(default_factory=list)
    site_url: str = ""  # public URL of the site; used for absolute og:image / og:url links
    keep_days: int = 365  # daily reports older than this are deleted after each run; 0 keeps them all


@dataclass
class ResearchSettings:
    """Journal / preprint search on target manufacturing technology (section `research:`)."""

    enabled: bool = True
    days: int = 30
    per_query: int = 50
    request_delay: float = 1.0
    openalex: bool = True
    arxiv: bool = True
    mailto: str = ""
    queries: list[str] = field(default_factory=list)
    arxiv_queries: list[str] = field(default_factory=list)
    feeds: list[dict[str, str]] = field(default_factory=list)
    topics: dict[str, list[str]] = field(default_factory=dict)


@dataclass
class Config:
    settings: Settings
    entities: list[Entity]
    research: ResearchSettings | None = None
    metals: list = field(default_factory=list)  # list[metals.MetalSpec]
    forecasts: list[dict] = field(default_factory=list)  # market forecasts (forecasts.yaml) for the site and the digest
    quiz: list[dict] = field(default_factory=list)  # fixed questions for the knowledge game (quiz.yaml)
    makers: list[dict] = field(default_factory=list)  # listed target makers (target_makers.yaml) for game questions
    updates: list[dict] = field(default_factory=list)  # new site features announced on the homepage (updates.yaml)

    @property
    def market_context(self) -> str:
        """Industry background for the digest prompt, from the forecasts' `context` lines."""
        return "\n".join(f"- {f['context'].strip()}" for f in self.forecasts if f.get("context"))


def load_config(path: str | Path) -> Config:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    s = raw.get("settings", {}) or {}
    sources = s.get("sources", {}) or {}
    settings = Settings(
        days=int(s.get("days", 3)),
        request_delay=float(s.get("request_delay", 0.6)),
        default_editions=list(s.get("default_editions", ["zh-TW", "en"])),
        editions=dict(s.get("editions", {}) or {}),
        google_news=bool(sources.get("google_news", True)),
        bing_news=bool(sources.get("bing_news", False)),
        gdelt=bool(sources.get("gdelt", False)),
        announcements=bool(sources.get("announcements", False)),
        excerpts=bool(sources.get("excerpts", False)),
        rerun_check=bool(sources.get("rerun_check", False)),
        feeds=list(sources.get("feeds", []) or []),
        context_terms=[str(t) for t in s.get("context_terms", [])],
        query_context_terms=[str(t) for t in s.get("query_context_terms") or s.get("context_terms", [])],
        categories={k: [str(t) for t in v] for k, v in (s.get("categories", {}) or {}).items()},
        hot_terms=[str(t) for t in s.get("hot_terms", [])],
        site_url=str(s.get("site_url", "") or ""),
        keep_days=int(s.get("keep_days", 365) or 0),
    )

    entities = []
    for e in raw.get("entities", []) or []:
        aliases = [str(a) for a in e.get("aliases", [])]
        if not aliases:
            raise ValueError(f"entity {e.get('name')!r} has no aliases")
        editions = list(e.get("editions") or settings.default_editions)
        unknown = [ed for ed in editions if ed not in settings.editions]
        if unknown:
            raise ValueError(f"entity {e.get('name')!r} uses unknown editions {unknown}")
        entities.append(
            Entity(
                name=str(e["name"]),
                role=str(e.get("role", "producer")),
                aliases=aliases,
                region=str(e.get("region", "")),
                ticker=str(e.get("ticker", "") or ""),
                require_context=bool(e.get("require_context", False)),
                editions=editions,
                context_terms=[str(t) for t in e.get("context_terms") or []],
                query_context=bool(e.get("query_context", True)),
                max_items=int(e.get("max_items", 0) or 0),
                also_terms=[str(t) for t in e.get("also_terms") or []],
            )
        )
    research = None
    r = raw.get("research")
    if r:
        sources = r.get("sources", {}) or {}
        research = ResearchSettings(
            enabled=bool(r.get("enabled", True)),
            days=int(r.get("days", 30)),
            per_query=int(r.get("per_query", 50)),
            request_delay=float(r.get("request_delay", 1.0)),
            openalex=bool(sources.get("openalex", True)),
            arxiv=bool(sources.get("arxiv", True)),
            mailto=str(r.get("mailto", "") or ""),
            queries=[str(q) for q in r.get("queries", [])],
            arxiv_queries=[str(q) for q in r.get("arxiv_queries", []) or []],
            feeds=list(sources.get("feeds", []) or []),
            topics={k: [str(t) for t in v] for k, v in (r.get("topics", {}) or {}).items()},
        )
    from .metals import MetalSpec

    m = raw.get("metals") or {}
    metals = [
        MetalSpec(name=str(x["name"]), code=str(x["code"]), stooq=str(x.get("stooq", "") or ""),
                  yahoo=str(x.get("yahoo", "") or ""), unit=str(x.get("unit", "USD/oz")),
                  settle=str(x.get("settle", "") or ""))
        for x in (m.get("symbols") or [])
    ] if m.get("enabled", True) else []
    # Market forecasts: settings.forecasts_file (relative to this config), default forecasts.yaml next to it.
    forecasts = _sibling(path, s.get("forecasts_file", "forecasts.yaml"), "forecasts")
    # Knowledge game: fixed questions, and the listed makers from the financial dashboard's config.
    quiz = _sibling(path, s.get("quiz_file", "quiz.yaml"), "questions")
    makers = _sibling(path, s.get("makers_file", "target_makers.yaml"), "companies")
    updates = _sibling(path, s.get("updates_file", "updates.yaml"), "updates")
    return Config(settings=settings, entities=entities, research=research, metals=metals, forecasts=forecasts,
                  quiz=quiz, makers=makers, updates=updates)


def _sibling(config_path: str | Path, name: str, key: str) -> list:
    """A list from another YAML file next to the config (missing file = empty)."""
    path = Path(config_path).parent / str(name)
    if not path.exists():
        return []
    return (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get(key) or []
