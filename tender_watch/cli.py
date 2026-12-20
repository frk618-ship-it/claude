"""python -m tender_watch fetch | site"""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path

from .fetch import Client, load_config, run
from .page import write_site

DEFAULT_OUT = "reports/tenders/tenders.json"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="tender_watch", description="政府採購標案追蹤(靶材、純鈦、鈦合金、鎳基合金、白銀)")
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch", help="依標案名稱搜尋關鍵字,整理成 reports/tenders/tenders.json")
    f.add_argument("-c", "--config", default="config/tenders.yaml")
    f.add_argument("-o", "--out", default=DEFAULT_OUT)
    f.add_argument("--years", type=int, help="只保留最近 N 年(預設看設定檔)")
    f.add_argument("--offline", action="store_true", help="不連網,只用已存的公告依新設定重新整理")
    f.add_argument("--pause", type=float, default=2.0, help="每次請求間隔秒數")
    sv = sub.add_parser("silver", help="中央造幣廠白銀:每公斤單價、溢價與招標中案件的試算(用最近一次台北 13:00 國際盤價)")
    sv.add_argument("-i", "--input", default=DEFAULT_OUT)
    sv.add_argument("--write", action="store_true", help="把結果寫回 JSON(網頁會用)")
    s = sub.add_parser("site", help="產生網頁 <out>/index.html")
    s.add_argument("-i", "--input", default=DEFAULT_OUT)
    s.add_argument("-o", "--out", default="site/tenders")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(levelname)s %(message)s")

    if args.cmd == "fetch":
        cfg = load_config(args.config)
        if args.years:
            cfg.years = args.years
        client = Client(pause=args.pause)
        rep = run(cfg, args.out, client, search=not args.offline)
        if cfg.details and not args.offline:
            from .details import fetch_details

            got = fetch_details(rep, cfg.details, Path(args.out).parent / "details", client)
            print(f"公告明細:更新 {len(got)} 案")
        from .prices import mint_silver, summary_lines

        rep["mint_silver"] = mint_silver(rep, Path(args.out).parent / "details")
        Path(args.out).write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
        print("\n".join(summary_lines(rep["mint_silver"])))
        for c in rep["summary"]["categories"]:
            print(f"{c['label']}: {c['count']} 案(招標中 {c['open']}、已決標 {c['awarded']})")
        if rep["failed_keywords"]:
            print("失敗的關鍵字:", "、".join(rep["failed_keywords"]))
        # every keyword failing means the API refused us: fail the job instead of publishing nothing new
        return 1 if not args.offline and len(rep["failed_keywords"]) == sum(len(c.keywords) for c in cfg.categories) else 0

    if args.cmd == "silver":
        from .prices import mint_silver, summary_lines

        src = Path(args.input)
        rep = json.loads(src.read_text(encoding="utf-8"))
        rep["mint_silver"] = mint_silver(rep, src.parent / "details")
        print("\n".join(summary_lines(rep["mint_silver"])) or "沒有中央造幣廠白銀標案")
        if args.write:
            src.write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
        return 0

    src = Path(args.input)
    if not src.exists():
        print(f"沒有 {src},略過")
        return 0
    page = write_site(json.loads(src.read_text(encoding="utf-8")), args.out)
    print(page)
    return 0
