// Lumi 前台。會員、點數與計費以伺服器回傳為準,這裡只負責畫面。
(async () => {
  "use strict";
  const state = { user: null, hosts: [], cfg: { plans: [], gifts: [], cats: [] }, cat: "全部", onlineOnly: false, sort: "hot", q: "" };
  const STATUS_TXT = { online: "在線", busy: "通話中", offline: "離線" };
  const SILHOUETTE = '<svg viewBox="0 0 100 80" fill="#fff"><circle cx="50" cy="28" r="18"/><path d="M10 80c0-22 18-36 40-36s40 14 40 36z"/></svg>';
  const byId = id => state.hosts.find(h => h.id === id);
  const isFav = id => !!state.user?.favs.includes(id);
  const attempt = async fn => { try { return await fn(); } catch (e) { toast(e.message); if (e.code === 401) setUser(null); } };

  // ---------- 會員狀態 ----------
  function setUser(u) {
    state.user = u;
    $("#loginBtn").textContent = u ? u.nick : "登入 / 註冊";
    $("#pointsBtn").hidden = !u; $("#adminLink").hidden = u?.role !== "admin";
    if (u) setPoints(u.points);
    $("#checkinBtn").disabled = !!u?.checked_in; $("#checkinBtn").textContent = u?.checked_in ? "今天已簽到" : "簽到";
    renderGrid(); renderFav();
  }
  function setPoints(n) { if (state.user) state.user.points = n; $("#points").textContent = num(n); }
  function needLogin() { if (state.user) return false; openAuth("login"); return true; }
  function openAuth(tab) {
    $$("#authTabs button").forEach(b => b.classList.toggle("active", b.dataset.auth === tab));
    $("#registerForm").hidden = tab !== "register";
    $("#loginForm").hidden = tab !== "login" || !LIVE;
    $("#demoLogin").hidden = tab !== "login" || LIVE;
    if (!$("#authModal").open) $("#authModal").showModal();
  }
  function signedIn({ user }, msg) { $("#authModal").close(); $("#loginForm").reset(); $("#registerForm").reset(); setUser(user); toast(msg); }
  onSubmit($("#loginForm"), async f => { const r = await api("login", f); signedIn(r, `歡迎回來,${r.user.nick}`); });
  onSubmit($("#registerForm"), async f => { const r = await api("register", { ...f, agree: f.agree === "on" }); signedIn(r, `歡迎,${r.user.nick}!已送出 100 點`); });
  $$("[data-demo]").forEach(b => b.addEventListener("click", () => attempt(async () => { const r = await api("demo-login", { role: b.dataset.demo }); signedIn(r, `歡迎,${r.user.nick}`); })));

  // ---------- 會員中心 ----------
  function openAccount() {
    const u = state.user, f = $("#acc-profile");
    $("#accNick").textContent = u.nick; $("#accMail").textContent = `${u.email} · ${num(u.points)} 點`;
    f.nick.value = u.nick; f.gender.value = u.gender; $(".err", f).textContent = "";
    accTab("profile"); $("#accountModal").showModal();
  }
  async function accTab(name) {
    $$("#accTabs .tab").forEach(t => t.classList.toggle("active", t.dataset.acc === name));
    $$(".acc").forEach(p => (p.hidden = p.id !== "acc-" + name));
    if (name !== "ledger" && name !== "orders") return;
    const h = await attempt(() => api("history")); if (!h) return;
    const none = '<p class="muted small">還沒有紀錄。</p>';
    $("#acc-ledger").innerHTML = h.ledger.map(l => `<div class="item"><span>${esc(l.note)}<br><span class="muted small">${when(l.at)} · 餘額 ${num(l.balance)}</span></span><b class="${l.delta > 0 ? "plus" : ""}">${l.delta > 0 ? "+" : ""}${num(l.delta)}</b></div>`).join("") || none;
    $("#acc-orders").innerHTML = h.orders.map(o => `<div class="item"><span>#${o.id} · ${num(o.points)} 點<br><span class="muted small">NT$ ${num(o.nt)} · ${when(o.at)}</span></span><span>${ORDER_TXT[o.status]}</span></div>`).join("") || none;
  }
  onSubmit($("#acc-profile"), async f => { setUser((await api("profile", f)).user); $("#accNick").textContent = state.user.nick; toast("已儲存"); });
  onSubmit($("#acc-password"), async (f, el) => { await api("password", f); el.reset(); toast("密碼已更新,其他裝置已登出"); });
  $("#logoutBtn").addEventListener("click", () => attempt(async () => { await api("logout", {}); $("#accountModal").close(); setUser(null); toast("已登出"); }));

  // ---------- 主播列表 ----------
  function card(h) {
    return `<article class="card" data-id="${h.id}" tabindex="0">
      <div class="thumb" style="background:${bg(h)}">
        <span class="initial">${esc([...h.name][0])}</span>${SILHOUETTE}
        <span class="status ${h.status}"><i></i>${STATUS_TXT[h.status]}</span>
        <button class="fav ${isFav(h.id) ? "on" : ""}" data-fav="${h.id}" aria-label="收藏">${isFav(h.id) ? "♥" : "♡"}</button>
        ${h.is_new ? '<span class="badge-new">新人</span>' : ""}
      </div>
      <div class="info">
        <div class="name"><b>${esc(h.name)}</b><span class="price">${num(h.price)} 點/分</span></div>
        <div class="meta">${h.age} 歲 · ${esc(h.city)}</div>
        <div class="tags">${[h.cat, ...h.tags].slice(0, 3).map(t => `<span class="tag">${esc(t)}</span>`).join("")}</div>
      </div>
    </article>`;
  }
  function renderGrid() {
    const q = state.q.toLowerCase(), order = { online: 0, busy: 1, offline: 2 };
    const cmp = { hot: (a, b) => b.rank.month - a.rank.month, new: (a, b) => b.created - a.created, price: (a, b) => a.price - b.price }[state.sort];
    const list = state.hosts.filter(h =>
      (state.cat === "全部" || (state.cat === "新人" ? h.is_new : h.cat === state.cat)) &&
      (!state.onlineOnly || h.status !== "offline") &&
      (!q || [h.name, h.cat, h.city, ...h.tags].join(" ").toLowerCase().includes(q)))
      .sort((a, b) => order[a.status] - order[b.status] || cmp(a, b));
    $("#grid").innerHTML = list.map(card).join(""); $("#empty").hidden = list.length > 0;
    $("#statOnline").textContent = state.hosts.filter(h => h.status === "online").length;
  }
  function renderFav() {
    const list = state.hosts.filter(h => isFav(h.id));
    $("#favGrid").innerHTML = list.map(card).join(""); $("#favEmpty").hidden = list.length > 0;
  }
  const renderTabs = () => { $("#tabs").innerHTML = ["全部", "新人", ...state.cfg.cats].map(c => `<button class="tab ${c === state.cat ? "active" : ""}" data-cat="${esc(c)}">${esc(c)}</button>`).join(""); };
  function renderRank() {
    const k = $("#rankTabs .active").dataset.r;
    $("#rankList").innerHTML = [...state.hosts].sort((a, b) => b.rank[k] - a.rank[k] || a.id - b.id).slice(0, 15).map((h, i) => `<li data-id="${h.id}" tabindex="0">
      <span class="no">${i + 1}</span><span class="avatar" style="background:${bg(h)}">${esc([...h.name][0])}</span>
      <span><b>${esc(h.name)}</b><br><span class="muted small">${esc(h.city)} · ${esc([h.cat, ...h.tags].join(" / "))}</span></span>
      <span class="tag hide-sm">${STATUS_TXT[h.status]}</span><span class="score">${num(h.rank[k])} 點</span></li>`).join("");
  }
  async function loadHosts() { state.hosts = (await api("hosts")).hosts; renderGrid(); renderFav(); renderRank(); }

  function show(view) {
    $$(".view").forEach(v => (v.hidden = v.id !== "view-" + view));
    $$("#nav a").forEach(a => a.classList.toggle("active", a.dataset.view === view));
    $("#nav").classList.remove("open"); window.scrollTo({ top: 0 });
  }

  // ---------- 主播資料 ----------
  function openProfile(id) {
    const h = byId(id); if (!h) return;
    const on = h.status === "online";
    $("#profileBody").innerHTML = `<button class="close" data-close aria-label="關閉">✕</button>
      <div class="thumb" style="background:${bg(h)}"><span class="initial">${esc([...h.name][0])}</span>${SILHOUETTE}
        <span class="status ${h.status}"><i></i>${STATUS_TXT[h.status]}</span></div>
      <div class="body"><h2>${esc(h.name)}</h2><p>${esc(h.bio)}</p>
        <dl><dt>年齡</dt><dd>${h.age}</dd><dt>地區</dt><dd>${esc(h.city)}</dd><dt>專長</dt><dd>${esc([h.cat, ...h.tags].join("、"))}</dd><dt>費用</dt><dd>${num(h.price)} 點 / 分鐘</dd></dl>
        <div class="actions"><button class="btn primary" data-call="${h.id}" ${on ? "" : "disabled"}>${on ? "開始視訊" : STATUS_TXT[h.status] + ",稍後再試"}</button>
          <button class="btn ghost" data-fav="${h.id}">${isFav(h.id) ? "♥ 已收藏" : "♡ 收藏"}</button></div></div>`;
    if (!$("#profileModal").open) $("#profileModal").showModal();
  }
  async function toggleFav(id) {
    if (needLogin()) return;
    const on = !isFav(id), r = await attempt(() => api("fav", { id, on })); if (!r) return;
    setUser(r.user); toast(on ? "已加入收藏" : "已取消收藏"); if ($("#profileModal").open) openProfile(id);
  }

  // ---------- 視訊房間(對方畫面為模擬)----------
  const REPLIES = ["哈哈真的嗎?", "今天過得怎麼樣?", "我也這麼覺得耶", "你好有趣 😄", "再多說一點嘛", "謝謝你陪我聊天"];
  let room = null, calling = false;
  function addMsg(text, cls = "") {
    const d = document.createElement("div"); d.className = "msg " + cls; d.textContent = text;
    $("#chat").append(d); $("#chat").scrollTop = $("#chat").scrollHeight;
  }
  function openTopup() {
    $("#plans").innerHTML = state.cfg.plans.map((p, i) => `<button class="plan" data-plan="${i}"><b>${num(p.points)} 點</b><small>NT$ ${num(p.nt)}</small></button>`).join("");
    if (!$("#topupModal").open) $("#topupModal").showModal();
  }
  async function spend(fn) {
    try { return await fn(); } catch (e) { if (e.code === 402) openTopup(); toast(e.code === 402 ? "點數不足,請先儲值" : e.message); if (e.code === 401) setUser(null); }
  }
  async function startCall(id) {
    if (calling || room || needLogin()) return;
    calling = true;
    const h = byId(id), r = await spend(() => api("call/start", { id })); calling = false;
    if (!r) return;
    setPoints(r.points); $("#profileModal").close();
    const my = room = { h, start: Date.now(), stream: null };
    $("#room").hidden = false; document.body.style.overflow = "hidden";
    $("#remote").style.background = bg(h); $("#remote").className = "remote live";
    $("#remote").innerHTML = `<span class="initial">${esc([...h.name][0])}</span>`;
    $("#roomHost").innerHTML = `<span class="avatar" style="background:${bg(h)}">${esc([...h.name][0])}</span><span><b>${esc(h.name)}</b><br><small>${num(h.price)} 點/分</small></span>`;
    $("#timer").textContent = "00:00"; $("#chat").innerHTML = ""; $("#camBtn").classList.remove("off"); $("#micBtn").classList.remove("off");
    addMsg(`已接通 ${h.name},每分鐘 ${num(h.price)} 點`, "sys"); addMsg(`嗨 ${state.user.nick}!很高興認識你 👋`);
    let beatAt = 0;
    room.timer = setInterval(async () => {
      const s = Math.floor((Date.now() - my.start) / 1000);
      $("#timer").textContent = `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
      const slot = Math.floor(s / 15); if (slot === beatAt) return; beatAt = slot;
      try {
        const b = await api("call/beat", {}); if (room !== my) return;
        setPoints(b.points); if (!b.active) { closeRoom(); toast("點數用完或連線中斷,通話已結束"); }
      } catch (e) { if (room === my && e.code) { closeRoom(); toast(e.message); } }
    }, 1000);
    try {
      const st = await navigator.mediaDevices.getUserMedia({ video: true, audio: true });
      if (room !== my) return st.getTracks().forEach(t => t.stop()); // 授權前就掛斷
      my.stream = st; $("#selfVideo").srcObject = st;
    } catch { if (room === my) addMsg("未開啟鏡頭", "sys"); }
  }
  function closeRoom() {
    if (!room) return;
    clearInterval(room.timer); room.stream?.getTracks().forEach(t => t.stop()); $("#selfVideo").srcObject = null;
    room = null; $("#room").hidden = true; document.body.style.overflow = ""; attempt(loadHosts);
  }
  async function endCall() {
    if (!room) return;
    const time = $("#timer").textContent, r = attempt(() => api("call/end", {}));
    room.ending = true; const res = await r; closeRoom();
    if (res) { setPoints(res.points); toast(`通話結束 ${time}` + (res.cost ? `,視訊花費 ${num(res.cost)} 點` : "")); }
  }
  async function sendGift(i) {
    if (!room) return;
    const [icon, name, cost] = state.cfg.gifts[i], r = await spend(() => api("gift", { gift: i })); if (!r || !room) return;
    setPoints(r.points);
    const d = document.createElement("div"); d.textContent = `${icon} 送出 ${name}`; $("#giftFly").append(d); setTimeout(() => d.remove(), 3000);
    addMsg(`你送出了 ${icon} ${name}(${cost} 點)`, "sys"); setTimeout(() => room && addMsg(`哇,謝謝你的${name}!${icon}`), 800);
  }

  const INFO = {
    terms: ["服務條款", "使用者需年滿 18 歲,並應尊重每一位聊天對象。違反規範的帳號可能被停權。點數僅供站內使用。"],
    privacy: ["隱私權政策", LIVE ? "註冊時會儲存 Email、暱稱、性別、生日,以及加密雜湊後的密碼;使用時會記錄點數異動、儲值申請與通話時間。管理員可以查看上述資料,但看不到密碼。鏡頭畫面只在你的裝置預覽,不會上傳。"
      : "目前是示範模式,所有資料只存在你的瀏覽器,不會上傳。"],
    help: ["常見問題", "如何開始視訊?<br>登入後點選在線主播,按「開始視訊」。<br><br>點數如何計算?<br>接通時先扣第一分鐘,之後每滿一分鐘扣一次。<br><br>忘記密碼?<br>請聯絡管理員重設。"],
    host: ["成為主播", "主播資料由管理員在後台建立,請聯絡管理員申請。"],
  };

  // ---------- 事件 ----------
  document.addEventListener("click", e => {
    const t = e.target.closest("[data-view],[data-fav],[data-call],[data-cat],[data-plan],[data-info],[data-r],[data-acc],[data-auth],[data-gift],.card,.rank li"); if (!t) return;
    const d = t.dataset;
    if (d.view) { e.preventDefault(); show(d.view); }
    else if (d.fav) toggleFav(+d.fav);
    else if (d.call) startCall(+d.call);
    else if (d.cat) { state.cat = d.cat; renderTabs(); renderGrid(); }
    else if (d.plan) attempt(async () => { await api("topup", { plan: +d.plan }); $("#topupModal").close(); toast("已送出儲值申請,等待管理員確認"); });
    else if (d.info) { e.preventDefault(); const [h, b] = INFO[d.info]; $("#infoBody").innerHTML = `<h3>${h}</h3><p class="muted">${b}</p>`; $("#infoModal").showModal(); }
    else if (d.r) { $$("#rankTabs .tab").forEach(x => x.classList.toggle("active", x === t)); renderRank(); }
    else if (d.acc) accTab(d.acc);
    else if (d.auth) openAuth(d.auth);
    else if (d.gift) sendGift(+d.gift);
    else if (d.id) openProfile(+d.id);
  });
  document.addEventListener("keydown", e => {
    if (e.key === "Enter" && e.target.matches(".card, .rank li")) openProfile(+e.target.dataset.id);
    if (e.key === "Escape" && room && !$("dialog[open]")) endCall();
  });
  $("#search").addEventListener("input", e => { state.q = e.target.value.trim(); renderGrid(); if ($("#view-home").hidden) show("home"); });
  $("#onlineOnly").addEventListener("change", e => { state.onlineOnly = e.target.checked; renderGrid(); });
  $("#sort").addEventListener("change", e => { state.sort = e.target.value; renderGrid(); });
  $("#menuBtn").addEventListener("click", () => $("#nav").classList.toggle("open"));
  $("#pointsBtn").addEventListener("click", openTopup);
  $("#loginBtn").addEventListener("click", () => (state.user ? openAccount() : openAuth("login")));
  $("#randomBtn").addEventListener("click", () => {
    const on = state.hosts.filter(h => h.status === "online");
    if (on.length) openProfile(on[Math.floor(Math.random() * on.length)].id); else toast("目前沒有在線主播");
  });
  $("#checkinBtn").addEventListener("click", () => { if (!needLogin()) attempt(async () => { setUser((await api("checkin", {})).user); toast("簽到成功 +5 點"); }); });
  $("#hangBtn").addEventListener("click", endCall);
  const toggleTrack = (btn, kind) => $(btn).addEventListener("click", () => {
    const t = room?.stream?.getTracks().find(x => x.kind === kind); if (!t) return toast("鏡頭或麥克風未開啟");
    t.enabled = !t.enabled; $(btn).classList.toggle("off", !t.enabled);
  });
  toggleTrack("#camBtn", "video"); toggleTrack("#micBtn", "audio");
  $("#chatForm").addEventListener("submit", e => {
    e.preventDefault(); const v = $("#chatInput").value.trim(); if (!v || !room) return;
    addMsg(v, "me"); $("#chatInput").value = "";
    setTimeout(() => room && addMsg(REPLIES[Math.floor(Math.random() * REPLIES.length)]), 900 + Math.random() * 1200);
  });

  // ---------- 啟動 ----------
  if (!store.get("adult")) $("#ageGate").hidden = false;
  $("#ageYes").addEventListener("click", () => { store.set("adult", true); $("#ageGate").hidden = true; });
  $("#ageNo").addEventListener("click", () => { location.href = "about:blank"; });
  await attempt(async () => {
    state.cfg = await api("config"); renderTabs();
    $("#gifts").innerHTML = state.cfg.gifts.map((g, i) => `<button class="gift" data-gift="${i}"><span>${esc(g[0])}</span>${esc(g[1])}<small>${g[2]}</small></button>`).join("");
    const { user } = await api("me"); await loadHosts(); setUser(user);
  });
  setInterval(() => { if (!room && !document.hidden) loadHosts().catch(() => {}); }, 20000);
})();
