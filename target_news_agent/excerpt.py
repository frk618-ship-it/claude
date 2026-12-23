"""Opening lines of each story, so summaries rest on more than a headline.

Google News feeds carry no text and only an encoded link (its robots.txt closes the redirect pages), so each
headline is looked up in Bing News RSS, which gives the publisher's own blurb and address. When the publisher's
robots.txt allows it the page is fetched too, and its opening is used only if the blurb is found in it: consent
walls, login pages and other stories never match. Only a short excerpt is kept; the link leads to the full text.
"""

from __future__ import annotations

import logging
import re
import time
import zlib
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from difflib import SequenceMatcher
from html.parser import HTMLParser
from typing import Callable
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.robotparser import RobotFileParser

from .models import NewsItem
from .processing import normalize_title
from .sources import USER_AGENT, bing_news_url, http_fetch, parse_feed

log = logging.getLogger(__name__)

EXCERPT_CHARS = 500
MAX_PAGE_BYTES = 3_000_000
MIN_SIMILARITY = 0.88
_AGENT = "TargetNewsAgent"
_FOOTER_RE = re.compile(r"關於我們|隱私權?政策|著作權|版權所有|All rights reserved|©|無断転載|무단\s?전재", re.I)


def same_story(a: str, b: str) -> bool:
    """Same headline, allowing a cut-off end or small edits, but never different figures or dates."""
    x, y = normalize_title(a), normalize_title(b)
    short, long = sorted((x, y), key=len)
    if len(short) < 8:
        return x == y
    if long.startswith(short) and len(short) >= 12:
        return True
    return re.findall(r"\d+", x) == re.findall(r"\d+", y) and SequenceMatcher(None, x, y).ratio() >= MIN_SIMILARITY


def headline(title: str) -> str:
    """The title without trailing site or section names ("… | 熱門話題", "… - 日報")."""
    head = re.split(r"\s*[|｜丨]\s*|\s*[-–] (?=[^-–]{1,20}$)", title)[0].strip()
    return head if len(normalize_title(head)) >= 12 else title


def has_text(item: NewsItem) -> bool:
    """False for no snippet, or one that only repeats the headline and the publisher."""
    return len(item.snippet) >= 40 and not _key(item.snippet).startswith(_key(item.title)[:30])


def original_url(link: str) -> str:
    """Publisher address inside a Bing redirect link."""
    parts = urlsplit(link)
    if (parts.hostname or "").endswith("bing.com"):
        link = parse_qs(parts.query).get("url", [""])[0]
        parts = urlsplit(link)
    host = parts.hostname or ""
    return link if parts.scheme in ("http", "https") and re.search(r"\.[a-z][a-z-]+$", host) else ""


def look_up(item: NewsItem, edition: dict[str, str], fetch: Callable) -> tuple[str, str]:
    """(blurb, publisher address) of the same story in Bing News; empty strings when it is not listed."""
    title = headline(item.title)
    for hit in parse_feed(fetch(bing_news_url(title, edition))):
        near = not (item.published and hit.published) or abs(item.published - hit.published) <= timedelta(days=4)
        if near and (same_story(title, hit.title) or same_story(title, headline(hit.title))):
            return hit.snippet, original_url(hit.link)
    return "", ""


class _Page(HTMLParser):
    """Text of a page as <p> paragraphs, as blocks (for pages that use <br> or <div> instead), and its titles."""

    _SKIP = {"script", "style", "noscript", "nav", "footer", "aside", "form", "button", "figcaption"}
    _BLOCK = {"p", "br", "div", "article", "section", "td", "li", "h1", "h2", "h3", "header", "main", "title"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.paras: list[str] = []
        self.blocks: list[str] = []
        self.titles: list[str] = []
        self._para: list[str] | None = None
        self._block: list[str] = []
        self._skip = 0
        self._title = False

    @staticmethod
    def _add(buf: list[str] | None, out: list[str]) -> None:
        text = re.sub(r"\s+", " ", "".join(buf or [])).strip()
        if text and not _FOOTER_RE.search(text):
            out.append(text)

    def end_para(self) -> None:
        self._add(self._para, self.paras)
        self._para = None

    def end_block(self) -> None:
        self._add(self._block, self.blocks)
        self._block = []

    def handle_starttag(self, tag, attrs):
        if tag in self._BLOCK:
            self.end_block()
        if tag in self._SKIP:
            self._skip += 1
        elif tag == "p":
            self.end_para()
            self._para = []
        elif tag == "br" and self._para is not None:
            self._para.append(" ")
        elif tag == "meta" and dict(attrs).get("property") == "og:title":
            self.titles.append(dict(attrs).get("content") or "")
        elif tag in ("title", "h1"):
            self._title = True

    def handle_endtag(self, tag):
        if tag in self._SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag in ("p", "div", "article", "section"):
            self.end_para()
        elif tag in ("title", "h1") and self._title:
            self._title = False
            self._add(self._block, self.titles)
        if tag in self._BLOCK:
            self.end_block()

    def handle_data(self, data):
        if self._skip:
            return
        self._block.append(data)
        if self._para is not None:
            self._para.append(data)


def parse_page(page: bytes) -> _Page:
    if page[:2] == b"\x1f\x8b":     # some sites compress whether asked to or not
        page = zlib.decompressobj(31).decompress(page, MAX_PAGE_BYTES)
    m = re.search(rb"""charset=["']?([\w-]+)""", page[:4096])
    try:
        text = page.decode(m.group(1).decode() if m else "utf-8", "replace")
    except LookupError:
        text = page.decode("utf-8", "replace")
    parser = _Page()
    parser.feed(text)
    parser.end_para()
    parser.end_block()
    return parser


def _key(text: str) -> str:
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", text)).lower()


def opening(page: _Page, blurb: str, title: str, limit: int = EXCERPT_CHARS) -> str:
    """The article's opening, or "" when the page is not clearly this story.

    Normally the text around the blurb. When the blurb was written separately (a meta description), a page that
    carries the same headline gives its first real paragraphs.
    """
    k = _key(blurb)
    probes = [k[i:i + 16] for i in (0, len(k) // 3, len(k) // 2) if len(k[i:i + 16]) >= 12]
    for texts, back in ((page.paras, 2), (page.blocks, 0)):
        at = next((n for n, p in enumerate(texts) if any(q in _key(p) for q in probes)), None)
        if at is not None:
            before = [p for p in texts[max(0, at - back):at] if len(p) >= 40]
            after = [p for p in texts[at + 1:at + 6] if back or len(p) >= 40]
            return cut(" ".join(before + [texts[at]] + after), limit)
    if any(same_story(title, t) or same_story(title, headline(t)) for t in page.titles):
        return cut(" ".join([p for p in page.paras if len(p) >= 60][:4]), limit)
    return ""


def cut(text: str, limit: int = EXCERPT_CHARS) -> str:
    """Shorten to the limit, at the end of a sentence when one is near."""
    if len(text) <= limit:
        return text
    head = text[:limit]
    end = max(head.rfind(c) for c in "。!?！？") + 1 or head.rfind(". ") + 1
    return head[:end] if end >= limit * 0.6 else head.rstrip() + "…"


class _Robots:
    def __init__(self, fetch: Callable) -> None:
        self._fetch, self._sites = fetch, {}

    def allows(self, url: str) -> bool:
        p = urlsplit(url)
        site = f"{p.scheme}://{p.netloc}"
        if site not in self._sites:
            rules: RobotFileParser | None = RobotFileParser()
            try:
                rules.parse(self._fetch(site + "/robots.txt").decode("utf-8", "replace").splitlines())
            except HTTPError as exc:
                rules = None if exc.code in (401, 403, 429) or exc.code >= 500 else rules
                if rules:
                    rules.parse([])     # no robots.txt: nothing is closed
            except Exception:
                rules = None
            self._sites[site] = rules
        rules = self._sites[site]
        return bool(rules and rules.can_fetch(_AGENT, url))


def page_fetch(url: str) -> bytes:
    import urllib.request

    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.read(MAX_PAGE_BYTES)


def add_excerpts(items: list[NewsItem], editions: dict[str, dict[str, str]], *, fetch: Callable = http_fetch,
                 fetch_page: Callable = page_fetch, sleep: Callable[[float], None] = time.sleep,
                 budget: float = 240, delay: float = 0.6) -> tuple[int, int]:
    """Fill the snippet of items that have none. Returns (blurbs found, of which replaced by the page's opening).

    Stops looking up after ``budget`` seconds or three refusals in a row; the report never depends on it.
    """
    fallback = next(iter(editions.values()), None)
    started, refused, found = time.monotonic(), 0, []
    for item in items:
        edition = editions.get(item.edition) or fallback
        if item.edition == "official" or has_text(item) or not edition:
            continue
        if refused >= 3 or time.monotonic() - started > budget:
            log.warning("excerpts: stopped early (%s)", "refused" if refused >= 3 else "out of time")
            break
        try:
            blurb, url = look_up(item, edition, fetch)
            refused = 0
        except Exception as exc:
            refused += 1
            log.info("excerpt lookup failed: %s", exc)
            blurb = url = ""
        if len(blurb) >= 20 and not same_story(blurb, item.title):
            item.snippet = cut(blurb)
            if url:
                found.append((item, url, blurb))
        sleep(delay)

    robots = _Robots(fetch_page)

    def read(job) -> bool:
        item, url, blurb = job
        try:
            text = opening(parse_page(fetch_page(url)), blurb, headline(item.title)) if robots.allows(url) else ""
        except Exception as exc:
            log.info("page not read (%s): %s", urlsplit(url).hostname, exc)
            return False
        if len(text) <= len(item.snippet):
            return False
        item.snippet = text
        return True

    with ThreadPoolExecutor(4) as pool:
        pages = sum(pool.map(read, found))
    blurbs = sum(1 for i in items if has_text(i) and i.edition != "official")
    log.warning("excerpts: %d of %d items have text, %d from the publisher's page", blurbs, len(items), pages)
    return blurbs, pages
