import json
import shutil
import subprocess
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from conftest import CONFIG, FIXTURES, ROOT

from target_news_agent import daily_email as dm
from target_news_agent.cli import main
from target_news_agent.config import load_config
from target_news_agent.site import subscribe_button, subscribe_dialog

URL = "https://script.google.com/macros/s/abc/exec"
ENV = {"SUBSCRIBE_URL": URL, "SUBSCRIBE_KEY": "k", "SMTP_HOST": "smtp.x.com", "SMTP_USER": "news@x.com", "ALERT_EMAIL_FROM": "靶材新聞 <news@x.com>"}


def item(i, imp, summary="摘要內容", link="https://e.com/a"):
    return {"id": str(i), "title": f"<b>標題{i}</b>", "link": link, "source": "S", "published": "2026-12-23T00:00:00+00:00", "snippet": "",
            "entities": [], "categories": [], "importance": imp, "summary": summary, "score": 1}


def report(source="claude"):
    return {"digest": {"source": source, "overview": "今日總覽。", "key_trends": ["趨勢A"], "watch_points": ["觀察B"]},
            "items": [item(1, 4), item(2, 1, "低分新聞"), item(3, 3, link="javascript:alert(1)")],
            "metals": [{"name": "白銀", "code": "Ag", "price": 41.33, "prev": 42.31, "date": "2026-12-22", "unit": "USD/oz", "change_pct": -2.32}]}


def test_each_subscriber_gets_a_private_message_and_is_marked():
    calls, out = [], []

    def api(url, data):
        calls.append(data)
        return {"ok": True, "subscribers": [{"email": f"{n}@x.com", "token": n * 32} for n in "abc"]}

    def deliver(env, msg):
        if msg["To"] == "b@x.com":
            raise OSError("mailbox")
        out.append(msg)

    assert dm.send(report(), load_config(CONFIG), "2026-12-23", ENV, "https://s/news/2026-12-23.html", api, deliver) == (2, 1)
    assert [m["To"] for m in out] == ["a@x.com", "c@x.com"]
    assert calls[-1] == {"action": "sent", "key": "k", "issue": "2026-12-23", "tokens": "a" * 32 + "," + "c" * 32}   # b is retried next time
    m = out[0]
    body = m.get_body(("html",)).get_content()
    assert "a" * 32 in body and "c" * 32 not in body and "c@x.com" not in m.as_string()
    assert "今日總覽" in body and "&lt;b&gt;標題1" in body and "低分新聞" not in body and "javascript:" not in body
    assert m["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"


def test_nothing_is_sent_without_setup_or_claude_summary(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(dm, "send", lambda *a, **k: pytest.fail("must not send"))
    for k in ENV:
        monkeypatch.delenv(k, raising=False)
    args = ["daily-email", "-c", str(CONFIG), "-i", str(tmp_path)]
    assert main(args) == 0 and "not set" in capsys.readouterr().out
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    assert main(args) == 0                                                            # no report today
    day = datetime.now(ZoneInfo("Asia/Taipei")).date().isoformat()
    (tmp_path / f"{day}.json").write_text(json.dumps(report("auto")), encoding="utf-8")
    assert main(args) == 0 and "no Claude summary" in capsys.readouterr().out


def test_subscribe_button_needs_a_valid_backend_address(monkeypatch):
    for bad in ("", "https://evil.example/exec", URL + "'</script>"):
        monkeypatch.setenv("SUBSCRIBE_URL", bad)
        assert subscribe_button() == subscribe_dialog() == ""
    monkeypatch.setenv("SUBSCRIBE_URL", URL)
    assert "訂閱每日摘要" in subscribe_button() and URL in subscribe_dialog()


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_backend_script():
    r = subprocess.run(["node", str(FIXTURES / "subscribe_backend_check.js"), str(ROOT / "subscribe_backend" / "Code.gs")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
