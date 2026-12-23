import json
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit
from target_news_agent.config import load_config
from target_news_agent.excerpt import _Robots, headline, look_up, opening, page_fetch, parse_page
from target_news_agent.models import NewsItem
from target_news_agent.processing import is_noise
from target_news_agent.sources import http_fetch

E = load_config("config/watchlist.yaml").settings.editions
N = [NewsItem.from_dict(i) for d in ("20", "21", "22", "23") for i in json.load(open(f"reports/2026-12-{d}.json"))["items"]]
N = [i for i in N if i.edition != "official" and not is_noise(i) and i.importance >= 2]
R = _Robots(page_fetch)

def one(i):
    try:
        blurb, url = look_up(i, E.get(i.edition) or E["zh-TW"], http_fetch)
    except Exception as e:
        return f"LOOKUP-ERR {e!r}"[:90]
    if not blurb:
        return "no hit"
    host = urlsplit(url).hostname
    if not url:
        return "blurb, no url"
    if not R.allows(url):
        return f"blurb, robots {host}"
    try:
        page = page_fetch(url)
    except Exception as e:
        return f"blurb, page {host} {e!r}"[:110]
    pg = parse_page(page); ps = pg.paras or pg.blocks
    t = opening(pg, blurb, headline(i.title))
    return f"PAGE {len(t)} {host} {t[:130]}" if t else f"blurb, unmatched {host} bytes={len(page)} p={len(ps)} blurb={blurb[:40]!r} longest={max(ps, key=len, default='')[:60]!r}"

with ThreadPoolExecutor(3) as ex:
    for i, r in zip(N, ex.map(one, N)):
        print(i.edition, i.importance, i.source[:14], "|", headline(i.title)[:30], "|", r)
