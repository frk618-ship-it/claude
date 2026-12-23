import json
import math
import random
import time
from datetime import datetime, timedelta, timezone

import pytest
from conftest import ROOT

from metal_alert import forecast as F
from metal_alert import silver_ai
from metal_alert.config import load_config
from metal_alert.engine import run_once
from metal_alert.page import render_page
from metal_alert.yahoo import Bar

CONFIG = ROOT / "config" / "metal_alert.yaml"
NOW = int(time.time())


def _daily(n=1300, seed=3, end=NOW - 86400, base=30.0):
    rnd = random.Random(seed)
    p, out = base, []
    for i in range(n):
        p *= math.exp(rnd.gauss(0, 0.015))
        out.append(Bar(end - (n - 1 - i) * 86400, p, p, p, p))
    return out


# a champion whose rolling backtest significantly beats guessing the majority direction
ROLLING = {"da_h": 62.0, "n": 600, "n_eff": 200, "majority": 52.0, "p_value": 0.003, "horizon": 3, "folds": 4}


def _ai_file(tmp_path, daily, move=0.05, days=7, generated=None, **extra):
    dates = F.next_weekdays(daily[-1].ts, days)
    base = daily[-1].close
    path = [{"date": d, "price": round(base * (1 + move * (k + 1) / days), 4), "p_up": 60.0} for k, d in enumerate(dates)]
    doc = {"schema": 1, "symbol": "SI=F", "source": "silver-ai-trader", "app_url": "https://silver-ai.streamlit.app/",
           "generated_at": (generated or datetime.now(timezone.utc)).isoformat(timespec="seconds"),
           "model": {"source": "冠軍模型", "algorithm": "BiGRU", "pred_target": "logreturn", "pred_target_name": "對數報酬率",
                     "lookback": 10, "n_factors": 25, "holdout_da": 52.3, "holdout_n": 75, "trained_at": "2026-11-25T08:00:00+00:00",
                     "rolling": dict(ROLLING)},
           "base_date": dates[0], "base_price": base, "path": path,
           "drivers": [{"name": "黃金價格 (GC=F)", "effect": 0.0123}, {"name": "美元指數 (DXY)", "effect": -0.0081}]}
    doc.update(extra)
    (tmp_path / silver_ai.FILE).write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return doc


# ---------- forecast with an outside centre line ----------

def test_center_replaces_median_and_keeps_bands():
    daily = _daily()
    days = F.next_weekdays(daily[-1].ts)
    base = daily[-1].close
    center = {d: base * (1 + 0.01 * (k + 1)) for k, d in enumerate(days)}
    f = F.forecast(daily, center=center)
    plain = F.forecast(daily)
    for r, d in zip(f["path"], days):
        assert r["p50"] == pytest.approx(center[d], abs=0.011)
        assert r["p10"] < r["p25"] < r["p50"] < r["p75"] < r["p90"]
    # band widths come from the statistical model (same volatility), only the centre moves
    for a, b in zip(f["path"], plain["path"]):
        assert (a["p90"] - a["p10"]) / a["p50"] == pytest.approx((b["p90"] - b["p10"]) / b["p50"], rel=0.02)
    assert f["expected_pct"] == pytest.approx(5.0, abs=0.05)
    assert f["p_up"] > plain["p_up"] and f["stat"]["expected_pct"] == plain["expected_pct"]
    assert plain["stat"] is None


def test_center_missing_days_fall_back_to_statistical_drift():
    daily = _daily()
    days = F.next_weekdays(daily[-1].ts)
    plain = F.forecast(daily)
    f = F.forecast(daily, center={days[-1]: plain["path"][-1]["p50"] * 1.02})
    assert f["path"][0]["p50"] == plain["path"][0]["p50"]          # day 1 not covered -> statistical
    assert f["path"][-1]["p50"] == pytest.approx(plain["path"][-1]["p50"] * 1.02, abs=0.011)


# ---------- the AI file ----------

def test_load_validates_and_expires(tmp_path):
    daily = _daily()
    assert silver_ai.load(tmp_path)[1] == "尚未產生 AI 預測"
    _ai_file(tmp_path, daily)
    ai, why = silver_ai.load(tmp_path)
    assert ai and not why and len(ai["_prices"]) == 7
    _ai_file(tmp_path, daily, generated=datetime.now(timezone.utc) - timedelta(days=5))
    ai, why = silver_ai.load(tmp_path)
    assert ai is None and "過期" in why
    _ai_file(tmp_path, daily, symbol="GC=F")
    assert silver_ai.load(tmp_path)[0] is None
    (tmp_path / silver_ai.FILE).write_text("{not json", encoding="utf-8")
    assert "無法讀取" in silver_ai.load(tmp_path)[1]


def test_center_for_requires_the_week_end():
    ai = {"_prices": {"2026-11-30": 1.0, "2026-12-01": 1.0, "2026-12-02": 1.0}}
    assert silver_ai.center_for(ai, ["2026-11-30", "2026-12-01", "2026-12-02"]) is not None
    assert silver_ai.center_for(ai, ["2026-11-30", "2026-12-01", "2026-12-02", "2026-12-03"]) is None
    assert silver_ai.center_for(ai, ["2026-12-02", "2026-12-03", "2026-12-04"]) is None


# ---------- engine: only silver uses the AI model ----------

def _fetch_for(daily):
    def fetch(url):
        bars = daily if "interval=1d" in url else [Bar(NOW - (600 - i) * 3600, b.close, b.close, b.close, b.close)
                                                    for i, b in enumerate(daily[-600:])]
        return json.dumps({"chart": {"error": None, "result": [{"meta": {}, "timestamp": [b.ts for b in bars],
            "indicators": {"quote": [{k: [getattr(b, k) for b in bars] for k in ("open", "high", "low", "close", "volume")}]}}]}}).encode()
    return fetch


def test_engine_uses_ai_for_silver_only(tmp_path):
    cfg = load_config(CONFIG)
    daily = _daily()
    _ai_file(tmp_path, daily, move=0.04, days=24)
    snap = run_once(cfg, tmp_path, fetch=_fetch_for(daily), notify=False, record=False)
    fc = {m["code"]: m["forecast"] for m in snap["metals"]}
    assert fc["Ag"]["model"]["kind"] == "silver-ai" and fc["Ag"]["model"]["algorithm"] == "BiGRU"
    assert fc["Ag"]["expected_pct"] == pytest.approx(4 * 20 / 24, abs=0.1)     # silver: AI's 20th trading day of 24
    assert fc["Ag"]["horizon_days"] == 20 and len(fc["Ag"]["path"]) == 20
    assert all(fc[c]["horizon_days"] == 5 for c in ("Au", "Pt", "Pd"))
    assert all("model" not in fc[c] for c in ("Au", "Pt", "Pd"))
    html = render_page(snap)
    assert "白銀 AI 冠軍模型" in html and "renderAiForecast" in html


def test_engine_falls_back_without_ai_file(tmp_path):
    cfg = load_config(CONFIG)
    daily = _daily()
    snap = run_once(cfg, tmp_path, fetch=_fetch_for(daily), notify=False, record=False)
    ag = next(m for m in snap["metals"] if m["code"] == "Ag")["forecast"]
    assert ag["model"] == {"kind": "stat", "fallback_reason": "尚未產生 AI 預測"}
    assert ag["stat"] is None and ag["backtest"] is not None


def test_engine_falls_back_when_ai_dates_do_not_cover_this_week(tmp_path):
    cfg = load_config(CONFIG)
    daily = _daily()
    old = _daily(end=NOW - 20 * 86400)          # predictions for two weeks ago
    _ai_file(tmp_path, old)
    snap = run_once(cfg, tmp_path, fetch=_fetch_for(daily), notify=False, record=False)
    ag = next(m for m in snap["metals"] if m["code"] == "Ag")["forecast"]
    assert ag["model"]["kind"] == "stat" and "基準日" in ag["model"]["fallback_reason"]


def test_engine_shows_direct_multi_day_model(tmp_path):
    cfg = load_config(CONFIG)
    daily = _daily()
    doc = _ai_file(tmp_path, daily, move=0.03, days=20, drivers_horizon=20)
    doc["model"].update(method="direct", horizon=20, direct_days=20, holdout_da_h=58.1, holdout_n_h=71,
                        pred_target="multi", pred_target_name="多日報酬率（直接預測 T+1…T+N）")
    (tmp_path / silver_ai.FILE).write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    snap = run_once(cfg, tmp_path, fetch=_fetch_for(daily), notify=False, record=False)
    ag = next(m for m in snap["metals"] if m["code"] == "Ag")["forecast"]
    assert ag["model"]["method"] == "direct" and ag["model"]["horizon"] == 20 and ag["model"]["direct_days"] == 20
    assert ag["model"]["holdout_da_h"] == 58.1 and ag["model"]["drivers_horizon"] == 20
    assert ag["expected_pct"] == pytest.approx(3.0, abs=0.1)


def test_center_for_rebases_when_a_new_session_has_opened():
    # AI forecast made after the 12/03 close covers 12/04..12/10; Yahoo already has the 12/04 bar,
    # so the page's week is 12/07..12/11. The AI's day-k move is applied to the page's day k.
    ai = {"base_date": "2026-12-03", "base_price": 40.0,
          "_prices": {"2026-12-04": 41.0, "2026-12-07": 42.0, "2026-12-08": 43.0, "2026-12-09": 44.0, "2026-12-10": 44.0}}
    week = ["2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11"]
    c = silver_ai.center_for(ai, week, "2026-12-04", 50.0)
    assert {d: round(v, 6) for d, v in c.items()} == {"2026-12-07": 51.25, "2026-12-08": 52.5, "2026-12-09": 53.75,
                                                      "2026-12-10": 55.0, "2026-12-11": 55.0}
    assert ai["_lag_days"] == 1
    # more than two trading days behind: not used
    assert silver_ai.center_for(ai, week, "2026-12-08", 50.0) is None


def test_load_rejects_a_champion_without_a_significant_rolling_win(tmp_path):
    daily = _daily()
    doc = _ai_file(tmp_path, daily, move=0.15, days=5)
    # a great-looking holdout no longer counts: the rolling backtest is not significant
    doc["model"].update(algorithm="Transformer", method="direct", horizon=5, holdout_da_h=70.0, holdout_n_h=70,
                        rolling={**ROLLING, "horizon": 5, "da_h": 54.3, "majority": 53.3, "p_value": 0.41})
    (tmp_path / silver_ai.FILE).write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    ai, why = silver_ai.load(tmp_path)
    assert ai is None and "滾動回測 T+5 方向命中率 54.3%" in why and "Transformer" in why and "p = 0.41" in why
    snap = run_once(load_config(CONFIG), tmp_path, fetch=_fetch_for(daily), notify=False, record=False)
    ag = next(m for m in snap["metals"] if m["code"] == "Ag")["forecast"]
    assert ag["model"]["kind"] == "stat" and "滾動回測" in ag["model"]["fallback_reason"]
    assert abs(ag["expected_pct"]) < 10


def test_rolling_gate_accepts_a_significant_champion():
    assert silver_ai.hit_rate_issue({"model": {"rolling": ROLLING}}) == ""
    # the holdout numbers do not matter any more
    assert silver_ai.hit_rate_issue({"model": {"rolling": ROLLING, "holdout_da_h": 30, "holdout_n_h": 5}}) == ""


def test_rolling_gate_fails_closed():
    # legacy champion promoted before the rolling rule: no record, not used
    why = silver_ai.hit_rate_issue({"model": {"algorithm": "LSTM", "holdout_da_h": 70, "holdout_n_h": 180}})
    assert "沒有滾動回測紀錄" in why and "LSTM" in why
    assert "沒有完整" in silver_ai.hit_rate_issue({"model": {"rolling": {**ROLLING, "p_value": None}}})
    assert "只有 12 筆有效樣本" in silver_ai.hit_rate_issue({"model": {"rolling": {**ROLLING, "n_eff": 12}}})
    # the export fell back to a model that never passed promotion
    assert "沒有通過晉升" in silver_ai.hit_rate_issue({"model": {"champion": False, "rolling": ROLLING}})


def test_rolling_gate_must_beat_the_majority_significantly():
    why = silver_ai.hit_rate_issue({"model": {"rolling": {**ROLLING, "da_h": 52.0}}})
    assert "沒有贏過「猜多數方向」的 52.0%" in why          # a tie is not a win
    why = silver_ai.hit_rate_issue({"model": {"rolling": {**ROLLING, "da_h": 54.0, "p_value": 0.2}}})
    assert "不顯著" in why and "p = 0.20" in why
    assert "T+1" not in silver_ai.hit_rate_issue({"model": {"rolling": {**ROLLING, "horizon": 1, "p_value": 0.5}}})


def test_engine_shows_base_rate_and_placeholder_factors(tmp_path):
    cfg = load_config(CONFIG)
    daily = _daily()
    doc = _ai_file(tmp_path, daily, move=0.03, days=20, drivers_horizon=20)
    doc["model"].update(method="direct", horizon=20, direct_days=20, holdout_da_h=61.0, holdout_n_h=71, holdout_up_h=55.0,
                        champion=True, placeholder_factors=["Google Trends「silver」"], scaling="frozen",
                        out_of_range_factors=["白銀期貨價格 (Lag)"],
                        pred_target="multi", pred_target_name="多日報酬率（直接預測 T+1…T+N）")
    (tmp_path / silver_ai.FILE).write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    snap = run_once(cfg, tmp_path, fetch=_fetch_for(daily), notify=False, record=False)
    ag = next(m for m in snap["metals"] if m["code"] == "Ag")["forecast"]
    assert ag["model"]["kind"] == "silver-ai" and ag["model"]["holdout_up_h"] == 55.0
    assert ag["model"]["placeholder_factors"] == ["Google Trends「silver」"]
    assert ag["model"]["scaling"] == "frozen" and ag["model"]["out_of_range_factors"] == ["白銀期貨價格 (Lag)"]
    html = render_page(snap)
    assert "猜多數方向的命中率" in html and "補位的因子" in html and "超出訓練範圍的因子" in html


def test_forecast_horizon_is_configurable():
    daily = _daily()
    f3, f5 = F.forecast(daily, horizon=3), F.forecast(daily)
    assert f3["horizon_days"] == 3 and len(f3["path"]) == 3 and f5["horizon_days"] == 5
    assert f3["sigma_week_pct"] < f5["sigma_week_pct"]           # 3-day spread is narrower than 5-day
    assert f3["backtest"]["n"] > 0
    assert load_config(CONFIG).metals[1].forecast_days == 20


def test_week_move_guard():
    week = ["2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18", "2026-12-21"]
    ok = {d: 40.0 * (1 + 0.04 * (k + 1)) for k, d in enumerate(week)}        # T+5 +20%: kept
    assert silver_ai.week_move_issue(ok, 40.0) == ""
    wild = {d: 40.0 * (1 + 0.09 * (k + 1)) for k, d in enumerate(week)}      # T+5 +45%
    assert "2026-12-18" in silver_ai.week_move_issue(wild, 40.0) and "±21%" in silver_ai.week_move_issue(wild, 40.0)
    crash = {d: 40.0 * (1 - 0.06 * (k + 1)) for k, d in enumerate(week[:3])}  # short path: last day, -18%
    assert silver_ai.week_move_issue(crash, 40.0) == ""
    assert silver_ai.week_move_issue({"2026-12-14": 30.0}, 40.0) != ""      # -25%


def test_engine_falls_back_when_the_ai_week_move_is_implausible(tmp_path):
    cfg = load_config(CONFIG)
    daily = _daily()
    _ai_file(tmp_path, daily, move=0.9, days=20)   # +4.5% a day: about +22.5% by T+5
    snap = run_once(cfg, tmp_path, fetch=_fetch_for(daily), notify=False, record=False)
    ag = next(m for m in snap["metals"] if m["code"] == "Ag")["forecast"]
    assert ag["model"]["kind"] == "stat" and "±21%" in ag["model"]["fallback_reason"]


# ---------- volatility model: the AI sets the band width ----------

VOL_ROLLING = {"target": "vol", "err": 18.0, "naive_err": 26.0, "win": 68.0, "n": 1000, "n_eff": 50,
               "p_value": 0.004, "horizon": 20, "folds": 4}


def _vol_file(tmp_path, daily, daily_vol=0.03, rolling=None):
    model = {"source": "冠軍模型", "algorithm": "LSTM", "pred_target": "vol", "pred_target_name": "波動率",
             "lookback": 10, "n_factors": 9, "champion": True, "rolling": dict(rolling or VOL_ROLLING)}
    vol = {"horizon": 20, "daily": daily_vol, "annual_pct": round(daily_vol * math.sqrt(252) * 100, 2),
           "naive_daily": 0.02, "naive_annual_pct": 31.75}
    return _ai_file(tmp_path, daily, move=0.0, days=20, model=model, vol=vol)


def test_sigma_widens_the_bands_but_keeps_the_centre():
    daily = _daily()
    plain = F.forecast(daily, horizon=20)
    wide = F.forecast(daily, horizon=20, sigma=0.03)
    assert wide["sigma_week_pct"] == pytest.approx(3 * math.sqrt(20), abs=0.01)
    assert wide["stat_sigma_pct"] == pytest.approx(plain["sigma_week_pct"] * plain["band_scale"], rel=0.01)
    assert wide["expected_pct"] == pytest.approx(plain["expected_pct"], abs=0.01)   # same expected move
    w = lambda f: f["range80"][1] - f["range80"][0]  # noqa: E731
    assert w(wide) > w(plain) and plain["stat_sigma_pct"] is None


def test_engine_uses_the_ai_volatility_for_silver_bands(tmp_path):
    cfg = load_config(CONFIG)
    daily = _daily()
    _vol_file(tmp_path, daily, daily_vol=0.03)
    snap = run_once(cfg, tmp_path, fetch=_fetch_for(daily), notify=False, record=False)
    ag = next(m for m in snap["metals"] if m["code"] == "Ag")["forecast"]
    assert ag["model"]["kind"] == "silver-ai-vol" and ag["model"]["vol"]["daily"] == 0.03
    assert ag["sigma_week_pct"] == pytest.approx(3 * math.sqrt(20), abs=0.01)
    assert "AI 波動模型" in render_page(snap)


def test_vol_gate_needs_a_significant_win_over_the_naive_guess(tmp_path):
    daily = _daily()
    _vol_file(tmp_path, daily, rolling={**VOL_ROLLING, "p_value": 0.2})
    ai, why = silver_ai.load(tmp_path)
    assert ai is None and "不顯著" in why
    _vol_file(tmp_path, daily, rolling={**VOL_ROLLING, "err": 27.0})
    ai, why = silver_ai.load(tmp_path)
    assert ai is None and "沿用前 20 日波動" in why
    _vol_file(tmp_path, daily)
    ai, why = silver_ai.load(tmp_path)
    assert ai is not None and why == ""


def test_blend_sigma_keeps_the_ai_horizon_then_reverts():
    path = F.blend_sigma(0.02, 5, 0.04, 20, half_life=10)
    assert path[:5] == [0.02] * 5
    assert 0.02 < path[5] < path[10] < path[-1] < 0.04
    assert path[14] ** 2 == pytest.approx(0.04 ** 2 + (0.02 ** 2 - 0.04 ** 2) * 0.5, rel=1e-9)   # one half-life
    assert F.blend_sigma(0.02, 5, None, 8) == [0.02] * 8
    assert F.long_run_sigma([100 * math.exp(0.01 * (i % 2)) for i in range(300)]) == pytest.approx(0.01)


def test_engine_blends_a_short_ai_volatility_into_the_long_run(tmp_path):
    cfg = load_config(CONFIG)
    daily = _daily()
    ai = _vol_file(tmp_path, daily, daily_vol=0.005)
    ai["vol"]["horizon"] = 5
    (tmp_path / silver_ai.FILE).write_text(json.dumps(ai, ensure_ascii=False), encoding="utf-8")
    snap = run_once(cfg, tmp_path, fetch=_fetch_for(daily), notify=False, record=False)
    ag = next(m for m in snap["metals"] if m["code"] == "Ag")["forecast"]
    assert ag["vol_blend"]["ai_days"] == 5 and ag["vol_blend"]["long_run_annual_pct"] > 0
    assert ag["sigma_week_pct"] > 0.5 * math.sqrt(20)          # wider than the 5-day AI level held for 20 days
    assert "逐步回到過去一年的實際波動" in render_page(snap)


def test_band_coverage_is_shown_only_for_the_model_it_was_measured_on():
    from metal_alert.silver_ai import BAND_BACKTEST, model_info

    ai = {"vol": {"daily": 0.02}, "model": {"pred_target": "vol", "trained_at": BAND_BACKTEST["trained_at"]}}
    assert model_info(ai)["band_backtest"] == BAND_BACKTEST
    ai["model"]["trained_at"] = "2027-01-01T00:00:00+00:00"
    assert model_info(ai)["band_backtest"] is None


def test_past_misses_widen_the_ai_band_and_never_narrow_it():
    daily = _daily()
    dates = [datetime.fromtimestamp(b.ts, timezone.utc).astimezone(F.NY).date().isoformat() for b in daily]
    sigma = F.blend_sigma(0.004, 5, 0.004, 20)
    plain = F.forecast(daily, horizon=20, sigma=sigma, run_backtest=False)
    low = F.forecast(daily, horizon=20, sigma=sigma, run_backtest=False, vol_history={d: 0.0005 for d in dates[-300:]})
    high = F.forecast(daily, horizon=20, sigma=sigma, run_backtest=False, vol_history={d: 0.2 for d in dates[-300:]})
    few = F.forecast(daily, horizon=20, sigma=sigma, run_backtest=False, vol_history={d: 0.0005 for d in dates[-60:]})
    w = lambda f: f["range80"][1] - f["range80"][0]  # noqa: E731
    assert plain["vol_scale"] is None and few["vol_scale"] is None and w(few) == w(plain)
    assert low["vol_scale"] > 1 and w(low) > w(plain)
    assert high["vol_scale"] >= 1 and w(high) >= w(plain)
    # today's own forecast has no outcome yet, so it must not matter
    assert F.forecast(daily, horizon=20, sigma=sigma, run_backtest=False, vol_history={dates[-1]: 0.0005})["vol_scale"] is None


def test_volatility_history_follows_the_champion(tmp_path):
    ai = {"base_date": "2026-12-23", "vol": {"daily": 0.024}, "model": {"pred_target": "vol", "trained_at": "A"}}
    (tmp_path / silver_ai.FILE).write_text(json.dumps(ai), encoding="utf-8")
    hist = tmp_path / silver_ai.HISTORY_FILE
    assert silver_ai.vol_history(tmp_path, ai) is None
    hist.write_text(json.dumps({"trained_at": "A", "preds": {"2026-12-22": 0.03}}), encoding="utf-8")
    assert "recorded" in silver_ai.record_vol(tmp_path)
    assert silver_ai.vol_history(tmp_path, ai) == {"2026-12-22": 0.03, "2026-12-23": 0.024}
    ai["model"]["trained_at"] = "B"
    (tmp_path / silver_ai.FILE).write_text(json.dumps(ai), encoding="utf-8")
    before = hist.read_text(encoding="utf-8")
    assert "champion changed" in silver_ai.record_vol(tmp_path) and hist.read_text(encoding="utf-8") == before
    assert silver_ai.vol_history(tmp_path, ai) is None
