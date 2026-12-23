"""Old stories listed again under a new date (no network)."""

import json
from datetime import datetime, timedelta, timezone

import pytest
from conftest import CONFIG

from target_news_agent import cli
from target_news_agent.config import load_config
from target_news_agent.models import NewsItem
from target_news_agent.rerun import flag_reruns
from target_news_agent.site import is_low

ED = {"zh-TW": {"hl": "zh-TW", "gl": "TW", "ceid": "TW:zh-Hant"}}
NOW = datetime(2026, 12, 22, tzinfo=timezone.utc)


def item(title, **kw):
    return NewsItem(title=title, link="https://x", source="LINE TODAY", published=NOW, edition="zh-TW", id="a1", importance=4, reason="靶材需求:新廠", **kw)


def feed(*hits):
    rows = "".join(f"<item><title>{t} - {s}</title><link>https://y/{n}</link><source url='https://y'>{s}</source><pubDate>"
                   f"{(NOW - timedelta(days=d)):%a, %d %b %Y %H:%M:%S} GMT</pubDate></item>" for n, (t, s, d) in enumerate(hits))
    return lambda url: f"<rss version='2.0'><channel>{rows}</channel></rss>".encode()


@pytest.mark.parametrize("title,hits,expected", [
    ("合作27年 黃仁勳為矽品新廠揭牌", [("合作27年 黃仁勳為矽品新廠揭牌", "中華日報", 705)], "2025-01-16 中華日報"),
    # reworded, but ten years old and carrying nearly the same words
    ("光洋科爆不當遞延虧損董座高層自首請辭| 財經", [("光洋科爆不當遞延虧損!董座自首請辭 17日下櫃", "ETtoday", 3875)], "2016-05-13 ETtoday"),
    ("合作27年 黃仁勳為矽品新廠揭牌", [("合作27年 黃仁勳為矽品新廠揭牌", "中央社", 2)], ""),                      # other outlets today
    ("精材牽緊台積 衝先進封裝產能擴大", [("精材牽緊台積 擴大先進封裝產能衝刺", "經濟日報", 38)], ""),              # recent and reworded
    ("銅建値、7万円上げ JX金属", [("銅建値、7万円下げ JX金属", "日経", 200)], ""),                              # the other direction
    ("銅建値、5万円上げ JX金属", [("銅建値5万円上げ JX金属", "日経", 234)], ""),                              # routine notice
    ("光洋科法說會重點整理與展望", [("光洋科法說會重點整理與展望", "UDN", 90), ("光洋科法說會重點整理與展望", "UDN", 270)], ""),  # recurring
    ("Materion Corporation Reports Record Third-Quarter 2026 Financial Results and Raises Full-Year Outlook",
     [("Materion Corporation Reports Record Second-Quarter 2026 Financial Results and Raises Full-Year Outlook", "BW", 92)], ""),
    ("有研新材:有研新材料股份有限公司2026年第三季度报告", [("有研新材:有研新材料股份有限公司2026年半年度报告", "Moomoo", 72)], ""),
    ("日月光斥120億元買下兩處廠房擴產", [("日月光斥150億元買下兩處廠房擴產", "UDN", 400)], ""),                  # other figures
])
def test_flags_only_old_copies(title, hits, expected):
    i = item(title)
    assert flag_reruns([i], ED, fetch=feed(*hits), sleep=lambda s: None) == bool(expected)
    assert i.rerun_of == expected


def test_quotes_and_filings_are_not_looked_up():
    def fail(url):
        pytest.fail("looked up")
    filing = item("光洋科:董事會決議增資公告")
    filing.edition = "official"
    flag_reruns([item("Gold slips on Fed rate-hike bets", entities=["行情綜合:Precious Metals"]), filing], ED, fetch=fail, sleep=lambda s: None)


def test_a_throttled_story_is_tried_again():
    ok, n = feed(("合作27年 黃仁勳為矽品新廠揭牌", "中華日報", 705)), []

    def fetch(url):
        n.append(url)
        if len(n) == 1:
            raise OSError("429")
        return ok(url)
    assert flag_reruns([item("合作27年 黃仁勳為矽品新廠揭牌")], ED, fetch=fetch, sleep=lambda s: None) == 1


def test_stops_after_repeated_failures(caplog):
    calls = []

    def refuse(url):
        calls.append(url)
        raise OSError("429")
    assert flag_reruns([item(f"第{n}則完全不同的擴產新聞標題") for n in range(9)], ED, fetch=refuse, sleep=lambda s: None) == 0
    assert len(calls) == 3 and "9 stories could not be checked" in caplog.text


def test_reruns_command_demotes_and_a_digest_can_overrule(tmp_path, monkeypatch):
    path = tmp_path / "2026-12-22.json"
    path.write_text(json.dumps({"generated": "2026-12-22T08:00:00+08:00", "items": [item("合作27年 黃仁勳為矽品新廠揭牌", summary="s").to_dict()]}), encoding="utf-8")

    def flag(items, editions, budget):
        items[0].rerun_of = "2025-01-16 中華日報"
        return 1
    monkeypatch.setattr(cli, "flag_reruns", flag)
    assert cli.main(["reruns", str(path), "-c", str(CONFIG)]) == 0
    d = json.loads(path.read_text(encoding="utf-8"))["items"][0]
    assert (d["rerun_of"], d["importance"], d["reason"]) == ("2025-01-16 中華日報", 1, "")
    assert is_low({**d, "kind": "news"}) and "原載 2025-01-16" in path.with_suffix(".md").read_text(encoding="utf-8")

    for entry, stars in (({"importance": 5}, 1), ({"importance": 4, "not_rerun": True}, 4)):
        digest = tmp_path / "digest.json"
        digest.write_text(json.dumps({"news": [{"id": "a1", "summary": "s", **entry}]}), encoding="utf-8")
        assert cli.main(["apply-digest", str(digest), str(path), "-c", str(CONFIG)]) == 0
        assert json.loads(path.read_text(encoding="utf-8"))["items"][0]["importance"] == stars


def test_check_is_enabled():
    assert load_config(CONFIG).settings.rerun_check
