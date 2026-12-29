"""Lumi 後端:會員、點數與管理後台。只用 Python 標準函式庫與 SQLite。

點數、權限與計費一律由伺服器決定,前端送來的只有「想做什麼」。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

HERE = Path(__file__).parent
STATIC = {  # 白名單:資料庫與原始碼不會被當成靜態檔送出
    "/": "index.html", "/index.html": "index.html", "/admin.html": "admin.html",
    "/style.css": "style.css", "/common.js": "common.js", "/app.js": "app.js", "/admin.js": "admin.js",
}
MIME = {".html": "text/html", ".css": "text/css", ".js": "text/javascript"}
TW = timezone(timedelta(hours=8))
SESSION_DAYS = 14
SIGNUP_POINTS, CHECKIN_POINTS = 100, 5
PLANS = [{"nt": 150, "points": 150}, {"nt": 300, "points": 330}, {"nt": 990, "points": 1150}, {"nt": 2990, "points": 3600}]
GIFTS = [["🌹", "玫瑰", 10], ["☕", "咖啡", 30], ["🧸", "熊熊", 88], ["💎", "鑽石", 520]]
CATS = ["聊天", "唱歌", "才藝", "遊戲", "旅行"]
CALL_TIMEOUT = 90  # 超過這麼久沒有心跳就視為斷線,之後的時間不計費
PAGE = 20

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, email TEXT NOT NULL UNIQUE, pw TEXT NOT NULL, nick TEXT NOT NULL,
  gender TEXT NOT NULL, birth TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'member',
  status TEXT NOT NULL DEFAULT 'active', points INTEGER NOT NULL DEFAULT 0 CHECK(points >= 0),
  checkin TEXT, created REAL NOT NULL, last_login REAL);
CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, user_id INTEGER NOT NULL, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS hosts(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, age INTEGER NOT NULL, city TEXT NOT NULL, cat TEXT NOT NULL,
  tags TEXT NOT NULL, bio TEXT NOT NULL, price INTEGER NOT NULL, status TEXT NOT NULL, is_new INTEGER NOT NULL,
  visible INTEGER NOT NULL DEFAULT 1, hue1 INTEGER NOT NULL, hue2 INTEGER NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS favs(user_id INTEGER, host_id INTEGER, PRIMARY KEY(user_id, host_id));
CREATE TABLE IF NOT EXISTS ledger(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, delta INTEGER NOT NULL, balance INTEGER NOT NULL,
  kind TEXT NOT NULL, note TEXT NOT NULL, host_id INTEGER, at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS ledger_user ON ledger(user_id, id);
CREATE INDEX IF NOT EXISTS ledger_host ON ledger(host_id, at);
CREATE TABLE IF NOT EXISTS orders(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, nt INTEGER NOT NULL, points INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending', at REAL NOT NULL, handled_by INTEGER, handled_at REAL);
CREATE TABLE IF NOT EXISTS calls(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, host_id INTEGER NOT NULL, price INTEGER NOT NULL,
  started REAL NOT NULL, beat REAL NOT NULL, billed INTEGER NOT NULL, ended REAL);
CREATE TABLE IF NOT EXISTS audit(
  id INTEGER PRIMARY KEY, admin_id INTEGER NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL, at REAL NOT NULL);
"""

SEED = [  # 虛構的示範主播:暱稱, 年齡, 城市, 分類, 標籤, 自介, 每分鐘點數, 狀態, 新人, 色相
    ("小雨", 24, "台北", "聊天", "傾聽,知性", "喜歡下班後喝杯熱可可,聽你說說今天發生的事。", 30, "online", 0, 350, 20),
    ("Mia", 26, "台中", "唱歌", "KTV,抒情", "會一點吉他,心情好就唱給你聽。", 50, "online", 0, 280, 320),
    ("安安", 22, "高雄", "旅行", "攝影,美食", "週末常去爬山拍照,可以聊旅行和美食。", 20, "online", 1, 160, 190),
    ("Yuki", 27, "新北", "才藝", "舞蹈", "跳舞八年,也教過小朋友律動課。", 60, "online", 0, 330, 260),
    ("晴晴", 25, "桃園", "遊戲", "手遊,桌遊", "桌遊收藏破百款,規則我都可以教你。", 30, "online", 0, 200, 240),
    ("Coco", 23, "台南", "聊天", "幽默", "安靜的人,但打開話匣子就停不下來。", 20, "online", 1, 20, 45),
    ("Luna", 28, "台北", "唱歌", "抒情,吉他", "民謠和老歌都行,歡迎點歌。", 50, "online", 0, 200, 240),
    ("小鹿", 24, "新竹", "旅行", "露營", "露營新手,正在收集全台營地。", 40, "online", 0, 160, 190),
    ("Ivy", 29, "台中", "才藝", "鋼琴,繪畫", "白天教鋼琴,晚上畫水彩。", 60, "offline", 0, 280, 320),
    ("朵朵", 22, "宜蘭", "遊戲", "Switch", "動物森友會島主,歡迎來玩。", 20, "offline", 1, 350, 20),
    ("Hana", 26, "高雄", "聊天", "傾聽,幽默", "貓派,也喜歡看電影,最近在追推理劇。", 30, "online", 0, 330, 260),
    ("柚子", 25, "台南", "旅行", "美食,攝影", "台南小吃地圖都在我腦袋裡。", 40, "offline", 0, 20, 45),
]


class ApiError(Exception):
    def __init__(self, msg, code=400):
        super().__init__(msg)
        self.code = code


# ---------- 密碼 ----------
def hash_pw(pw: str) -> str:
    salt = secrets.token_bytes(16)
    return salt.hex() + "$" + hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1).hex()


def check_pw(pw: str, stored: str) -> bool:
    salt, want = stored.split("$")
    got = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1).hex()
    return hmac.compare_digest(got, want)


DUMMY_PW = hash_pw(secrets.token_hex(8))  # 帳號不存在時也算一次,讓回應時間看不出差別


# ---------- 輸入檢查 ----------
def text(b, key, label, lo=1, hi=40):
    v = b.get(key)
    if not isinstance(v, str) or not lo <= len(v.strip()) <= hi:
        raise ApiError(f"{label}需為 {lo}–{hi} 個字")
    return v.strip()


def integer(b, key, label, lo, hi):
    v = b.get(key)
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise ApiError(f"{label}需為 {lo:,}–{hi:,} 的整數")
    return v


def choice(b, key, label, options):
    v = b.get(key)
    if not isinstance(v, str) or v not in options:
        raise ApiError(f"{label}不正確")
    return v


def email_of(b):
    v = text(b, "email", "Email", 5, 120).lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", v):
        raise ApiError("Email 格式不正確")
    return v


def password_of(b, key="password", lo=8):
    v = b.get(key)
    if not isinstance(v, str) or not lo <= len(v) <= 128:
        raise ApiError(f"密碼需為 {lo}–128 個字元")
    return v


def adult_birth(b):
    try:
        d = date.fromisoformat(b.get("birth") or "")
    except (TypeError, ValueError):
        raise ApiError("請填寫生日") from None
    today = datetime.now(TW).date()
    age = today.year - d.year - ((today.month, today.day) < (d.month, d.day))
    if age < 18:
        raise ApiError("需年滿 18 歲才能註冊")
    if age > 120:
        raise ApiError("生日不正確")
    return d.isoformat()


class Limiter:
    """記憶體內的失敗次數限制。"""

    def __init__(self, limit, window):
        self.limit, self.window, self.hits, self.lock = limit, window, {}, threading.Lock()

    def _recent(self, key):
        now = time.time()
        if len(self.hits) > 10000:
            self.hits = {k: v for k, v in self.hits.items() if v[-1] > now - self.window}
        return [t for t in self.hits.get(key, []) if t > now - self.window]

    def check(self, key):
        with self.lock:
            if len(self._recent(key)) >= self.limit:
                raise ApiError("嘗試次數過多,請稍後再試", 429)

    def hit(self, key):
        with self.lock:
            self.hits[key] = self._recent(key) + [time.time()]


class Lumi:
    def __init__(self, db_path):
        self.path = str(db_path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.login_limit = Limiter(8, 900)     # 同一 IP + 帳號
        self.login_ip_limit = Limiter(40, 900)  # 同一 IP 嘗試多個帳號
        self.signup_limit = Limiter(10, 3600)
        with self.db() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(SCHEMA)
            if not c.execute("SELECT 1 FROM hosts").fetchone():
                c.executemany(
                    "INSERT INTO hosts(name,age,city,cat,tags,bio,price,status,is_new,hue1,hue2,created)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", [(*h, time.time() - i * 86400) for i, h in enumerate(SEED)])

    @contextmanager
    def db(self, write=False):
        c = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        c.row_factory = sqlite3.Row
        try:
            if write:
                c.execute("BEGIN IMMEDIATE")  # 寫入動作排隊執行,餘額檢查與扣點不會交錯
            yield c
            if write:
                c.execute("COMMIT")
        except BaseException:
            if c.in_transaction:
                c.execute("ROLLBACK")
            raise
        finally:
            c.close()

    # ---------- 共用 ----------
    def add_points(self, c, uid, delta, kind, note, host_id=None):
        cur = c.execute("UPDATE users SET points=points+? WHERE id=? AND points+?>=0", (delta, uid, delta))
        if not cur.rowcount:
            raise ApiError("點數不足", 402)
        bal = c.execute("SELECT points FROM users WHERE id=?", (uid,)).fetchone()[0]
        c.execute("INSERT INTO ledger(user_id,delta,balance,kind,note,host_id,at) VALUES(?,?,?,?,?,?,?)",
                  (uid, delta, bal, kind, note, host_id, time.time()))
        return bal

    def audit(self, c, admin, action, detail):
        c.execute("INSERT INTO audit(admin_id,action,detail,at) VALUES(?,?,?,?)", (admin["id"], action, detail, time.time()))

    def insert_user(self, c, email, pw_hash, nick, gender, birth, role="member"):
        try:
            return c.execute("INSERT INTO users(email,pw,nick,gender,birth,role,created) VALUES(?,?,?,?,?,?,?)",
                             (email, pw_hash, nick, gender, birth, role, time.time())).lastrowid
        except sqlite3.IntegrityError:
            raise ApiError("這個 Email 已經註冊過了", 409) from None

    def create_admin(self, email, pw, nick="管理員"):
        email = email_of({"email": email})
        h = hash_pw(password_of({"password": pw}, lo=10))
        with self.db(True) as c:
            u = c.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone()
            if u:
                c.execute("UPDATE users SET role='admin',status='active',pw=? WHERE id=?", (h, u["id"]))
                c.execute("DELETE FROM sessions WHERE user_id=?", (u["id"],))
            else:
                self.insert_user(c, email, h, nick, "x", "1900-01-01", "admin")

    def new_session(self, c, uid):
        token = secrets.token_urlsafe(32)
        now = time.time()
        c.execute("DELETE FROM sessions WHERE expires<?", (now,))
        c.execute("INSERT INTO sessions VALUES(?,?,?)", (self.digest(token), uid, now + SESSION_DAYS * 86400))
        c.execute("UPDATE users SET last_login=? WHERE id=?", (now, uid))
        return token

    @staticmethod
    def digest(token):
        return hashlib.sha256(token.encode()).hexdigest()  # 資料庫只存雜湊,外洩也不能直接拿來登入

    def user_for(self, c, token):
        if not token:
            return None
        return c.execute("SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id"
                         " WHERE s.token=? AND s.expires>? AND u.status='active'", (self.digest(token), time.time())).fetchone()

    def me(self, c, uid):
        u = c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        d = {k: u[k] for k in ("id", "email", "nick", "gender", "birth", "role", "points", "created")}
        d["checked_in"] = u["checkin"] == datetime.now(TW).date().isoformat()
        d["favs"] = [r[0] for r in c.execute("SELECT host_id FROM favs WHERE user_id=?", (uid,))]
        return d

    # ---------- 訪客 ----------
    def register(self, ctx, b):
        if b.get("agree") is not True:
            raise ApiError("請先同意服務條款與隱私權政策")
        args = email_of(b), password_of(b), text(b, "nick", "暱稱", 1, 16), choice(b, "gender", "性別", ("m", "f", "x")), adult_birth(b)
        self.signup_limit.check(ctx.ip)
        self.signup_limit.hit(ctx.ip)
        h = hash_pw(args[1])
        with self.db(True) as c:
            uid = self.insert_user(c, args[0], h, *args[2:])
            self.add_points(c, uid, SIGNUP_POINTS, "signup", "新會員體驗點數")
            ctx.set_token = self.new_session(c, uid)
            return {"user": self.me(c, uid)}

    def login(self, ctx, b):
        email, pw = email_of(b), password_of(b, lo=1)
        key = (ctx.ip, email)
        self.login_limit.check(key)
        self.login_ip_limit.check(ctx.ip)
        with self.db() as c:
            u = c.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        if not check_pw(pw, u["pw"] if u else DUMMY_PW) or not u:
            self.login_limit.hit(key)
            self.login_ip_limit.hit(ctx.ip)
            raise ApiError("Email 或密碼錯誤", 401)
        if u["status"] != "active":
            raise ApiError("此帳號已停權,請聯絡客服", 403)
        with self.db(True) as c:
            ctx.set_token = self.new_session(c, u["id"])
            return {"user": self.me(c, u["id"])}

    def logout(self, ctx, b):
        with self.db(True) as c:
            c.execute("DELETE FROM sessions WHERE token=?", (self.digest(ctx.token or ""),))
        ctx.set_token = ""
        return {}

    def get_me(self, ctx, q):
        with self.db() as c:
            return {"user": self.me(c, ctx.user["id"]) if ctx.user else None}

    def get_config(self, ctx, q):
        return {"plans": PLANS, "gifts": GIFTS, "cats": CATS}

    def get_hosts(self, ctx, q):
        now = time.time()
        with self.db() as c:
            busy = {r[0] for r in c.execute("SELECT host_id FROM calls WHERE ended IS NULL AND beat>?", (now - CALL_TIMEOUT,))}
            spent = {r["host_id"]: r for r in c.execute(
                "SELECT host_id, -SUM(delta) AS month, -SUM(CASE WHEN at>? THEN delta ELSE 0 END) AS week,"
                " -SUM(CASE WHEN at>? THEN delta ELSE 0 END) AS day"
                " FROM ledger WHERE host_id IS NOT NULL AND at>? GROUP BY host_id",
                (now - 7 * 86400, now - 86400, now - 30 * 86400))}
            out = []
            for h in c.execute("SELECT * FROM hosts WHERE visible=1"):
                d = self.host_dict(h)
                if h["id"] in busy and h["status"] == "online":
                    d["status"] = "busy"
                s = spent.get(h["id"])
                d["rank"] = {k: s[k] if s else 0 for k in ("day", "week", "month")}
                out.append(d)
        return {"hosts": out}

    @staticmethod
    def host_dict(h):
        d = dict(h)
        d["tags"] = [t for t in h["tags"].split(",") if t]
        return d

    # ---------- 會員 ----------
    def profile(self, ctx, b):
        nick, gender = text(b, "nick", "暱稱", 1, 16), choice(b, "gender", "性別", ("m", "f", "x"))
        with self.db(True) as c:
            c.execute("UPDATE users SET nick=?,gender=? WHERE id=?", (nick, gender, ctx.user["id"]))
            return {"user": self.me(c, ctx.user["id"])}

    def password(self, ctx, b):
        key = ("pw", ctx.user["id"])
        self.login_limit.check(key)
        if not check_pw(password_of(b, "old", 1), ctx.user["pw"]):
            self.login_limit.hit(key)
            raise ApiError("目前的密碼不正確", 403)
        h = hash_pw(password_of(b, "new", 10 if ctx.user["role"] == "admin" else 8))
        with self.db(True) as c:
            c.execute("UPDATE users SET pw=? WHERE id=?", (h, ctx.user["id"]))
            c.execute("DELETE FROM sessions WHERE user_id=? AND token<>?", (ctx.user["id"], self.digest(ctx.token)))
        return {}

    def fav(self, ctx, b):
        hid = integer(b, "id", "主播", 1, 10**9)
        with self.db(True) as c:
            self.host(c, hid)
            if b.get("on"):
                c.execute("INSERT OR IGNORE INTO favs VALUES(?,?)", (ctx.user["id"], hid))
            else:
                c.execute("DELETE FROM favs WHERE user_id=? AND host_id=?", (ctx.user["id"], hid))
            return {"user": self.me(c, ctx.user["id"])}

    def checkin(self, ctx, b):
        today = datetime.now(TW).date().isoformat()
        with self.db(True) as c:
            if not c.execute("UPDATE users SET checkin=? WHERE id=? AND checkin IS NOT ?", (today, ctx.user["id"], today)).rowcount:
                raise ApiError("今天已經簽到過了", 409)
            self.add_points(c, ctx.user["id"], CHECKIN_POINTS, "checkin", "每日簽到")
            return {"user": self.me(c, ctx.user["id"])}

    def topup(self, ctx, b):
        plan = PLANS[integer(b, "plan", "方案", 0, len(PLANS) - 1)]
        with self.db(True) as c:
            n = c.execute("SELECT COUNT(*) FROM orders WHERE user_id=? AND status='pending'", (ctx.user["id"],)).fetchone()[0]
            if n >= 3:
                raise ApiError("已有 3 筆待審核的儲值申請,請等候處理", 409)
            oid = c.execute("INSERT INTO orders(user_id,nt,points,at) VALUES(?,?,?,?)",
                            (ctx.user["id"], plan["nt"], plan["points"], time.time())).lastrowid
        return {"order": oid}

    def get_history(self, ctx, q):
        uid = ctx.user["id"]
        with self.db() as c:
            return {"ledger": [dict(r) for r in c.execute("SELECT id,delta,balance,kind,note,at FROM ledger WHERE user_id=? ORDER BY id DESC LIMIT 50", (uid,))],
                    "orders": [dict(r) for r in c.execute("SELECT id,nt,points,status,at FROM orders WHERE user_id=? ORDER BY id DESC LIMIT 20", (uid,))]}

    # ---------- 視訊計費 ----------
    @staticmethod
    def host(c, hid):
        h = c.execute("SELECT * FROM hosts WHERE id=? AND visible=1", (hid,)).fetchone()
        if not h:
            raise ApiError("找不到這位主播", 404)
        return h

    def call_start(self, ctx, b):
        hid, now, uid = integer(b, "id", "主播", 1, 10**9), time.time(), ctx.user["id"]
        with self.db(True) as c:
            h = self.host(c, hid)
            c.execute("UPDATE calls SET ended=beat WHERE ended IS NULL AND (user_id=? OR beat<=?)", (uid, now - CALL_TIMEOUT))
            if h["status"] != "online" or c.execute("SELECT 1 FROM calls WHERE host_id=? AND ended IS NULL", (hid,)).fetchone():
                raise ApiError("主播目前無法接聽", 409)
            bal = self.add_points(c, uid, -h["price"], "call", f"視訊 {h['name']}", hid)
            c.execute("INSERT INTO calls(user_id,host_id,price,started,beat,billed) VALUES(?,?,?,?,?,1)", (uid, hid, h["price"], now, now))
        return {"points": bal, "price": h["price"]}

    def current_call(self, c, uid):
        return c.execute("SELECT c.*, h.name FROM calls c JOIN hosts h ON h.id=c.host_id"
                         " WHERE c.user_id=? AND c.ended IS NULL AND c.beat>?", (uid, time.time() - CALL_TIMEOUT)).fetchone()

    def call_beat(self, ctx, b):
        """前端定時呼叫;伺服器依實際經過時間補扣,點數不足就結束通話。"""
        uid, now = ctx.user["id"], time.time()
        with self.db(True) as c:
            call = self.current_call(c, uid)
            points = c.execute("SELECT points FROM users WHERE id=?", (uid,)).fetchone()[0]
            if not call:
                return {"active": False, "points": points}
            due = int((now - call["started"]) // 60) + 1 - call["billed"]
            pay = min(due, points // call["price"])
            for _ in range(pay):
                points = self.add_points(c, uid, -call["price"], "call", f"視訊 {call['name']}", call["host_id"])
            active = pay == due and not b.get("end")
            c.execute("UPDATE calls SET billed=billed+?,beat=?,ended=? WHERE id=?", (pay, now, None if active else now, call["id"]))
            return {"active": active, "points": points, "cost": (call["billed"] + pay) * call["price"]}

    def call_end(self, ctx, b):
        return self.call_beat(ctx, {"end": True})

    def gift(self, ctx, b):
        icon, name, cost = GIFTS[integer(b, "gift", "禮物", 0, len(GIFTS) - 1)]
        with self.db(True) as c:
            call = self.current_call(c, ctx.user["id"])
            if not call:
                raise ApiError("通話已結束", 409)
            return {"points": self.add_points(c, ctx.user["id"], -cost, "gift", f"{icon} {name} → {call['name']}", call["host_id"])}

    # ---------- 管理後台 ----------
    def adm_stats(self, ctx, q):
        now = time.time()
        midnight = datetime.now(TW).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        one = lambda c, sql, *a: c.execute(sql, a).fetchone()[0] or 0  # noqa: E731
        with self.db() as c:
            return {
                "members": one(c, "SELECT COUNT(*) FROM users WHERE role='member'"),
                "new_today": one(c, "SELECT COUNT(*) FROM users WHERE role='member' AND created>=?", midnight),
                "suspended": one(c, "SELECT COUNT(*) FROM users WHERE status='suspended'"),
                "pending": one(c, "SELECT COUNT(*) FROM orders WHERE status='pending'"),
                "revenue": one(c, "SELECT SUM(nt) FROM orders WHERE status='approved' AND handled_at>?", now - 30 * 86400),
                "spent": one(c, "SELECT -SUM(delta) FROM ledger WHERE host_id IS NOT NULL AND at>?", now - 30 * 86400),
                "calls": one(c, "SELECT COUNT(*) FROM calls WHERE ended IS NULL AND beat>?", now - CALL_TIMEOUT),
                "hosts": one(c, "SELECT COUNT(*) FROM hosts WHERE visible=1"),
            }

    @staticmethod
    def page(c, cols, rest, args, q, order):
        try:
            p = max(1, min(int(q.get("page", "1")), 10**6))
        except ValueError:
            p = 1
        total = c.execute(f"SELECT COUNT(*) {rest}", args).fetchone()[0]
        rows = c.execute(f"SELECT {cols} {rest} ORDER BY {order} LIMIT ? OFFSET ?", (*args, PAGE, (p - 1) * PAGE))
        return {"rows": [dict(r) for r in rows], "total": total, "page": p, "pages": max(1, -(-total // PAGE))}

    def adm_users(self, ctx, q):
        where, args = "FROM users WHERE 1=1", []
        if q.get("q"):
            like = "%" + re.sub(r"([\\%_])", r"\\\1", q["q"]) + "%"
            where += " AND (email LIKE ? ESCAPE '\\' OR nick LIKE ? ESCAPE '\\')"
            args += [like, like]
        if q.get("status") in ("active", "suspended"):
            where += " AND status=?"
            args.append(q["status"])
        with self.db() as c:
            return self.page(c, "id,email,nick,gender,birth,role,status,points,created,last_login", where, args, q, "id DESC")

    def adm_ledger(self, ctx, q):
        uid = int(q["id"]) if q.get("id", "").isdecimal() and len(q["id"]) < 10 else 0
        with self.db() as c:
            return self.page(c, "id,delta,balance,kind,note,at", "FROM ledger WHERE user_id=?", [uid], q, "id DESC")

    def target(self, c, b):
        u = c.execute("SELECT * FROM users WHERE id=?", (integer(b, "id", "會員", 1, 10**9),)).fetchone()
        if not u:
            raise ApiError("找不到這位會員", 404)
        return u

    def adm_user(self, ctx, b):
        """停權 / 復權、設定角色。不能改自己,因此系統一定還有至少一位管理員。"""
        with self.db(True) as c:
            u = self.target(c, b)
            if u["id"] == ctx.user["id"]:
                raise ApiError("不能變更自己的狀態或角色")
            if "status" in b:
                v = choice(b, "status", "狀態", ("active", "suspended"))
                c.execute("UPDATE users SET status=? WHERE id=?", (v, u["id"]))
                self.audit(c, ctx.user, "停權" if v == "suspended" else "復權", u["email"])
            elif "role" in b:
                v = choice(b, "role", "角色", ("member", "admin"))
                c.execute("UPDATE users SET role=? WHERE id=?", (v, u["id"]))
                self.audit(c, ctx.user, "設為管理員" if v == "admin" else "取消管理員", u["email"])
            else:
                raise ApiError("沒有要變更的項目")
            c.execute("DELETE FROM sessions WHERE user_id=?", (u["id"],))
        return {}

    def adm_points(self, ctx, b):
        delta, note = integer(b, "delta", "點數", -1_000_000, 1_000_000), text(b, "note", "原因", 1, 60)
        if not delta:
            raise ApiError("點數不能為 0")
        with self.db(True) as c:
            u = self.target(c, b)
            bal = self.add_points(c, u["id"], delta, "admin", note)
            self.audit(c, ctx.user, "調整點數", f"{u['email']} {delta:+,}({note})")
        return {"points": bal}

    def adm_reset(self, ctx, b):
        temp = secrets.token_urlsafe(9)
        h = hash_pw(temp)
        with self.db(True) as c:
            u = self.target(c, b)
            if u["id"] == ctx.user["id"]:
                raise ApiError("請到會員中心修改自己的密碼")
            c.execute("UPDATE users SET pw=? WHERE id=?", (h, u["id"]))
            c.execute("DELETE FROM sessions WHERE user_id=?", (u["id"],))
            self.audit(c, ctx.user, "重設密碼", u["email"])
        return {"password": temp}

    def adm_hosts(self, ctx, q):
        with self.db() as c:
            return {"rows": [self.host_dict(h) for h in c.execute("SELECT * FROM hosts ORDER BY visible DESC, id")]}

    def adm_host(self, ctx, b):
        tags = b.get("tags")
        if not isinstance(tags, list) or len(tags) > 5 or any(not isinstance(t, str) or len(t) > 10 for t in tags):
            raise ApiError("標籤最多 5 個,每個 10 字以內")
        v = {
            "name": text(b, "name", "暱稱", 1, 16), "age": integer(b, "age", "年齡", 18, 99), "city": text(b, "city", "地區", 1, 10),
            "cat": choice(b, "cat", "分類", CATS), "tags": ",".join(t.strip().replace(",", "") for t in tags if t.strip()),
            "bio": text(b, "bio", "自我介紹", 1, 200), "price": integer(b, "price", "每分鐘點數", 1, 10000),
            "status": choice(b, "status", "狀態", ("online", "offline")), "is_new": int(bool(b.get("is_new"))), "visible": int(bool(b.get("visible"))),
        }
        with self.db(True) as c:
            if b.get("id"):
                hid = integer(b, "id", "主播", 1, 10**9)
                if not c.execute(f"UPDATE hosts SET {','.join(k + '=?' for k in v)} WHERE id=?", (*v.values(), hid)).rowcount:
                    raise ApiError("找不到這位主播", 404)
            else:
                hue = secrets.randbelow(360)
                v |= {"hue1": hue, "hue2": (hue + 40) % 360, "created": time.time()}
                hid = c.execute(f"INSERT INTO hosts({','.join(v)}) VALUES({','.join('?' * len(v))})", tuple(v.values())).lastrowid
            self.audit(c, ctx.user, "編輯主播" if b.get("id") else "新增主播", v["name"] + ("" if v["visible"] else "(下架)"))
        return {"id": hid}

    def adm_orders(self, ctx, q):
        where, args = "FROM orders o JOIN users u ON u.id=o.user_id WHERE 1=1", []
        if q.get("status") in ("pending", "approved", "rejected"):
            where += " AND o.status=?"
            args.append(q["status"])
        with self.db() as c:
            return self.page(c, "o.id,o.nt,o.points,o.status,o.at,o.handled_at,u.email,u.nick", where, args, q, "o.status='pending' DESC, o.id DESC")

    def adm_order(self, ctx, b):
        oid, st = integer(b, "id", "訂單", 1, 10**9), choice(b, "status", "狀態", ("approved", "rejected"))
        with self.db(True) as c:
            # 只有待審核的訂單能處理,重複點擊或兩位管理員同時按都只會入帳一次
            if not c.execute("UPDATE orders SET status=?,handled_by=?,handled_at=? WHERE id=? AND status='pending'",
                             (st, ctx.user["id"], time.time(), oid)).rowcount:
                raise ApiError("這筆訂單不存在或已處理過", 409)
            o = c.execute("SELECT o.*,u.email FROM orders o JOIN users u ON u.id=o.user_id WHERE o.id=?", (oid,)).fetchone()
            if st == "approved":
                self.add_points(c, o["user_id"], o["points"], "topup", f"儲值訂單 #{oid}")
            self.audit(c, ctx.user, "核准儲值" if st == "approved" else "拒絕儲值", f"#{oid} {o['email']} NT${o['nt']:,} / {o['points']:,} 點")
        return {}

    def adm_log(self, ctx, q):
        with self.db() as c:
            return self.page(c, "a.id,a.action,a.detail,a.at,u.nick,u.email", "FROM audit a JOIN users u ON u.id=a.admin_id", [], q, "a.id DESC")


# 路徑 → (方法名, 需要的身分)。權限集中在這張表,新增 API 時一定要填。
GET = {"me": ("get_me", None), "config": ("get_config", None), "hosts": ("get_hosts", None), "history": ("get_history", "member"),
       "admin/stats": ("adm_stats", "admin"), "admin/users": ("adm_users", "admin"), "admin/ledger": ("adm_ledger", "admin"),
       "admin/hosts": ("adm_hosts", "admin"), "admin/orders": ("adm_orders", "admin"), "admin/log": ("adm_log", "admin")}
POST = {"register": ("register", None), "login": ("login", None), "logout": ("logout", None),
        "profile": ("profile", "member"), "password": ("password", "member"), "fav": ("fav", "member"), "checkin": ("checkin", "member"),
        "topup": ("topup", "member"), "call/start": ("call_start", "member"), "call/beat": ("call_beat", "member"),
        "call/end": ("call_end", "member"), "gift": ("gift", "member"),
        "admin/user": ("adm_user", "admin"), "admin/points": ("adm_points", "admin"), "admin/reset": ("adm_reset", "admin"),
        "admin/host": ("adm_host", "admin"), "admin/order": ("adm_order", "admin")}


def make_server(app: Lumi, host="127.0.0.1", port=8000, https=False, trust_proxy=False):
    class Handler(BaseHTTPRequestHandler):
        server_version, sys_version, timeout = "Lumi", "", 20

        def do_GET(self):
            url = urlsplit(self.path)
            if url.path.startswith("/api/"):
                q = {k: v[0] for k, v in parse_qs(url.query).items()}
                return self.api(GET, url.path[5:], lambda: q)
            name = STATIC.get(url.path)
            if not name:
                return self.send(404, b"Not found", "text/plain")
            body = (HERE / name).read_bytes()
            if name.endswith(".html"):  # 檔案本身是示範模式;由伺服器送出時切換成正式模式
                body = body.replace(b'data-mode="demo"', b'data-mode="live"')\
                    .replace(b'<script src="demo-api.js"></script>\n', b"")
            self.send(200, body, MIME[Path(name).suffix])

        def do_POST(self):
            url = urlsplit(self.path)
            if not url.path.startswith("/api/"):
                return self.send(404, b"Not found", "text/plain")
            self.api(POST, url.path[5:], self.body)

        def body(self):
            # 自訂標頭無法由其他網站的表單送出,搭配 SameSite cookie 防止 CSRF
            if self.headers.get("X-Lumi") != "1":
                raise ApiError("請求來源不正確", 403)
            n = self.headers.get("Content-Length", "")
            if not n.isdecimal() or int(n) > 20000:
                raise ApiError("請求過大", 413)
            try:
                b = json.loads(self.rfile.read(int(n)))
            except (ValueError, RecursionError):
                b = None
            if not isinstance(b, dict):
                raise ApiError("請求格式不正確")
            return b

        def api(self, table, path, get_input):
            self.set_token = self.user = None
            self.ip = self.client_address[0]
            if trust_proxy and self.headers.get("X-Forwarded-For"):
                self.ip = self.headers["X-Forwarded-For"].split(",")[-1].strip()
            try:
                if path not in table:
                    raise ApiError("找不到這個功能", 404)
                name, need = table[path]
                data = get_input()
                try:
                    jar = SimpleCookie(self.headers.get("Cookie", ""))
                    self.token = jar["lumi"].value if "lumi" in jar else None
                except CookieError:
                    self.token = None
                with app.db() as c:
                    self.user = app.user_for(c, self.token)
                if need and not self.user:
                    raise ApiError("請先登入", 401)
                if need == "admin" and self.user["role"] != "admin":
                    raise ApiError("需要管理員權限", 403)
                code, out = 200, getattr(app, name)(self, data)
            except ApiError as e:
                code, out = e.code, {"error": str(e)}
            except Exception:
                self.log_error("API %s failed", path)
                import traceback
                traceback.print_exc()
                code, out = 500, {"error": "伺服器發生錯誤,請稍後再試"}
            self.send(code, json.dumps(out, ensure_ascii=False).encode(), "application/json")

        def send(self, code, body, mime):
            self.send_response(code)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store" if mime == "application/json" else "no-cache")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "same-origin")
            self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
            token = getattr(self, "set_token", None)
            if token is not None:
                self.send_header("Set-Cookie", f"lumi={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={SESSION_DAYS * 86400 if token else 0}"
                                 + ("; Secure" if https else ""))
            self.end_headers()
            self.wfile.write(body)


    class Server(ThreadingHTTPServer):
        daemon_threads = True

    return Server((host, port), Handler)
