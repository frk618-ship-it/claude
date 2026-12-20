import json
from datetime import date

from tender_watch.fetch import (
    Category, Config, companies, merge, parse_amount, parse_deadline, run, status_of,
)

CFG = Config([
    Category("target", "靶材", ["靶材", "濺鍍靶"], ["射擊"]),
    Category("ti", "純鈦", ["純鈦", "鈦板"]),
    Category("silver", "白銀", ["白銀", "銀錠"], ["銀髮"]),
], years=3, max_pages=2)


def rec(date_, fn, title, typ, job="J1", unit="3.1", detail=None, names=None):
    return {"date": date_, "filename": fn, "job_number": job, "unit_id": unit, "unit_name": "國家實驗研究院",
            "source_url": f"https://web.pcc.gov.tw/x?fn={fn}", "url": f"/index/entry/{date_}/{fn}",
            "brief": {"type": typ, "title": title, "companies": names or {}}, "detail": detail or {}}


def test_parsers():
    assert parse_amount("1,234,567元") == 1234567
    assert parse_amount(None) is None and parse_amount("無") is None
    assert parse_deadline("114/12/31 17:00") == "2025-12-31 17:00"
    assert parse_deadline("2026/01/05") == "2026-01-05"
    assert status_of(["公開招標公告", "決標公告"]) == "已決標"
    assert status_of(["公開招標公告", "無法決標公告"]) == "無法決標"
    assert status_of(["公開取得報價單或企劃書公告"]) == "招標中"


def test_winners_are_told_apart_from_losing_bidders():
    w, b = companies({"companies": {"names": ["甲公司", "乙公司"], "name_key": {
        "甲公司": ["投標廠商:投標廠商1:廠商名稱", "決標品項:第1品項:得標廠商1:得標廠商"],
        "乙公司": ["投標廠商:投標廠商2:廠商名稱", "決標品項:第1品項:未得標廠商1:未得標廠商"]}}})
    assert w == ["甲公司"] and b == ["甲公司", "乙公司"]


def test_merge_groups_notices_into_one_tender():
    names = {"names": ["光洋應用材料科技股份有限公司"], "name_key": {"光洋應用材料科技股份有限公司": ["決標品項:第1品項:得標廠商1:得標廠商"]}}
    recs = [
        rec("20251101", "A", "鈦板及白銀靶材採購", "公開招標公告", detail={"採購資料:預算金額": "2,000,000元", "領投開標:截止投標": "114/11/20 17:00"}),
        rec("20251201", "B", "鈦板及白銀靶材採購", "決標公告", detail={"決標資料:總決標金額": "1,850,000元"}, names=names),
        rec("20251110", "C", "射擊靶材一批", "公開招標公告", job="J2"),        # excluded word
        rec("20251115", "D", "長照銀髮據點白銀活動", "公開招標公告", job="J3"),  # excluded for silver, no other category
        rec("20251120", "E", "濺鍍靶材", "公開招標公告", job="J4", detail={"領投開標:截止投標": "114/11/30"}),
    ]
    ts = merge(recs, CFG, today=date(2025, 12, 20))
    assert [t["job_number"] for t in ts] == ["J1", "J4"]
    t = ts[0]
    assert t["categories"] == ["target", "ti", "silver"] and t["status"] == "已決標"
    assert (t["budget"], t["award"], t["deadline"]) == (2_000_000, 1_850_000, "2025-11-20 17:00")
    assert t["winners"] == ["光洋應用材料科技股份有限公司"] and t["first_date"] == "2025-11-01"
    assert t["url"].endswith("fn=B") and [n["type"] for n in t["notices"]] == ["決標公告", "公開招標公告"]
    assert ts[1]["status"] == "已截止"  # past the bid deadline with no award notice yet


def test_a_failed_tender_put_out_again_counts_as_open():
    recs = [
        rec("20261209", "N1", "白銀2,500公斤", "無法決標公告"),
        rec("20261216", "T2", "白銀2,500公斤", "公開招標公告", detail={"領投開標:截止投標": "115/12/22 13:00"}),
    ]
    assert merge(recs, CFG, today=date(2026, 12, 20))[0]["status"] == "招標中"
    assert merge(recs, CFG, today=date(2026, 12, 23))[0]["status"] == "無法決標"
    stale = [rec("20240101", "S", "純鈦板", "公開招標公告", job="S1")]  # no deadline, no award for months
    assert merge(stale, CFG, today=date(2026, 12, 20))[0]["status"] == "未見決標"


class FakeClient:
    def __init__(self, pages):
        self.pages, self.calls = pages, []

    def get(self, path, params):
        self.calls.append((params["query"], params["page"]))
        if params["query"] == "銀錠":
            raise RuntimeError("HTTP 429")
        return self.pages.get((params["query"], params["page"]), {"records": [], "total_pages": 0})


def test_run_pages_back_to_the_cutoff_and_keeps_going_after_a_failure(tmp_path):
    p1 = {"total_pages": 3, "records": [rec("20251201", "A", "純鈦管採購", "公開招標公告"), rec("20220101", "Z", "純鈦舊案", "公開招標公告", job="old")]}
    client = FakeClient({("純鈦", 1): p1})
    out = tmp_path / "t.json"
    rep = run(CFG, out, client, today=date(2025, 12, 20))
    assert ("純鈦", 2) not in client.calls  # page 1 already reached past the 3-year cutoff
    assert [t["title"] for t in rep["tenders"]] == ["純鈦管採購"] and rep["failed_keywords"] == ["銀錠"]
    assert rep["summary"]["categories"][1] == {"key": "ti", "label": "純鈦", "count": 1, "open": 1, "awarded": 0, "award_total": 0}
    # a later run that finds nothing keeps what the earlier run stored
    rep2 = run(CFG, out, FakeClient({}), today=date(2025, 12, 21))
    assert [t["title"] for t in rep2["tenders"]] == ["純鈦管採購"]
    assert json.loads(out.read_text(encoding="utf-8"))["records"][0]["brief"]["title"] == "純鈦管採購"


def test_site_page_embeds_the_report(tmp_path):
    from tender_watch.page import write_site

    rep = run(CFG, tmp_path / "t.json", FakeClient({("白銀", 1): {"total_pages": 1, "records": [rec("20251201", "A", "白銀</script>採購", "決標公告")]}}),
              today=date(2025, 12, 20))
    html = write_site(rep, tmp_path / "site").read_text(encoding="utf-8")
    assert "白銀<\\/script>採購" in html and '"records"' not in html and 'aria-current=page>政府標案' in html


def test_details_are_fetched_for_matching_tenders_and_refreshed_only_on_new_notices(tmp_path):
    from tender_watch.details import fetch_details

    rep = {"tenders": [
        {"unit_id": "3.47.2", "unit_name": "中央造幣廠", "job_number": "J-1", "title": "白銀1,000公斤", "latest_date": "2026-08-17"},
        {"unit_id": "3.47.2", "unit_name": "中央造幣廠", "job_number": "J2", "title": "白銀條塊外包裝材料", "latest_date": "2026-08-17"},
        {"unit_id": "9.9", "unit_name": "臺北榮民總醫院", "job_number": "J3", "title": "白銀", "latest_date": "2026-08-17"},
    ]}
    rules = [{"unit": "中央造幣廠", "title": "白銀", "exclude": ["包裝"]}]

    class C:
        calls = []

        def get(self, path, params, columns=True):
            assert path == "tender" and columns is False
            self.calls.append(params["job_number"])
            return {"records": [{"detail": {"決標品項:第1品項:品項名稱": "白銀"}}]}

    c = C()
    assert [p.name for p in fetch_details(rep, rules, tmp_path, c)] == ["3.47.2_J-1.json"]
    assert fetch_details(rep, rules, tmp_path, c) == [] and c.calls == ["J-1"]  # unchanged: not fetched again
    rep["tenders"][0]["latest_date"] = "2026-09-01"
    assert len(fetch_details(rep, rules, tmp_path, c)) == 1


def test_a_dash_one_job_is_tagged_as_a_supplement_of_the_original():
    recs = [rec("20260507", "A", "白銀1,000公斤", "決標公告", job="115041314", detail={"決標資料:總決標金額": "80,169,600元"}),
            rec("20260817", "B", "白銀1,000公斤", "決標公告", job="115041314-1", detail={"決標資料:總決標金額": "313,824元"})]
    ts = {t["job_number"]: t for t in merge(recs, CFG, today=date(2026, 12, 20))}
    assert ts["115041314-1"]["supplement_of"] == "115041314" and ts["115041314"]["supplement_of"] is None


def test_mint_silver_uses_the_1pm_taipei_price_and_a_trial_bid_for_open_tenders(tmp_path):
    from datetime import datetime, timedelta, timezone

    from tender_watch.prices import TPE, Market, kg_in, mint_silver, roc_date, summary_lines

    assert kg_in("白銀3,000公斤") == 3000 and kg_in("白銀條塊外包裝") is None and roc_date("115/05/05") == "2026-05-05"
    det = {"latest_date": "2026-05-07", "api": {"records": [{"date": "20260507", "brief": {"type": "決標公告"}, "detail": {
        "決標資料:決標日期": "115/05/05", "決標資料:底價金額": "82,775,700元", "決標資料:總決標金額": "80,169,600元", "投標廠商:投標廠商家數": "1"}}]}}
    (tmp_path / "3.47.2_115041314.json").write_text(json.dumps(det, ensure_ascii=False), encoding="utf-8")
    t = lambda job, title, status, award, sup=None, deadline=None, latest="2026-05-07": {
        "unit_id": "3.47.2", "unit_name": "中央造幣廠", "job_number": job, "title": title, "status": status, "award": award,
        "supplement_of": sup, "latest_date": latest, "deadline": deadline,
        "winners": ["鑫科材料科技股份有限公司"], "bidders": ["鑫科材料科技股份有限公司"], "url": "u"}
    rep = {"tenders": [t("115041314", "白銀1,000公斤", "已決標", 80169600), t("115041314-1", "白銀1,000公斤", "已決標", 313824, "115041314"),
                       t("X", "白銀2,800公斤", "已決標", 70631442, latest="2024-03-26", deadline="2024-02-20 13:00"),
                       t("N", "白銀2,500公斤", "招標中", None, deadline="2026-12-22 13:00")]}

    def h(day, hour_tpe):  # bar start in unix seconds for an hour given in Taipei time
        return int(datetime.fromisoformat(day).replace(hour=hour_tpe, tzinfo=TPE).timestamp())

    m = Market(
        daily={"SI=F": {"2024-02-16": 23.0, "2026-05-04": 70.0}, "TWD=X": {"2024-02-16": 31.4, "2026-05-04": 31.0}},
        hourly={"SI=F": [(h("2026-05-05", 11), 71.0, 72.0), (h("2026-05-05", 12), 72.0, 73.0), (h("2026-05-05", 14), 99.0, 99.0),
                         (h("2026-12-18", 12), 42.0, 43.0)],
                "TWD=X": [(h("2026-05-05", 12), 31.5, 31.6), (h("2026-12-18", 12), 33.0, 33.0)]})
    # Monday 07:30: today's 13:00 hasn't come, the weekend has no bars -> Friday 13:00 is the latest
    out = mint_silver(rep, tmp_path, m, now=datetime(2026, 12, 21, 7, 30, tzinfo=TPE))
    a = {r["job_number"]: r for r in out["awards"]}
    new, old = a["115041314"], a["X"]
    assert (new["per_kg"], new["reserve_per_kg"], new["bidders"]) == (80170, 82776, 1)
    assert new["market_at"] == "2026-05-05 13:00" and new["market_per_kg"] == round(73.0 * 32.1507466 * 31.6)  # the 12:00 bar's close
    assert (old["market_basis"], old["market_at"]) == ("close", "2024-02-16 收盤")  # no hourly data that far back
    reopen = Market(hourly={"S": [(h("2025-02-17", 12), 1.0, 2.0), (h("2025-02-18", 13), 3.0, 4.0)]})
    assert reopen.at("S", datetime(2025, 2, 18, 13, tzinfo=TPE)) == 3.0  # reopening at 13:00 after a US holiday: its open
    assert reopen.at("S", datetime(2025, 2, 18, 12, tzinfo=TPE)) is None  # the previous close is a day old
    assert new["supplements"] == [{"job_number": "115041314-1", "award": 313824, "kg": round(313824 / 80170, 2)}]
    o = out["open"][0]
    mkt = 43.0 * 32.1507466 * 33.0
    assert o["market_at"] == "2026-12-18 13:00" and o["market_total"] == round(mkt * 2500)
    lo = min(new["premium_pct"], old["premium_pct"])
    assert o["trial"]["low"] == {"premium_pct": lo, "per_kg": round(mkt * (1 + lo / 100)), "total": round(mkt * (1 + lo / 100) * 2500)}
    assert "試算" in summary_lines(out)[0]
