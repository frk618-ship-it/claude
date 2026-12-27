"""The homepage section 原料、產能與廠商動向: its data rules, the two writers and the page."""

import copy
import json
import re
from datetime import date

import pytest

from conftest import CONFIG, FIXTURES, ROOT
from target_news_agent import market
from target_news_agent.config import load_config

TODAY = date(2026, 12, 27)
SRC = {"source": "SMM", "url": "https://example.com/a"}


@pytest.fixture
def data():
    return {
        "updated": "2026-12-20",
        "prices": [
            {"id": "cu", "metal": "銅", "product": "LME 現貨結算價", "target": "銅靶", "unit": "美元/噸", **SRC,
             "history": [{"date": "2026-11-20", "price": 12230.5}, {"date": "2026-12-18", "price": 11866}]},
            {"id": "co", "metal": "鈷", "product": "電解鈷", "target": "鈷靶", "unit": "人民幣/噸",
             "history": [{"date": "2026-12-04", "price": 350000, **SRC}]},
        ],
        "capacity": [{"id": "jx", "maker": "JX 金屬", "site": "茨城", "what": "靶材產能 1.6 倍", "invest": "約 230 億日圓", "target_label": "2027 年度下半年",
                      "target_date": "2027-10-01", "status": "延後", "announced": "2026-03-11", **SRC}],
        "fabs": [{"id": "s", "name": "三星 德州", "usd_bn": 133, "note": "總額上限", "basis": "total", "status": "新宣布", "date": "2026-12-17", **SRC},
                 {"id": "n", "name": "Solidigm 紐約", "usd_bn": 45, "note": "放棄", "status": "取消", "date": "2026-12-04", **SRC}],
        "events": [{"date": "2026-12-16", "cat": "廠商動態", "maker": "JX 金屬", "title": "JX 新消息", "detail": "內容", **SRC},
                   {"date": "2026-10-28", "cat": "廠商動態", "maker": "JX 金屬", "title": "JX 較早消息", "detail": "內容", **SRC},
                   {"date": "2026-12-18", "cat": "政策", "title": "出口管制", "detail": "內容", **SRC}],
    }


def _site(tmp_path, data):
    from target_news_agent.site import build_site

    reports = tmp_path / "reports"
    reports.mkdir(exist_ok=True)
    (reports / "2026-12-27.json").write_text(json.dumps({"generated": "2026-12-27T07:40:00+08:00", "days": 7, "items": [
        {"id": "1", "title": "JX金屬增產", "link": "https://x", "entities": ["JX金屬 (JX Advanced Metals)"], "categories": ["擴產與投資"],
         "score": 3, "importance": 4, "source": "s", "published": "2026-12-26"}]}, ensure_ascii=False), encoding="utf-8")
    if data is not None:
        market.save(reports / market.MARKET_FILE, data)
    build_site(reports, tmp_path / "out", load_config(CONFIG))
    return {n: (tmp_path / "out" / n).read_text(encoding="utf-8") for n in ("index.html", "2026-12-27.html")}


def test_published_data_is_valid_and_covers_the_metals():
    real = market.load(ROOT / "reports" / market.MARKET_FILE)
    assert market.validate(real) == []
    assert set(market.MAIN_METALS) <= {p["metal"] for p in real["prices"]}
    assert "<svg" in market.render_section(real, market.day_of(real["updated"]))


def test_section_follows_top_stories_on_the_homepage_only(tmp_path, data):
    pages = _site(tmp_path, data)
    home = pages["index.html"]
    assert home.index('id="top"') < home.index('id="market"') < home.index('id="data"') and "mk-" not in pages["2026-12-27.html"]


@pytest.mark.parametrize("broken", [None, {"prices": [{"id": "cu"}]}])
def test_home_is_unchanged_without_usable_data(tmp_path, broken):
    home = _site(tmp_path, broken)["index.html"]
    assert 'id="market"' not in home and "mk-" not in home and 'id="data"' in home


def test_every_figure_links_to_its_source(data):
    page = market.render_section(data, TODAY)
    for block in re.findall(r"<article.*?</article>|<li(?! class=\"mk-axis\").*?</li>|<tbody>.*?</tbody>", page, re.S):
        assert 'href="https://example.com/a"' in block and "來源:SMM" in block and "<time" in block
    assert "目前只有一筆報價" in page and "較舊" in page  # one quote is never drawn as a trend; an old one says so
    assert "累計總額" in page and "取消" in page and 'class=late' in page
    assert page.count("JX 新消息") == 1 and page.count("JX 較早消息") == 1  # the newest move is not repeated in the timeline


def test_page_text_is_escaped_and_bad_links_refused(data):
    data["events"][2]["title"] = "<script>alert(1)</script>"
    assert "<script>alert" not in market.render_section(data, TODAY)
    data["events"][2]["url"] = "javascript:alert(1)"
    assert any("http" in e for e in market.validate(data, TODAY)) and "javascript:" not in market.render_section(data, TODAY)


@pytest.mark.parametrize("change, said", [
    ({"events": [{"date": "2026-12-26", "cat": "廠商動態", "maker": "光洋科", "title": "第三季毛利率創高", "detail": "x", **SRC}]}, "毛利"),
    ({"events": [{"date": "2026-12-26", "cat": "產能", "title": "擴產", "detail": "x", **SRC}]}, "maker"),
    ({"events": [{"date": "2026-12-26", "cat": "八卦", "title": "t", "detail": "x", **SRC}]}, "cat"),
    ({"events": [{"date": "2026-12-28", "cat": "政策", "title": "t", "detail": "x", **SRC}]}, "future"),
    ({"prices": [{"id": "co", "date": "2026-12-25", "price": 319000}]}, "source"),
    ({"prices": [{"id": "co", "date": "2026-12-25", "price": 31.9, **SRC}]}, "jump"),
    ({"prices": [{"id": "co", "date": "2026-12-25", "price": 319000, "unit": "美元/噸", **SRC}]}, "unit"),
    ({"prices": [{"id": "co", "date": "昨天", "price": 319000, **SRC}]}, "bad date"),
    ({"news": []}, "unknown"),
])
def test_bad_update_changes_nothing(data, change, said):
    before = copy.deepcopy(data)
    # a good row beside the bad one is held back too
    merged, errors = market.merge_update(data, {"fabs": [{"id": "s", "note": "新附註"}], **change}, TODAY)
    assert merged == before == data and any(said in e for e in errors)


def test_update_merges_by_id_and_drops_duplicates(data):
    update = {"prices": [{"id": "co", "date": "2026-12-25", "price": 319000, **SRC}],
              "capacity": [{"id": "jx", "status": "進行中"}],
              "events": [dict(data["events"][2], detail="改寫"), {"date": "2026-12-26", "cat": "下游需求", "title": "新廠", "detail": "x", **SRC}]}
    merged, errors = market.merge_update(data, update, TODAY)
    assert errors == [] and merged["updated"] == "2026-12-27"
    assert [q["price"] for q in merged["prices"][1]["history"]] == [350000, 319000]
    assert merged["capacity"][0]["status"] == "進行中" and merged["capacity"][0]["maker"] == "JX 金屬"
    assert [e["title"] for e in merged["events"]] == ["新廠", "出口管制", "JX 新消息", "JX 較早消息"] and merged["events"][1]["detail"] == "改寫"
    again, errors = market.merge_update(merged, update, date(2026, 12, 28))
    assert again == merged and not errors  # nothing new: the date stays


def test_lme_reads_westmetall_and_keeps_old_quotes_on_failure(data):
    page = (FIXTURES / "westmetall_lme_cu.html").read_bytes()
    assert market.parse_lme(page)[-1] == {"date": "2026-12-23", "price": 11843}
    before = copy.deepcopy(data)

    def down(url):
        raise OSError("503")

    for fetch in (down, lambda url: b"<html></html>", lambda url: page.replace(b">11,", b">1,")):
        assert market.fetch_lme(data, fetch, TODAY) == [] and data == before
    assert market.fetch_lme(data, lambda url: page, TODAY) == ["cu"] and data["updated"] == "2026-12-27"
    assert data["prices"][0]["history"][-1] == {"date": "2026-12-23", "price": 11843} and market.validate(data, TODAY) == []
    assert market.fetch_lme(data, lambda url: page, TODAY) == []


def test_change_names_what_it_compares_with():
    quotes = lambda *rows: {"history": [{"date": d, "price": p} for d, p in rows]}
    assert market.change_of(quotes(("2026-11-02", 200), ("2026-11-20", 100), ("2026-12-23", 90))) == (-10.0, "與 11/20 相比")
    assert market.change_of(quotes(("2025-12-31", 100), ("2026-12-23", 145))) == (45.0, "與 2025/12/31 相比")
    assert market.change_of(quotes(("2026-11", 100), ("2026-12", 107))) == (7.0, "與 11 月 相比")
    assert market.change_of(quotes(("2026-12-23", 90))) is None


def test_cli_saves_good_updates_only(tmp_path, data, capsys):
    from target_news_agent.cli import main

    path, update = tmp_path / "market.json", tmp_path / "u.json"
    market.save(path, data)
    assert market.load(path) == data
    before = path.read_text(encoding="utf-8")
    update.write_text(json.dumps({"fabs": [{"id": "s", "status": "?"}]}), encoding="utf-8")
    assert main(["market-apply", str(update), "--file", str(path)]) == 1 and path.read_text(encoding="utf-8") == before
    update.write_text(json.dumps({"fabs": [{"id": "s", "status": "進行中"}]}), encoding="utf-8")
    assert main(["market-apply", str(update), "--file", str(path)]) == 0 and market.load(path)["fabs"][0]["status"] == "進行中"


def test_daily_workflows_carry_the_section():
    wf = ROOT / ".github" / "workflows"
    news = (wf / "target-news.yml").read_text(encoding="utf-8")
    assert news.index("market-fetch") < news.index("name: Commit report")
    assert "reports/market/*.json" in (wf / "pages.yml").read_text(encoding="utf-8")
    assert "market-apply" in (ROOT / ".claude/skills/target-news-digest/SKILL.md").read_text(encoding="utf-8")
