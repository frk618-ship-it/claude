"""Command line: ``python -m stock_screener run | site | explain``."""

from __future__ import annotations

import argparse
import logging
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .config import Config, load_config
from .data import Source, load_fundamentals
from .report import build_snapshot, load_latest, write_reports
from .scoring import screen_market

log = logging.getLogger("stock_screener")
TZ = ZoneInfo("Asia/Taipei")


def run_screen(cfg: Config, source: Source, market_keys: list[str], cache_path: Path | None,
               today=None) -> list[dict]:
    markets = [cfg.markets[k] for k in market_keys]
    symbols = [s for m in markets for s in m.stocks] + [m.benchmark for m in markets if m.benchmark]
    prices = source.history(symbols, cfg.history)
    infos = load_fundamentals([s for m in markets for s in m.stocks], source, cache_path,
                              cfg.fundamentals_max_age_days, today)
    return [screen_market(m, prices, infos, cfg) for m in markets]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="stock_screener", description="台股 / 美股績優股選股:技術指標 + 財務指標")
    p.add_argument("-c", "--config", default="config/stock_screener.yaml")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="command", required=True)

    r = sub.add_parser("run", help="抓資料、評分、選股,輸出報告")
    r.add_argument("-m", "--market", nargs="+", help="只跑這些市場(tw / us),預設全部")
    r.add_argument("-o", "--out", default="reports/stocks", help="報告資料夾")
    r.add_argument("--data-dir", default="data/stock_screener", help="財務資料快取資料夾")
    r.add_argument("--no-llm", action="store_true", help="不呼叫 Claude 撰寫點評")
    r.add_argument("--model", help="Claude 模型 ID(預設 claude-opus-5-5 或 STOCK_SCREENER_MODEL)")
    r.add_argument("--site", help="同時輸出網頁到此資料夾,例如 site/stocks")

    s = sub.add_parser("site", help="用最近一次的結果產生靜態網頁")
    s.add_argument("-i", "--input", default="reports/stocks")
    s.add_argument("-o", "--out", default="site/stocks")

    e = sub.add_parser("explain", help="顯示單一股票在最近一次結果中的評分細節")
    e.add_argument("symbol")
    e.add_argument("-i", "--input", default="reports/stocks")

    args = p.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(levelname)s %(name)s: %(message)s")
    for noisy in ("yfinance", "peewee", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING if args.verbose else logging.CRITICAL)

    if args.command == "run":
        cfg = load_config(args.config)
        keys = args.market or list(cfg.markets)
        unknown = [k for k in keys if k not in cfg.markets]
        if unknown:
            p.error(f"未知的市場:{', '.join(unknown)}(可用:{', '.join(cfg.markets)})")
        from .data import YahooSource

        today = datetime.now(TZ).date()
        markets = run_screen(cfg, YahooSource(), keys, Path(args.data_dir) / "fundamentals.json", today)
        commentary = None
        if not args.no_llm and os.environ.get("ANTHROPIC_API_KEY"):
            from .commentary import write_commentary

            commentary = write_commentary(markets, model=args.model)
        elif not args.no_llm:
            log.info("未設定 ANTHROPIC_API_KEY,略過 Claude 點評")
        snap = build_snapshot(markets, cfg, today.isoformat(), commentary)
        js, md = write_reports(snap, Path(args.out))
        if args.site:
            from .page import write_site

            write_site(snap, Path(args.site), Path(args.out))
        _summary(snap)
        print(f"\n報告:{md}\n資料:{js}")
        return 0 if any(m["rows"] and any(r["score"] is not None for r in m["rows"]) for m in snap["markets"]) else 1

    if args.command == "site":
        from .page import write_site

        snap = load_latest(Path(args.input))
        page = write_site(snap, Path(args.out), Path(args.input))
        print(f"網頁:{page}" + ("" if snap else "(尚無選股結果,輸出佔位頁)"))
        return 0

    if args.command == "explain":
        snap = load_latest(Path(args.input))
        if not snap:
            print("尚無選股結果,請先執行 run")
            return 1
        for m in snap["markets"]:
            for row in m["rows"]:
                if row["symbol"].upper() == args.symbol.upper():
                    _explain(row)
                    return 0
        print(f"找不到 {args.symbol}")
        return 1
    return 2


def _summary(snap: dict) -> None:
    for m in snap["markets"]:
        rows = {r["symbol"]: r for r in m["rows"]}
        print(f"\n== {m['name']} 精選 {len(m['picks'])} 檔(共評分 {len(m['rows'])} 檔)")
        for i, sym in enumerate(m["picks"], 1):
            r = rows[sym]
            print(f"{i:>2}. {sym:<10} {r['name']:<12} 綜合 {r['score']:>5.1f}  技術 {r['technical']['score']:>5.1f}  "
                  f"財務 {r['fundamental']['score']:>5.1f}  {'、'.join(r['technical']['signals'])}")


def _explain(row: dict) -> None:
    print(f"{row['symbol']} {row['name']}({row['sector']} / {row['industry']})")
    print(f"排名 #{row['rank']}  綜合 {row['score']}  {'★ 精選' if row['pick'] else ''}")
    if row["excluded"]:
        print("未通過:" + "、".join(row["excluded"]))
    for label, sec in (("技術面", row["technical"]), ("財務面", row["fundamental"])):
        print(f"\n{label} {sec['score']}(資料涵蓋 {sec['coverage']:.0%})")
        for k, v in sec["parts"].items():
            print(f"  {k:<16} {'—' if v is None else f'{v * 100:5.0f}'}")
        print("  原始數值:" + ", ".join(f"{k}={v}" for k, v in sec["metrics"].items() if v is not None))
    if row["technical"]["signals"]:
        print("\n訊號:" + "、".join(row["technical"]["signals"]))
