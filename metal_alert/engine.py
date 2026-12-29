"""One check cycle: fetch → analyse → detect alerts → save state and snapshot → notify."""

from __future__ import annotations

import json
import logging
import math
import time
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from target_news_agent.futures import CONTRACTS, followed_contract

from . import alerts as al
from . import silver_ai
from .config import Config
from .forecast import NY, VOL_HALF_LIFE, blend_sigma, forecast, long_run_sigma, next_weekdays
from .signals import analyse
from .yahoo import Bar, Fetcher, fetch_bars, http_fetch

log = logging.getLogger(__name__)


def _forecast(spec, daily, data_dir: Path | None) -> dict | None:
    """Price forecast; silver can use the silver AI champion.

    A price model (multi-day returns) replaces the centre line; a volatility model replaces the width of the
    price bands and leaves the centre line statistical. Either way, when the AI cannot be used the page falls
    back to the statistical model and says why.
    """
    if not daily:
        return None
    center, sigma, model, blend = None, None, None, None
    if spec.symbol == silver_ai.SYMBOL and data_dir is not None:
        ai, why = silver_ai.load(data_dir)
        if ai:
            last_date = datetime.fromtimestamp(daily[-1].ts, timezone.utc).astimezone(NY).date().isoformat()
            if silver_ai.is_vol(ai):
                sigma = silver_ai.sigma_for(ai, last_date)
                if sigma is not None:
                    # the AI's own horizon, then back to the long-run volatility
                    ai_days = int((ai.get("vol") or {}).get("horizon") or spec.forecast_days)
                    long_run = long_run_sigma([b.close for b in daily])
                    sigma = blend_sigma(sigma, ai_days, long_run, spec.forecast_days)
                    blend = {"ai_days": min(ai_days, spec.forecast_days), "half_life": VOL_HALF_LIFE,
                             "long_run_annual_pct": round(long_run * math.sqrt(252) * 100, 1) if long_run else None}
                if sigma is None:
                    why = (f"AI 波動預測的基準日({ai.get('base_date')})落後最新行情超過 {silver_ai.MAX_LAG_DAYS} "
                           "個交易日或數值不合理,可能尚未更新")
            else:
                center = silver_ai.center_for(ai, next_weekdays(daily[-1].ts, spec.forecast_days), last_date,
                                              daily[-1].close)
                if center is None:
                    why = (f"AI 預測的基準日({ai.get('base_date')})落後最新行情超過 {silver_ai.MAX_LAG_DAYS} 個交易日"
                           "或涵蓋天數不足,可能尚未更新")
                elif issue := silver_ai.week_move_issue(center, daily[-1].close):
                    center, why = None, issue
        if center or sigma:
            model = silver_ai.model_info(ai)
        else:
            model = {"kind": "stat", "fallback_reason": why}
            log.warning("silver AI forecast not used: %s", why)
    f = forecast(daily, center=center, horizon=spec.forecast_days, sigma=sigma,
                 vol_history=silver_ai.vol_history(data_dir, ai) if sigma else None,
                 ai_days=blend["ai_days"] if blend else 5)
    if f is not None and model:
        f["model"] = model
        if sigma and blend:
            f["vol_blend"] = blend
    return f


def previous_close(symbol: str, bars: list[Bar], daily: list[Bar], fetch: Fetcher) -> float | None:
    """Close of the session before the newest daily bar, from the contract the newest price belongs to.

    The daily history of ``SI=F`` style symbols is the expiring contract, about 1% away from the live
    price, so for those an unknown contract gives None (no daily change) rather than a false move.
    """
    if len(daily) < 2:
        return None
    if symbol not in CONTRACTS:
        return daily[-2].close
    found = followed_contract(symbol, {b.ts: b.close for b in bars}, "1h", "5d", fetch)
    if not found:
        log.warning("%s: contract unknown, daily change left out", symbol)
        return None
    own, _ = fetch_bars(found[0], "1d", "1mo", fetch, 1)
    day = lambda ts: datetime.fromtimestamp(ts, timezone.utc).astimezone(NY).date()
    before = [b.close for b in own if day(b.ts) == day(daily[-2].ts)]
    return before[-1] if before else None


def collect(cfg: Config, fetch: Fetcher = http_fetch, retries: int = 2,
            data_dir: Path | None = None) -> tuple[list[dict], list[str]]:
    metals, errors = [], []
    for spec in cfg.metals:
        try:
            bars, _ = fetch_bars(spec.symbol, cfg.bar_interval, cfg.history_range, fetch, retries)
            try:
                daily, _ = fetch_bars(spec.symbol, "1d", cfg.daily_range, fetch, retries)
            except Exception as exc:  # trend filter falls back to hourly data only
                log.warning("%s daily bars unavailable: %s", spec.symbol, exc)
                daily = []
            a = analyse(spec, bars, daily, cfg)
            try:
                prev = previous_close(spec.symbol, bars, daily, fetch)
            except Exception as exc:
                log.warning("%s daily change unavailable: %s", spec.symbol, exc)
                prev = None
            a["change_day"] = round((a["price"] / prev - 1) * 100, 2) if prev else None
            try:
                a["forecast"] = _forecast(spec, daily, data_dir)
            except Exception as exc:  # the alert itself does not depend on the forecast
                log.warning("%s forecast failed: %s", spec.symbol, exc)
                a["forecast"] = None
            log.info("%-4s %10.2f score %+6.1f %s", spec.code, a["price"], a["score"], a["level_name"])
            metals.append(a)
        except Exception as exc:
            log.error("%s (%s) failed: %s", spec.name, spec.symbol, exc)
            errors.append(f"{spec.name}({spec.symbol})資料取得失敗:{exc}")
    return metals, errors


def run_once(cfg: Config, data_dir: Path, fetch: Fetcher = http_fetch, notify: bool = True,
             now: int | None = None, env: dict | None = None, retries: int = 2, record: bool = True) -> dict:
    """Run a check and return the snapshot written to ``data_dir/latest.json``.

    ``record=False`` only computes the snapshot (for building the page elsewhere): state, the
    alert log and ``latest.json`` are left untouched, so no alert is consumed without being sent.
    """
    now = int(time.time()) if now is None else now
    metals, errors = collect(cfg, fetch, retries, data_dir)
    state_path, log_path = data_dir / "state.json", data_dir / "alerts.jsonl"
    new_alerts: list[dict] = []
    if metals and record:
        state = al.load_state(state_path)
        new_alerts, state = al.detect(metals, state, cfg, now)
        al.save_state(state_path, state)
    history = al.append_log(log_path, new_alerts) if new_alerts else al.read_log(log_path)
    snapshot = {
        "generated_at": now,
        "next_run": now + cfg.interval_minutes * 60,
        "interval_minutes": cfg.interval_minutes,
        "cooldown_hours": cfg.cooldown_hours,
        "tz": cfg.tz,
        "levels": cfg.levels,
        "metals": metals,
        "alerts": history[-100:],
        "new_alerts": new_alerts,
        "errors": errors,
    }
    if not record:
        return snapshot
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "latest.json").write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
    if new_alerts:
        tz = ZoneInfo(cfg.tz)
        texts = [al.format_text(a, datetime.fromtimestamp(a["ts"], tz).strftime("%m/%d %H:%M")) for a in new_alerts]
        for t in texts:
            log.warning("ALERT\n%s", t)
        if notify:
            used = al.notify(new_alerts, texts, env)
            log.info("notified via %s", ", ".join(used) or "(no channel configured)")
    return snapshot


def load_snapshot(data_dir: Path) -> dict | None:
    try:
        return json.loads((data_dir / "latest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
