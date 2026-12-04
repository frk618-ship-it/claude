"""Snapshot (JSON) and Markdown report for one screening run."""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path

DISCLAIMER = "本報告由程式依公開資料與固定規則自動產生,僅供研究參考,不構成任何投資建議。"


def _clean(o):
    if isinstance(o, float):
        return None if math.isnan(o) or math.isinf(o) else round(o, 4)
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_clean(v) for v in o]
    return o


def build_snapshot(markets: list[dict], cfg, run_date: str, commentary: dict | None = None) -> dict:
    return _clean({
        "date": run_date,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "settings": {"top_n": cfg.top_n, "min_score": cfg.min_score,
                     "weights": {"technical": cfg.w_technical, "fundamental": cfg.w_fundamental},
                     "filters": cfg.filters},
        "markets": markets,
        "commentary": commentary,
    })


def _pct(v, digits: int = 1) -> str:
    return "—" if v is None else f"{v * 100:+.{digits}f}%"


def _pct_plain(v, digits: int = 1) -> str:
    return "—" if v is None else f"{v * 100:.{digits}f}%"


def _num(v, digits: int = 1) -> str:
    return "—" if v is None else f"{v:,.{digits}f}"


def render_markdown(snap: dict) -> str:
    c = snap.get("commentary") or {}
    s = snap["settings"]
    lines = [
        f"# 台股 / 美股績優股精選 {snap['date']}",
        "",
        f"綜合分數 = 技術面 × {s['weights']['technical']:g} + 財務面 × {s['weights']['fundamental']:g};"
        f"須通過必要條件且綜合分數 ≥ {s['min_score']:g},每個市場取前 {s['top_n']} 檔。",
        "",
    ]
    for m in snap["markets"]:
        rows = {r["symbol"]: r for r in m["rows"]}
        lines += [f"## {m['name']}", ""]
        if m.get("benchmark_ret_3m") is not None:
            lines += [f"大盤({m['benchmark']})近 3 個月 {_pct(m['benchmark_ret_3m'])}", ""]
        if (c.get("markets") or {}).get(m["key"]):
            lines += [f"> {c['markets'][m['key']]}", ""]
        if not m["picks"]:
            lines += ["本次沒有股票同時通過必要條件與分數門檻。", ""]
        else:
            lines += [
                "| # | 代號 | 名稱 | 綜合 | 技術 | 財務 | 股價 | 6 個月 | ROE | 營收年增 | 本益比 | 殖利率 | 訊號 |",
                "|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|",
            ]
            for i, sym in enumerate(m["picks"], 1):
                r = rows[sym]
                t, f = r["technical"]["metrics"], r["fundamental"]["metrics"]
                lines.append(
                    f"| {i} | {sym} | {r['name']} | **{_num(r['score'])}** | {_num(r['technical']['score'])} | "
                    f"{_num(r['fundamental']['score'])} | {_num(t.get('price'), 2)} | {_pct(t.get('ret_6m'))} | "
                    f"{_pct_plain(f.get('roe'))} | {_pct(f.get('revenue_growth'))} | {_num(f.get('pe'))} | "
                    f"{_pct_plain(f.get('dividend_yield'), 2)} | {'、'.join(r['technical']['signals']) or '—'} |"
                )
            lines.append("")
            notes = [(sym, (c.get("picks") or {}).get(sym)) for sym in m["picks"]]
            if any(n for _, n in notes):
                lines += ["**AI 點評**", ""]
                lines += [f"- **{sym} {rows[sym]['name']}**:{n}" for sym, n in notes if n]
                lines.append("")
        near = [r for r in m["rows"] if not r["pick"] and r["score"] is not None][:5]
        if near:
            lines += ["<details><summary>未入選的高分股(前 5)</summary>", ""]
            for r in near:
                why = "、".join(r["excluded"]) or f"綜合分數未達門檻或名額已滿"
                lines.append(f"- {r['symbol']} {r['name']}:{_num(r['score'])} 分 — {why}")
            lines += ["", "</details>", ""]
    lines += ["---", "", f"*{DISCLAIMER}*", ""]
    return "\n".join(lines)


def write_reports(snap: dict, out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    js = out_dir / f"{snap['date']}.json"
    md = out_dir / f"{snap['date']}.md"
    text = json.dumps(snap, ensure_ascii=False, indent=1)
    js.write_text(text, encoding="utf-8")
    (out_dir / "latest.json").write_text(text, encoding="utf-8")
    md.write_text(render_markdown(snap), encoding="utf-8")
    return js, md


def load_latest(out_dir: Path) -> dict | None:
    p = out_dir / "latest.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def history(out_dir: Path, limit: int = 30) -> list[dict]:
    """Past runs' picks, newest first: ``[{"date", "picks": {market: [symbols]}}]``."""
    out = []
    for p in sorted(out_dir.glob("????-??-??.json"), reverse=True)[:limit]:
        try:
            snap = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            continue
        out.append({"date": snap["date"], "picks": {m["key"]: m["picks"] for m in snap["markets"]}})
    return out
