"""Static page for the published site (``site/stocks/``): data embedded, works offline and behind protect."""

from __future__ import annotations

import json
from pathlib import Path

from .report import history

TEMPLATE = Path(__file__).with_name("template.html")


def _js(o) -> str:
    return json.dumps(o, ensure_ascii=False).replace("</", "<\\/")


def render_page(snapshot: dict | None, past: list[dict] | None = None) -> str:
    html = TEMPLATE.read_text(encoding="utf-8")
    return html.replace("/*__DATA__*/null", _js(snapshot), 1).replace("/*__HISTORY__*/[]", _js(past or []), 1)


def write_site(snapshot: dict | None, out_dir: Path, reports_dir: Path | None = None) -> Path:
    from target_news_agent.fabnav import fab_nav

    out_dir.mkdir(parents=True, exist_ok=True)
    past = history(reports_dir) if reports_dir and reports_dir.exists() else []
    page = out_dir / "index.html"
    html = render_page(snapshot, past).replace("</body>", fab_nav("stocks", "../") + "\n</body>", 1)
    page.write_text(html, encoding="utf-8")
    return page
