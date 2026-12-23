"""白銀的一週預測改用「白銀 AI 冠軍模型」(https://silver-ai.streamlit.app/)。

每個交易日美東收盤後,「白銀 AI 預測」workflow 會從私人備份 repo 還原 App 的冠軍模型、
抓最新行情、只做預測(不訓練),把未來 20 個交易日的逐日預測寫到 ``data/metal_alert/silver_ai.json``
(由 silver-ai-trader 的 ``python -m silver_trader.export`` 產生)。

這裡讀取該檔,把白銀一週預測的中心線換成 AI 模型的逐日預測;50% / 80% 價格區間沿用統計模型
(forecast.py)的波動與殘差分位數。檔案不存在、格式不對或太舊時,改回統計模型並在頁面說明原因。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger(__name__)

FILE = "silver_ai.json"
SYMBOL = "SI=F"
MAX_AGE_DAYS = 4          # 週五收盤後產生的預測要撐過週末;超過就視為過期
MIN_DAYS_COVERED = 3      # 頁面預測天數(白銀 3 日)中,AI 預測至少要涵蓋幾天才採用
MAX_P_VALUE = 0.05        # 滾動回測的命中率要「顯著」贏過猜多數方向(單尾二項檢定)
MIN_EFFECTIVE_N = 30      # 滾動回測的有效樣本(多日結果重疊,每 H 筆算 1 筆)至少要這麼多


def _num(v) -> float | None:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return v if v == v else None          # NaN → None


def hit_rate_issue(ai: dict) -> str:
    """AI 預測不該採用時回傳原因;可以採用時回傳空字串。

    門檻看冠軍模型晉升時存下的滾動回測(silver-ai-trader 的 ``model.rolling``):最近 40% 的交易日切成
    4 段,每段只用之前的資料重新訓練再預測,合併後和「永遠猜多數方向」做二項檢定。
    沒有滾動回測紀錄(規則改版前上任的舊冠軍)、有效樣本太少、沒贏過猜多數、贏得不顯著,
    或不是冠軍模型,都不採用(寧可退回統計模型)。單一保留集的命中率只在頁面上顯示,不當門檻。
    """
    m = ai.get("model") or {}
    name = m.get("algorithm") or "冠軍模型"
    if m.get("champion") is False:
        return f"冠軍模型讀取失敗,目前的 {name} 沒有通過晉升裁決"
    r = m.get("rolling")
    if not isinstance(r, dict) or not r:
        return f"冠軍模型 {name} 沒有滾動回測紀錄(在改用滾動回測晉升之前上任),無法確認比猜多數方向準"
    if is_vol(ai):
        return _vol_issue(name, r)
    h = int(_num(r.get("horizon")) or 1)
    what = f"滾動回測 T+{h} 方向命中率" if h > 1 else "滾動回測方向命中率"
    da, maj, pv = _num(r.get("da_h")), _num(r.get("majority")), _num(r.get("p_value"))
    n_eff = int(_num(r.get("n_eff")) or 0)
    if da is None or maj is None or pv is None:
        return f"冠軍模型 {name} 沒有完整的{what}資料,無法確認比猜多數方向準"
    if n_eff < MIN_EFFECTIVE_N:
        return f"冠軍模型 {name} 的{what}只有 {n_eff} 筆有效樣本(需 {MIN_EFFECTIVE_N} 筆),不足以判斷"
    if da <= maj:
        return f"目前冠軍模型 {name} 的{what} {da:.1f}% 沒有贏過「猜多數方向」的 {maj:.1f}%(有效樣本 {n_eff} 筆)"
    if pv >= MAX_P_VALUE:
        return (f"目前冠軍模型 {name} 的{what} {da:.1f}% 只比「猜多數方向」的 {maj:.1f}% 高一點,"
                f"統計上不顯著(p = {pv:.2f},需 < {MAX_P_VALUE})")
    return ""


def is_vol(ai: dict) -> bool:
    """波動模型:預測未來 H 日的波動(價格區間寬度),不預測價格方向。"""
    return (ai.get("model") or {}).get("pred_target") == "vol" or bool(ai.get("vol"))


def _vol_issue(name: str, r: dict) -> str:
    """波動模型的門檻:滾動回測的平均誤差要顯著小於「沿用前 H 日波動」(單尾 Diebold-Mariano 檢定)。"""
    if r.get("target") != "vol":
        return f"波動模型 {name} 的滾動回測紀錄格式不符"
    h = int(_num(r.get("horizon")) or 1)
    err, naive, pv = _num(r.get("err")), _num(r.get("naive_err")), _num(r.get("p_value"))
    n_eff = int(_num(r.get("n_eff")) or 0)
    what = f"滾動回測 {h} 日波動平均誤差"
    if err is None or naive is None or pv is None:
        return f"波動模型 {name} 沒有完整的{what}資料"
    if n_eff < MIN_EFFECTIVE_N:
        return f"波動模型 {name} 的{what}只有 {n_eff} 筆有效樣本(需 {MIN_EFFECTIVE_N} 筆),不足以判斷"
    if err >= naive:
        return f"波動模型 {name} 的{what} {err:.1f}% 沒有比「沿用前 {h} 日波動」的 {naive:.1f}% 準"
    if pv >= MAX_P_VALUE:
        return (f"波動模型 {name} 的{what} {err:.1f}% 只比「沿用前 {h} 日波動」的 {naive:.1f}% 好一點,"
                f"統計上不顯著(p = {pv:.2f},需 < {MAX_P_VALUE})")
    return ""


def sigma_for(ai: dict, last_date: str | None) -> float | None:
    """波動模型預測的日波動(對數報酬標準差);基準日落後超過 MAX_LAG_DAYS 個交易日或數值不合理就不採用。"""
    v = ai.get("vol") or {}
    d = _num(v.get("daily"))
    if d is None or not 0 < d < 0.2:
        return None
    if last_date and ai.get("base_date"):
        lag = _weekdays_between(ai["base_date"], last_date)
        if lag > MAX_LAG_DAYS:
            return None
        ai["_lag_days"] = lag
    return d


def load(data_dir: Path, now: datetime | None = None) -> tuple[dict | None, str]:
    """回傳 (AI 預測, 無法使用時的原因)。"""
    p = Path(data_dir) / FILE
    try:
        ai = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, "尚未產生 AI 預測"
    except (OSError, ValueError) as exc:
        return None, f"AI 預測檔無法讀取:{exc}"
    try:
        if ai.get("schema") != 1 or ai.get("symbol") != SYMBOL:
            return None, "AI 預測檔格式不符"
        gen = datetime.fromisoformat(ai["generated_at"])
        if gen.tzinfo is None:
            gen = gen.replace(tzinfo=timezone.utc)
        prices = {r["date"]: float(r["price"]) for r in ai["path"]}
        if not prices or min(prices.values()) <= 0:
            return None, "AI 預測檔沒有有效的價格"
    except (KeyError, TypeError, ValueError) as exc:
        return None, f"AI 預測檔格式不符:{exc}"
    age = ((now or datetime.now(timezone.utc)) - gen).total_seconds() / 86400
    if age > MAX_AGE_DAYS:
        return None, f"AI 預測已過期({gen.astimezone(timezone.utc):%Y-%m-%d} 產生,超過 {MAX_AGE_DAYS} 天)"
    issue = hit_rate_issue(ai)
    if issue:
        return None, issue
    ai["_prices"] = prices
    return ai, ""


MAX_WEEK_MOVE = 0.21      # AI 第 5 個交易日的漲跌超過 ±21%(約白銀一週波動的 3 倍)就視為離譜,不採用
WEEK_DAYS = 5


def week_move_issue(center: dict[str, float], base_price: float) -> str:
    """AI 中心線第 WEEK_DAYS 個交易日(不足則最後一天)相對基準價的漲跌超過 MAX_WEEK_MOVE 時回傳原因。"""
    if not center or not base_price or base_price <= 0:
        return ""
    days = sorted(center)
    day = days[min(WEEK_DAYS, len(days)) - 1]
    move = center[day] / base_price - 1
    if abs(move) <= MAX_WEEK_MOVE:
        return ""
    return (f"AI 預測一週後({day}){move * 100:+.1f}%,超過 ±{MAX_WEEK_MOVE * 100:.0f}% 的合理範圍"
            "(約白銀一週波動的 3 倍)")


MAX_LAG_DAYS = 2          # AI 預測的基準日最多落後最新日 K 幾個交易日仍採用


def _weekdays_between(a: str, b: str) -> int:
    """a 之後到 b(含)之間的美國交易日數(跳過週末與休市日);b 不晚於 a 時為 0。"""
    from datetime import date

    from .market_days import trading_days_between

    return trading_days_between(date.fromisoformat(a), date.fromisoformat(b))


def center_for(ai: dict, days: list[str], last_date: str | None = None, base_price: float | None = None) -> dict[str, float] | None:
    """把 AI 預測換成本週(``days``)的中心線。

    AI 預測的是「基準日收盤之後第 1…N 個交易日」;但新一個交易時段開盤後,Yahoo 的日 K 就多出
    當天,頁面的一週會比 AI 晚一天。所以改用相對漲跌:AI 第 k 天的預測價 ÷ AI 基準價,乘上目前的
    基準價(``base_price``,最新日 K 收盤),套到本週第 k 天。基準日落後超過 MAX_LAG_DAYS 個交易日
    就不採用。沒有 base_price / last_date 時,只用日期完全相同的那幾天(舊行為)。
    """
    path = sorted(ai["_prices"].items())
    ai_base = ai.get("base_price")
    ai_date = ai.get("base_date")
    if base_price and last_date and ai_base and ai_date and float(ai_base) > 0:
        lag = _weekdays_between(ai_date, last_date)
        if lag > MAX_LAG_DAYS:
            return None
        ratios = [p / float(ai_base) for _, p in path]
        c = {d: base_price * r for d, r in zip(days, ratios)}
        ai["_lag_days"] = lag
        return c if len(c) >= MIN_DAYS_COVERED and days[-1] in c else None
    c = {d: ai["_prices"][d] for d in days if d in ai["_prices"]}
    return c if len(c) >= MIN_DAYS_COVERED and days[-1] in c else None


# Measured coverage of the page's 80% band when its width comes from the AI volatility and is widened by past
# misses (forecast.vol_scales). Champion settings retrained on earlier data for each rolling block, 3 seeds,
# scored 2024-01 to 2026-12. Without the widening it was 67% (5 days) and 72% (20 days).
# Valid only for the champion it was measured on; any other model shows as not backtested.
BAND_BACKTEST = {"trained_at": "2026-12-20T16:29:35+00:00", "years": 3, "coverage80": {"5": 83, "20": 80}}

HISTORY_FILE = "silver_ai_vol_history.json"   # base date -> daily volatility forecast, for the calibration
HISTORY_KEEP = 600


def _read_history(data_dir: Path) -> dict:
    try:
        h = json.loads((Path(data_dir) / HISTORY_FILE).read_text(encoding="utf-8"))
        return h if isinstance(h.get("preds"), dict) else {}
    except (OSError, ValueError, AttributeError):
        return {}


def vol_history(data_dir: Path | None, ai: dict) -> dict[str, float] | None:
    """The champion's earlier volatility forecasts; None when the file belongs to another champion."""
    h = _read_history(data_dir) if data_dir else {}
    if not h or h.get("trained_at") != (ai.get("model") or {}).get("trained_at"):
        return None
    return {d: v for d, v in ((d, _num(v)) for d, v in h["preds"].items()) if v and v > 0}


def record_vol(data_dir: Path) -> str:
    """Add today's forecast to the history (run by the forecast workflow after each prediction)."""
    ai = json.loads((Path(data_dir) / FILE).read_text(encoding="utf-8"))
    if not is_vol(ai):
        return "not a volatility model: nothing recorded"
    daily, h = _num((ai.get("vol") or {}).get("daily")), _read_history(data_dir)
    if h.get("trained_at") != (ai.get("model") or {}).get("trained_at"):
        return "the champion changed: rebuild the history from its rolling backtest (band shown uncalibrated until then)"
    if not daily or daily <= 0 or not ai.get("base_date"):
        return "no valid forecast: nothing recorded"
    h["preds"][ai["base_date"]] = round(daily, 6)
    h["preds"] = dict(sorted(h["preds"].items())[-HISTORY_KEEP:])
    (Path(data_dir) / HISTORY_FILE).write_text(json.dumps(h, indent=0) + "\n", encoding="utf-8")
    return f"recorded {ai['base_date']}"


def model_info(ai: dict) -> dict:
    m = ai.get("model") or {}
    vol = is_vol(ai)
    return {
        # silver-ai-vol: the AI sets the width of the price bands; the centre line stays statistical
        "kind": "silver-ai-vol" if vol else "silver-ai",
        "name": "白銀 AI 波動模型" if vol else "白銀 AI 冠軍模型",
        "vol": ai.get("vol") if vol else None,
        "band_backtest": BAND_BACKTEST if vol and m.get("trained_at") == BAND_BACKTEST["trained_at"] else None,
        "app_url": ai.get("app_url"),
        "algorithm": m.get("algorithm"),
        "target": m.get("pred_target_name") or m.get("pred_target"),
        "lookback": m.get("lookback"),
        "n_factors": m.get("n_factors"),
        "holdout_da": m.get("holdout_da"),
        "holdout_n": m.get("holdout_n"),
        # 直接多日模型(method=direct)另附 T+H 方向命中率
        "method": m.get("method") or "recursive",
        "horizon": m.get("horizon"),
        # 直接輸出的天數;之後的天數是模型迭代延伸(舊檔沒有這欄 = 全部直接輸出)
        "direct_days": m.get("direct_days"),
        "holdout_da_h": m.get("holdout_da_h"),
        "holdout_n_h": m.get("holdout_n_h"),
        # 保留集裡實際上漲的比例(%);「永遠猜多數方向」的命中率 = max(up, 100 − up)
        "holdout_up": m.get("holdout_up"),
        "holdout_up_h": m.get("holdout_up_h"),
        # 滾動回測(晉升與頁面門檻的依據):da_h、n、n_eff、majority、p_value、horizon、folds
        "rolling": m.get("rolling"),
        # 這次資料來源失敗、以補位值代替的因子(模型有用到的)
        "placeholder_factors": m.get("placeholder_factors") or [],
        # frozen = 沿用模型訓練時存下的正規化範圍;refit = 舊模型沒存,用目前資料重新計算(會隨資料漂移)
        "scaling": m.get("scaling"),
        # 最新值超出訓練時範圍的因子(模型沒看過這種輸入)
        "out_of_range_factors": m.get("out_of_range_factors") or [],
        "drivers_horizon": ai.get("drivers_horizon") or 1,
        "trained_at": m.get("trained_at"),
        "source": m.get("source"),
        "generated_at": ai.get("generated_at"),
        "base_date": ai.get("base_date"),
        "drivers": ai.get("drivers") or [],
        # 本週中心線以相對漲跌套用;lag_days = AI 基準日落後最新日 K 的交易日數
        "lag_days": ai.get("_lag_days"),
    }


if __name__ == "__main__":     # python -m metal_alert.silver_ai <data dir>; standard library only
    import sys

    print(record_vol(Path(sys.argv[1] if len(sys.argv) > 1 else "data/metal_alert")))
