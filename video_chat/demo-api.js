// 示範模式:在瀏覽器裡模擬 server.py 的 API,讓網頁不必架站也能預覽。
// 這裡沒有任何安全性可言(資料都在 localStorage),正式網站不會載入這個檔案,也不收集密碼。
"use strict";
const demoApi = (() => {
  const now = () => Date.now() / 1000, DAY = 86400;
  const PLANS = [[150, 150], [300, 330], [990, 1150], [2990, 3600]].map(([nt, points]) => ({ nt, points }));
  const GIFTS = [["🌹", "玫瑰", 10], ["☕", "咖啡", 30], ["🧸", "熊熊", 88], ["💎", "鑽石", 520]];
  const CATS = ["聊天", "唱歌", "才藝", "遊戲", "旅行"];
  const seed = () => {
    const t = now();
    const hosts = [
      ["小雨", 24, "台北", "聊天", "傾聽,知性", "喜歡下班後喝杯熱可可,聽你說說今天發生的事。", 30, 1, 0, 350, 20],
      ["Mia", 26, "台中", "唱歌", "KTV,抒情", "會一點吉他,心情好就唱給你聽。", 50, 1, 0, 280, 320],
      ["安安", 22, "高雄", "旅行", "攝影,美食", "週末常去爬山拍照,可以聊旅行和美食。", 20, 1, 1, 160, 190],
      ["Yuki", 27, "新北", "才藝", "舞蹈", "跳舞八年,也教過小朋友律動課。", 60, 1, 0, 330, 260],
      ["晴晴", 25, "桃園", "遊戲", "手遊,桌遊", "桌遊收藏破百款,規則我都可以教你。", 30, 1, 0, 200, 240],
      ["Coco", 23, "台南", "聊天", "幽默", "安靜的人,但打開話匣子就停不下來。", 20, 1, 1, 20, 45],
      ["Luna", 28, "台北", "唱歌", "抒情,吉他", "民謠和老歌都行,歡迎點歌。", 50, 1, 0, 200, 240],
      ["小鹿", 24, "新竹", "旅行", "露營", "露營新手,正在收集全台營地。", 40, 1, 0, 160, 190],
      ["Ivy", 29, "台中", "才藝", "鋼琴,繪畫", "白天教鋼琴,晚上畫水彩。", 60, 0, 0, 280, 320],
      ["Hana", 26, "高雄", "聊天", "傾聽,幽默", "貓派,也喜歡看電影,最近在追推理劇。", 30, 1, 0, 330, 260],
    ].map((h, i) => ({ id: i + 1, name: h[0], age: h[1], city: h[2], cat: h[3], tags: h[4].split(","), bio: h[5], price: h[6],
      status: h[7] ? "online" : "offline", is_new: h[8], hue1: h[9], hue2: h[10], visible: 1, created: t - i * DAY,
      rank: { day: (i * 37 % 11) * 30, week: (i * 37 % 11) * 170 + 60, month: (i * 37 % 11) * 640 + 210 } }));
    const user = (id, nick, email, role, points, status, days) =>
      ({ id, nick, email, role, points, status, gender: "x", birth: "1995-05-20", created: t - days * DAY, last_login: t - days * 3600, favs: [], checked: "" });
    return {
      me: null, call: null, hosts, seq: 100,
      users: [user(1, "示範管理員", "admin@example.com", "admin", 0, "active", 40), user(2, "小明", "ming@example.com", "member", 380, "active", 12),
        user(3, "阿傑", "jay@example.com", "member", 25, "active", 8), user(4, "Kevin", "kevin@example.com", "member", 0, "suspended", 5),
        user(5, "Peggy", "peggy@example.com", "member", 1150, "active", 0)],
      ledger: [{ id: 1, uid: 2, delta: 100, balance: 100, kind: "signup", note: "新會員體驗點數", at: t - 12 * DAY },
        { id: 2, uid: 2, delta: 330, balance: 430, kind: "topup", note: "儲值訂單 #11", at: t - 11 * DAY },
        { id: 3, uid: 2, delta: -50, balance: 380, kind: "call", note: "視訊 Mia", at: t - 10 * DAY }],
      orders: [{ id: 13, uid: 3, nt: 990, points: 1150, status: "pending", at: t - 1200 }, { id: 12, uid: 5, nt: 990, points: 1150, status: "approved", at: t - 9000 },
        { id: 11, uid: 2, nt: 300, points: 330, status: "approved", at: t - 11 * DAY }],
      log: [{ id: 1, action: "核准儲值", detail: "#12 peggy@example.com NT$990 / 1,150 點", at: t - 8000, nick: "示範管理員" }],
    };
  };
  let db = store.get("demo", null) || seed();
  const fail = (m, code = 400) => { throw Object.assign(new Error(m), { code }); };
  const today = () => new Date().toDateString();
  const user = id => db.users.find(u => u.id === id) || fail("找不到這位會員", 404);
  const add = (u, delta, kind, note) => {
    if (u.points + delta < 0) fail("點數不足", 402);
    u.points += delta; db.ledger.unshift({ id: ++db.seq, uid: u.id, delta, balance: u.points, kind, note, at: now() });
    return u.points;
  };
  const audit = (action, detail) => db.log.unshift({ id: ++db.seq, action, detail, at: now(), nick: user(db.me).nick });
  const pub = u => ({ ...u, checked_in: u.checked === today() });
  const page = (rows, q) => { const p = +q.page || 1; return { rows: rows.slice((p - 1) * 20, p * 20), total: rows.length, page: p, pages: Math.max(1, Math.ceil(rows.length / 20)) }; };
  const byId = (a, b) => b.id - a.id;

  const open = {
    me: () => ({ user: db.me ? pub(user(db.me)) : null }),
    config: () => ({ plans: PLANS, gifts: GIFTS, cats: CATS }),
    hosts: () => ({ hosts: db.hosts.filter(h => h.visible) }),
    logout: () => { db.me = null; return {}; },
    "demo-login": b => { db.me = b.role === "admin" ? 1 : 2; const u = user(db.me); u.status = "active"; return { user: pub(u) }; },
    register: b => {
      if (db.users.some(u => u.email === b.email.toLowerCase())) fail("這個 Email 已經註冊過了", 409);
      const d = new Date(); d.setFullYear(d.getFullYear() - 18);
      if (!b.birth || new Date(b.birth) > d) fail("需年滿 18 歲才能註冊");
      const u = { id: ++db.seq, nick: b.nick, email: b.email.toLowerCase(), role: "member", points: 0, status: "active", gender: b.gender, birth: b.birth, created: now(), last_login: now(), favs: [], checked: "" };
      db.users.push(u); add(u, 100, "signup", "新會員體驗點數"); db.me = u.id; return { user: pub(u) };
    },
  };
  const member = {
    history: (b, u) => ({ ledger: db.ledger.filter(l => l.uid === u.id), orders: db.orders.filter(o => o.uid === u.id) }),
    profile: (b, u) => { u.nick = b.nick.trim() || u.nick; u.gender = b.gender; return { user: pub(u) }; },
    fav: (b, u) => { u.favs = u.favs.filter(x => x !== b.id); if (b.on) u.favs.push(b.id); return { user: pub(u) }; },
    checkin: (b, u) => { if (u.checked === today()) fail("今天已經簽到過了"); u.checked = today(); add(u, 5, "checkin", "每日簽到"); return { user: pub(u) }; },
    topup: (b, u) => {
      if (db.orders.filter(o => o.uid === u.id && o.status === "pending").length >= 3) fail("已有 3 筆待審核的儲值申請,請等候處理");
      const o = { id: ++db.seq, uid: u.id, ...PLANS[b.plan], status: "pending", at: now() }; db.orders.unshift(o); return { order: o.id };
    },
    "call/start": (b, u) => {
      const h = db.hosts.find(x => x.id === b.id); if (h.status !== "online") fail("主播目前無法接聽");
      const points = add(u, -h.price, "call", "視訊 " + h.name); db.call = { price: h.price, name: h.name, started: now(), billed: 1 };
      return { points, price: h.price };
    },
    "call/beat": (b, u) => {
      const c = db.call; if (!c) return { active: false, points: u.points };
      const due = Math.floor((now() - c.started) / 60) + 1 - c.billed, pay = Math.min(due, Math.floor(u.points / c.price));
      for (let i = 0; i < pay; i++) add(u, -c.price, "call", "視訊 " + c.name);
      c.billed += pay; const active = pay === due && !b.end; if (!active) db.call = null;
      return { active, points: u.points, cost: c.billed * c.price };
    },
    "call/end": (b, u) => member["call/beat"]({ end: true }, u),
    gift: (b, u) => { if (!db.call) fail("通話已結束"); const [i, n, cost] = GIFTS[b.gift]; return { points: add(u, -cost, "gift", `${i} ${n} → ${db.call.name}`) }; },
  };
  const admin = {
    stats: () => ({ members: db.users.filter(u => u.role === "member").length, new_today: db.users.filter(u => u.role === "member" && u.created > now() - DAY).length,
      suspended: db.users.filter(u => u.status === "suspended").length, pending: db.orders.filter(o => o.status === "pending").length,
      revenue: db.orders.filter(o => o.status === "approved").reduce((a, o) => a + o.nt, 0),
      spent: -db.ledger.filter(l => ["call", "gift"].includes(l.kind)).reduce((a, l) => a + l.delta, 0), calls: db.call ? 1 : 0, hosts: db.hosts.filter(h => h.visible).length }),
    users: q => page(db.users.filter(u => (!q.q || (u.email + u.nick).toLowerCase().includes(q.q.toLowerCase())) && (!q.status || u.status === q.status)).sort(byId), q),
    ledger: q => page(db.ledger.filter(l => l.uid === +q.id), q),
    hosts: () => ({ rows: db.hosts }),
    orders: q => page(db.orders.filter(o => !q.status || o.status === q.status).map(o => ({ ...o, nick: user(o.uid).nick, email: user(o.uid).email }))
      .sort((a, b) => (b.status === "pending") - (a.status === "pending") || byId(a, b)), q),
    log: q => page(db.log, q),
    user: (b, me) => {
      const u = user(b.id); if (u === me) fail("不能變更自己的狀態或角色");
      if (b.status) { u.status = b.status; audit(b.status === "suspended" ? "停權" : "復權", u.email); }
      if (b.role) { u.role = b.role; audit(b.role === "admin" ? "設為管理員" : "取消管理員", u.email); }
      return {};
    },
    points: b => { const u = user(b.id); if (!b.delta) fail("點數不能為 0"); const points = add(u, b.delta, "admin", b.note); audit("調整點數", `${u.email} ${b.delta > 0 ? "+" : ""}${b.delta}(${b.note})`); return { points }; },
    reset: b => { audit("重設密碼", user(b.id).email); return { password: "(示範模式不產生密碼)" }; },
    host: b => {
      const old = db.hosts.find(h => h.id === b.id);
      if (old) Object.assign(old, b); else db.hosts.push({ ...b, id: ++db.seq, hue1: Math.random() * 360 | 0, hue2: Math.random() * 360 | 0, created: now(), rank: { day: 0, week: 0, month: 0 } });
      audit(old ? "編輯主播" : "新增主播", b.name + (b.visible ? "" : "(下架)")); return {};
    },
    order: b => {
      const o = db.orders.find(x => x.id === b.id); if (o.status !== "pending") fail("這筆訂單不存在或已處理過");
      o.status = b.status; if (b.status === "approved") add(user(o.uid), o.points, "topup", "儲值訂單 #" + o.id);
      audit(b.status === "approved" ? "核准儲值" : "拒絕儲值", `#${o.id} ${user(o.uid).email}`); return {};
    },
  };
  return async (path, body) => {
    const [p, qs] = path.split("?"), input = body || Object.fromEntries(new URLSearchParams(qs));
    db = store.get("demo", null) || db; // 前台與後台開在不同分頁時保持同步
    const me = db.me && user(db.me);
    let out;
    if (open[p]) out = open[p](input);
    else if (!me) fail("請先登入", 401);
    else if (p.startsWith("admin/")) { if (me.role !== "admin") fail("需要管理員權限", 403); out = admin[p.slice(6)](input, me); }
    else out = member[p](input, me);
    store.set("demo", db);
    return JSON.parse(JSON.stringify(out));
  };
})();
