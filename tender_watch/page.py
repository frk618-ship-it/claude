"""Render the tender page (data embedded, so it also works encrypted and offline)."""

from __future__ import annotations

import json
from pathlib import Path

TEMPLATE = Path(__file__).with_name("template.html")


def render_page(report: dict) -> str:
    data = {k: v for k, v in report.items() if k != "records"}  # raw notices aren't shown
    js = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    return TEMPLATE.read_text(encoding="utf-8").replace("/*__DATA__*/null", js, 1)


def write_site(report: dict, out_dir: str | Path, nav: bool = True, root: str = "../") -> Path:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    html = render_page(report)
    if nav:
        from target_news_agent.fabnav import fab_nav

        html = html.replace("</body>", fab_nav("tenders", root) + "\n</body>", 1)
    page = out / "index.html"
    page.write_text(html, encoding="utf-8")
    return page
