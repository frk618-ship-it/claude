"""stock_screener: indicators, scoring, filters, reports and the run pipeline, all offline."""

from datetime import date
import json

import numpy as np
import pandas as pd
import pytest

from conftest import ROOT
from stock_screener.config import load_config, parse_config
from stock_screener.indicators import crossed_up, kd, macd, rsi, sma
from stock_screener.scoring import fundamental, fundamental_metrics, ramp, screen_market, technical


def bars(closes, volume=1_000_000) -> pd.DataFrame:
    c = pd.Series(closes, dtype=float, index=pd.bdate_range("2024-01-01", periods=len(closes)))
    return pd.DataFrame({"Open": c, "High": c * 1.01, "Low": c * 0.99, "Close": c, "Volume": float(volume)})


UPTREND = list(np.linspace(100, 200, 300) + np.sin(np.arange(300) / 3) * 2)
DOWNTREND = list(np.linspace(200, 100, 300) + np.sin(np.arange(300) / 3) * 2)
FLAT = [100.0] * 300

GOOD_INFO = {
    "longName": "Good Co", "sector": "Technology", "industry": "Semiconductors", "currentPrice": 200,
    "marketCap": 1e12, "trailingPE": 15, "trailingEps": 13, "returnOnEquity": 0.30, "operatingMargins": 0.35,
    "grossMargins": 0.55, "revenueGrowth": 0.30, "earningsGrowth": 0.40, "debtToEquity": 20,
    "currentRatio": 2.5, "freeCashflow": 6e10, "dividendRate": 8,
}
BAD_INFO = {
    "longName": "Bad Co", "sector": "Industrials", "currentPrice": 50, "marketCap": 1e10, "trailingPE": 80,
    "trailingEps": -1, "returnOnEquity": -0.05, "operatingMargins": -0.02, "grossMargins": 0.05,
    "revenueGrowth": -0.2, "earningsGrowth": -0.5, "debtToEquity": 400, "currentRatio": 0.6, "freeCashflow": -1e9,
}


def test_ramp_both_directions_and_clamps():
    assert ramp(0.15, 0.05, 0.25) == pytest.approx(0.5)
    assert ramp(1.0, 0.05, 0.25) == 1.0 and ramp(-1, 0.05, 0.25) == 0.0
    assert ramp(12, 45, 12) == 1.0 and ramp(28.5, 45, 12) == pytest.approx(0.5)  # lower P/E is better
    assert ramp(None, 0, 1) is None and ramp(float("nan"), 0, 1) is None


def test_indicators():
    s = pd.Series(np.arange(1, 41, dtype=float))
    assert sma(s, 5).iloc[-1] == pytest.approx(38.0) and sma(s, 5).isna().sum() == 4
    assert rsi(s).iloc[-1] == 100.0                      # only gains
    assert rsi(pd.Series(np.arange(40, 0, -1, dtype=float))).iloc[-1] == pytest.approx(0.0)
    _, _, hist = macd(pd.Series(UPTREND))
    assert hist.notna().sum() > 200
    k, d = kd(pd.Series(UPTREND) * 1.01, pd.Series(UPTREND) * 0.99, pd.Series(UPTREND))
    assert 0 <= k.dropna().min() and k.dropna().max() <= 100 and d.notna().sum() == 292
    a = pd.Series([1, 1, 1, 3, 3.0]); b = pd.Series([2.0] * 5)
    assert crossed_up(a, b, 2) and not crossed_up(a, b, 1) and not crossed_up(b, a, 3)


def test_technical_prefers_uptrend():
    spec = load_config(ROOT / "config" / "stock_screener.yaml").markets["tw"].technical
    bench = bars(FLAT)["Close"]
    up, down = technical(bars(UPTREND), bench, spec), technical(bars(DOWNTREND), bench, spec)
    assert up["score"] > 70 > 40 > down["score"]
    assert "均線多頭排列" in up["signals"] and "跌破季線" in down["signals"]
    assert up["parts"]["trend"] == 1.0 and up["metrics"]["rel_3m"] > 0
    assert up["coverage"] == 1.0
    short = technical(bars(UPTREND[:60]), bench, spec)
    assert short["score"] is None and "歷史資料不足" in short["signals"]


def test_fundamental_scores_and_financials():
    spec = load_config(ROOT / "config" / "stock_screener.yaml").markets["us"].fundamental
    good, bad = fundamental(GOOD_INFO, spec), fundamental(BAD_INFO, spec)
    assert good["score"] > 80 and bad["score"] < 15
    assert bad["parts"]["pe"] == 0.0                       # loss-making: worst valuation, not "missing"
    m = fundamental_metrics(GOOD_INFO)
    assert m["dividend_yield"] == pytest.approx(0.04) and m["fcf_yield"] == pytest.approx(0.06)
    assert m["peg"] == pytest.approx(15 / 40)
    bank = fundamental({**GOOD_INFO, "sector": "Financial Services", "debtToEquity": 900}, spec)
    assert "debt_to_equity" not in bank["parts"] and bank["financial"]
    ky = fundamental_metrics({**GOOD_INFO, "currency": "TWD", "financialCurrency": "USD"})
    assert ky["fcf_yield"] is None                         # statements in USD, quote in TWD
    assert fundamental({}, spec)["score"] is None


def test_market_overrides_merge():
    cfg = parse_config({
        "fundamental": {"pe": {"weight": 2, "bad": 45, "good": 12}, "roe": {"weight": 3, "bad": 0.05, "good": 0.25}},
        "market_overrides": {"tw": {"fundamental": {"pe": {"bad": 35}}}},
        "filters": {"min_avg_turnover": {"tw": 5e7}},
        "markets": {"tw": {"stocks": {"2330.TW": "台積電"}}, "us": {"stocks": {"AAPL": "Apple"}}},
    })
    assert cfg.markets["tw"].fundamental["pe"] == {"weight": 2, "bad": 35, "good": 12}
    assert cfg.markets["us"].fundamental["pe"]["bad"] == 45
    assert cfg.markets["tw"].min_avg_turnover == 5e7 and cfg.markets["us"].min_avg_turnover == 0


class FakeSource:
    def __init__(self):
        self.info_calls = []

    def history(self, symbols, period):
        shapes = {"GOOD": UPTREND, "BAD": DOWNTREND, "THIN": UPTREND, "^BENCH": FLAT}
        return {s: bars(shapes[s], volume=10 if s == "THIN" else 1_000_000) for s in symbols if s in shapes}

    def info(self, symbol):
        self.info_calls.append(symbol)
        return {"GOOD": GOOD_INFO, "THIN": GOOD_INFO, "BAD": BAD_INFO}.get(symbol, {})


def fake_config():
    raw = load_config.__globals__["yaml"].safe_load((ROOT / "config" / "stock_screener.yaml").read_text(encoding="utf-8"))
    raw["markets"] = {"x": {"name": "測試", "benchmark": "^BENCH", "currency": "USD",
                            "stocks": {"GOOD": "好公司", "BAD": "壞公司", "THIN": "冷門股", "GONE": "下市"}}}
    raw["filters"]["min_avg_turnover"] = {"x": 1_000_000}
    return parse_config(raw)


def test_run_pipeline_picks_and_reports(tmp_path):
    from stock_screener.cli import run_screen
    from stock_screener.page import write_site
    from stock_screener.report import build_snapshot, render_markdown, write_reports

    cfg, src = fake_config(), FakeSource()
    cache = tmp_path / "data" / "fundamentals.json"
    [m] = run_screen(cfg, src, ["x"], cache, date(2026, 12, 4))
    rows = {r["symbol"]: r for r in m["rows"]}
    assert m["picks"] == ["GOOD"]
    assert rows["GOOD"]["rank"] == 1 and rows["GOOD"]["pick"]
    assert "成交金額不足" in rows["THIN"]["excluded"]
    assert {"虧損(EPS ≤ 0)", "ROE < 5%", "負債比過高", "股價在 MA240 之下"} <= set(rows["BAD"]["excluded"])
    assert rows["GONE"]["score"] is None and "財務資料不足" in rows["GONE"]["excluded"]

    # fundamentals cache: fresh entries are not refetched, stale ones are
    calls = len(src.info_calls)
    run_screen(cfg, src, ["x"], cache, date(2026, 12, 5))
    assert len(src.info_calls) == calls + 1               # only GONE (never cached) is retried
    run_screen(cfg, src, ["x"], cache, date(2026, 12, 9))
    assert len(src.info_calls) == calls + 1 + 4

    snap = build_snapshot([m], cfg, "2026-12-04", {"model": "m", "markets": {"x": "整體偏多"}, "picks": {"GOOD": "獲利強"}})
    js, md = write_reports(snap, tmp_path / "reports")
    assert json.loads(js.read_text(encoding="utf-8"))["markets"][0]["picks"] == ["GOOD"]
    text = render_markdown(snap)
    assert "| 1 | GOOD | 好公司 |" in text and "獲利強" in text and "整體偏多" in text and "壞公司" in text
    page = write_site(snap, tmp_path / "site" / "stocks", tmp_path / "reports").read_text(encoding="utf-8")
    assert '"picks": ["GOOD"]' in page and "/*__DATA__*/null" not in page and 'aria-current=page' in page
    empty = write_site(None, tmp_path / "empty").read_text(encoding="utf-8")
    assert "const DATA = null" in empty


def test_commentary_uses_structured_output():
    from stock_screener.commentary import Commentary, MarketView, PickComment, write_commentary

    cfg = fake_config()
    [m] = __import__("stock_screener.cli", fromlist=["run_screen"]).run_screen(cfg, FakeSource(), ["x"], None, date(2026, 12, 4))

    class Resp:
        stop_reason = "end_turn"
        parsed_output = Commentary(markets=[MarketView(market="x", summary=" 摘要 ")],
                                   picks=[PickComment(symbol="GOOD", comment="強勢")])

    class Client:
        class beta:
            class messages:
                @staticmethod
                def parse(**kw):
                    assert "GOOD" in kw["messages"][0]["content"] and "BAD" not in kw["messages"][0]["content"]
                    return Resp()

    out = write_commentary([m], model="test-model", client=Client())
    assert out == {"model": "test-model", "markets": {"x": "摘要"}, "picks": {"GOOD": "強勢"}}
