"""Optional Claude commentary: a short view per market and one-line reasoning per pick.

Runs only when ``ANTHROPIC_API_KEY`` is set (and ``--no-llm`` is not given); any API failure
leaves the report without commentary instead of failing the run.
"""

from __future__ import annotations

import json
import logging
import os

from pydantic import BaseModel

log = logging.getLogger(__name__)

DEFAULT_MODEL = "claude-opus-5-5"

SYSTEM = """你是資深的股票研究員,為台灣讀者用繁體中文撰寫選股評論。
輸入是規則式選股器的結果:每檔股票有綜合分數、技術面分數與財務面分數,以及原始指標
(報酬率、均線、RSI、KD、MACD、ROE、毛利率、營益率、營收/盈餘年增率、本益比、殖利率、負債比等;
比率以小數表示,例如 0.25 = 25%;debt_to_equity 單位為 %)。

規則:
- 只根據輸入的數據評論,不要編造新聞、目標價、法人動向或數據中沒有的事實。
- 每檔精選股的 comment 用 1–2 句(60 字內)說明入選的關鍵優勢,並點出一個需要留意的風險(例如本益比偏高、RSI 過熱、成長放緩)。
- 每個市場的 summary 用 2–4 句總結這次精選股的共同特徵(產業集中度、技術面強弱、評價水準)。
- 不要給出買賣建議或保證報酬的字眼。"""


class PickComment(BaseModel):
    symbol: str
    comment: str


class MarketView(BaseModel):
    market: str
    summary: str


class Commentary(BaseModel):
    markets: list[MarketView]
    picks: list[PickComment]


def _brief(row: dict) -> dict:
    t, f = row["technical"], row["fundamental"]
    keep_t = ("price", "ret_1m", "ret_3m", "ret_6m", "rel_3m", "rsi", "k", "d", "off_52w_high", "vol_ratio")
    keep_f = ("roe", "gross_margin", "operating_margin", "revenue_growth", "earnings_growth",
              "pe", "peg", "dividend_yield", "debt_to_equity", "fcf_yield")
    rnd = lambda v: round(v, 4) if isinstance(v, float) else v  # noqa: E731
    return {
        "symbol": row["symbol"], "name": row["name"], "sector": row["sector"], "industry": row["industry"],
        "score": row["score"], "technical_score": t["score"], "fundamental_score": f["score"],
        "signals": t["signals"],
        "technical": {k: rnd(t["metrics"].get(k)) for k in keep_t},
        "fundamental": {k: rnd(f["metrics"].get(k)) for k in keep_f},
    }


def build_prompt(markets: list[dict]) -> str:
    payload = [
        {"market": m["key"], "name": m["name"], "benchmark_ret_3m": m.get("benchmark_ret_3m"),
         "picks": [_brief(r) for r in m["rows"] if r["pick"]]}
        for m in markets
    ]
    return ("<screen>\n" + json.dumps(payload, ensure_ascii=False, indent=1) + "\n</screen>\n\n"
            "請為每個市場寫 summary(market 欄位填市場代碼),並為每檔精選股寫 comment(symbol 欄位填股票代號)。")


def write_commentary(markets: list[dict], model: str | None = None, client=None) -> dict | None:
    """Returns ``{"model", "markets": {key: summary}, "picks": {symbol: comment}}`` or None."""
    if not any(m["picks"] for m in markets):
        return None
    import anthropic

    client = client or anthropic.Anthropic()
    model = model or os.environ.get("STOCK_SCREENER_MODEL", DEFAULT_MODEL)
    try:
        resp = client.beta.messages.parse(
            model=model,
            max_tokens=8000,
            system=SYSTEM,
            messages=[{"role": "user", "content": build_prompt(markets)}],
            output_config={"effort": "medium"},
            output_format=Commentary,
            # Server-side fallback: if a request is declined, the API retries it on a fallback model.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
    except anthropic.APIError as exc:
        log.warning("Claude commentary failed: %s", exc)
        return None
    if resp.stop_reason in ("refusal", "max_tokens") or resp.parsed_output is None:
        log.warning("Claude commentary skipped (stop_reason=%s)", resp.stop_reason)
        return None
    out = resp.parsed_output
    return {
        "model": model,
        "markets": {m.market: m.summary.strip() for m in out.markets},
        "picks": {p.symbol: p.comment.strip() for p in out.picks},
    }
