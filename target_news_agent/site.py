"""Static news site for GitHub Pages, built from the JSON reports in reports/.

index.html shows the latest report and YYYY-MM-DD.html keeps every earlier one.
Titles and abstracts are shown in Traditional Chinese (see translate.py). Each item gets a "kind" label (news,
filing, market data, forum, research, profile page) so readers can tell real
news from the market-data and forum noise that news search also returns.
"""

from __future__ import annotations

import html
import json
import re
import shutil
from collections import Counter, OrderedDict
from datetime import date
from pathlib import Path

from .config import Config
from .charts import CHART_SCRIPT, CHART_STYLE, columns, hbar, index_lines, meter
from .fabnav import fab_nav
from .taste import FONT_LINKS
from .icons import SPRITE, favicon_href, icon, topic_icon
from .research import GENERAL_TOPIC
from .thumbs import pick as pick_thumb
from .events import group_events
from .translate import to_traditional

OG_IMAGE = Path(__file__).with_name("assets") / "og.png"  # 1200x630 share-preview image
VENDOR = Path(__file__).with_name("assets") / "vendor"
SPUTTER = Path(__file__).with_name("assets") / "sputter"  # 鍍膜工坊: the catching game shown in a tab of quiz.html
HOME_PAGE = "home"  # `current` value for the combined homepage
REPORT_RE = re.compile(r"^\d{4}-\d{2}-\d{2}\.json$")

KINDS = OrderedDict([
    ("news", "新聞"),
    ("filing", "公司公告"),
    ("recycling", "回收循環"),
    ("market", "行情數據"),
    ("forum", "論壇與自媒體"),
    ("research", "市場報告"),
    ("profile", "資料頁"),
    ("metals", "貴金屬行情"),
])
SIGNAL_KINDS = ("news", "filing", "recycling")
RECYCLING_CATEGORY = "回收與循環"

_MARKET_RE = re.compile(
    r"主力资金|主力資金|股东户数|股東戶數|开盘|開盤|低开|低開|賣超|买超|買超|周KD|週KD|大阳线|跌近|涨停|漲停|Decline|shares? (?:rose|fell)|stock (?:rose|fell)"
    # quote pages, fund flows, block trades, dividends, short interest, valuation scores and daily stock recaps
    r"|融资净|融資淨|净买入|淨買入|净卖出|淨賣出|大宗交易|出来高|出來高|起漲K線|复盘|復盤|覆盤|早评|早評"
    r"|stock price, news, quote|\bStock Price\b|Short Interest|Ex-Dividend|GF Value|GF Score|Seasonality|Stock Forecast", re.I)
_RESEARCH_RE = re.compile(r"市場|市场|Market|レポート|予測|CAGR", re.I)
_FILING_RE = re.compile(r"\(\d{6}\)[::]|公告")


def item_kind(item: dict) -> str:
    title, source = item.get("title", ""), item.get("source", "")
    if item.get("entities") and all(e.startswith(METAL_PREFIX) for e in item["entities"]):
        return "metals"
    if "企業情報" in title or "個股概覽" in title:
        return "profile"
    if "股市爆料同學會" in title or source in ("财富号", "財富號", "PTT", "Mobile01", "YouTube"):
        return "forum"
    if any(e.startswith(TOPIC_PREFIXES + (RECYCLE_PREFIX,)) for e in item.get("entities", [])) and _RESEARCH_RE.search(title):
        return "research"
    if source == "中财网" or _FILING_RE.search(title):
        return "filing"
    if _MARKET_RE.search(title):
        return "market"
    if item.get("entities") and all(e.startswith(RECYCLE_PREFIX) for e in item["entities"]):
        return "recycling"
    return "news"


def is_low(item: dict) -> bool:
    """Little to act on: quotes, forums, reports and profile pages, or a story Claude rated 1 of 5."""
    return item["kind"] not in SIGNAL_KINDS or item.get("importance") == 1 or bool(item.get("rerun_of"))


KEY_IMPORTANCE = 4  # stories rated this or higher are pinned and carry a "why it matters" line
CUSTOMER_ROLES = {"process", "packaging"}
# when Claude gave no reason: the story's first category, read from the side of the first company's role
_WHY = {
    "擴產與投資": ("靶材需求:客戶擴產與資本支出", "靶材供給:靶材廠產能擴充", "靶材需求:設備商接單與擴產"),
    "營收與財報": ("靶材需求:客戶營運與資本支出動向", "競爭格局:靶材廠營運表現", "靶材需求:設備商營運反映機台需求"),
    "併購與合作": ("靶材需求:客戶合作與產能布局", "競爭格局:併購與策略合作", "競爭格局:設備商合作與訂單"),
    "原物料與價格": ("原料成本:金屬與原料價格變動",) * 3,
    "技術與新產品": ("技術趨勢:客戶製程與材料變化", "技術趨勢:靶材新產品與製程", "技術趨勢:濺鍍設備新機種"),
    "客戶與供應鏈": ("靶材需求:客戶供應鏈與產能變化", "競爭格局:供應鏈與客戶認證", "靶材需求:設備供應鏈變化"),
    "回收與循環": ("原料成本:回收再生與循環供應",) * 3,
    "政策與貿易": ("政策風險:關稅、管制與補貼",) * 3,
}


def why(item: dict) -> str:
    """Why a key story matters: Claude's reason, else one inferred from its category and companies."""
    if (item.get("importance") or 0) < KEY_IMPORTANCE:
        return ""
    if item.get("reason"):
        return item["reason"]
    roles = item.get("roles") or []
    side = 0 if roles and roles[0] in CUSTOMER_ROLES else 2 if roles and roles[0] == "equipment" else 1
    for cat in item.get("categories") or []:
        if cat in _WHY:
            return _WHY[cat][side]
    return ""


def pick_events(items: list[dict], config: Config) -> list[dict]:
    """One card per event: the best-rated report leads, the rest ride along as item["also"]."""
    reps = []
    for group in group_events(items, config):
        lead = max(group, key=lambda it: (it["kind"] in SIGNAL_KINDS, it.get("importance", 0), bool(it.get("summary")), it.get("score", 0)))
        lead["also"] = [it for it in group if it is not lead]
        lead["ev_entities"] = list(dict.fromkeys(e for it in group for e in it.get("entities", [])))
        reps.append(lead)
    return reps


# Industry-wide searches are named after their search phrase; show which language edition they cover instead.
TOPIC_PREFIXES = ("產業綜合", "設備綜合")
METAL_PREFIX = "行情綜合"
RECYCLE_PREFIX = "回收綜合"
TOPIC_LABELS = {
    "回收綜合:靶材回收": "靶材回收循環(繁中)", "回收綜合:靶材回收(简)": "靶材回收循環(簡中)",
    "回收綜合:Target Recycling": "靶材回收循環(英文)", "回收綜合:ターゲットリサイクル": "靶材回收循環(日文)",
    "行情綜合:貴金屬": "貴金屬行情(繁中)", "行情綜合:贵金属": "貴金屬行情(簡中)", "行情綜合:Precious Metals": "貴金屬行情(英文)",
    "行情綜合:貴金属相場": "貴金屬行情(日文)", "行情綜合:귀금속 시세": "貴金屬行情(韓文)",
    "設備綜合:濺鍍設備": "濺鍍設備綜合(繁中)", "設備綜合:溅射设备": "濺鍍設備綜合(簡中)",
    "設備綜合:Sputtering Equipment": "濺鍍設備綜合(英文)", "設備綜合:スパッタ装置": "濺鍍設備綜合(日文)",
    "設備綜合:스퍼터 장비": "濺鍍設備綜合(韓文)",
    "產業綜合:濺鍍靶材": "產業綜合(繁中)", "產業綜合:溅射靶材": "產業綜合(簡中)", "產業綜合:Sputtering Target": "產業綜合(英文)",
    "產業綜合:スパッタリングターゲット": "產業綜合(日文)", "產業綜合:스퍼터링 타겟": "產業綜合(韓文)",
}


def short_name(entity: str) -> str:
    return TOPIC_LABELS.get(entity) or re.sub(r"\s*\(.*\)$", "", entity)


def esc(v) -> str:
    return html.escape(str(v if v is not None else ""), quote=True)


STYLE = """
/* Hallmark · restyle · brand: 鑫科材料 (TTMC) navy, teal and orange, kept · genre: editorial · posture: restrained (navy is the signal) · layout: kept */
/* critique: labels in the body face and sentence case, no eyebrows or dot-joined meta, every colour and length a token, instant focus rings, motion off under reduced motion */
/* Colour roles follow the 鑫科材料 (TTMC) logo, run through the data-viz method: cool-grey surfaces,
   charcoal ink, navy accent with the logo's teal as the second accent and its orange as a brand rule;
   eight validated series slots (navy-blue, orange, teal first; item types take fixed slots),
   reserved status colours (price moves), and a de-emphasis grey for context marks. */
:root{--bg:#f3f4f6;--surface:#fbfcfd;--fg:#131415;--muted:#4d4e4f;--faint:#7c7d80;--line:#dfe1e5;--grid:#e4e6ea;--axis:#c3c6cc;
--accent:#173c66;--accent-2:#005a7f;--accent-soft:#e4eaf2;--accent-track:#c9d6e6;--hero:#e4eaf2;--deemph:#b4b6ba;--brand-orange:#f39043;--brand-orange-ink:#b35a10;
--series-1:#1f5fa8;--series-2:#ee8a2e;--series-3:#0f8fa6;--series-4:#eda100;--series-5:#e87ba4;--series-6:#008300;--series-7:#6250d6;--series-8:#e34948;
--ok:#006300;--ok-soft:#e3f1e3;--none:#52514e;--none-soft:#efeeea;--up:#c62f2f;--down:#006300;
--k-news:var(--series-1);--k-filing:var(--series-2);--k-recycling:var(--series-3);--k-market:var(--series-4);--k-forum:var(--series-5);
--k-research:var(--series-6);--k-metals:var(--series-7);--k-profile:var(--series-8);
--on-accent:#fbfcfd;--on-signal:#131415;--focus:#1f5fa8;--space-3xs:2px;--space-2xs:4px;--space-xs:8px;--space-sm:12px;--space-md:16px;--space-lg:24px;--space-xl:40px;--space-2xl:64px;--space-3xl:96px;--space-4xl:144px;
--radius-s:4px;--radius:6px;--radius-l:8px;--radius-pill:99px;--ease-out:cubic-bezier(.16,1,.3,1);--ease-in:cubic-bezier(.7,0,.84,0);--dur-micro:120ms;--dur-short:220ms;--dur-long:420ms;
--font-display:"Geist","Noto Sans TC","PingFang TC","Microsoft JhengHei",system-ui,sans-serif;--font-body:"Geist","Noto Sans TC","PingFang TC","Microsoft JhengHei",system-ui,sans-serif;--font-data:"Geist Mono","IBM Plex Mono",ui-monospace,Menlo,monospace}
@media (prefers-color-scheme:dark){:root{--bg:#0f1319;--surface:#161c24;--fg:#eef0f3;--muted:#b4b6ba;--faint:#888889;--line:#29313c;--grid:#29313c;--axis:#3a4350;
--accent:#7fa6d6;--accent-2:#4fb3cf;--accent-soft:#1a2a40;--accent-track:#2b4c78;--hero:#1a2a40;--deemph:#4d5560;--brand-orange:#f39043;--brand-orange-ink:#f39043;
--series-1:#4a8ad6;--series-2:#d36f1c;--series-3:#1ba3bd;--series-4:#c98500;--series-5:#d55181;--series-6:#008300;--series-7:#9085e9;--series-8:#e66767;
--ok:#0ca30c;--ok-soft:#14261a;--none:#c3c2b7;--none-soft:#262624;--up:#ef6b6b;--down:#0ca30c;--on-accent:#0f1319;--focus:#9cbde6;
color-scheme:dark}}
*{box-sizing:border-box}html,body{overflow-x:clip}body{margin:0;background:var(--bg);color:var(--fg);font-family:var(--font-body);font-size:16px;line-height:1.6;font-synthesis:none;-webkit-font-smoothing:antialiased;text-rendering:optimizeLegibility}
.wrap{--measure:1200px;max-width:var(--measure);margin:0 auto;padding-inline:var(--space-lg);padding-block:var(--space-lg) var(--space-2xl);display:grid;gap:var(--space-3xl)}
a{color:var(--accent);text-underline-offset:3px;text-decoration-thickness:1px}a:hover{text-decoration-thickness:2px}
:where(a,button,summary,input,select,textarea,[tabindex]):focus-visible{outline:2px solid var(--focus);outline-offset:2px;border-radius:var(--radius-s)}
.ic{width:1.15em;height:1.15em;fill:none;stroke:currentColor;stroke-width:1.75;stroke-linecap:round;stroke-linejoin:round;flex:none;vertical-align:-.18em}
h1,h2,h3{font-family:var(--font-display);text-wrap:balance;margin:0;overflow-wrap:break-word;min-width:0}h1{font-size:clamp(1.9rem,5vw,2.6rem);font-weight:600;line-height:1.12;letter-spacing:-.02em}p,li{text-wrap:pretty}
h2{font-size:1.375rem;font-weight:600;line-height:1.25;letter-spacing:-.01em;display:flex;flex-wrap:wrap;align-items:center;gap:var(--space-xs) var(--space-sm)}
h2 .hic{display:inline-grid;place-items:center;width:26px;height:26px;color:var(--accent)}
h2 .hic .ic{width:19px;height:19px}h2 .count{font-family:var(--font-body);font-variant-numeric:tabular-nums;font-size:.875rem;color:var(--muted);font-weight:400;letter-spacing:0}
.mono{font-family:var(--font-data);font-variant-numeric:tabular-nums}p{margin:0;max-width:68ch}section{display:grid;gap:var(--space-md);min-width:0}
/* masthead: the wordmark and this page's section links over the brand rule (navy with an orange lead) */
.mast{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:var(--space-sm) var(--space-lg);padding-bottom:var(--space-md);border-bottom:3px solid var(--accent);position:relative}
.mast::after{content:"";position:absolute;left:0;bottom:-3px;width:96px;height:3px;background:var(--brand-orange)}
.wordmark{display:inline-flex;align-items:center;gap:var(--space-sm);font-weight:700;font-size:1.0625rem;color:var(--fg);text-decoration:none}
.wordmark .logo{width:36px;height:36px;border-radius:var(--radius);display:grid;place-items:center;background:var(--accent);color:var(--on-accent);flex:none}.wordmark .logo .ic{width:22px;height:22px;stroke-width:1.6}
.secnav{display:flex;flex-wrap:wrap;gap:var(--space-2xs) var(--space-lg);font-size:.9375rem}.secnav a{color:var(--muted);text-decoration:none;white-space:nowrap}.secnav a:hover{color:var(--accent);text-decoration:underline}
/* hero: the head on seven columns, the period's lead story on five */
.hero{display:grid;grid-template-columns:repeat(12,minmax(0,1fr));gap:var(--space-xl);align-items:end;margin-top:calc(var(--space-2xl) - var(--space-3xl))}
.hero-text{grid-column:1/span 7;display:grid;gap:var(--space-md);align-content:end}.hero-plain .hero-text{grid-column:1/span 9}
.hero h1{font-size:clamp(2.5rem,5.6vw,4.25rem);font-weight:600;line-height:1.04;letter-spacing:-.035em;max-width:14ch}
.dateline{display:inline-flex;gap:var(--space-xs);align-items:center;color:var(--muted);font-size:.9375rem;font-variant-numeric:tabular-nums}
.lede{font-size:1.1875rem;line-height:1.55;max-width:34ch;color:var(--fg)}.lede.long{font-size:1.0625rem;line-height:1.7;max-width:46ch}
.actions{display:flex;flex-wrap:wrap;gap:var(--space-sm);margin-top:var(--space-xs)}.actions .btn{min-height:44px;padding-inline:var(--space-lg);font-size:.9375rem;white-space:nowrap}
.lead-story{grid-column:8/span 5;display:grid;gap:var(--space-sm);align-content:start;background:var(--accent-soft);border-radius:var(--radius-l);padding:var(--space-lg)}
.lead-story .head{display:flex;justify-content:space-between;gap:var(--space-xs);align-items:center}.lead-story time{font-family:var(--font-data);font-size:.8125rem;color:var(--muted)}
.lead-title{font-size:1.5rem;line-height:1.3;letter-spacing:-.015em;display:block}.lead-title a{color:var(--fg);text-decoration:none}.lead-title a:hover{color:var(--accent);text-decoration:underline}
.lead-story .sum{margin:0;color:var(--muted);line-height:1.6}
/* figures: siblings parted by vertical hairlines, no boxes */
.figures{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:var(--space-sm);margin:calc(var(--space-xl) - var(--space-3xl)) 0 0}
.figures>div{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);padding:var(--space-md) var(--space-lg)}
.figures dt{font-size:.875rem;color:var(--muted)}.figures dd{margin:0;font-size:2.25rem;font-weight:700;line-height:1.1;letter-spacing:-.02em;font-variant-numeric:tabular-nums}
/* summary beside its lists */
.split{display:grid;grid-template-columns:minmax(0,7fr) minmax(0,5fr);gap:var(--space-xl);align-items:start}.split>div{display:grid;gap:var(--space-md)}
.digest-aside{display:grid;gap:var(--space-sm);background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);padding:var(--space-lg)}.digest-aside h3{font-size:1rem}.digest-aside ol{margin:0 0 var(--space-sm);padding-left:1.4em;display:grid;gap:var(--space-xs);font-size:.9375rem}
.pair{display:grid;grid-template-columns:minmax(0,8fr) minmax(0,4fr);gap:var(--space-xl);align-items:start}
.foot{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,260px),1fr));gap:var(--space-md) var(--space-xl);font-size:.875rem;color:var(--muted);background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);padding:var(--space-lg)}
.foot p{display:flex;gap:var(--space-xs);align-items:flex-start;margin:0}.foot strong{display:block;color:var(--fg)}.foot .ic{margin-top:.25em;color:var(--accent)}.foot .disclaimer{grid-column:1/-1;color:var(--faint)}
/* the data band: a tinted well across the page */
section[aria-labelledby="data"]{background:var(--surface);box-shadow:0 0 0 100vmax var(--surface);clip-path:inset(0 -100vmax);padding-block:var(--space-xl)}
.brand{display:flex;gap:var(--space-md);align-items:center}.brand .logo{width:56px;height:56px;border-radius:8px;display:grid;place-items:center;background:var(--accent);color:var(--on-accent);flex:none}
.brand .logo .ic{width:34px;height:34px;stroke-width:1.6}.brand>div{display:grid;gap:var(--space-3xs);min-width:0}
.meta{display:flex;flex-wrap:wrap;gap:var(--space-xs) var(--space-md);color:var(--muted);font-size:.88rem;align-items:center}.meta>*{display:inline-flex;gap:var(--space-xs);align-items:center}.meta>.rerun{color:var(--fg);border:1px solid var(--line);border-radius:var(--radius-sm,6px);padding:0 .5em}
.btn{display:inline-flex;gap:var(--space-xs);align-items:center;padding:var(--space-xs) var(--space-md);border:0;border-radius:6px;background:var(--accent-soft);color:var(--accent);text-decoration:none;font-size:.85rem;font-weight:500}
.btn{transition:background-color var(--dur-short) var(--ease-out),color var(--dur-short) var(--ease-out)}.btn:hover{background:var(--accent);color:var(--on-accent)}.btn:active{transform:translateY(1px)}.btn.primary{background:var(--accent);color:var(--on-accent)}.btn.primary:hover{background:var(--accent-2)}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:var(--space-sm)}
.stat{display:flex;gap:var(--space-sm);align-items:center;background:var(--surface);border:1px solid var(--line);border-radius:6px;padding:var(--space-md) var(--space-md)}
.stat .sic{width:28px;height:28px;display:grid;place-items:center;flex:none;color:var(--faint)}
.stat .sic .ic{width:22px;height:22px}.stat b{display:block;font-size:1.6rem;font-weight:700;line-height:1.15}.stat span{font-size:.8rem;color:var(--muted)}
.fc-stats .stat>div:last-child{min-width:0}.fc-stats .stat b{font-size:1.15rem;white-space:normal;word-break:keep-all}.fc-stats .stat span{display:block}
.fc-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,340px),1fr));gap:var(--space-sm);margin-top:var(--space-md)}.card.fc h3{display:flex;align-items:center;gap:var(--space-xs);margin:0;font-size:1rem}.card.fc h3 .ic{width:20px;height:20px;color:var(--accent)}.card.fc li{line-height:1.6}
.lead{font-size:1.04rem}ul.plain{margin:0;padding-left:1.2em;display:grid;gap:var(--space-2xs)}
.filters{display:grid;gap:var(--space-sm);background:var(--surface);border:1px solid var(--line);border-radius:6px;padding:var(--space-md) var(--space-md)}
.frow{display:flex;flex-wrap:wrap;gap:var(--space-xs);align-items:center}.frow .lbl{font-size:.8rem;color:var(--muted);margin-right:var(--space-2xs);min-width:3.2em;display:inline-flex;gap:var(--space-2xs);align-items:center}
button.f{font:inherit;font-size:.84rem;border:1px solid transparent;background:var(--bg);color:var(--fg);padding:var(--space-2xs) var(--space-sm);border-radius:4px;cursor:pointer;display:inline-flex;gap:var(--space-xs);align-items:center}
button.f{transition:background-color var(--dur-micro) var(--ease-out),border-color var(--dur-micro) var(--ease-out)}button.f .mono{font-size:.75rem;color:var(--muted)}button.f:hover{border-color:var(--accent)}button.f:active{transform:translateY(1px)}
button.f[aria-pressed=true]{background:var(--fg);color:var(--bg);border-color:var(--fg)}button.f[aria-pressed=true] .mono{color:var(--bg)}
.shown{font-size:.84rem;color:var(--muted)}button.reset{font:inherit;font-size:.84rem;background:none;border:0;color:var(--accent);cursor:pointer;text-decoration:underline;padding:0}
.co{display:flex;flex-wrap:wrap;gap:var(--space-2xs) var(--space-md);font-size:.78rem;color:var(--muted);align-items:center}.co>span{display:inline-flex;gap:var(--space-2xs);align-items:center}.co .ic{width:13px;height:13px}
.kind{font-size:.74rem;font-weight:500;color:var(--muted)}.kind .ic{color:var(--k)}
.k-news{--k:var(--k-news)}.k-filing{--k:var(--k-filing)}.k-market{--k:var(--k-market)}.k-forum{--k:var(--k-forum)}.k-research{--k:var(--k-research)}.k-profile{--k:var(--k-profile)}.k-metals{--k:var(--k-metals)}.k-recycling{--k:var(--k-recycling)}
[hidden]{display:none!important}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));gap:var(--space-sm)}
.cards.features{grid-template-columns:repeat(auto-fit,minmax(min(100%,420px),1fr));gap:var(--space-sm);margin-bottom:var(--space-sm)}
.cards.features .card{padding:var(--space-lg)}.cards.features .card h3{font-size:1.25rem;line-height:1.35}
.card{--k:var(--accent);display:grid;gap:var(--space-sm);align-content:start;background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);padding:var(--space-md);min-width:0}
.card .head{display:flex;gap:var(--space-xs);align-items:center;justify-content:space-between}.card .head time{font-family:var(--font-data);font-size:.76rem;color:var(--muted)}
.card h3{margin:0;font-size:1.0625rem;font-weight:700;line-height:1.45;overflow-wrap:break-word}
.card h3 a{color:var(--fg);text-decoration:none}.card h3 a:hover{color:var(--accent);text-decoration:underline}.card .sum{margin:0;font-size:.9rem;line-height:1.7;color:var(--muted)}
.kind{display:inline-flex;gap:var(--space-2xs);align-items:center}.kind .ic{width:13px;height:13px}
.card.low{background:transparent;border-color:transparent}.card.low h3{font-weight:500}.card.low h3 a{color:var(--muted)}
.card.has-thumb{grid-template-columns:76px minmax(0,1fr);column-gap:var(--space-md)}.card.has-thumb>*{grid-column:2}
.card.has-thumb>.thumb{grid-column:1;grid-row:1/span 4;align-self:start}
.thumb{position:relative;width:76px;height:76px;border-radius:6px;display:grid;place-items:center;align-content:center;gap:var(--space-2xs);color:var(--k);background:color-mix(in srgb,var(--k) 15%,var(--surface))}
.thumb .ic{width:32px;height:32px;stroke-width:1.5;vertical-align:0}.thumb .cap{font-size:.66rem;line-height:1;color:var(--muted);white-space:nowrap}
.thumb .sym{position:absolute;right:-5px;bottom:-5px;min-width:24px;height:22px;padding:0 var(--space-2xs);border-radius:4px;background:var(--k);color:var(--on-accent);font-family:var(--font-data);font-size:.7rem;font-weight:500;display:grid;place-items:center;border:2px solid var(--surface)}
.card.low .thumb{filter:saturate(.55);opacity:.85}
.why{display:flex;gap:var(--space-2xs);align-items:flex-start;margin:0;font-size:.82rem;font-weight:600;color:var(--brand-orange-ink)}.why .ic{width:13px;height:13px;margin-top:.2em;flex:none}
.card.pin{border-color:var(--accent-track)}
.hits{display:block;margin-top:var(--space-2xs);height:20px;width:auto}
.also{font-size:.82rem;color:var(--muted)}.also summary{cursor:pointer;width:fit-content;color:var(--accent);font-weight:500}.also ul{margin:var(--space-xs) 0 0;padding-left:1.1em;display:grid;gap:var(--space-2xs)}
.also li a{color:var(--fg)}.also .src{margin-left:var(--space-xs);color:var(--faint)}
.lowgrp{grid-column:1/-1;border-top:1px solid var(--line);padding-top:var(--space-md)}.lowgrp>summary{cursor:pointer;display:flex;flex-wrap:wrap;gap:var(--space-2xs) var(--space-xs);align-items:center;font-weight:600}
.lowgrp>summary .sub{font-weight:400}.lowgrp>.cards{margin-top:var(--space-md)}
.k-market .thumb .sym{color:var(--on-signal)}/* label inside a fill: white, near-black on yellow */
/* per-type colour wins over the .card default */
.card.k-news{--k:var(--k-news)}.card.k-filing{--k:var(--k-filing)}.card.k-market{--k:var(--k-market)}.card.k-forum{--k:var(--k-forum)}.card.k-research{--k:var(--k-research)}.card.k-profile{--k:var(--k-profile)}.card.k-metals{--k:var(--k-metals)}.card.k-recycling{--k:var(--k-recycling)}
.ledger{display:grid;grid-template-columns:repeat(auto-fit,minmax(250px,1fr));gap:var(--space-sm)}
.region{background:var(--surface);border:1px solid var(--line);border-radius:6px;padding:var(--space-sm) var(--space-md)}
.region h3{margin:0 0 var(--space-2xs);font-size:.85rem;color:var(--muted);font-weight:500;display:flex;gap:var(--space-xs);align-items:center}
.rb{display:inline-grid;place-items:center;min-width:30px;height:24px;padding:0 var(--space-xs);border-radius:4px;background:var(--accent);color:var(--on-accent);font-family:var(--font-data);font-size:.75rem;font-weight:500}
.region ul{list-style:none;margin:0;padding:0}.region li{display:grid;grid-template-columns:1fr auto;align-items:center;gap:var(--space-sm);padding:var(--space-xs) 0;border-bottom:1px solid var(--line);font-size:.92rem}
.region li:last-child{border-bottom:0}
.tk{font-family:var(--font-data);font-size:.72rem;color:var(--muted);margin-left:var(--space-xs)}.pill{font-size:.72rem;padding:1px var(--space-xs);border-radius:99px;white-space:nowrap}
.ledger li a{color:var(--fg);text-decoration:none}.ledger li a:hover{color:var(--accent);text-decoration:underline}
.pill.yes{background:var(--ok-soft);color:var(--ok);font-weight:700}.pill.no{background:var(--none-soft);color:var(--none)}
.archive{display:grid;gap:var(--space-sm);font-size:.9rem}.archive a{color:var(--fg);text-decoration:none;font-family:var(--font-data);font-variant-numeric:tabular-nums}
.archive a:hover{color:var(--accent);text-decoration:underline}.archive a[aria-current=page]{color:var(--accent);font-weight:700;text-decoration:underline;text-decoration-thickness:2px}
.archive .arc-recent{font-family:var(--font-body);justify-self:start;color:var(--accent)}.arc-months{margin:0;display:grid;gap:var(--space-xs)}
.arc-m{display:grid;grid-template-columns:7.5em 1fr;gap:var(--space-2xs) var(--space-sm);align-items:baseline;padding-top:var(--space-xs);border-top:1px solid var(--line)}
.arc-m dt{color:var(--muted);font-size:.84rem}.arc-m dd{margin:0;display:flex;flex-wrap:wrap;gap:var(--space-3xs) var(--space-md)}
h3.topic{margin:var(--space-xs) 0 0;font-size:.98rem;font-weight:700;display:flex;gap:var(--space-sm);align-items:center}
h3.topic .tic{width:24px;height:24px;display:grid;place-items:center;color:var(--accent)}h3.topic .tic .ic{width:17px;height:17px}
h3.topic .mono{font-size:.8rem;color:var(--muted);font-weight:400}
.note{background:var(--surface);border:1px solid var(--line);border-radius:6px;padding:var(--space-md) var(--space-md);display:grid;gap:var(--space-sm);font-size:.88rem;color:var(--muted)}
.note p{display:flex;gap:var(--space-sm);align-items:flex-start}.note .ic{margin-top:.25em;color:var(--accent)}.note strong{color:var(--fg)}
footer{font-size:.8rem;color:var(--muted);border-top:1px solid var(--line);padding-top:var(--space-md)}
.sub{font-size:.88rem;color:var(--muted)}
/* what's new: one slim, dismissible line under the masthead */
.tip{display:flex;flex-wrap:wrap;align-items:center;gap:var(--space-xs) var(--space-md);margin-top:calc(var(--space-md) - var(--space-3xl));padding:var(--space-sm) var(--space-md);background:var(--accent-soft);border-radius:var(--radius);font-size:.9375rem}
.tip>.ic{color:var(--brand-orange-ink);width:20px;height:20px}.tip p{flex:1 1 22em;min-width:0}.tip strong{margin-right:var(--space-xs)}.tip .acts{display:flex;gap:var(--space-xs)}
.tip .btn{min-height:44px;padding-inline:var(--space-md);font:inherit;font-size:.9rem;font-weight:600;white-space:nowrap;cursor:pointer}.tip button.btn{background:transparent}.tip button.btn:hover{background:var(--accent)}
@media (max-width:900px){.hero,.split,.pair{grid-template-columns:1fr}.hero-text,.hero-plain .hero-text,.lead-story{grid-column:1/-1}.figures>div{padding-inline:var(--space-md)}}
@media (max-width:520px){.figures{grid-template-columns:1fr 1fr}.figures dd{font-size:1.75rem}.stat{padding:var(--space-sm);gap:var(--space-sm)}.stat .sic{width:36px;height:36px}.stat b{font-size:1.25rem}.card{padding:var(--space-sm) var(--space-md)}.card.has-thumb{grid-template-columns:56px minmax(0,1fr);column-gap:var(--space-sm)}.thumb{width:56px;height:56px;border-radius:6px}.thumb .ic{width:24px;height:24px}.thumb .cap{display:none}.brand .logo{width:46px;height:46px}}
@media (prefers-reduced-motion:reduce){*,*::before,*::after{transition:none!important;animation:none!important;scroll-behavior:auto!important}}
""" + CHART_STYLE

SCRIPT = """
(function(){var items=[].slice.call(document.querySelectorAll('#list article.card')),low=document.getElementById('lowgrp'),shown=document.getElementById('shown'),reset=document.getElementById('reset'),
buttons=[].slice.call(document.querySelectorAll('button.f')),active={kind:null,ent:null};
function apply(){var n=0;items.forEach(function(el){var ok=(!active.kind||el.dataset.kind===active.kind)&&(!active.ent||el.dataset.ent.split('|').indexOf(active.ent)!==-1);el.hidden=!ok;if(ok)n++;});
if(low){var m=low.querySelectorAll('article.card:not([hidden])').length;low.querySelector('.n').textContent=m;low.hidden=m===0;low.open=!!(active.kind||active.ent)&&m>0;}
buttons.forEach(function(b){b.setAttribute('aria-pressed',String(active[b.dataset.filter]===b.dataset.value));});shown.textContent='顯示 '+n+' / '+items.length+' 則';reset.hidden=!active.kind&&!active.ent;}
buttons.forEach(function(b){b.addEventListener('click',function(){var k=b.dataset.filter;active[k]=active[k]===b.dataset.value?null:b.dataset.value;apply();});});
reset.addEventListener('click',function(){active={kind:null,ent:null};apply();});})();
"""


def _title_link(item: dict) -> str:
    original = item["title"]
    shown = item.get("title_zh") or to_traditional(original)
    tip = f' title="原文:{esc(original)}"' if shown != original else ""
    link = item.get("link", "")
    if link.startswith(("https://", "http://")):
        return f'<a href="{esc(link)}" target="_blank" rel="noopener"{tip}>{esc(shown)}</a>'
    return f"<span{tip}>{esc(shown)}</span>"  # never turn javascript:/data: links from feeds into clickable links


KIND_ICONS = {"news": "news", "filing": "filing", "market": "market", "forum": "forum", "research": "research", "profile": "profile", "metals": "gem", "recycling": "recycle"}


def _date(published: str | None, full: bool = False) -> str:
    if not published:
        return "日期不明"
    d = published[:10].replace("-", "/")
    return d if full else d[5:]


def _news_summary(item: dict) -> str:
    """Card summary: Claude's summary, else the feed's snippet when it adds something beyond the title."""
    if item.get("summary"):
        return item["summary"]
    snippet = item.get("snippet_zh") or to_traditional(item.get("snippet") or "")
    titles = (item.get("title_zh") or "", to_traditional(item.get("title") or ""))
    if len(snippet) > 120:
        snippet = snippet[:120].rstrip() + "…"
    return snippet if snippet and not any(snippet in t for t in titles) else ""


def _thumb(motif: str, caption: str, symbol: str = "") -> str:
    """Content thumbnail: a picture of what the story is about, plus the material when named."""
    sym = f'<span class="sym">{esc(symbol)}</span>' if symbol else ""
    return (
        f'<div class="thumb" role="img" aria-label="{esc(caption + (","+ symbol if symbol else ""))}">'
        f'{icon(motif)}<span class="cap">{esc(caption)}</span>{sym}</div>'
    )


def _also(item: dict) -> str:
    """The other outlets that ran the same story, folded under the card."""
    others = item.get("also") or []
    if not others:
        return ""
    rows = "".join(f'<li>{_title_link(o)}<span class="src">{esc(source_name(o.get("source")))}</span></li>' for o in others)
    return f'<details class="also"><summary>另有 {len(others)} 家媒體報導</summary><ul>{rows}</ul></details>'


def _card(kind_class: str, label: str, label_icon: str, published: str | None, title: str, summary: str,
          meta: str, attrs: str = "", extra_class: str = "", full_date: bool = False, thumb: str = "", also: str = "",
          reason: str = "") -> str:
    """One card: thumbnail, then label + date, title, summary and source details."""
    date = esc((published or "")[:10])
    sum_html = f'<p class="sum">{esc(summary)}</p>' if summary else ""
    why_html = f'<p class="why">{icon("star")}<span>{esc(reason)}</span></p>' if reason else ""
    return (
        f'<article class="card {kind_class}{extra_class}{" has-thumb" if thumb else ""}"{attrs}>{thumb}'
        f'<div class="head"><span class="kind {kind_class}">{icon(label_icon)}{esc(label)}</span>'
        f'<time datetime="{date}">{_date(published, full=full_date)}</time></div>'
        f"<h3>{title}</h3>{why_html}{sum_html}<div class=\"co\">{meta}</div>{also}</article>"
    )


# Japanese / Korean outlet names shown in Traditional Chinese (Latin brand names stay as they are).
SOURCE_ZH = {
    "Yahoo!ファイナンス": "Yahoo!財經(日本)", "日本経済新聞": "日本經濟新聞", "日経会社情報DIGITAL": "日經公司資訊",
    "ドリームニュース": "Dream News", "アットプレス": "@Press", "株探": "股探 Kabutan", "みんかぶ": "Minkabu",
    "日刊工業新聞": "日刊工業新聞", "化学工業日報": "化學工業日報", "電子デバイス産業新聞": "電子元件產業新聞",
    "연합뉴스": "韓聯社", "전자신문": "電子新聞(韓國)", "조선비즈": "朝鮮Biz", "한국경제": "韓國經濟新聞", "매일경제": "每日經濟新聞",
}


def source_name(source: str | None) -> str:
    return SOURCE_ZH.get(source or "", to_traditional(source or ""))


def _news_meta(item: dict) -> str:
    ents = [short_name(e) for e in item.get("entities", [])]
    old = f'<span class="rerun">舊聞重新上架(原載 {esc(item["rerun_of"])})</span>' if item.get("rerun_of") else ""
    return old + "".join(f'<span>{icon("building")}{esc(e)}</span>' for e in ents) + (
        f'<span>{icon("news")}{esc(source_name(item.get("source")))}</span>' if item.get("source") else ""
    )


def _item_html(item: dict, extra_class: str = "") -> str:
    """News card for the filterable list."""
    kind = item["kind"]
    ents = [short_name(e) for e in item.get("ev_entities") or item.get("entities", [])]
    stars = f" {'★' * item['importance']}" if item.get("importance") else ""
    low = " low" if is_low(item) else ""
    attrs = f' data-kind="{kind}" data-ent="{esc("|".join(dict.fromkeys(ents)))}"'
    return _card(f"k-{kind}", KINDS[kind], KIND_ICONS[kind], item.get("published"), _title_link(item) + stars,
                 _news_summary(item), _news_meta(item), attrs, low + (" pin" if why(item) else "") + extra_class,
                 thumb=_thumb(*pick_thumb(item)), also=_also(item), reason=why(item))


def _card_html(item: dict) -> str:
    """Top-news card."""
    return _item_html(item, " top")


SOURCE_ICONS = {"OpenAlex": "database", "arXiv": "filing"}


def _paper_html(p: dict, filterable: bool = False) -> str:
    authors = p.get("authors") or []
    author_text = ", ".join(authors[:3]) + (" 等" if len(authors) > 3 else "")
    stars = f" {'★' * p['importance']}" if p.get("importance") else ""
    if p.get("summary"):
        summary = p["summary"]
    elif p.get("abstract"):
        abstract = p.get("abstract_zh") or to_traditional(p["abstract"])
        summary = abstract[:200] + ("…" if len(abstract) > 200 else "")
    else:
        summary = ""
    topic = (p.get("topics") or [GENERAL_TOPIC])[0]
    meta = ""
    if p.get("venue"):
        meta += f'<span>{icon(SOURCE_ICONS.get(p.get("source", ""), "book"))}{esc(p["venue"])}</span>'
    if author_text:
        meta += f'<span>{icon("user")}{esc(author_text)}</span>'
    if p.get("tier") == "related":  # sputtering study where the target is a variable, not target making itself
        meta += f'<span title="濺鍍研究中以靶材為變因或主題(如毒化、成分、密度、侵蝕),非靶材製造本身">{icon("layers")}延伸相關</span>'
    attrs = ""
    if filterable:
        attrs = f' data-kind="{esc(p.get("source", ""))}" data-ent="{esc("|".join(p.get("topics") or [GENERAL_TOPIC]))}"'
    from .thumbs import material

    thumb = _thumb(topic_icon(topic), "技術文獻", material(f"{p.get('title', '')} {p.get('title_zh', '')}"))
    return _card("k-research", topic, topic_icon(topic), p.get("published"), _title_link(p) + stars,
                 summary, meta, attrs, full_date=filterable, thumb=thumb)


def _data_section(items: list[dict], config: Config, daily: list[tuple[str, int]], current: str) -> str:
    """本期數據: news per category (bars) and news per day across the archive (columns)."""
    signal = [it for it in items if it["kind"] in SIGNAL_KINDS]
    if not signal and not daily:
        return ""
    by_cat = Counter((it.get("categories") or ["未分類"])[0] for it in signal)
    order = list(config.settings.categories) + [c for c in by_cat if c not in config.settings.categories]
    rows = sorted(((c, by_cat.get(c, 0)) for c in order), key=lambda r: -r[1])
    cat_chart = (
        f'<div class="ch"><h3>本期新聞的主題分布</h3><p class="chs">新聞與公司公告 {len(signal)} 則,依第一個主題分類</p>'
        f'{hbar(rows, "則", total=len(signal))}</div>' if signal else ""
    )
    focus = current if any(d == current for d, _ in daily) else (daily[-1][0] if daily else "")
    day_chart = (
        f'<div class="ch"><h3>每日新聞與公告數</h3><p class="chs">最近 {len(daily)} 期報告;藍色為本頁日期,滑鼠移上可看各日數字</p>'
        f'{columns(daily, highlight=focus, unit="則", label=lambda d: d[5:].replace("-", "/"))}</div>' if daily else ""
    )
    return (f'<section aria-labelledby="data">{_h2("data", "bars", "本期數據")}'
            f'<div class="ch-grid">{cat_chart}{day_chart}</div></section>')


def _recycling_section(items: list[dict], config: Config) -> str:
    """News from the target-recycling searches plus company news classified as 回收與循環."""
    if not any(e.role == "recycling" for e in config.entities):
        return ""
    picked = [it for it in items if it["kind"] in SIGNAL_KINDS
              and (it["kind"] == "recycling" or RECYCLING_CATEGORY in (it.get("categories") or []))]
    picked.sort(key=lambda it: (it.get("importance", 0), it.get("score", 0)), reverse=True)
    shown = picked[:8]
    body = (f'<div class="cards">{"".join(_card_html(it) for it in shown)}</div>' if shown
            else "<p>本期沒有靶材回收循環相關新聞。</p>")
    more = (f'<p class="sub">共 {len(picked)} 則,僅列評分最高的 {len(shown)} 則;其餘可在下方「全部新聞」選擇「回收循環」查看。</p>'
            if len(picked) > len(shown) else "")
    return (
        f'<section aria-labelledby="recycle">{_h2("recycle", "recycle", "靶材回收循環", "廢靶回收、稀有/貴金屬精煉再生、循環經濟")}'
        f"{body}{more}</section>"
    )


def _h2(id_: str, icon_name: str, title: str, count: str = "") -> str:
    count_html = f' <span class="count">{count}</span>' if count else ""
    return f'<h2 id="{id_}"><span class="hic">{icon(icon_name)}</span>{title}{count_html}</h2>'


PAPER_SOURCES_NOTE = (
    "來源:OpenAlex、arXiv 與期刊 RSS(Thin Solid Films、Surface and Coatings Technology、Vacuum 等);"
    "只收錄標題或摘要明確談到濺鍍靶材的研究。"
)


def _grouped_papers(papers: list[dict]) -> str:
    groups: "OrderedDict[str, list]" = OrderedDict()
    ranked = sorted(papers, key=lambda p: (p.get("importance", 0), p.get("published") or ""), reverse=True)
    for p in ranked:
        groups.setdefault((p.get("topics") or [GENERAL_TOPIC])[0], []).append(p)
    return "".join(
        f'<h3 class="topic"><span class="tic">{icon(topic_icon(t))}</span>{esc(t)} <span class="mono">{len(ps)}</span></h3>'
        f'<div class="cards">{"".join(_paper_html(p) for p in ps)}</div>'
        for t, ps in groups.items()
    )


def _papers_section(report: dict, library: list[dict], is_latest: bool, home: str = "") -> str:
    papers = report.get("papers")
    link = (
        f'<p><a class="btn" href="{home}papers.html">{icon("book")}查看技術文獻庫:累積收錄的全部 {len(library)} 篇,可依製程主題篩選 {icon("arrow-right")}</a></p>'
        if library else ""
    )
    if papers:
        days = report.get("research_days") or 30
        span = report.get("span") or []
        when = f"最近 {len(span)} 天新收錄" if len(span) > 1 else "本期新收錄"
        count = f"{when} {len(papers)} 篇,依製程分類"
        inner = _grouped_papers(papers)
    elif is_latest and library:
        # Homepage: no new papers today, so show the most recently collected ones.
        recent = library[:10]
        count = f"本期無新收錄,以下為最近收錄的 {len(recent)} 篇"
        inner = '<div class="cards">' + "".join(_paper_html(p) for p in recent) + "</div>"
    elif "papers" in report or is_latest:
        count = "本期沒有新收錄的文獻"
        inner = "<p>本期沒有新的靶材製造技術文獻。</p>"
    else:
        return ""  # older reports from before papers were collected
    return (
        f'<section aria-labelledby="papers">{_h2("papers", "book", "技術文獻:靶材製造技術", count)}'
        f'<p class="sub">{PAPER_SOURCES_NOTE}</p>{inner}{link}</section>'
    )


def _archive(archive: list[tuple[str, int]], current: str, home: str) -> str:
    """歷次報告, kept plain: one line per month (newest first), its days as bare numbers in date order;
    the news count sits in the tooltip, the open page is marked in the accent colour."""
    if not archive:
        return ""
    months: dict[str, list[tuple[str, int]]] = {}
    for d, n in sorted(archive, reverse=True):
        months.setdefault(d[:7], []).append((d, n))
    recent = f'<a class="arc-recent" href="{home}index.html"{" aria-current=page" if current == HOME_PAGE else ""}>最近 {HOME_DAYS} 天</a>'
    rows = "".join(
        f'<div class="arc-m"><dt>{m[:4]} 年 {int(m[5:])} 月</dt><dd>'
        + "".join(f'<a href="{home}{d}.html" title="{d}:{n} 則"{" aria-current=page" if d == current else ""}>{int(d[8:])}</a>'
                  for d, n in sorted(days))
        + "</dd></div>"
        for m, days in months.items()
    )
    return f'{recent}<dl class="arc-months">{rows}</dl>'


def paper_library(reports: list[tuple[str, dict]]) -> list[dict]:
    """Every paper across all reports, one entry per paper ID, newest publication first."""
    seen: dict[str, dict] = {}
    for date, report in sorted(reports):  # oldest report first, so "collected" is the first sighting
        for p in report.get("papers") or []:
            if p.get("id") and p["id"] not in seen:
                seen[p["id"]] = {**p, "collected": date}
    return sorted(seen.values(), key=lambda p: (p.get("published") or "", p["collected"]), reverse=True)


def merge_library(stored: list[dict], current: list[dict]) -> list[dict]:
    """The permanent papers library: the stored archive plus papers in the reports still kept.
    A paper in both takes the report's copy (newer summaries) and keeps its earliest "collected" date."""
    merged = {p["id"]: p for p in stored if p.get("id")}
    for p in current:
        old = merged.get(p["id"])
        merged[p["id"]] = {**p, "collected": min(p["collected"], old["collected"])} if old and old.get("collected") else p
    return sorted(merged.values(), key=lambda p: (p.get("published") or "", p.get("collected") or ""), reverse=True)


def load_paper_archive(path: str | Path | None) -> list[dict]:
    if not path or not Path(path).exists():
        return []
    return json.loads(Path(path).read_text(encoding="utf-8"))


def update_paper_archive(path: str | Path, reports_dir: str | Path) -> int:
    """Fold every paper in reports_dir into the archive file, so papers outlive the reports'
    retention period. Returns the archive's size."""
    reports_dir = Path(reports_dir)
    reports = [(p.stem, json.loads(p.read_text(encoding="utf-8"))) for p in reports_dir.iterdir() if REPORT_RE.match(p.name)]
    library = merge_library(load_paper_archive(path), paper_library(reports))
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(library, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return len(library)


SITE_DESCRIPTION = "每日彙整全球濺鍍靶材產業新聞、公司公告、貴金屬行情與技術文獻,附 AI 繁體中文摘要。"


def _share_meta(title: str, description: str, site_url: str, page: str) -> str:
    """Description + Open Graph / Twitter tags so shared links get a preview card (LINE, Slack, Teams)."""
    tags = [f'<meta name="description" content="{esc(description)}">',
            '<meta property="og:type" content="website">', '<meta property="og:site_name" content="靶材產業新聞摘要">',
            '<meta property="og:locale" content="zh_TW">',
            f'<meta property="og:title" content="{esc(title)}">', f'<meta property="og:description" content="{esc(description)}">',
            '<meta name="twitter:card" content="summary_large_image">', f'<meta name="twitter:title" content="{esc(title)}">',
            f'<meta name="twitter:description" content="{esc(description)}">']
    if site_url:  # crawlers need absolute URLs
        base = site_url.rstrip("/") + "/"
        image = base + OG_IMAGE.name
        tags += [f'<meta property="og:url" content="{esc(base + page)}">', f'<meta property="og:image" content="{esc(image)}">',
                 '<meta property="og:image:width" content="1200">', '<meta property="og:image:height" content="630">',
                 f'<meta name="twitter:image" content="{esc(image)}">']
    return "".join(tags)


def _head(title: str, description: str = SITE_DESCRIPTION, site_url: str = "", page: str = "") -> str:
    return (
        '<!doctype html>\n<html lang="zh-Hant"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>{esc(title)}</title>{_share_meta(title, description, site_url, page)}<link rel="icon" href="{favicon_href()}">'
        + FONT_LINKS
        + f"<style>{STYLE}</style></head><body>{SPRITE}"
    )


def _fab(current: str, config: Config) -> str:
    """Floating page switcher; news pages sit in news/, one level below the site root."""
    skip = ({"forecast"} if not config.forecasts else set()) | ({"quiz"} if not config.quiz else set())
    return fab_nav(current, "../", skip)



def _mast(home: str, links: list[tuple[str, str]]) -> str:
    """The masthead: the wordmark home link and this page's section links (the floating switcher moves between pages)."""
    nav = "".join(f'<a href="{esc(h)}">{esc(t)}</a>' for h, t in links)
    nav_html = f'<nav class="secnav" aria-label="本頁段落">{nav}</nav>' if links else ""
    return (f'<header class="mast"><a class="wordmark" href="{home}index.html"><span class="logo">{icon("target")}</span>'
            f'靶材產業新聞</a>{nav_html}</header>')


TIP_DAYS = 30  # a new feature is announced on the homepage for this long


def _update_tip(config: Config, today: str) -> str:
    """The newest entry of updates.yaml as a dismissible line, until TIP_DAYS after its date; future entries wait."""
    try:
        now = date.fromisoformat(today)
    except ValueError:
        return ""
    live = [u for u in config.updates if 0 <= (now - date.fromisoformat(str(u["date"]))).days <= TIP_DAYS]
    if not live:
        return ""
    u = max(live, key=lambda x: str(x["date"]))
    link = (f'<a class="btn primary" href="{esc(u["link"])}">{esc(u.get("action") or "看看新功能")}</a>' if u.get("link") else "")
    return (
        f'<aside class="tip" id="tip" data-id="{esc(u["id"])}" aria-label="網站新功能">{icon("sparkle")}'
        f'<p><strong>{esc(u["title"])}</strong>{esc(u.get("text", ""))}</p>'
        f'<div class="acts">{link}<button type="button" class="btn">知道了</button></div></aside>'
        "<script>(function(){var t=document.getElementById('tip'),k='tip-seen',s='';try{s=localStorage.getItem(k)}catch(e){}"
        "if(s===t.dataset.id){t.hidden=true;return}t.addEventListener('click',function(e){var b=e.target.closest('.btn');if(!b)return;"
        "try{localStorage.setItem(k,t.dataset.id)}catch(x){}if(b.tagName==='BUTTON')t.hidden=true})})()</script>"
    )


def _figures(rows: list[tuple[str, str]]) -> str:
    """Sibling figures parted by hairlines: the number large, its label beneath."""
    return '<dl class="figures">' + "".join(f'<div><dt>{esc(k)}</dt><dd>{v}</dd></div>' for v, k in rows) + "</dl>"


def _lead_html(item: dict) -> str:
    """The hero's signature: the period's highest-rated story, set large."""
    kind = item["kind"]
    summary = item.get("summary") or _news_summary(item)
    date = esc((item.get("published") or "")[:10])
    return (
        f'<article class="lead-story k-{kind}"><div class="head"><span class="kind k-{kind}">{icon(KIND_ICONS[kind])}{esc(KINDS[kind])}</span>'
        f'<time datetime="{date}">{_date(item.get("published"))}</time></div>'
        f'<h2 class="lead-title">{_title_link(item)}</h2>'
        + (f'<p class="why">{icon("star")}<span>{esc(why(item))}</span></p>' if why(item) else "")
        + (f'<p class="sum">{esc(summary)}</p>' if summary else "")
        + f'<div class="co">{_news_meta(item)}</div>{_also(item)}</article>'
    )


# a clause ends at a colon, semicolon, full stop or comma, but not at the comma inside a number ("2,489 億")
_CLAUSE_END = re.compile(r"[:;。]|,(?!\d{3})|(?<!\d),")


def _headline_clause(text: str, limit: int = 32) -> str:
    """The overview's opening clause when it reads as a headline ("本期焦點為日月光法說"), else ""."""
    t = (text or "").replace(":", ":").replace(";", ";")
    m = _CLAUSE_END.search(t)
    head = t[:m.start()] if m else ""
    return head + "。" if 4 <= len(head) <= limit else ""


def _lead_sentences(text: str, n: int = 3) -> str:
    """The overview's first n sentences (all of it when shorter), for the page's opening line."""
    parts = re.findall(r"[^。!?]+[。!?]?", (text or "").strip())
    return "".join(p.strip() for p in parts[:n] if p.strip())


def _count_line(n_items: int, n_covered: int, n_companies: int) -> str:
    return f"本期蒐集 {n_items} 則,{n_covered} / {n_companies} 家追蹤公司有報導。"



FORECAST_ICONS = {"市場概況": "market", "用途與材料": "layers", "技術路線": "chip", "價格": "tag", "主要廠商": "building"}


def _figure(x: dict) -> str:
    note = f'<span>{esc(x["note"])}</span>' if x.get("note") else ""
    return (f'<div class="stat"><div class="sic">{icon("bars")}</div><div><b>{esc(x.get("value", ""))}</b>'
            f'<span>{esc(x.get("label", ""))}</span>{note}</div></div>')


def render_forecasts(config: Config, generated: str) -> str:
    """商情預測: summaries of market-forecast reports (config/forecasts.yaml), with attribution."""
    sections = []
    for n, f in enumerate(config.forecasts):
        figures = "".join(_figure(x) for x in f.get("figures") or [])
        charts = ""
        tr = f.get("trend") or {}
        if tr.get("years") and tr.get("series"):
            charts += (f'<div class="ch"><h3>金額成長快於出貨量</h3><p class="chs">指數化走勢,{tr["years"][0]} 年 = 100;'
                       f'同一軸比較不同單位的指標</p>{index_lines(tr["years"], tr.get("kinds") or ["實績"] * len(tr["years"]), tr["series"])}</div>')
        sh = f.get("share") or {}
        if sh.get("value") is not None:
            charts += f'<div class="ch"><h3>市場集中度</h3>{meter(float(sh["value"]), sh.get("label", ""), sh.get("note", ""))}</div>'
        charts = f'<div class="ch-grid">{charts}</div>' if charts else ""
        groups = "".join(
            f'<article class="card fc"><h3>{icon(FORECAST_ICONS.get(g.get("title", ""), "info"))}{esc(g.get("title", ""))}</h3>'
            f'<ul class="plain">{"".join(f"<li>{esc(i)}</li>" for i in g.get("items") or [])}</ul></article>'
            for g in f.get("points") or []
        )
        url = f.get("url", "") if str(f.get("url", "")).startswith(("https://", "http://")) else ""
        source = f'<a href="{esc(url)}" rel="noopener" target="_blank">{esc(f.get("source", ""))}</a>' if url else esc(f.get("source", ""))
        sections.append(
            f'<section aria-labelledby="fc{n}">{_h2(f"fc{n}", "research", esc(f.get("section") or f.get("report", "")))}'
            f'<p class="sub">{icon("book")}{source}《{esc(f.get("report", ""))}》,發刊於 <span class="mono">{esc(f.get("published", ""))}</span></p>'
            f'<p class="sub">範圍:{esc(f.get("scope", ""))}</p>'
            f'<div class="stats fc-stats">{figures}</div>{charts}<div class="fc-grid">{groups}</div></section>'
        )
    body = "".join(sections) or "<p>尚未加入商情預測資料(config/forecasts.yaml)。</p>"
    return (
        _head("靶材商情預測", "濺鍍靶材市場規模預測、用途與材料趨勢、技術路線與主要廠商動向的重點摘要。",
              config.settings.site_url, "forecast.html")
        + f"""<div class="wrap">
{_mast("", [(f"#fc{n}", esc(f.get("section") or f.get("report", ""))) for n, f in enumerate(config.forecasts)])}
<section class="hero hero-plain" data-enter aria-labelledby="h1"><div class="hero-text">
<p class="dateline">{icon("calendar")}<span>更新於 <span class="mono">{esc(generated)}</span></span></p>
<h1 id="h1">靶材商情預測</h1>
<p class="lede">市場調查報告的重點摘要:規模、用途、材料與廠商動向,均註明出處。</p></div></section>
{body}
<footer>本頁為市場調查報告的重點摘要,經改寫整理並註明出處;完整數據請參閱原報告。預測不構成投資建議。</footer>
</div><script>{CHART_SCRIPT}</script>{_fab("forecast", config)}</body></html>"""
    )


def render_library(library: list[dict], config: Config, generated: str) -> str:
    topics = Counter(t for p in library for t in (p.get("topics") or [GENERAL_TOPIC]))
    sources = Counter(p.get("source", "") for p in library)
    order = list(config.research.topics) + [GENERAL_TOPIC] if config.research else list(topics)
    topic_chips = "".join(
        f'<button type="button" class="f" data-filter="ent" data-value="{esc(t)}" aria-pressed="false">{icon(topic_icon(t))}{esc(t)}<span class="mono">{topics[t]}</span></button>'
        for t in order if topics.get(t)
    )
    source_chips = "".join(
        f'<button type="button" class="f" data-filter="kind" data-value="{esc(s)}" aria-pressed="false">{icon(SOURCE_ICONS.get(s, "book"))}{esc(s)}<span class="mono">{n}</span></button>'
        for s, n in sources.most_common() if s
    )
    body = (
        "".join(_paper_html(p, filterable=True) for p in library)
        if library else "<p>尚未收錄任何文獻;每日執行後會累積在這裡。</p>"
    )
    return (
        _head("靶材技術文獻庫", "濺鍍靶材製造技術文獻庫:粉末冶金、熔煉、接合、純化、靶材回收等期刊與預印本,附繁體中文摘要。",
              config.settings.site_url, "papers.html")
        + f"""<div class="wrap">
{_mast("", [("#lib", "全部文獻")])}
<section class="hero hero-plain" data-enter aria-labelledby="h1"><div class="hero-text">
<p class="dateline">{icon("calendar")}<span>更新於 <span class="mono">{esc(generated)}</span></span></p>
<h1 id="h1">靶材技術文獻庫</h1>
<p class="lede">靶材製造的期刊論文與預印本,永久收錄,附繁體中文摘要。</p></div></section>
{_figures([(str(len(library)), "累積收錄文獻(篇)"), (str(len([t for t in topics if t != GENERAL_TOPIC])), "涵蓋製程主題"), (str(len([s for s in sources if s])), "資料來源")])}
<section aria-labelledby="lib">{_h2("lib", "list", "全部文獻", "依發表日期,新到舊")}
<p class="sub">{PAPER_SOURCES_NOTE}</p>
<div class="filters" role="group" aria-label="篩選文獻"><div class="frow"><span class="lbl">{icon("filter")}主題</span>{topic_chips}</div>
<div class="frow"><span class="lbl">{icon("database")}來源</span>{source_chips}</div>
<div class="frow"><span class="shown" id="shown" aria-live="polite">顯示 {len(library)} / {len(library)} 篇</span><button type="button" class="reset" id="reset" hidden>清除篩選</button></div></div>
<div class="cards" id="list">{body}</div></section>
<footer>文獻摘要為改寫整理;引用請以原文為準。</footer>
</div><script>{SCRIPT.replace("則", "篇")}</script>{_fab("papers", config)}</body></html>"""
    )


REGION_CODES = {"日本": "JP", "中國大陸": "CN", "台灣": "TW", "韓國": "KR", "歐美": "EU/US", "其他": "OT"}


NON_PRODUCER_GROUPS = {"distributor": "銷售商", "equipment": "濺鍍設備商", "process": "製程相關(PVD 半導體廠)", "packaging": "封裝廠(PVD)"}
GROUP_ICONS = {"銷售商": "store", "濺鍍設備商": "cube", "製程相關(PVD 半導體廠)": "building", "封裝廠(PVD)": "layers"}


def company_slug(entity) -> str:
    from .explore import slug

    return slug(entity)


def _ledger(config: Config, counts: Counter, links: dict[str, str] | None = None) -> str:
    groups: "OrderedDict[str, list]" = OrderedDict(
        (k, []) for k in ("日本", "中國大陸", "台灣", "韓國", "歐美", "銷售商", "濺鍍設備商", "製程相關(PVD 半導體廠)", "封裝廠(PVD)", "其他")
    )
    western = {"美國", "奧地利", "德國", "比利時", "英國", "法國", "瑞士", "荷蘭"}
    for e in config.entities:
        if e.is_topic:
            continue
        key = NON_PRODUCER_GROUPS.get(e.role) or ("歐美" if e.region in western else e.region)
        groups.setdefault(key if key in groups else "其他", []).append(e)
    out = []
    for key, ents in groups.items():
        if not ents:
            continue
        lis = []
        for e in ents:
            n = counts.get(short_name(e.name), 0)
            tk = f'<span class="tk">{esc(e.ticker)}</span>' if e.ticker else ""
            pill = f'<span class="pill yes">{n} 則</span>' if n else '<span class="pill no">無報導</span>'
            name = esc(short_name(e.name))
            href = (links or {}).get(short_name(e.name))
            name = f'<a href="{esc(href)}">{name}</a>' if href else name
            lis.append(f"<li><span>{name}{tk}</span>{pill}</li>")
        group_icon = GROUP_ICONS.get(key)
        label = key if group_icon else f"{key}靶材生產商"
        badge = icon(group_icon) if group_icon else REGION_CODES.get(key, "OT")
        out.append(f'<div class="region"><h3><span class="rb">{badge}</span>{label}</h3><ul>{"".join(lis)}</ul></div>')
    return "\n".join(out)


def render_page(
    report: dict,
    config: Config,
    archive: list[tuple[str, int]],
    current: str,
    home: str = "",
    library: list[dict] | None = None,
    is_latest: bool = False,
    daily: list[tuple[str, int]] | None = None,
    market_html: str = "",
) -> str:
    library = library or []
    items = report.get("items", [])
    span = report.get("span") or []
    if current == HOME_PAGE and span:
        label = f"最近 {len(span)} 天({span[-1]} 至 {span[0]})" if len(span) > 1 else span[0]
    else:
        label = current
    role_of = {e.name: e.role for e in config.entities}
    for it in items:
        it["kind"] = item_kind(it)
        it["roles"] = [role_of.get(e, "") for e in it.get("entities", [])]
    digest = report.get("digest") or {}
    events = pick_events(items, config)  # one card per story; reprints fold under it
    kinds = Counter(ev["kind"] for ev in events)
    chip_counts = Counter(n for ev in events for n in {short_name(e) for e in ev["ev_entities"]})
    ent_counts = Counter(short_name(e) for it in items for e in it.get("entities", []))
    companies = [e for e in config.entities if not e.is_topic]
    covered = [e for e in companies if ent_counts.get(short_name(e.name))]
    signal = [it for it in items if it["kind"] in SIGNAL_KINDS]
    generated = (report.get("generated") or "")[:16].replace("T", " ")

    lede, aside = "", ""
    if digest.get("overview"):
        auto = digest.get("source") == "auto"  # rule-based fallback; Claude's digest replaces it later
        summary = (
            '<p class="sub">AI 摘要尚未產生,以下為依類別與評分自動整理的重點;Claude 摘要完成後會自動更新。</p>' if auto else ""
        )
        lede = _lead_sentences(digest["overview"], 3) or _count_line(len(items), len(covered), len(companies))
        summary += f'<p class="lead" data-moment="word-highlight">{esc(digest["overview"])}</p>'
        if digest.get("key_trends"):
            aside += f"<h3>{'主要主題' if auto else '產業趨勢'}</h3><ol class='plain'>" + "".join(f"<li>{esc(t)}</li>" for t in digest["key_trends"]) + "</ol>"
        if digest.get("watch_points"):
            aside += f"<h3>{'評分最高的新聞' if auto else '後續追蹤'}</h3><ol class='plain'>" + "".join(f"<li>{esc(t)}</li>" for t in digest["watch_points"]) + "</ol>"
    elif items:
        top_names = "、".join(f"{n}({c})" for n, c in ent_counts.most_common(4) if not n.startswith("產業綜合"))
        lede = _count_line(len(items), len(covered), len(companies))
        summary = (
            f'<p class="lead">其中新聞與公司公告 {len(signal)} 則,報導最多的是 {esc(top_names)}。</p>'
            '<p class="sub">本期未產生 AI 摘要(設定 ANTHROPIC_API_KEY 後,這裡會顯示 Claude 撰寫的本期總覽與趨勢)。</p>'
        )
    else:
        lede, summary = "本期沒有新的相關新聞。", ""

    # Highest-rated news/filings, at most 2 per company so one busy company doesn't fill the list.
    top, per_company = [], Counter()
    for it in sorted((ev for ev in events if ev["kind"] in SIGNAL_KINDS), key=lambda it: (it.get("importance", 0), it.get("score", 0)), reverse=True):
        key = (it.get("entities") or [""])[0]
        if per_company[key] < 2:
            top.append(it)
            per_company[key] += 1
        if len(top) == 8:
            break
    span_note = (
        f'<p class="sub">總結為最新一期({esc(span[0])})的 AI 整理;以下重點新聞、技術文獻與全部新聞為最近 {len(span)} 天合併,'
        f'各日完整內容請見「歷次報告」。</p>' if len(span) > 1 else ""
    )
    lead_story = _lead_html(top[0]) if top else ""
    rest_top = top[1:]
    top_html = (f'<div class="cards features">{"".join(_card_html(it) for it in rest_top[:2])}</div>'
                f'<div class="cards rows">{"".join(_card_html(it) for it in rest_top[2:])}</div>') if rest_top else "<p>本期沒有其他新聞或公司公告。</p>"
    kind_chips = "".join(
        f'<button type="button" class="f" data-filter="kind" data-value="{k}" aria-pressed="false">{icon(KIND_ICONS[k])}{v}<span class="mono">{kinds[k]}</span></button>'
        for k, v in KINDS.items() if kinds[k]
    )
    ent_chips = "".join(
        f'<button type="button" class="f" data-filter="ent" data-value="{esc(e)}" aria-pressed="false">{esc(e)}<span class="mono">{n}</span></button>'
        for e, n in chip_counts.most_common()
    )
    # key stories (4-5 stars) pinned to the top of the list, newest first within each group
    main_cards = sorted((ev for ev in events if not is_low(ev)), key=lambda ev: not why(ev))
    low_cards = [ev for ev in events if is_low(ev)]
    low_html = (
        f'<details class="lowgrp" id="lowgrp"><summary>{icon("layers")}其他 <span class="n">{len(low_cards)}</span> 則參考價值較低'
        f'<span class="sub">行情與股價、論壇、市場報告、資料頁,以及 AI 評為 1 分的報導</span></summary>'
        f'<div class="cards rows">{"".join(_item_html(ev) for ev in low_cards)}</div></details>' if low_cards else ""
    )
    all_count = f"{len(items)} 則" + (f",合併為 {len(events)} 個事件" if len(events) < len(items) else "")
    figures = [(str(len(items)), "蒐集到的新聞(則)"), (str(len(signal)), "其中新聞與公司公告"),
               (f"{len(covered)} / {len(companies)}", "有報導的追蹤公司")]
    if "papers" in report:
        figures.append((str(len(report["papers"])), "技術文獻(篇)"))
    links = [("#top", "重點"), ("#sum", "總結"), ("#data", "數據"), ("#papers", "文獻"), ("#all", "全部新聞"), ("#arc", "歷次報告")]
    archive_html = _archive(archive, current, home)

    return (
        _head(f"靶材產業新聞摘要 {label}", SITE_DESCRIPTION, config.settings.site_url,
              "" if current == HOME_PAGE else f"{current}.html")
        + f"""<div class="wrap">
{_mast(home, links)}
{_update_tip(config, span[0]) if current == HOME_PAGE and span else ""}
<section class="hero" data-enter aria-labelledby="h1">
<div class="hero-text"><p class="dateline">{icon("calendar")}<span>{esc(label)}{" 合併" if len(span) > 1 else ""}</span></p>
<h1 id="h1">靶材產業新聞摘要</h1>
<p class="lede{' long' if len(lede) > 60 else ''}">{esc(lede)}</p>
<div class="actions"><a class="btn primary" href="#top">看重點新聞</a><a class="btn" href="#all">全部 {len(items)} 則</a><a class="btn" href="{home}weekly.html">上週週報</a></div></div>
{lead_story}</section>
{_figures(figures)}
<section aria-labelledby="sum" class="split"><div>{_h2("sum", "sparkle", "本期總結", span[0] if len(span) > 1 else "")}{span_note}{summary}</div>{f'<aside class="digest-aside">{aside}</aside>' if aside else ""}</section>
<section aria-labelledby="top" class="top">{_h2("top", "star", "重點新聞", f"評分最高的 {len(top)} 則,每家最多 2 則;第一則在頁首")}{top_html}</section>
{market_html}{_data_section(items, config, daily or [], current)}
{_recycling_section(events, config)}
{_papers_section(report, library, is_latest, home)}
<section aria-labelledby="all">{_h2("all", "list", "全部新聞", all_count)}
<div class="filters" role="group" aria-label="篩選新聞"><div class="frow"><span class="lbl">{icon("filter")}類型</span>{kind_chips}</div>
<div class="frow"><span class="lbl">{icon("building")}公司</span>{ent_chips}</div>
<div class="frow"><span class="shown" id="shown" aria-live="polite">顯示 {len(events)} / {len(events)} 則</span><button type="button" class="reset" id="reset" hidden>清除篩選</button></div></div>
<div class="cards rows" id="list">{"".join(_item_html(ev) for ev in main_cards)}{low_html}</div></section>
<div class="pair"><section aria-labelledby="ledger">{_h2("ledger", "globe", "追蹤清單", f"{len(companies)} 家公司的本期報導則數")}<div class="ledger">{_ledger(config, ent_counts, {short_name(e.name): f"{home}co-{company_slug(e)}.html" for e in companies})}</div></section>
<section aria-labelledby="arc">{_h2("arc", "calendar", "歷次報告")}<div class="archive">{archive_html}</div></section></div>
<footer class="foot"><p>{icon("news")}<span><strong>資料來源</strong>Google News RSS(繁中、簡中、英、日、韓),由靶材新聞 Agent 每日自動蒐集,更新於 <span class="mono">{esc(generated)}</span>。每期蒐集最近 {esc(report.get("days", ""))} 天新聞。</span></p>
<p>{icon("book")}<span><strong>技術文獻</strong>OpenAlex 學術索引、arXiv 預印本與期刊 RSS,每篇只出現一次。</span></p>
<p>{icon("info")}<span><strong>類型標籤</strong>依標題與來源自動判斷;同一事件的多家報導合併為一張卡片,行情與股價、論壇、市場報告、資料頁與 AI 評為 1 分的報導收在「全部新聞」最後。</span></p>
{visits_badge() if current == HOME_PAGE else ""}<p class="disclaimer">資料來源為公開新聞,摘要為改寫整理,不構成投資建議。</p></footer>
</div><script>{SCRIPT}{CHART_SCRIPT}</script>{_fab("news", config)}</body></html>"""
    )


# Visitor badge (hits.sh): every homepage load fetches this image and counts one view; it shows
# today's / total views. A fixed key, no referrer: the secret path never reaches the service.
HITS_KEY = "frk618-ship-it.github.io/claude/news"
VISITS_START, VISITS_END = "<!--visits-->", "<!--/visits-->"


def visits_badge() -> str:
    src = f"https://hits.sh/{HITS_KEY}.svg?view=today-total&style=flat-square&label=%E7%80%8F%E8%A6%BD%E4%BA%BA%E6%AC%A1&color=173c66&labelColor=4d4e4f"
    return (f'{VISITS_START}<p>{icon("user")}<span><strong>瀏覽人次</strong>今日 / 累計:'
            f'<img class="hits" src="{src}" alt="今日與累計瀏覽人次" height="20" referrerpolicy="no-referrer"></span></p>{VISITS_END}')


HOME_DAYS = 3  # the homepage combines this many of the latest daily reports
CHART_DAYS = 14  # the daily-count chart covers this many reports


def merge_recent(reports: list[tuple[str, dict]], n: int = HOME_DAYS) -> dict:
    """One report out of the latest n daily reports (newest first): items and papers
    de-duplicated by ID, the newest day's digest and metal quotes."""
    recent = reports[:n]
    items, papers, seen_items, seen_papers = [], [], set(), set()
    for date, r in recent:
        for it in r.get("items", []):
            if it.get("id") not in seen_items:
                seen_items.add(it.get("id"))
                items.append(it)
        for p in r.get("papers") or []:
            if p.get("id") not in seen_papers:
                seen_papers.add(p.get("id"))
                papers.append(p)
    latest = recent[0][1] if recent else {}
    merged = {
        "generated": latest.get("generated"),
        "days": latest.get("days"),
        "digest": latest.get("digest") or {},
        "items": items,
        "metals": next((r["metals"] for _, r in recent if r.get("metals")), []),
        "span": [d for d, _ in recent],
    }
    if any("papers" in r for _, r in recent):
        merged["papers"] = papers
        merged["research_days"] = latest.get("research_days")
    return merged


def build_site(reports_dir: str | Path, out_dir: str | Path, config: Config, papers_archive: str | Path | None = None) -> list[Path]:
    reports_dir, out = Path(reports_dir), Path(out_dir)
    paths = sorted((p for p in reports_dir.iterdir() if REPORT_RE.match(p.name)), reverse=True)
    out.mkdir(parents=True, exist_ok=True)
    if OG_IMAGE.exists():
        shutil.copyfile(OG_IMAGE, out / OG_IMAGE.name)
    reports = [(p.stem, json.loads(p.read_text(encoding="utf-8"))) for p in paths]
    archive = [(d, len(r.get("items", []))) for d, r in reports]
    # chart data across the archive, oldest first: news + filings per day
    recent = list(reversed(reports[:CHART_DAYS]))
    daily = [(d, sum(1 for it in r.get("items", []) if item_kind(it) in SIGNAL_KINDS)) for d, r in recent]
    library = merge_library(load_paper_archive(papers_archive), paper_library(reports))  # papers are kept for good
    written = []
    generated = (reports[0][1].get("generated") or "")[:16].replace("T", " ") if reports else ""
    (out / "papers.html").write_text(render_library(library, config, generated), encoding="utf-8")
    written.append(out / "papers.html")
    if config.forecasts:
        (out / "forecast.html").write_text(render_forecasts(config, generated), encoding="utf-8")
        written.append(out / "forecast.html")
    for date, report in reports:
        page = render_page(report, config, archive, date, library=library, daily=daily)
        (out / f"{date}.html").write_text(page, encoding="utf-8")
        written.append(out / f"{date}.html")
    if reports and config.quiz:
        from .quiz import render_quiz  # quiz imports this module

        (out / "quiz.html").write_text(render_quiz(config, merge_recent(reports)["items"], generated, seed=reports[0][0]), encoding="utf-8")
        written.append(out / "quiz.html")
        vendor = out / "vendor"  # three.js served from the site itself: no third-party script runs on a decrypted page
        vendor.mkdir(exist_ok=True)
        for f in sorted(VENDOR.iterdir()):
            shutil.copyfile(f, vendor / f.name)
            written.append(vendor / f.name)
        game = out / "sputter"
        game.mkdir(exist_ok=True)
        for f in sorted(p for p in SPUTTER.iterdir() if p.is_file()):  # not blender/, the models' source
            shutil.copyfile(f, game / f.name)
            written.append(game / f.name)
    if reports:
        from .explore import build_explore  # explore and weekly import this module
        from .market import section_from
        from .metals import load_settlements
        from .weekly import build_weekly_pages

        written += build_explore(reports, config, out, generated)
        written += build_weekly_pages(reports, config, out, generated, load_settlements(reports_dir))
        home = merge_recent(reports)
        page = render_page(home, config, archive, HOME_PAGE, library=library, is_latest=True, daily=daily,
                           market_html=section_from(reports_dir, reports[0][0]))
        (out / "index.html").write_text(page, encoding="utf-8")
        written.append(out / "index.html")
    if not reports:
        empty = {"items": [], "days": config.settings.days}
        (out / "index.html").write_text(render_page(empty, config, [], "尚無報告", is_latest=True), encoding="utf-8")
        written.append(out / "index.html")
    return written


def write_redirect(root_dir: str | Path, target_dir: str | Path) -> Path:
    """index.html in root_dir that forwards to the news site in target_dir (a subfolder of root_dir)."""
    root, target = Path(root_dir), Path(target_dir)
    rel = target.resolve().relative_to(root.resolve()).as_posix().rstrip("/") + "/"
    root.mkdir(parents=True, exist_ok=True)
    path = root / "index.html"
    path.write_text(
        "<!doctype html><html lang='zh-Hant'><head><meta charset='utf-8'>"
        f"<meta http-equiv='refresh' content='0; url={esc(rel)}'><link rel='canonical' href='{esc(rel)}'>"
        f"<title>靶材產業新聞摘要</title></head><body><p><a href='{esc(rel)}'>前往靶材產業新聞摘要</a></p></body></html>",
        encoding="utf-8",
    )
    return path

