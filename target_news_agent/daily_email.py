"""Daily digest email to the people who subscribed on the website.

Addresses live in a private Google Sheet behind an Apps Script (subscribe_backend/), never in this
public repository: SUBSCRIBE_URL is its web address and SUBSCRIBE_KEY the key that reads the list.
Each subscriber gets a separate message with a personal unsubscribe link. The backend remembers who
has received an issue, so running this again the same day only reaches those not mailed yet.
"""

from __future__ import annotations

import json
import logging
import urllib.parse
import urllib.request
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr
from typing import Callable

from .config import Config
from .site import item_kind, pick_events, short_name, source_name, why
from .translate import to_traditional
from .weekly import _e

log = logging.getLogger(__name__)
MAX_STORIES = 10
MIN_IMPORTANCE = 3


def call(url: str, data: dict, timeout: float = 60) -> dict:
    req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode())
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        out = json.loads(resp.read())
    if not out.get("ok"):
        raise RuntimeError(f"subscriber list refused the request: {out.get('error') or 'unknown error'}")
    return out


def ready(report: dict) -> bool:
    """Only a report with Claude's overview is mailed; the raw collection of the morning is not."""
    return (report.get("digest") or {}).get("source") == "claude" and bool(report["digest"].get("overview"))


def stories(report: dict, config: Config) -> list[dict]:
    items = [{**it, "kind": item_kind(it)} for it in report.get("items") or []]
    events = [e for e in pick_events(items, config)
              if (e.get("importance") or 0) >= MIN_IMPORTANCE and e.get("summary")]
    return sorted(events, key=lambda e: -(e.get("importance") or 0))[:MAX_STORIES]


def _title(ev: dict) -> str:
    return ev.get("title_zh") or to_traditional(ev.get("title") or "")


def _link(ev: dict) -> str:
    return ev["link"] if str(ev.get("link") or "").startswith(("https://", "http://")) else ""


def subject(day: str) -> str:
    return f"【靶材產業每日摘要】{day.replace('-', '/')}"


def render_text(report: dict, picked: list[dict], day: str, page: str, unsubscribe: str) -> str:
    d = report["digest"]
    lines = [f"靶材產業每日摘要 {day}", "", d["overview"], ""]
    if page:
        lines += [f"完整報告(需網站密碼):{page}", ""]
    if d.get("key_trends"):
        lines += ["■ 關鍵趨勢", *(f"・{t}" for t in d["key_trends"]), ""]
    if picked:
        lines.append("■ 重點新聞")
        for ev in picked:
            lines += [f"・{_title(ev)}", f"  {ev['summary']}"] + ([f"  {_link(ev)}"] if _link(ev) else [])
        lines.append("")
    if d.get("watch_points"):
        lines += ["■ 觀察重點", *(f"・{t}" for t in d["watch_points"]), ""]
    if report.get("metals"):
        lines.append("■ 貴金屬")
        for m in report["metals"]:
            ch = "" if m.get("change_pct") is None else f"({m['change_pct']:+.2f}%)"
            lines.append(f"・{m['name']} {m['price']:,.2f} {m['unit']}{ch} {m['date']}")
        lines.append("")
    return "\n".join(lines + ["摘要由 AI 依公開新聞改寫整理,不構成投資建議。", f"取消訂閱:{unsubscribe}"])


def render_html(report: dict, picked: list[dict], day: str, page: str, unsubscribe: str) -> str:
    """Inline styles only (mail clients drop <style>); colours follow the weekly report email."""
    navy, muted, line, orange = "#173c66", "#4d4e4f", "#dfe1e5", "#b35a10"
    d = report["digest"]

    def h2(t: str) -> str:
        return f'<h2 style="font-size:17px;margin:24px 0 4px;color:{navy}">{t}</h2>'

    def ul(rows: list[str]) -> str:
        return '<ul style="padding-left:20px;margin:0">' + "".join(f'<li style="margin:4px 0">{_e(r)}</li>' for r in rows) + "</ul>"

    news = []
    for ev in picked:
        title = f'<a href="{_e(_link(ev))}" style="color:{navy};font-weight:600;text-decoration:none">{_e(_title(ev))}</a>' if _link(ev) else f"<strong>{_e(_title(ev))}</strong>"
        who = "、".join(dict.fromkeys(short_name(x) for x in ev.get("ev_entities") or ev.get("entities") or []))
        reason = why(ev)
        news.append(f'<div style="padding:10px 0;border-bottom:1px solid {line}"><div style="font-size:12px;color:{muted}">{"★" * ev["importance"]} {_e(who)} {_e(source_name(ev.get("source")))}</div>{title}'
                    + (f'<div style="font-size:13px;color:{orange};font-weight:600">{_e(reason)}</div>' if reason else "")
                    + f'<div style="font-size:14px;color:{muted};margin-top:4px">{_e(ev["summary"])}</div></div>')
    metals = ""
    for m in report.get("metals") or []:
        ch = m.get("change_pct")
        color = "#c62f2f" if ch and ch > 0 else "#006300" if ch and ch < 0 else muted
        metals += (f'<tr><td style="padding:6px 0;border-bottom:1px solid {line}">{_e(m["name"])}</td>'
                   f'<td style="padding:6px 10px;border-bottom:1px solid {line};text-align:right">{m["price"]:,.2f}</td>'
                   f'<td style="padding:6px 0;border-bottom:1px solid {line};text-align:right;color:{color};font-weight:600">{"—" if ch is None else f"{ch:+.2f}%"}</td></tr>')
    button = (f'<p style="margin:20px 0"><a href="{_e(page)}" style="background:{navy};color:#fff;padding:10px 18px;border-radius:6px;text-decoration:none;font-weight:600">開啟完整報告</a>'
              f' <span style="font-size:12px;color:{muted}">需輸入網站密碼</span></p>' if page else "")
    metal_day = _e(report["metals"][0]["date"]) if report.get("metals") else ""
    return f"""<!doctype html><html lang="zh-Hant"><body style="margin:0;background:#f3f4f6">
<div style="max-width:680px;margin:0 auto;background:#fbfcfd;padding:24px;font-family:'Noto Sans TC','PingFang TC','Microsoft JhengHei',Arial,sans-serif;color:#131415;line-height:1.65">
<div style="border-top:4px solid {navy};padding-top:12px;font-size:13px;color:{muted}">{_e(day.replace("-", "/"))}</div>
<h1 style="font-size:22px;margin:6px 0 8px">靶材產業每日摘要</h1>
<p style="margin:0">{_e(d["overview"])}</p>{button}
{h2("關鍵趨勢") + ul(d["key_trends"]) if d.get("key_trends") else ""}
{h2("重點新聞") + "".join(news) if news else ""}
{h2("觀察重點") + ul(d["watch_points"]) if d.get("watch_points") else ""}
{h2(f"貴金屬結算價(USD/oz,{metal_day})") + f'<table style="border-collapse:collapse;width:100%;font-size:14px">{metals}</table>' if metals else ""}
<p style="font-size:12px;color:{muted};margin-top:28px">摘要由 AI 依公開新聞改寫整理,不構成投資建議。您收到這封信是因為曾在網站訂閱並完成確認。<a href="{_e(unsubscribe)}" style="color:{muted}">取消訂閱</a></p>
</div></body></html>"""


def build_message(env, to: str, token: str, report: dict, picked: list[dict], day: str, page: str) -> EmailMessage:
    from metal_alert.alerts import resolve_sender

    base = env["SUBSCRIBE_URL"].strip()
    link = f"{base}?a=unsubscribe&t={token}"
    sender = resolve_sender(env)
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject(day), sender, to
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid("daily-digest", domain=(parseaddr(sender)[1] or sender).rpartition("@")[2] or None)
    msg["Content-Language"] = "zh-TW"
    msg["List-Unsubscribe"] = f"<{base}?action=unsubscribe&t={token}>"
    msg["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
    msg.set_content(render_text(report, picked, day, page, link))
    msg.add_alternative(render_html(report, picked, day, page, link), subtype="html")
    return msg


def send(report: dict, config: Config, day: str, env, page: str = "", api: Callable[[str, dict], dict] = call,
         deliver: Callable | None = None) -> tuple[int, int]:
    """Mail the issue to everyone who has not had it; returns (sent, failed). Addresses are never logged."""
    if deliver is None:
        from metal_alert.alerts import _deliver as deliver
    url, key = env["SUBSCRIBE_URL"].strip(), env["SUBSCRIBE_KEY"].strip()
    people = api(url, {"action": "list", "key": key, "issue": day})["subscribers"]
    picked, done, failed = stories(report, config), [], 0
    try:
        for n, person in enumerate(people, start=1):
            try:
                deliver(env, build_message(env, person["email"], person["token"], report, picked, day, page))
                done.append(person["token"])
            except Exception as exc:  # one bad address must not stop the others
                failed += 1
                log.error("subscriber %d of %d not mailed: %s", n, len(people), type(exc).__name__)
    finally:
        if done:
            api(url, {"action": "sent", "key": key, "issue": day, "tokens": ",".join(done)})
    return len(done), failed
