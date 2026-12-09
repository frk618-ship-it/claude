"""More free news sources: the GDELT DOC 2.0 API and company filings (MOPS 重大訊息, cninfo 公告).

- GDELT (https://api.gdeltproject.org/api/v2/doc/doc): free, no key, a global multilingual index that
  catches regional media Google News misses. Queried by groups of target makers / distributors /
  equipment makers (English names) and by the industry topics, one request every few seconds.
- 公開資訊觀測站 重大訊息: the TWSE and TPEx open-data feeds of the latest day's material announcements
  (openapi.twse.com.tw, www.tpex.org.tw). Run daily, so each day's filings are picked up.
- 巨潮資訊 cninfo: announcements of the A-share companies in the watchlist over the last `days` days.

Filings are first-hand and earlier than the press, but most are routine, so target makers keep all but
the boilerplate (legal opinions, board procedure, ...), while chip / packaging makers keep only those
about capital spending, new plants, capital increases or M&A. Filing items are tagged edition
"official" and tied to their company, so the context-word filter does not drop them.
"""

from __future__ import annotations

import json
import logging
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Callable
from zoneinfo import ZoneInfo

from .config import Config, Entity
from .models import NewsItem

log = logging.getLogger(__name__)

Fetcher = Callable[[str], bytes]
Poster = Callable[[str, dict], bytes]

OFFICIAL = "official"
TAIPEI = ZoneInfo("Asia/Taipei")
SHANGHAI = ZoneInfo("Asia/Shanghai")
UA = "Mozilla/5.0 (compatible; TargetNewsAgent/1.0)"

# ---------------------------------------------------------------------------------------------- GDELT
GDELT_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
GDELT_ROLES = ("producer", "distributor", "equipment")
GDELT_GROUP = 8            # company names per query (GDELT limits query length)
GDELT_DELAY = 6.0          # GDELT asks for at most one request every 5 seconds
GDELT_MAX = 75
GDELT_LANG = {"english": "en", "chinese": "zh-CN", "japanese": "ja", "korean": "ko"}
GDELT_CONTEXT = '(sputtering OR "sputter target" OR PVD OR "thin film")'


def _ascii_names(e: Entity) -> list[str]:
    """English aliases long enough for GDELT (it rejects very short words)."""
    return [a for a in e.aliases if a.isascii() and len(a) >= 4]


def gdelt_queries(config: Config) -> list[tuple[str, str]]:
    """(query, entity name for topic queries) pairs."""
    out: list[tuple[str, str]] = []
    plain, ctx = [], []
    for e in config.entities:
        if e.is_topic:
            names = _ascii_names(e)
            if names and e.role == "topic":
                out.append(("(" + " OR ".join(f'"{n}"' for n in names) + ")", e.name))
            continue
        if e.role in GDELT_ROLES:
            (ctx if e.require_context or e.context_terms else plain).extend(_ascii_names(e))
    for names, suffix in ((plain, ""), (ctx, " " + GDELT_CONTEXT)):
        for i in range(0, len(names), GDELT_GROUP):
            chunk = names[i:i + GDELT_GROUP]
            q = f'"{chunk[0]}"' if len(chunk) == 1 else "(" + " OR ".join(f'"{n}"' for n in chunk) + ")"
            out.append((q + suffix, ""))
    return out


def gdelt_url(query: str, days: int) -> str:
    params = {"query": query, "mode": "artlist", "format": "json", "maxrecords": str(GDELT_MAX),
              "timespan": f"{max(1, days)}d", "sort": "datedesc"}
    return GDELT_URL + "?" + urllib.parse.urlencode(params)


def parse_gdelt(data: bytes, query_entity: str = "") -> list[NewsItem]:
    try:
        doc = json.loads(data.decode("utf-8", "replace"))
    except ValueError:  # GDELT answers plain text for bad queries / rate limits
        log.warning("GDELT: %s", data[:160].decode("utf-8", "replace").strip())
        return []
    items = []
    for a in doc.get("articles") or []:
        title, url = (a.get("title") or "").strip(), a.get("url") or ""
        if not title or not url:
            continue
        try:
            published = datetime.strptime(a.get("seendate", ""), "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        except ValueError:
            published = None
        items.append(NewsItem(title=title, link=url, source=a.get("domain") or "GDELT", published=published,
                              edition=GDELT_LANG.get((a.get("language") or "").lower(), ""), query_entity=query_entity))
    return items


def collect_gdelt(config: Config, fetch: Fetcher, sleep: Callable[[float], None] = time.sleep) -> list[NewsItem]:
    items: list[NewsItem] = []
    for i, (query, entity) in enumerate(gdelt_queries(config)):
        if i:
            sleep(GDELT_DELAY)
        got = None
        for attempt in range(3):  # GDELT answers 429 / resets the connection when called too often
            try:
                got = parse_gdelt(fetch(gdelt_url(query, config.settings.days)), entity)
                break
            except Exception as exc:
                log.warning("GDELT fetch failed (%s, try %d): %s", query[:60], attempt + 1, exc)
                sleep(GDELT_DELAY * (attempt + 2))
        if got is None:
            continue
        log.info("%-12s %-30s %3d items", "GDELT", (entity or query)[:30], len(got))
        items.extend(got)
    return items


# ------------------------------------------------------------------------------------- company filings
CAPEX_WORDS = ("取得機器設備", "取得設備", "機器設備", "廠務工程", "工程合約", "使用權資產", "資本預算", "資本支出", "擴建", "擴產", "擴充產能", "新廠",
               "廠房", "取得不動產", "土地", "增資", "併購", "合併", "收購", "投資",
               "扩产", "扩建", "扩充产能", "新建", "建设项目", "投资建设", "购买设备", "增资", "收购", "并购", "募集资金")
ROUTINE_WORDS = ("法律意见", "核查意见", "独立董事", "监事会", "股东大会", "股东会", "章程", "管理制度", "工作细则",
                 "议事规则", "英文版", "保荐", "审计报告", "鉴证报告", "专项说明", "公开征集", "董事津贴", "担保",
                 "資金貸與", "背書保證", "擔保", "股東會", "股東大會", "股東常會", "股東臨時會", "更正", "補充公告",
                 # board elections and related-party transactions
                 "换届", "換屆", "董事改選", "全面改選", "董事候选人", "董事候選人",
                 "关联交易", "關聯交易", "關係人交易",
                 # investor-conference invitations and notices
                 "法人說明會", "法說會", "受邀參加", "投資論壇", "业绩说明会", "投资者关系活动", "投资者交流",
                 "投资者说明会", "调研活动")


# Procedural filings whose title says nothing about the business: the generic board-meeting minutes
# ("第四届董事会第四十四次会议决议公告") and share-buyback progress / account notices.
ROUTINE_PATTERNS = (
    re.compile(r"董事[会會]第.{1,8}次(会议|會議)(决议|決議)"),
    re.compile(r"回[购購].{0,12}(进展|進展|专用|專用|账户|帳戶|实施结果|實施結果)"),
    re.compile(r"買回.{0,12}(執行情形|進度|專戶)"),
)


def _keep_filing(entity: Entity, title: str) -> bool:
    if any(w in title for w in ROUTINE_WORDS) or any(p.search(title) for p in ROUTINE_PATTERNS):
        return False
    return entity.role == "producer" or any(w in title for w in CAPEX_WORDS)


def _tw_code(ticker: str) -> str:
    """Taiwan listing code: '2330.TW' / '3711.TW' / '1785' -> digits; Tokyo ('5016.T'), HK, A-shares -> ''."""
    code, _, exch = ticker.partition(".")
    return code if code.isdigit() and len(code) == 4 and exch in ("", "TW", "TWO") else ""


def _roc_datetime(date: str, clock: str = "") -> datetime | None:
    """'1151207' + '83010' -> 2026-12-07 08:30:10 Taipei."""
    try:
        y, m, d = int(date[:-4]) + 1911, int(date[-4:-2]), int(date[-2:])
        c = (clock or "0").zfill(6)
        return datetime(y, m, d, int(c[:2]), int(c[2:4]), int(c[4:6]), tzinfo=TAIPEI)
    except (ValueError, TypeError):
        return None


MOPS_FEEDS = (
    ("https://openapi.twse.com.tw/v1/opendata/t187ap04_L", "公司代號", "公司名稱"),
    ("https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap04_O", "SecuritiesCompanyCode", "CompanyName"),
)


def parse_mops(data: bytes, by_code: dict[str, Entity], code_key: str, name_key: str) -> list[NewsItem]:
    rows = json.loads(data.decode("utf-8-sig", "replace"))
    items = []
    for r in rows if isinstance(rows, list) else []:
        r = {k.strip(): v for k, v in r.items()}  # the TWSE feed has a key "主旨 " with a trailing space
        e = by_code.get(str(r.get(code_key, "")).strip())
        subject = re.sub(r"\s+", " ", str(r.get("主旨", ""))).strip()
        if e is None or not subject or not _keep_filing(e, subject):
            continue
        date, clock = str(r.get("發言日期", "")), str(r.get("發言時間", ""))
        detail = re.sub(r"\s+", " ", str(r.get("說明", ""))).strip()
        items.append(NewsItem(
            title=f"{r.get(name_key) or e.aliases[0]}:{subject}",
            link=f"https://mopsov.twse.com.tw/mops/web/t05st01?co_id={r.get(code_key)}&date={date}&time={clock}",
            source="公開資訊觀測站", published=_roc_datetime(date, clock),
            snippet=detail[:300], edition=OFFICIAL, query_entity=e.name))
    return items


def collect_mops(config: Config, fetch: Fetcher) -> list[NewsItem]:
    by_code = {c: e for e in config.entities if (c := _tw_code(e.ticker)) and not e.is_topic}
    items: list[NewsItem] = []
    for url, code_key, name_key in MOPS_FEEDS:
        try:
            got = parse_mops(fetch(url), by_code, code_key, name_key)
        except Exception as exc:
            log.warning("MOPS 重大訊息 fetch failed (%s): %s", url, exc)
            continue
        log.info("%-12s %-30s %3d items", "MOPS", url.rsplit("/", 1)[-1], len(got))
        items.extend(got)
    return items


CNINFO = "https://www.cninfo.com.cn/new"


def http_post(url: str, fields: dict, timeout: float = 20.0) -> bytes:
    req = urllib.request.Request(url, data=urllib.parse.urlencode(fields).encode(),
                                 headers={"User-Agent": UA, "Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def parse_cninfo(data: bytes, entity: Entity) -> list[NewsItem]:
    items = []
    for a in json.loads(data.decode("utf-8", "replace")).get("announcements") or []:
        title = re.sub(r"<[^>]+>", "", a.get("announcementTitle") or "").strip()
        if not title or not _keep_filing(entity, title):
            continue
        ts = a.get("announcementTime")
        items.append(NewsItem(
            title=f"{a.get('secName') or entity.aliases[0]}:{title}",
            link="https://static.cninfo.com.cn/" + (a.get("adjunctUrl") or f"id/{a.get('announcementId')}"),
            source="巨潮資訊", published=datetime.fromtimestamp(ts / 1000, timezone.utc) if ts else None,
            edition=OFFICIAL, query_entity=entity.name))
    return items


def collect_cninfo(config: Config, post: Poster = http_post, sleep: Callable[[float], None] = time.sleep,
                   now: datetime | None = None) -> list[NewsItem]:
    now = (now or datetime.now(timezone.utc)).astimezone(SHANGHAI)
    window = f"{(now - timedelta(days=config.settings.days)):%Y-%m-%d}~{now:%Y-%m-%d}"
    items: list[NewsItem] = []
    for e in config.entities:
        code, _, exch = e.ticker.partition(".")
        if e.is_topic or exch not in ("SZ", "SS") or not code.isdigit():
            continue
        try:
            found = json.loads(post(f"{CNINFO}/information/topSearch/query", {"keyWord": code, "maxNum": "5"}))
            org = next((f["orgId"] for f in found if f.get("code") == code), None)
            if not org:
                log.warning("cninfo: no orgId for %s", code)
                continue
            sleep(1.0)
            data = post(f"{CNINFO}/hisAnnouncement/query", {
                "stock": f"{code},{org}", "column": "szse" if exch == "SZ" else "sse", "pageNum": "1",
                "pageSize": "30", "tabName": "fulltext", "seDate": window, "isHLtitle": "true"})
            got = parse_cninfo(data, e)
        except Exception as exc:
            log.warning("cninfo fetch failed (%s): %s", e.name, exc)
            continue
        log.info("%-12s %-30s %3d items", "cninfo", e.name, len(got))
        items.extend(got)
        sleep(1.0)
    return items
