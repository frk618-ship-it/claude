"""Materials, capacity and maker moves for the homepage section 原料、產能與廠商動向.

The data lives in reports/market/market.json, so the daily report commit and the daily digest commit
both carry it. Two writers keep it current:

* ``fetch_lme`` (target-news.yml, every run) appends the LME copper and aluminium cash settlements;
* ``merge_update`` (the daily digest task) merges what Claude read in the sources: other metals'
  quotes, target makers' capacity and moves, downstream fab investment.

Every figure carries a date, a source name and an http(s) link; anything without them, and anything
about company results or share prices, is refused as a whole, so a bad update never lands half-way.
"""

from __future__ import annotations

import copy
import json
import logging
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

from .charts import _num, esc, nice_ticks
from .icons import icon

log = logging.getLogger(__name__)

MARKET_FILE = Path("market") / "market.json"  # below the reports folder
CATEGORIES = ("價格與供應", "政策", "產能", "廠商動態", "下游需求", "市場規模")
MAKER_CATEGORIES = ("廠商動態", "產能")
CAPACITY_STATUS = ("進行中", "延後", "已投產", "取消")
FAB_STATUS = ("新宣布", "進行中", "延後", "取消")
MAIN_METALS = ("銅", "鋁", "鎢", "鉬", "鉭", "鈷", "鈦", "銦")  # one chart each, in this order
KEEP_DAYS = 400        # price history and events kept in the file
CHART_WINDOW = 90      # days a price chart shows (monthly series: a year)
STALE_DAYS = 14        # an older quote is marked as such
FAB_DAYS = 120         # fab investment news shown for this long
JUMP = 0.4             # a quote this far from the last one is refused unless it says "confirmed": true
FIRST_EVENTS = 8       # timeline entries before "show more"
# the site has its own financial dashboard; this section never carries results or share prices
_FINANCIAL = re.compile(r"營收|营收|毛利|淨利|净利|獲利|盈利|財報|财报|每股盈餘|\bEPS\b|股價|股价|市值|本益比|目標價|\brevenue\b|\bearnings\b", re.I)

LME_URL = "https://www.westmetall.com/en/markdaten.php?action=table&field={field}"
LME_FIELDS = {"cu": "LME_Cu_cash", "al": "LME_Al_cash"}
_MONTHS = {m: i for i, m in enumerate(("january", "february", "march", "april", "may", "june", "july", "august",
                                       "september", "october", "november", "december"), 1)}
_LME_ROW = re.compile(r"<td[^>]*>\s*(\d{1,2})\.\s*([A-Za-z]+)\s+(\d{4})\s*</td>\s*<td[^>]*>\s*([\d,]+(?:\.\d+)?)\s*</td>", re.I)


# ---------- data ----------

def taipei_today() -> date:
    return datetime.now(ZoneInfo("Asia/Taipei")).date()


def day_of(text: str) -> date:
    """A quote's date; a month ("2026-12") counts as its last day."""
    if re.fullmatch(r"\d{4}-\d{2}", text):
        y, m = map(int, text.split("-"))
        return date(y + m // 12, m % 12 + 1, 1) - timedelta(days=1)
    return date.fromisoformat(text)


def _is_link(url) -> bool:
    return isinstance(url, str) and re.match(r"https?://[^\s/]+", url) is not None


def _is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def validate(data: dict, today: date | None = None) -> list[str]:
    """Everything wrong with the data, one line each; an empty list means it may be published."""
    today = today or taipei_today()
    errors: list[str] = []

    def need(where: str, row: dict, *keys: str) -> None:
        errors.extend(f"{where}: missing {k}" for k in keys if row.get(k) in (None, ""))

    def sourced(where: str, row: dict) -> None:
        need(where, row, "source")
        if not _is_link(row.get("url")):
            errors.append(f"{where}: url must be an http(s) link to the source")

    def dated(where: str, value, future: bool = False) -> None:
        try:
            d = day_of(str(value))
        except ValueError:
            errors.append(f"{where}: bad date {value!r}")
            return
        monthly = len(str(value)) == 7
        if not future and (d.replace(day=1) if monthly else d) > today:
            errors.append(f"{where}: date {value} is in the future")

    def clean(where: str, row: dict, *keys: str) -> None:
        for k in keys:
            hit = _FINANCIAL.search(str(row.get(k) or ""))
            if hit:
                errors.append(f"{where}: {k} mentions {hit[0]!r}; results and share prices belong to the financial dashboard")

    def unique(name: str, keys: list) -> None:
        errors.extend(f"{name}: duplicate {k}" for k in sorted({str(k) for k in keys if keys.count(k) > 1}))

    for p in data.get("prices", []):
        where = f"prices/{p.get('id')}"
        need(where, p, "id", "metal", "product", "target", "unit")
        if not p.get("history"):
            errors.append(f"{where}: no quotes")
        for q in p.get("history", []):
            at = f"{where}/{q.get('date')}"
            dated(at, q.get("date"))
            if not _is_number(q.get("price")) or q["price"] <= 0:
                errors.append(f"{at}: price must be a positive number")
            sourced(at, {"source": q.get("source") or p.get("source"), "url": q.get("url") or p.get("url")})
            if q.get("change") is not None and not (_is_number(q["change"]) and q.get("change_label")):
                errors.append(f"{at}: change needs a number and a change_label naming what it is compared with")
        unique(where, [q.get("date") for q in p.get("history", [])])
    for c in data.get("capacity", []):
        where = f"capacity/{c.get('id')}"
        need(where, c, "id", "maker", "site", "what", "invest", "target_label")
        dated(where, c.get("target_date"), future=True)
        dated(where, c.get("announced"))
        sourced(where, c)
        clean(where, c, "what", "target_label")
        if c.get("status") not in CAPACITY_STATUS:
            errors.append(f"{where}: status must be one of {'、'.join(CAPACITY_STATUS)}")
    for f in data.get("fabs", []):
        where = f"fabs/{f.get('id')}"
        need(where, f, "id", "name", "note")
        dated(where, f.get("date"))
        sourced(where, f)
        clean(where, f, "name", "note")
        if not _is_number(f.get("usd_bn")) or f["usd_bn"] <= 0:
            errors.append(f"{where}: usd_bn must be a positive number")
        if f.get("status") not in FAB_STATUS:
            errors.append(f"{where}: status must be one of {'、'.join(FAB_STATUS)}")
    for e in data.get("events", []):
        where = f"events/{e.get('date')} {str(e.get('title'))[:20]}"
        need(where, e, "title", "detail")
        dated(where, e.get("date"))
        sourced(where, e)
        clean(where, e, "title", "detail")
        if e.get("cat") not in CATEGORIES:
            errors.append(f"{where}: cat must be one of {'、'.join(CATEGORIES)}")
        if e.get("cat") in MAKER_CATEGORIES and not e.get("maker"):
            errors.append(f"{where}: {e['cat']} needs the maker's name")
    for name in ("prices", "capacity", "fabs"):
        unique(name, [r.get("id") for r in data.get(name, [])])
    unique("events", [_event_key(e) for e in data.get("events", [])])
    return errors


def load(path: str | Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save(path: str | Path, data: dict) -> None:
    """One quote per line keeps the daily diff short."""
    text = json.dumps(data, ensure_ascii=False, indent=1)
    text = re.sub(r"\{\s*(\"date\": \"[^\"]*\",\s*\"price\": [\d.]+)\s*\}", lambda m: "{" + re.sub(r"\s+", " ", m[1]) + "}", text)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + "\n", encoding="utf-8")


def _event_key(e: dict) -> tuple:
    return (e.get("url"), e.get("title"))


def _add_quotes(series: dict, quotes: list[dict], today: date) -> bool:
    """Merge quotes by date (a later reading of one day replaces the earlier); True when something changed."""
    before = series.get("history", [])
    by_date = {q["date"]: q for q in before}
    by_date.update({q["date"]: q for q in quotes})
    oldest = today - timedelta(days=KEEP_DAYS)
    history = sorted(by_date.values(), key=lambda q: day_of(q["date"]))
    series["history"] = [q for q in history if day_of(q["date"]) >= oldest] or history[-1:]
    return series["history"] != before


def merge_update(data: dict, update: dict, today: date | None = None) -> tuple[dict, list[str]]:
    """The data with a digest-task update merged in, and what is wrong with it (then nothing may be saved).

    prices: one new quote per row, matched to its series by id; capacity and fabs: matched by id, only the given
    fields change; events: added unless the same link and title are already there, which are then replaced.
    """
    today = today or taipei_today()
    new = copy.deepcopy(data)
    errors: list[str] = []
    unknown = set(update) - {"prices", "capacity", "fabs", "events"}
    if unknown:
        errors.append(f"unknown keys: {', '.join(sorted(unknown))}")
    quote_keys = ("date", "price", "source", "url", "change", "change_label")
    for row in update.get("prices", []):
        quote = {k: row[k] for k in quote_keys if row.get(k) is not None}
        series = next((p for p in new.setdefault("prices", []) if p["id"] == row.get("id")), None)
        where = f"prices/{row.get('id')}"
        if not _is_number(quote.get("price")) or not _is_link(quote.get("url")) or not quote.get("source"):
            errors.append(f"{where}: a quote needs price, source and url")
            continue
        try:
            day_of(str(quote.get("date")))
        except ValueError:
            errors.append(f"{where}: bad date {quote.get('date')!r}")
            continue
        if series is None:
            series = {k: row.get(k) for k in ("id", "metal", "product", "target", "unit")}
            new["prices"].append(series)
        else:
            if row.get("unit") and row["unit"] != series["unit"]:
                errors.append(f"{where}: unit {row['unit']} differs from {series['unit']}")
            last = series["history"][-1]["price"]
            if abs(quote["price"] / last - 1) > JUMP and not row.get("confirmed"):
                errors.append(f"{where}: {last} -> {quote['price']} is a jump of over {JUMP:.0%}; check the unit, "
                              'or add "confirmed": true when the source really says so')
        _add_quotes(series, [quote], today)
    for name in ("capacity", "fabs"):
        for row in update.get(name, []):
            old = next((r for r in new.setdefault(name, []) if r["id"] == row.get("id")), None)
            if old:
                old.update(row)
            else:
                new[name].append(dict(row))
    events = {_event_key(e): e for e in new.get("events", [])}
    events.update({_event_key(e): dict(e) for e in update.get("events", [])})
    errors += validate({**new, "events": list(events.values())}, today)
    if errors:
        return data, list(dict.fromkeys(errors))
    oldest = (today - timedelta(days=KEEP_DAYS)).isoformat()
    new["events"] = sorted((e for e in events.values() if e["date"] >= oldest), key=lambda e: e["date"], reverse=True)
    if new != data:
        new["updated"] = today.isoformat()
    return new, []


def parse_lme(page: bytes) -> list[dict]:
    """Westmetall's table (date, cash settlement, 3-month, stock; newest first) as quotes, oldest first."""
    out = {}
    for d, month, y, price in _LME_ROW.findall(page.decode("utf-8", "replace")):
        m = _MONTHS.get(month.lower())
        if m:
            value = float(price.replace(",", ""))
            out[date(int(y), m, int(d)).isoformat()] = int(value) if value.is_integer() else value
    return [{"date": d, "price": p} for d, p in sorted(out.items())]


def fetch_lme(data: dict, fetch: Callable[[str], bytes], today: date | None = None) -> list[str]:
    """Append the latest LME cash settlements in place; returns the ids that changed. A failure keeps the old quotes."""
    today = today or taipei_today()
    changed = []
    for series in data.get("prices", []):
        field = LME_FIELDS.get(series["id"])
        if not field:
            continue
        try:
            quotes = parse_lme(fetch(LME_URL.format(field=field)))
        except Exception as exc:  # the news run goes on without it
            log.warning("LME %s failed: %s", series["id"], exc)
            continue
        quotes = [q for q in quotes if q["date"] <= today.isoformat()]
        if not quotes:
            log.warning("LME %s: no quotes on the page", series["id"])
            continue
        last = series["history"][-1]["price"]
        if abs(quotes[-1]["price"] / last - 1) > JUMP:
            log.warning("LME %s: %s -> %s looks wrong, kept the old quotes", series["id"], last, quotes[-1]["price"])
            continue
        if _add_quotes(series, quotes, today):
            changed.append(series["id"])
        log.info("LME %s %s %s", series["id"], series["history"][-1]["date"], series["history"][-1]["price"])
    if changed:
        data["updated"] = today.isoformat()
    return changed


# ---------- page ----------

STYLE = """
.mk h3{font-size:1.0625rem;font-weight:700}.mk-part{display:grid;gap:var(--space-sm);min-width:0;margin-top:var(--space-md)}.mk-part>.sub{margin-top:calc(-1*var(--space-2xs))}
.mk-prices{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,260px),1fr));gap:var(--space-sm)}
.mk-box{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);padding:var(--space-md);min-width:0}
.mk-price{display:grid;gap:var(--space-2xs);align-content:start}.mk-price h4{margin:0;font-size:1rem;font-weight:700}.mk-price h4 span{font-weight:400;font-size:.8125rem;color:var(--muted);margin-left:var(--space-xs)}
.mk-val{font-size:1.5rem;font-weight:700;line-height:1.2;font-variant-numeric:tabular-nums}.mk-val span{font-size:.8125rem;font-weight:400;color:var(--muted);margin-left:var(--space-2xs)}
.mk-chg{font-size:.8125rem;color:var(--muted)}.mk-chg b{font-variant-numeric:tabular-nums;margin-right:var(--space-2xs)}.mk-chg .up{color:var(--up)}.mk-chg .down{color:var(--down)}
.mk-src{font-size:.8125rem;color:var(--muted);display:flex;flex-wrap:wrap;gap:var(--space-2xs) var(--space-sm);align-items:center;overflow-wrap:anywhere}
.mk-line svg{display:block;width:100%;height:auto;overflow:visible}.mk-line text{font-family:var(--font-body);font-size:11px;fill:var(--muted)}
.mk-line .grid{stroke:var(--grid)}.mk-line .ln{fill:none;stroke:var(--series-1);stroke-width:2;stroke-linejoin:round;stroke-linecap:round}
.mk-line circle{fill:var(--series-1);stroke:var(--surface);stroke-width:2}.mk-line .hit circle{opacity:0}.mk-line .hit:hover circle{opacity:1}
.mk-wait{min-height:96px;display:grid;place-items:center;text-align:center;font-size:.8125rem;color:var(--muted);border:1px dashed var(--line);border-radius:var(--radius-s);padding:var(--space-sm)}
.mk-tag{font-size:.75rem;border:1px solid var(--axis);border-radius:var(--radius-pill);padding:0 var(--space-xs);color:var(--fg);white-space:nowrap}
.mk-tag.warn{border-color:var(--brand-orange-ink);color:var(--brand-orange-ink)}
.mk-tw{overflow-x:auto}.mk-tw table{min-width:620px}.mk-tw th,.mk-tw td{text-align:left!important}.mk-tw .num{text-align:right!important;white-space:nowrap}
.mk-rows{list-style:none;margin:0;display:grid}.mk-rows>li{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:var(--space-xs) var(--space-lg);padding:var(--space-sm) 0;border-top:1px solid var(--line);align-items:center}
.mk-rows>li:first-child{border-top:0;padding-top:0}.mk-rows>li:last-child{padding-bottom:0}.mk-rows p{font-size:.875rem;line-height:1.5}.mk-rows strong{margin-right:var(--space-xs)}
.mk-track{position:relative;height:12px;margin:var(--space-2xs) 8px}.mk-track::before{content:"";position:absolute;inset:5px -8px;background:var(--grid)}
.mk-track i{position:absolute;left:-8px;top:5px;height:2px;background:var(--series-1)}.mk-track b{position:absolute;top:0;width:12px;height:12px;margin-left:-6px;border-radius:50%;background:var(--series-1);box-shadow:0 0 0 2px var(--surface)}
.late .mk-track i{background:var(--brand-orange-ink)}.late .mk-track b{background:var(--surface);border:3px solid var(--brand-orange-ink)}
.mk-ax{position:relative;height:1.3em;margin:0 8px;font-size:.75rem;color:var(--muted);font-variant-numeric:tabular-nums}.mk-ax span{position:absolute;transform:translateX(-50%);white-space:nowrap}.mk-ax span:first-child{transform:translateX(-8px)}
.mk-rows>li.mk-axis{padding-bottom:0}.mk-axis>span{font-size:.75rem;color:var(--muted)}
.mk-bar{display:flex;align-items:center;gap:var(--space-xs);font-size:.875rem;font-variant-numeric:tabular-nums;white-space:nowrap}.mk-bar i{height:14px;min-width:2px;background:var(--series-1);border-radius:0 4px 4px 0}
.off .mk-bar i{background:repeating-linear-gradient(135deg,var(--deemph) 0 3px,transparent 3px 6px);border:1px solid var(--deemph)}.total .mk-bar i{background:var(--deemph)}
.mk-makers{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,300px),1fr));gap:var(--space-sm)}.mk-makers .mk-box{display:grid;gap:var(--space-2xs);align-content:start}
.mk-makers h4,.mk-ev h4{margin:0;font-size:.9375rem;font-weight:700;line-height:1.5}.mk-makers p,.mk-ev p{font-size:.875rem;color:var(--muted);line-height:1.6}.mk-makers .who{font-size:.875rem;font-weight:700;color:var(--accent)}
.mk-f{display:flex;flex-wrap:wrap;gap:var(--space-sm);align-items:center;font-size:.875rem;color:var(--muted)}.mk-f label{display:inline-flex;gap:var(--space-xs);align-items:center}
.mk-f select{font:inherit;color:var(--fg);background:var(--surface);border:1px solid var(--axis);border-radius:var(--radius-s);min-height:44px;padding:0 var(--space-sm)}
.mk-evs{list-style:none;margin:0 0 0 6px;padding:0 0 0 var(--space-md);border-left:2px solid var(--line);display:grid;gap:var(--space-md)}.mk-ev{position:relative;display:grid;gap:var(--space-3xs)}
.mk-ev::before{content:"";position:absolute;left:calc(-1*var(--space-md) - 6px);top:.45em;width:10px;height:10px;border-radius:50%;background:var(--accent);box-shadow:0 0 0 2px var(--bg)}
.mk-more{justify-self:start;font:inherit;font-size:.9rem;min-height:44px;cursor:pointer}
@media (max-width:700px){.mk-rows>li{grid-template-columns:minmax(0,1fr)}}
"""

SCRIPT = """
(function(){var r=document.getElementById('mk-timeline');if(!r)return;var c=r.querySelector('#mk-cat'),p=r.querySelector('#mk-period'),n=r.querySelector('#mk-n'),
more=r.querySelector('.mk-more'),none=r.querySelector('.mk-none'),items=[].slice.call(r.querySelectorAll('.mk-ev')),first=+r.dataset.first,all=false;
function draw(){var hit=items.filter(function(li){return(!c.value||li.dataset.cat===c.value)&&li.dataset.date>=p.value;});
items.forEach(function(li){var i=hit.indexOf(li);li.hidden=i<0||(!all&&i>=first);});
n.textContent='顯示 '+(all?hit.length:Math.min(hit.length,first))+' / '+hit.length+' 則';none.hidden=hit.length>0;
more.hidden=all||hit.length<=first;more.textContent='顯示其餘 '+(hit.length-first)+' 則';}
[c,p].forEach(function(s){s.addEventListener('change',function(){all=false;draw();});});
more.addEventListener('click',function(){var i=items.filter(function(li){return!li.hidden;}).length;all=true;draw();
var next=items.filter(function(li){return!li.hidden;})[i];if(next)next.querySelector('a').focus({preventScroll:true});});draw();})();
"""


def _source(row: dict, when: str = "") -> str:
    """The source link that every figure carries, with its date."""
    url = row.get("url")
    name = f'來源:{esc(row.get("source"))}'
    link = f'<a href="{esc(url)}" target="_blank" rel="noopener">{name}</a>' if _is_link(url) else name
    return (f'<time datetime="{esc(when)}">{esc(when.replace("-", "/"))}</time>' if when else "") + f"<span>{link}</span>"


def _figure_text(v: float) -> str:
    return f"{v:,.2f}".rstrip("0").rstrip(".") if not float(v).is_integer() else f"{v:,.0f}"


def _short(text: str, now: str = "") -> str:
    """11/3, or 11 月 for a monthly quote; the year is added when it is not that of ``now``."""
    year = f"{text[:4]}/" if now and text[:4] != now[:4] else ""
    return year + ("/".join(str(int(x)) for x in text.split("-")[1:]) if len(text) == 10 else f"{int(text[5:])} 月")


def change_of(series: dict) -> tuple[float, str] | None:
    """The change the source states, else one worked out from the quotes: a month back, or since the oldest one."""
    history = series["history"]
    last = history[-1]
    if last.get("change") is not None:
        return last["change"], last["change_label"]
    if len(history) < 2:
        return None
    end = day_of(last["date"])
    if len(last["date"]) == 7:
        base = history[-2]
    else:
        earlier = [q for q in history[:-1] if (end - day_of(q["date"])).days >= 30]
        base = earlier[-1] if earlier else history[0]
    return round((last["price"] / base["price"] - 1) * 100, 1), f'與 {_short(base["date"], last["date"])} 相比'


def _change_html(series: dict) -> str:
    change = change_of(series)
    if change is None:
        return '<p class="mk-chg">尚無比較基準</p>'
    pct, label = change
    mark = f'<b class="up">▲ {pct:g}%</b>' if pct > 0 else f'<b class="down">▼ {abs(pct):g}%</b>' if pct < 0 else "<b>持平</b>"
    return f'<p class="mk-chg">{mark}{esc(label)}</p>'


def line_chart(quotes: list[dict], label: str, unit: str) -> str:
    """One price over time on its own axis; every quote answers to the pointer."""
    W, H, L, R, T, B = 300, 120, 46, 10, 10, 20
    days = [day_of(q["date"]).toordinal() for q in quotes]
    prices = [q["price"] for q in quotes]
    lo, hi = min(prices), max(prices)
    ticks = nice_ticks(lo, hi, 2) if hi > lo else [lo * 0.98, lo, lo * 1.02]
    lo, hi = ticks[0], ticks[-1]
    x = lambda d: L + (d - days[0]) / ((days[-1] - days[0]) or 1) * (W - L - R)
    y = lambda v: H - B - (v - lo) / (hi - lo) * (H - T - B)
    axis = lambda v: f"{v / 10000:g} 萬" if hi >= 100000 else _figure_text(round(v, 2 if hi < 100 else 1))
    parts = [f'<line class="grid" x1="{L}" x2="{W - R}" y1="{y(t):.1f}" y2="{y(t):.1f}"/><text x="{L - 6}" y="{y(t) + 4:.1f}" text-anchor="end">{axis(t)}</text>'
             for t in ticks]
    pts = [(x(d), y(v)) for d, v in zip(days, prices)]
    parts.append('<polyline class="ln" points="' + " ".join(f"{a:.1f},{b:.1f}" for a, b in pts) + '"/>')
    shown = pts if len(pts) <= 12 else pts[-1:]  # a few quotes are drawn as the separate readings they are
    parts += [f'<circle cx="{a:.1f}" cy="{b:.1f}" r="4"/>' for a, b in shown]
    parts += [f'<text x="{L}" y="{H - 4}">{esc(_short(quotes[0]["date"]))}</text>',
              f'<text x="{W - R}" y="{H - 4}" text-anchor="end">{esc(_short(quotes[-1]["date"]))}</text>']
    for i, (q, (a, b)) in enumerate(zip(quotes, pts)):
        left = L - 6 if i == 0 else (pts[i - 1][0] + a) / 2
        right = W if i == len(pts) - 1 else (a + pts[i + 1][0]) / 2
        tip = f'{q["date"].replace("-", "/")}\n{_figure_text(q["price"])} {unit}'
        parts.append(f'<g class="hit" data-tip="{esc(tip)}"><rect x="{left:.1f}" y="{T}" width="{right - left:.1f}" height="{H - T - B}" fill="transparent"/>'
                     f'<circle cx="{a:.1f}" cy="{b:.1f}" r="4"/></g>')
    said = f'{label}走勢:{quotes[0]["date"]} {_figure_text(prices[0])},{quotes[-1]["date"]} {_figure_text(prices[-1])} {unit}'
    return f'<div class="mk-line"><svg viewBox="0 0 {W} {H}" role="img" aria-label="{esc(said)}">{"".join(parts)}</svg></div>'


def _sourced(series: dict) -> dict:
    last = series["history"][-1]
    return {"source": last.get("source") or series.get("source"), "url": last.get("url") or series.get("url")}


def _is_stale(series: dict, today: date) -> bool:
    return (today - day_of(series["history"][-1]["date"])).days > STALE_DAYS


def _price_card(series: dict, today: date) -> str:
    last = series["history"][-1]
    window = 366 if len(last["date"]) == 7 else CHART_WINDOW
    since = day_of(last["date"]) - timedelta(days=window)
    quotes = [q for q in series["history"] if day_of(q["date"]) >= since]
    chart = (line_chart(quotes, series["metal"], series["unit"]) if len(quotes) > 1
             else '<div class="mk-wait">目前只有一筆報價,走勢累積中</div>')
    stale = '<span class="mk-tag warn">較舊</span>' if _is_stale(series, today) else ""
    return (f'<article class="mk-box mk-price"><h4>{esc(series["metal"])}<span>{esc(series["product"])}</span></h4>'
            f'<p class="mk-val">{_figure_text(last["price"])}<span>{esc(series["unit"])}</span></p>{_change_html(series)}{chart}'
            f'<div class="mk-src">{_source(_sourced(series), last["date"])}{stale}</div></article>')


def _prices_part(prices: list[dict], today: date) -> str:
    if not prices:
        return ""
    charted = [next((p for p in prices if p["metal"] == m), None) for m in MAIN_METALS]
    cards = "".join(_price_card(p, today) for p in charted if p)
    rows = []
    for p in sorted(prices, key=lambda p: MAIN_METALS.index(p["metal"]) if p["metal"] in MAIN_METALS else 99):
        last, change = p["history"][-1], change_of(p)
        said = f"{change[0]:+g}% {change[1]}" if change else "—"
        rows.append(f'<tr><td>{esc(p["metal"])}</td><td>{esc(p["product"])}</td><td>{esc(p["target"])}</td>'
                    f'<td class="num">{_figure_text(last["price"])}</td><td>{esc(p["unit"])}</td><td>{esc(said)}</td>'
                    f'<td><div class="mk-src">{_source(_sourced(p), last["date"])}</div></td></tr>')
    return (f'<div class="mk-part"><h3>靶材相關金屬價格</h3><p class="sub">各金屬單位不同,座標各自獨立;漲跌的比較基準寫在數字旁。</p>'
            f'<div class="mk-prices">{cards}</div>'
            f'<details class="tvd"><summary>查看全部 {len(prices)} 項報價與對應靶材</summary><div class="mk-tw"><table class="tv"><thead><tr><th>金屬</th><th>品項</th>'
            f'<th>對應靶材</th><th class="num">價格</th><th>單位</th><th>變化</th><th>日期與來源</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div></details></div>')


def _capacity_part(rows: list[dict], today: date) -> str:
    rows = sorted((c for c in rows if (today - day_of(c["target_date"])).days <= 90), key=lambda c: c["target_date"])
    if not rows:
        return ""
    end = max(day_of(c["target_date"]) for c in rows) + timedelta(days=30)
    span = max((end - today).days, 1)
    at = lambda d: max(0.0, min(100.0, (d - today).days / span * 100))
    marks = [date(y, m, 1) for y in range(today.year, end.year + 1) for m in (1, 7)]
    if span > 365 * 3:
        marks = [d for d in marks if d.month == 1]
    ax = "<span style='left:0'>現在</span>" + "".join(
        f'<span style="left:{at(d):.1f}%">{d.year}/{d.month}</span>' for d in marks if 14 < at(d) < 95)
    out = []
    for c in rows:
        late = c["status"] in ("延後", "取消")
        tag = "" if c["status"] == "進行中" else f' <span class="mk-tag{" warn" if late else ""}">{esc(c["status"])}</span>'
        pos = at(day_of(c["target_date"]))
        out.append(
            f'<li{" class=late" if late else ""}><div><p><strong>{esc(c["maker"])}</strong>{esc(c["site"])}{tag}</p><p>{esc(c["what"])}</p>'
            f'<div class="mk-src"><span>投資:{esc(c["invest"])}</span>{_source(c, c["announced"])}</div></div>'
            f'<div><p>{esc(c["target_label"])}</p><div class="mk-track" data-tip="{esc(c["maker"] + ":" + c["target_label"])}">'
            f'<i style="width:calc({pos:.1f}% + 8px)"></i><b style="left:{pos:.1f}%"></b></div></div></li>')
    out.append(f'<li class="mk-axis"><span>圓點為預計投產或完工時間;空心圓為延後的項目</span><div class="mk-ax" aria-hidden="true">{ax}</div></li>')
    return ('<div class="mk-part"><h3>靶材廠擴產時程</h3><p class="sub">依各公司公告的時程;日本公司的「年度」從 4 月起算。</p>'
            f'<ul class="mk-rows mk-box">{"".join(out)}</ul></div>')


def latest_moves(events: list[dict]) -> list[dict]:
    """Each target maker's newest move, newest first."""
    seen: dict[str, dict] = {}
    for e in sorted(events, key=lambda e: e["date"], reverse=True):
        if e["cat"] in MAKER_CATEGORIES:
            seen.setdefault(e["maker"], e)
    return list(seen.values())


def _makers_part(moves: list[dict]) -> str:
    if not moves:
        return ""
    cards = "".join(
        f'<article class="mk-box"><span class="who">{esc(e["maker"])}</span><h4>{esc(e["title"])}</h4><p>{esc(e["detail"])}</p>'
        f'<div class="mk-src">{_source(e, e["date"])}</div></article>' for e in moves)
    return f'<div class="mk-part"><h3>主要靶材廠動向</h3><p class="sub">每家列最近一則,較早的在下方時間軸。</p><div class="mk-makers">{cards}</div></div>'


def _fabs_part(rows: list[dict], today: date) -> str:
    rows = sorted((f for f in rows if (today - day_of(f["date"])).days <= FAB_DAYS), key=lambda f: f["usd_bn"], reverse=True)
    if not rows:
        return ""
    top = rows[0]["usd_bn"]
    out = []
    for f in rows:
        off, total = f["status"] == "取消", f.get("basis") == "total"
        amount = f'{_num(f["usd_bn"] * 10)} 億美元'
        tag = f'<span class="mk-tag{" warn" if off else ""}">{esc(f["status"])}</span>' + (' <span class="mk-tag">累計總額</span>' if total else "")
        out.append(
            f'<li{" class=off" if off else " class=total" if total else ""}><div><p><strong>{esc(f["name"])}</strong>{tag}</p><p>{esc(f["note"])}</p>'
            f'<div class="mk-src">{_source(f, f["date"])}</div></div>'
            f'<div class="mk-bar" data-tip="{esc(f["name"] + ":" + amount + "(" + f["note"] + ")")}"><i style="width:{f["usd_bn"] / top * 62:.1f}%"></i>{amount}</div></li>')
    return ('<div class="mk-part"><h3>下游晶圓廠投資</h3><p class="sub">新廠代表未來的靶材需求。灰色為累計總額,不是單一新增案;斜線為已取消的計畫。</p>'
            f'<ul class="mk-rows mk-box">{"".join(out)}</ul></div>')


def _timeline_part(events: list[dict], n_moves: int, today: date) -> str:
    if not events:
        return ""
    cats = [c for c in CATEGORIES if any(e["cat"] == c for e in events)]
    options = '<option value="">全部類別</option>' + "".join(f'<option value="{c}">{c}</option>' for c in cats)
    periods = "".join(f'<option value="{(today - timedelta(days=d)).isoformat()}">近 {d} 天</option>' for d in (30, 90)) + '<option value="">全部期間</option>'
    lis = "".join(
        f'<li class="mk-ev" data-cat="{esc(e["cat"])}" data-date="{esc(e["date"])}"><div class="mk-src"><span class="mk-tag">{esc(e["cat"])}</span>{_source(e, e["date"])}</div>'
        f'<h4>{esc(e["title"])}</h4><p>{esc(e["detail"])}</p></li>' for e in sorted(events, key=lambda e: e["date"], reverse=True))
    note = f'<p class="sub">上方「主要靶材廠動向」的 {n_moves} 則不重複列出。</p>' if n_moves else ""
    return (f'<div class="mk-part" id="mk-timeline" data-first="{FIRST_EVENTS}"><h3>動態時間軸</h3>{note}'
            f'<div class="mk-f"><label>類別<select id="mk-cat">{options}</select></label><label>期間<select id="mk-period">{periods}</select></label>'
            f'<span id="mk-n" aria-live="polite"></span></div><ul class="mk-evs">{lis}</ul><p class="mk-none sub" hidden>這個條件下沒有資料。</p>'
            f'<button type="button" class="btn mk-more" hidden>顯示更多</button></div>')


def render_section(data: dict, today: date) -> str:
    """The homepage section, or "" when there is nothing to show."""
    events = data.get("events", [])
    moves = latest_moves(events)
    rest = [e for e in events if not any(e is m for m in moves)]
    body = (_prices_part(data.get("prices", []), today) + _capacity_part(data.get("capacity", []), today) + _makers_part(moves)
            + _fabs_part(data.get("fabs", []), today) + _timeline_part(rest, len(moves), today))
    if not body:
        return ""
    updated = f'更新於 {data["updated"]}' if data.get("updated") else ""
    return (f'<style>{STYLE}</style><section class="mk" aria-labelledby="market"><h2 id="market"><span class="hic">{icon("factory")}</span>原料、產能與廠商動向'
            f'<span class="count">{esc(updated)}</span></h2>{body}</section><script>{SCRIPT}</script>\n')


def section_from(reports_dir: str | Path, today: str) -> str:
    """The section from the reports folder; missing or broken data leaves it out and never stops the site build."""
    path = Path(reports_dir) / MARKET_FILE
    if not path.exists():
        return ""
    try:
        data = load(path)
        errors = validate(data)
        if errors:
            raise ValueError("; ".join(errors[:5]))
        return render_section(data, date.fromisoformat(today))
    except Exception as exc:
        log.warning("market section left out: %s", exc)
        return ""
