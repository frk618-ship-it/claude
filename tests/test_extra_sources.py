import json
from datetime import datetime, timezone

from target_news_agent import extra_sources as xs
from target_news_agent.config import Config, Entity, Settings
from target_news_agent.processing import match_entities


def _cfg(**s):
    ents = [
        Entity("光洋科 (Solar Applied Materials)", "producer", ["光洋科", "Solar Applied Materials"], ticker="1785"),
        Entity("鑫科材料 (Thintech)", "producer", ["鑫科材料", "鑫科"], ticker="3663", require_context=True),
        Entity("台積電 (TSMC)", "process", ["台積電", "TSMC"], ticker="2330.TW", require_context=True),
        Entity("JX金屬 (JX Advanced Metals)", "producer", ["JX金屬", "JX Advanced Metals"], ticker="5016.T"),
        Entity("江豐電子 (KFMI)", "producer", ["江豐電子", "江丰电子", "Konfoong"], ticker="300666.SZ"),
        Entity("應用材料 (AMAT)", "equipment", ["Applied Materials"], require_context=True),
        Entity("產業綜合:Sputtering Target", "topic", ["sputtering target", "ITO target"]),
    ]
    return Config(settings=Settings(context_terms=["靶材", "sputtering"], **s), entities=ents)


def test_tw_codes_only_for_taiwan_listings():
    assert xs._tw_code("2330.TW") == "2330" and xs._tw_code("1785") == "1785"
    assert xs._tw_code("5016.T") == "" and xs._tw_code("0981.HK") == "" and xs._tw_code("300666.SZ") == ""


def test_gdelt_queries_group_names_and_add_context_for_broad_companies():
    qs = xs.gdelt_queries(_cfg())
    assert ('("sputtering target" OR "ITO target")', "產業綜合:Sputtering Target") in qs
    plain = next(q for q, _ in qs if "JX Advanced Metals" in q)
    assert "Konfoong" in plain and "Solar Applied Materials" in plain and "sputtering OR" not in plain
    broad = next(q for q, _ in qs if "Applied Materials" in q and "Solar" not in q)
    assert broad.startswith('"Applied Materials"') and xs.GDELT_CONTEXT in broad
    assert all("TSMC" not in q for q, _ in qs)  # chip makers stay with Google / Bing


def test_parse_gdelt():
    data = json.dumps({"articles": [
        {"url": "https://ex.jp/a", "title": "JX Advanced Metals expands target plant", "seendate": "20261207T031500Z",
         "domain": "ex.jp", "language": "Japanese"},
        {"url": "", "title": "no link"}]}).encode()
    [item] = xs.parse_gdelt(data, "")
    assert item.edition == "ja" and item.source == "ex.jp"
    assert item.published == datetime(2026, 12, 7, 3, 15, tzinfo=timezone.utc)
    assert xs.parse_gdelt(b"Please limit requests to one every 5 seconds", "") == []


def test_mops_filings_keep_maker_news_and_chip_maker_capex_only():
    cfg = _cfg()
    by_code = {c: e for e in cfg.entities if (c := xs._tw_code(e.ticker))}
    rows = [
        {"公司代號": "1785", "公司名稱": "光洋科", "主旨 ": "公告本公司11月營收", "發言日期": "1151207", "發言時間": "83010", "說明": "1.事實發生日"},
        {"公司代號": "1785", "公司名稱": "光洋科", "主旨 ": "代子公司公告資金貸與", "發言日期": "1151207", "發言時間": "90000", "說明": ""},
        {"公司代號": "2330", "公司名稱": "台積電", "主旨 ": "本公司董事會核准資本預算", "發言日期": "1151207", "發言時間": "173000", "說明": ""},
        {"公司代號": "2330", "公司名稱": "台積電", "主旨 ": "公告本公司董事會決議發放股利", "發言日期": "1151207", "發言時間": "173100", "說明": ""},
        {"公司代號": "9999", "公司名稱": "其他", "主旨 ": "取得機器設備", "發言日期": "1151207", "發言時間": "100000", "說明": ""},
    ]
    items = xs.parse_mops(json.dumps(rows).encode(), by_code, "公司代號", "公司名稱")
    assert [i.title for i in items] == ["光洋科:公告本公司11月營收", "台積電:本公司董事會核准資本預算"]
    assert items[0].published.isoformat() == "2026-12-07T08:30:10+08:00"
    assert len({i.link for i in items}) == 2  # distinct links, so dedupe keeps both


def test_filings_bypass_the_context_filter():
    cfg = _cfg()
    by_code = {c: e for e in cfg.entities if (c := xs._tw_code(e.ticker))}
    rows = [{"SecuritiesCompanyCode": "3663", "CompanyName": "鑫科", "主旨": "公告本公司董事會決議增資", "發言日期": "1151207",
             "發言時間": "100000", "說明": ""}]
    [item] = xs.parse_mops(json.dumps(rows).encode(), by_code, "SecuritiesCompanyCode", "CompanyName")
    # 鑫科 requires a target-related word for news, but its own filings are kept anyway
    assert match_entities(item, cfg.entities, cfg.settings.context_terms) == ["鑫科材料 (Thintech)"]


def test_cninfo_drops_boilerplate():
    e = _cfg().entities[4]
    data = json.dumps({"announcements": [
        {"secName": "江丰电子", "announcementTitle": "关于向控股孙公司增资的公告", "announcementTime": 1796227200000,
         "adjunctUrl": "finalpage/2026-12-03/1.PDF"},
        {"secName": "江丰电子", "announcementTitle": "国泰海通证券关于江丰电子的核查意见", "announcementTime": 1796227200000,
         "adjunctUrl": "finalpage/2026-12-03/2.PDF"}]}).encode()
    [item] = xs.parse_cninfo(data, e)
    assert item.title == "江丰电子:关于向控股孙公司增资的公告" and item.link.endswith("/1.PDF")
    assert item.edition == xs.OFFICIAL and item.query_entity == e.name


def test_collect_cninfo_uses_org_id_and_window():
    calls = []

    def post(url, fields):
        calls.append((url, fields))
        if url.endswith("topSearch/query"):
            return json.dumps([{"code": "300666", "orgId": "9900031914"}]).encode()
        return json.dumps({"announcements": []}).encode()

    xs.collect_cninfo(_cfg(days=7), post=post, sleep=lambda s: None, now=datetime(2026, 12, 8, tzinfo=timezone.utc))
    q = calls[1][1]
    assert q["stock"] == "300666,9900031914" and q["column"] == "szse" and q["seDate"] == "2026-12-01~2026-12-08"


def test_gdelt_retries_after_rate_limit():
    calls, waits = [], []

    def fetch(url):
        calls.append(url)
        if len(calls) == 1:
            raise OSError("HTTP Error 429: Too Many Requests")
        return json.dumps({"articles": [{"url": "https://a", "title": "Materion news", "seendate": "20261207T000000Z"}]}).encode()

    cfg = _cfg()
    cfg.entities = [cfg.entities[-1]]  # one topic query
    items = xs.collect_gdelt(cfg, fetch, sleep=waits.append)
    assert len(calls) == 2 and len(items) == 1 and waits


def test_board_minutes_and_buyback_progress_are_routine():
    e = _cfg().entities[4]
    for t in ("第四届董事会第四十四次会议决议公告", "有研新材料股份有限公司第九届董事会第三十一次会议决议公告",
              "关于回购公司股份的进展公告", "关于新增回购专用证券账户的公告", "公告本公司買回股份執行情形"):
        assert not xs._keep_filing(e, t), t
    for t in ("关于向控股孙公司增资的公告", "董事會決議通過資本預算"):
        assert xs._keep_filing(e, t), t


def test_shareholder_meeting_notices_are_routine():
    e = _cfg().entities[0]
    for t in ("关于召开2026年第三次临时股东大会的通知", "关于召开2026年第一次临时股东会的通知", "2026年第二次临时股东会决议公告",
              "公告本公司董事會決議召開116年股東常會相關事宜", "公告本公司召開股東臨時會", "公告本公司股東會重要決議事項"):
        assert not xs._keep_filing(e, t), t


def test_board_elections_and_related_party_deals_are_routine():
    e = _cfg().entities[4]
    for t in ("关于董事会换届选举的公告", "关于增加2026年度日常关联交易预计的公告", "公告本公司董事會全面改選",
              "关于提名第五届董事会非独立董事候选人的公告", "公告本公司與關係人交易事項"):
        assert not xs._keep_filing(e, t), t


def test_investor_conference_notices_are_routine():
    e = _cfg().entities[0]
    for t in ("本公司受邀參加凱基證券投資論壇", "公告本公司將召開法人說明會", "关于召开2026年第三季度业绩说明会的公告",
              "投资者关系活动记录表"):
        assert not xs._keep_filing(e, t), t
