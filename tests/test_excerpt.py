"""Noise filter and story excerpts (no network)."""

import gzip
from datetime import datetime, timezone
from urllib.error import HTTPError

import pytest

from target_news_agent.config import load_config
from target_news_agent.excerpt import add_excerpts, cut, headline, opening, original_url, parse_page, same_story
from target_news_agent.models import NewsItem
from target_news_agent.processing import is_noise

ED = {"zh-TW": {"hl": "zh-TW", "gl": "TW", "ceid": "TW:zh-Hant"}}
NOW = datetime(2026, 12, 23, tzinfo=timezone.utc)
BLURB = "南亞科董事會今日通過2027年資本支出預算案,以不超過新台幣3028億元為上限,用於新廠。"
RSS = f"""<?xml version="1.0"?><rss version="2.0"><channel><item><title>南亞科上修資本支出 今年12吋支出總額達3028億</title>
<link>http://www.bing.com/news/apiclick.aspx?ref=x&amp;url=https%3a%2f%2fnews.example.com%2fa%2f1&amp;c=1</link>
<description>{BLURB}</description><pubDate>Tue, 22 Dec 2026 08:00:00 GMT</pubDate></item></channel></rss>""".encode()
PAGE = f"""<html><head><meta charset="utf-8"></head><body><nav><p>會員登入</p></nav><article><p>訂閱</p>
<p>{BLURB}</p><p>公司表示,<b>5A新廠</b>將於明年第一季裝機。</p><script>var p=1</script></article></body></html>""".encode()


def item(title="南亞科上修資本支出…今年12吋支出總額達3028億", source="UDN", **kw):
    return NewsItem(title=title, link="https://news.google.com/x", source=source, published=NOW, edition=kw.pop("edition", "zh-TW"), **kw)


def pages(robots=b"User-agent: *\nAllow: /", page=PAGE):
    def fetch(url):
        if url.endswith("/robots.txt"):
            if isinstance(robots, int):
                raise HTTPError(url, robots, "", None, None)
            return robots
        return page
    return fetch


def run(i, **kw):
    return add_excerpts([i], ED, fetch=kw.pop("fetch", lambda u: RSS), fetch_page=kw.pop("fetch_page", pages()), sleep=lambda s: None)


@pytest.mark.parametrize("title,source", [
    ("阿石创(300706)12月1日主力资金净卖出2372.49万元", "Sohu"), ("江豐電子龍虎榜數據(11月20日)", "東方財富網"),
    ("Singulus Technologies AG (SNG.DE) Seasonal returns chart", "Yahoo Finance UK"), ("有研新材会涨吗", "财富号"),
    ("Silver Price Today: Silver Falls 3.33%", "USA Today"),
])
def test_noise_is_dropped(title, source):
    assert is_noise(item(title, source))


@pytest.mark.parametrize("title", [
    "有研新材連續漲停:三季度營收降14%,定增計畫終止", "JX金属、InP基板に1200億円投資", "Gold falls toward $3,600 as Treasury yields rise",
    "股市必读:欧莱新材新发布向特定对象发行A股股票募集说明书", "Materion to expand tantalum target capacity",
])
def test_real_news_is_kept(title):
    assert not is_noise(item(title))


def test_filings_are_never_noise():
    assert not is_noise(item("光洋科:股東人數公告", "公開資訊觀測站", edition="official"))


def test_same_story_ignores_cuts_but_not_figures():
    assert same_story("Manhattan Five Partners and Plansee Group Form Joint Venture", "Manhattan Five Partners and Plansee Group Form Joint Venture to Supply Tungsten")
    assert not same_story("江丰电子12月17日主力资金净卖出2.61亿元", "江丰电子12月18日主力资金净卖出2.61亿元")
    assert headline("光洋科公告擴建台南廠靶材產線|熱門話題") == "光洋科公告擴建台南廠靶材產線"
    assert headline("Semi-annual low-k report") == "Semi-annual low-k report"


def test_excerpt_uses_the_publishers_page():
    i = item()
    assert run(i) == (1, 1)
    assert i.snippet.startswith("南亞科董事會") and "5A新廠" in i.snippet
    assert "登入" not in i.snippet and "var p" not in i.snippet


@pytest.mark.parametrize("fetch_page", [
    pages(robots=b"User-agent: *\nDisallow: /"), pages(robots=403), pages(robots=503), pages(page=b"<p>Please accept cookies</p>"),
])
def test_excerpt_falls_back_to_the_blurb(fetch_page):
    i = item()
    assert run(i, fetch_page=fetch_page) == (1, 0) and i.snippet == BLURB


def test_missing_robots_file_allows_reading():
    assert run(item(), fetch_page=pages(robots=404)) == (1, 1)


def test_other_stories_are_not_used():
    i = item("華邦電宣布高雄廠擴產計畫細節曝光")
    assert run(i) == (0, 0) and i.snippet == ""


def test_lookup_stops_when_refused():
    calls = []

    def refuse(url):
        calls.append(url)
        raise HTTPError(url, 429, "", None, None)

    add_excerpts([item() for _ in range(9)], ED, fetch=refuse, fetch_page=pages(), sleep=lambda s: None)
    assert len(calls) == 3


def test_helpers():
    assert original_url("http://www.bing.com/news/apiclick.aspx?url=http%3a%2f%2f127.0.0.1%2fx") == ""
    assert original_url("http://www.bing.com/news/apiclick.aspx?url=file%3a%2f%2f%2fetc%2fpasswd") == ""
    assert opening(parse_page(b"<p>cookie notice</p>"), BLURB, "x" * 20) == ""
    assert parse_page("<meta charset=gb2312><p>靶材</p>".encode("gb2312")).paras == ["靶材"]
    assert cut("一" * 400 + "。" + "二" * 200) == "一" * 400 + "。" and len(cut("x" * 900)) <= 501


def test_excerpts_are_enabled():
    assert load_config("config/watchlist.yaml").settings.excerpts


def test_pages_without_paragraph_tags():
    page = f"<div>首頁</div><div>{BLURB}<br><br>短句<br>{'第二段說明新廠的設備採購與裝機時程,並提到先進製程的投資規模與供應商名單。' * 2}</div>".encode()
    i = item()
    assert run(i, fetch_page=pages(page=page)) == (1, 1)
    assert "第二段" in i.snippet and "首頁" not in i.snippet and "短句" not in i.snippet


@pytest.mark.parametrize("title,used", [("南亞科上修資本支出 今年12吋支出總額達3028億 - 經濟日報", 1), ("會員登入 - 經濟日報", 0)])
def test_separately_written_blurb_needs_the_same_headline(title, used):
    body = "本篇內文以完全不同的文字說明這項投資案的背景,包含新廠時程、設備交期、資金來源與未來幾年的產能規劃,並引述總經理在法說會上的談話與法人看法。" * 2
    assert run(item(), fetch_page=pages(page=f"<title>{title}</title><p>訂閱</p><p>{body}</p>".encode())) == (1, used)


def test_compressed_pages_and_footers():
    page = gzip.compress(PAGE.replace(b"</article>", "<p>關於我們 · 會員服務 · 隱私權政策</p></article>".encode()))
    i = item()
    assert run(i, fetch_page=pages(page=page)) == (1, 1)
    assert "5A新廠" in i.snippet and "關於我們" not in i.snippet
