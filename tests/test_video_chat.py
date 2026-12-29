import http.client
import json
import threading
import time

import pytest

from video_chat.server import Lumi, make_server


class Client:
    def __init__(self, port):
        self.port, self.cookie = port, ""

    def raw(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request(method, path, body, {"Cookie": self.cookie, **(headers or {})})
        r = c.getresponse()
        data = r.read()
        if r.getheader("Set-Cookie"):
            self.last_cookie = r.getheader("Set-Cookie")
            self.cookie = self.last_cookie.split(";")[0]
        c.close()
        return r.status, data

    def get(self, path):
        s, d = self.raw("GET", "/api/" + path)
        return s, json.loads(d)

    def post(self, path, **b):
        s, d = self.raw("POST", "/api/" + path, json.dumps(b), {"X-Lumi": "1"})
        return s, json.loads(d)

    def register(self, email="a@example.com", **kw):
        return self.post("register", **({"email": email, "password": "password1", "nick": "小明", "gender": "m", "birth": "1990-01-01", "agree": True} | kw))


@pytest.fixture
def app(tmp_path):
    return Lumi(tmp_path / "t.sqlite3")


@pytest.fixture
def new(app):
    srv = make_server(app, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield lambda: Client(srv.server_address[1])
    srv.shutdown()
    srv.server_close()


@pytest.fixture
def admin(app, new):
    app.create_admin("boss@example.com", "adminpassword")
    c = new()
    assert c.post("login", email="boss@example.com", password="adminpassword")[0] == 200
    return c


def test_register_login_logout(app, new):
    c = new()
    s, d = c.register()
    assert s == 200 and d["user"]["points"] == 100 and d["user"]["role"] == "member" and "pw" not in d["user"]
    assert "HttpOnly" in c.last_cookie and "SameSite=Strict" in c.last_cookie
    old = c.cookie
    c.post("logout")
    c.cookie = old
    assert c.get("me")[1]["user"] is None  # 登出後舊 cookie 失效
    assert c.post("login", email="A@example.com", password="nope")[0] == 401
    assert c.post("login", email="A@example.com", password="password1")[0] == 200
    with app.db() as db:
        dump = "\n".join(db.iterdump())
    assert "password1" not in dump and c.cookie.split("=")[1] not in dump


@pytest.mark.parametrize("bad", [{"password": "short"}, {"email": "x"}, {"birth": "2020-01-01"}, {"birth": None}, {"agree": False}, {"nick": " "}, {"gender": ""}])
def test_register_rejects(new, bad):
    assert new().register(**bad)[0] == 400


def test_register_cannot_set_role_or_points(new):
    d = new().register(role="admin", points=9999)[1]["user"]
    assert (d["role"], d["points"]) == ("member", 100)
    assert new().register()[0] == 409


def test_login_rate_limit(new):
    c = new()
    c.register()
    for _ in range(8):
        assert c.post("login", email="a@example.com", password="nope")[0] == 401
    assert c.post("login", email="a@example.com", password="password1")[0] == 429


def test_all_admin_routes_need_admin(new):
    from video_chat.server import GET, POST
    guest, member = new(), new()
    member.register()
    for p, (_, need) in GET.items():
        if p.startswith("admin/"):
            assert need == "admin" and guest.get(p)[0] == 401 and member.get(p)[0] == 403
    for p, (_, need) in POST.items():
        if p.startswith("admin/"):
            assert need == "admin" and guest.post(p)[0] == 401 and member.post(p)[0] == 403


def test_post_needs_custom_header_and_static_whitelist(new):
    c = new()
    assert c.raw("POST", "/api/logout", "{}")[0] == 403
    for p in ("/server.py", "/../server.py", "/demo-api.js", "/README.md"):
        assert c.raw("GET", p)[0] == 404
    for p in ("/", "/admin.html"):
        html = c.raw("GET", p)[1]
        assert b'data-mode="live"' in html and b"demo-api.js" not in html


def test_call_billing(app, new):
    c, other = new(), new()
    c.register()
    other.register("b@example.com")
    assert c.post("gift", gift=0)[0] == 409
    assert c.post("call/start", id=1)[1]["points"] == 70
    assert other.post("call/start", id=1)[0] == 409  # 通話中
    assert next(h for h in other.get("hosts")[1]["hosts"] if h["id"] == 1)["status"] == "busy"
    assert c.post("gift", gift=0)[1]["points"] == 60
    with app.db(True) as db:
        db.execute("UPDATE calls SET started=started-65")
    assert c.post("call/beat")[1] == {"active": True, "points": 30, "cost": 60}
    assert c.post("call/beat")[1]["points"] == 30  # 同一分鐘不重複扣
    with app.db(True) as db:
        db.execute("UPDATE calls SET started=started-120")
    d = c.post("call/beat")[1]
    assert d["active"] is False and d["points"] == 0  # 只夠再付一分鐘
    assert c.post("call/start", id=1)[0] == 402
    assert next(h for h in c.get("hosts")[1]["hosts"] if h["id"] == 1)["rank"]["day"] == 100


def test_dropped_call_is_not_billed(app, new):
    c = new()
    c.register()
    c.post("call/start", id=1)
    with app.db(True) as db:
        db.execute("UPDATE calls SET started=started-3600, beat=beat-3600")
    assert c.post("call/end")[1] == {"active": False, "points": 70}


def test_topup_approved_once(new, admin):
    c = new()
    c.register()
    oid = c.post("topup", plan=1)[1]["order"]
    assert c.get("me")[1]["user"]["points"] == 100
    codes = []
    ts = [threading.Thread(target=lambda: codes.append(admin.post("admin/order", id=oid, status="approved")[0])) for _ in range(5)]
    [t.start() for t in ts], [t.join() for t in ts]
    assert sorted(codes) == [200, 409, 409, 409, 409]
    assert c.get("me")[1]["user"]["points"] == 430
    assert admin.get("admin/stats")[1]["revenue"] == 300


def test_admin_manages_member(new, admin):
    c = new()
    uid = c.register()[1]["user"]["id"]
    assert admin.post("admin/points", id=uid, delta=-101, note="x")[0] == 402
    assert admin.post("admin/points", id=uid, delta=50, note="補償")[1]["points"] == 150
    assert admin.post("admin/user", id=uid, status="suspended")[0] == 200
    assert c.get("me")[1]["user"] is None
    assert c.post("login", email="a@example.com", password="password1")[0] == 403
    admin.post("admin/user", id=uid, status="active")
    temp = admin.post("admin/reset", id=uid)[1]["password"]
    assert c.post("login", email="a@example.com", password=temp)[0] == 200
    assert c.post("password", old="wrong", new="newpassword")[0] == 403
    assert c.post("password", old=temp, new="newpassword")[0] == 200
    assert admin.get("admin/users?q=a%40EX")[1]["total"] == 1
    assert admin.get("admin/users?q=%25")[1]["total"] == 0
    log = admin.get("admin/log")[1]
    assert log["total"] == 4 and temp not in json.dumps(log)


def test_admin_cannot_lock_self_out(admin):
    uid = admin.get("me")[1]["user"]["id"]
    assert admin.post("admin/user", id=uid, role="member")[0] == 400
    assert admin.post("admin/user", id=uid, status="suspended")[0] == 400


def test_admin_hosts(new, admin):
    h = {"name": "測試", "age": 20, "city": "台北", "cat": "聊天", "tags": ["a"], "bio": "嗨", "price": 10, "status": "online", "is_new": 1, "visible": 1}
    assert admin.post("admin/host", **h | {"age": 17})[0] == 400
    hid = admin.post("admin/host", **h)[1]["id"]
    ids = lambda: [x["id"] for x in new().get("hosts")[1]["hosts"]]  # noqa: E731
    assert hid in ids()
    admin.post("admin/host", **h | {"id": hid, "visible": 0})
    assert hid not in ids()


def test_checkin_once_and_session_expiry(app, new):
    c = new()
    c.register()
    assert c.post("checkin")[1]["user"]["points"] == 105
    assert c.post("checkin")[0] == 409
    with app.db(True) as db:
        db.execute("UPDATE sessions SET expires=?", (time.time() - 1,))
    assert c.post("checkin")[0] == 401
