"""白銀的一週預測改用「白銀 AI 冠軍模型」(https://silver-ai.streamlit.app/)。

每個交易日美東收盤後,「白銀 AI 預測」workflow 會從私人備份 repo 還原 App 的冠軍模型、
抓最新行情、只做預測(不訓練),把未來 3 個交易日的逐日預測寫到 ``data/metal_alert/silver_ai.json``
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
MIN_HIT_PCT = 50.0        # 冠軍模型的方向命中率(直接多日模型看 T+H)至少要達到這個值
MIN_HOLDOUT_N = 20        # 命中率至少要有這麼多筆保留集樣本才算數


def hit_rate_issue(ai: dict) -> str:
    """AI 預測不該採用時回傳原因;可以採用時回傳空字串。

    命中率是匯出時「這次載入的模型」在最新資料最後 15% 上的成績(永遠在訓練段之後,屬於樣本外)。
    沒有命中率、樣本太少、不是冠軍模型,或沒有贏過「永遠猜多數方向」(保留集裡上漲與下跌較多的那一邊),
    都不採用(寧可退回統計模型)。
    """
    m = ai.get("model") or {}
    name = m.get("algorithm") or "冠軍模型"
    if m.get("champion") is False:
        return f"冠軍模型讀取失敗,目前的 {name} 沒有通過晉升裁決"
    direct = (m.get("method") or "recursive") == "direct"
    da, n, up = ((m.get("holdout_da_h"), m.get("holdout_n_h"), m.get("holdout_up_h")) if direct
                 else (m.get("holdout_da"), m.get("holdout_n"), m.get("holdout_up")))
    what = f" T+{m.get('horizon') or 5} 方向命中率" if direct else "方向命中率"
    try:
        da = float(da)
    except (TypeError, ValueError):
        return f"{name} 沒有{what}資料,無法確認比猜測準"
    try:
        n = int(n)
    except (TypeError, ValueError):
        n = 0
    if n < MIN_HOLDOUT_N:
        return f"{name} 的{what}只有 {n} 筆保留集樣本(需 {MIN_HOLDOUT_N} 筆),不足以判斷"
    if da < MIN_HIT_PCT:
        return f"目前冠軍模型 {name} 的{what} {da:.1f}% 低於 {MIN_HIT_PCT:.0f}%,不比猜測準"
    try:
        base = max(float(up), 100 - float(up))
    except (TypeError, ValueError):
        return ""
    if da <= base:
        side = "上漲" if float(up) >= 50 else "下跌"
        return (f"目前冠軍模型 {name} 的{what} {da:.1f}% 沒有贏過「永遠猜{side}」的 {base:.1f}%"
                f"(保留集 {n} 筆)")
    return ""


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


MAX_LAG_DAYS = 2          # AI 預測的基準日最多落後最新日 K 幾個交易日仍採用


def _weekdays_between(a: str, b: str) -> int:
    """a 之後到 b(含)之間的平日數;b 不晚於 a 時為 0。"""
    from datetime import date, timedelta

    d, end, n = date.fromisoformat(a), date.fromisoformat(b), 0
    while d < end:
        d += timedelta(days=1)
        n += d.weekday() < 5
    return n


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


def model_info(ai: dict) -> dict:
    m = ai.get("model") or {}
    return {
        "kind": "silver-ai",
        "name": "白銀 AI 冠軍模型",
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
        "holdout_da_h": m.get("holdout_da_h"),
        "holdout_n_h": m.get("holdout_n_h"),
        # 保留集裡實際上漲的比例(%);「永遠猜多數方向」的命中率 = max(up, 100 − up)
        "holdout_up": m.get("holdout_up"),
        "holdout_up_h": m.get("holdout_up_h"),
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
