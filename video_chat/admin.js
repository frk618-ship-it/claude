// Lumi 管理後台。這裡只是畫面;權限由伺服器逐一檢查每個 admin/ API。
(async () => {
  "use strict";
  let me = null, tab = "stats", page = 1, filter = {}, rows = [], cats = [], askFn = null, ticket = 0;
  const STATUS = { active: "正常", suspended: "停權" };
  const pill = (t, warn) => `<span class="pill ${warn ? "warn" : ""}">${t}</span>`;
  const table = (heads, body, empty) => `<div class="table"><table><thead><tr>${heads.map(h => `<th class="${h[0] === "#" ? "n" : ""}">${h.replace("#", "")}</th>`).join("")}</tr></thead>
    <tbody>${body.join("") || `<tr><td colspan="${heads.length}" class="muted">${empty}</td></tr>`}</tbody></table></div>`;

  function gate(msg) { $("#panel").hidden = true; $("#gate").hidden = false; $("#gateMsg").textContent = msg; }
  function failed(e) { if (e.code === 401 || e.code === 403) gate(e.message); else toast(e.message); }
  function ask(title, text, fn) { $("#askTitle").textContent = title; $("#askText").textContent = text; $("#askForm .err").textContent = ""; askFn = fn; $("#askModal").showModal(); }
  onSubmit($("#askForm"), async () => { await askFn(); $("#askModal").close(); });

  const views = {
    stats: s => `<div class="stats">${[["members", "會員總數"], ["new_today", "今日新會員"], ["pending", "待審核儲值"], ["suspended", "停權帳號"], ["revenue", "近 30 天已核准 NT$"], ["spent", "近 30 天消費點數"], ["calls", "進行中的通話"], ["hosts", "上架主播"]]
      .map(([k, l]) => `<div><b>${num(s[k])}</b><span>${l}</span></div>`).join("")}</div>`,
    users: d => table(["會員", "Email", "#點數", "角色", "狀態", "註冊時間", "最近登入", ""], d.rows.map(u => `<tr><td>${esc(u.nick)}</td><td>${esc(u.email)}</td><td class="n">${num(u.points)}</td>
      <td>${u.role === "admin" ? pill("管理員") : "會員"}</td><td>${pill(STATUS[u.status], u.status !== "active")}</td><td>${when(u.created)}</td><td>${when(u.last_login)}</td><td><button class="btn" data-user="${u.id}">管理</button></td></tr>`), "找不到符合的會員"),
    orders: d => table(["單號", "會員", "Email", "#金額", "#點數", "申請時間", "狀態", ""], d.rows.map(o => `<tr><td>#${o.id}</td><td>${esc(o.nick)}</td><td>${esc(o.email)}</td><td class="n">NT$ ${num(o.nt)}</td><td class="n">${num(o.points)}</td><td>${when(o.at)}</td>
      <td>${pill(ORDER_TXT[o.status], o.status === "pending")}</td><td>${o.status === "pending" ? `<button class="btn primary" data-order="${o.id}" data-to="approved">核准</button> <button class="btn" data-order="${o.id}" data-to="rejected">拒絕</button>` : ""}</td></tr>`), "沒有儲值申請"),
    hosts: d => table(["主播", "年齡", "地區", "分類", "#點/分", "狀態", "前台", ""], d.rows.map(h => `<tr><td>${esc(h.name)}</td><td>${h.age}</td><td>${esc(h.city)}</td><td>${esc(h.cat)}</td><td class="n">${num(h.price)}</td>
      <td>${h.status === "online" ? "在線" : "離線"}</td><td>${h.visible ? "上架" : pill("下架", true)}</td><td><button class="btn" data-host="${h.id}">編輯</button></td></tr>`), "還沒有主播"),
    log: d => table(["時間", "管理員", "動作", "內容"], d.rows.map(l => `<tr><td>${when(l.at)}</td><td>${esc(l.nick)}</td><td>${esc(l.action)}</td><td class="wide">${esc(l.detail)}</td></tr>`), "還沒有操作紀錄"),
  };
  const options = (label, o) => `<select data-filter="status" aria-label="${label}"><option value="">全部狀態</option>${Object.entries(o).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select>`;
  const FILTERS = {
    users: () => `<input type="search" data-filter="q" placeholder="搜尋 Email 或暱稱" aria-label="搜尋會員">${options("會員狀態", STATUS)}`,
    orders: () => options("訂單狀態", ORDER_TXT),
    hosts: () => '<button class="btn primary sm" data-host="0">新增主播</button>',
  };

  async function load() {
    const my = ++ticket, qs = new URLSearchParams({ ...filter, page });
    try {
      const d = await api(`admin/${tab}?${qs}`); if (my !== ticket) return; // 只採用最後一次查詢的結果
      rows = d.rows || []; $("#body").innerHTML = views[tab](d);
      $("#pager").innerHTML = d.pages > 1 ? `<button class="btn sm" data-page="-1" ${page <= 1 ? "disabled" : ""}>上一頁</button><span class="muted small">${d.page} / ${d.pages},共 ${num(d.total)} 筆</span><button class="btn sm" data-page="1" ${page >= d.pages ? "disabled" : ""}>下一頁</button>` : "";
    } catch (e) { failed(e); }
  }
  function show(t) {
    tab = t; page = 1; filter = {}; $("#body").innerHTML = "";
    $$("#tabs .tab").forEach(b => { b.classList.toggle("active", b.dataset.tab === t); if (b.dataset.tab === t) $("#title").textContent = b.textContent; });
    $("#filters").innerHTML = FILTERS[t]?.() || ""; load();
  }

  // ---------- 會員 ----------
  async function openUser(u) {
    const self = u.id === me.id, off = self ? "disabled" : "";
    $("#userBody").innerHTML = `<div><h3>${esc(u.nick)}</h3><p class="muted small">${esc(u.email)} · ${GENDER[u.gender]} · 生日 ${esc(u.birth)}</p></div>
      <p>目前 <b>${num(u.points)}</b> 點 · ${STATUS[u.status]} · ${u.role === "admin" ? "管理員" : "會員"}</p>
      <form class="stack" id="ptsForm"><div class="two"><label>加減點數<input name="delta" type="number" step="1" required placeholder="例如 100 或 -50"></label><label>原因<input name="note" required maxlength="60"></label></div><p class="err" role="alert"></p><button class="btn block">調整點數</button></form>
      <div class="row gap"><button class="btn sm" data-act="status" ${off}>${u.status === "active" ? "停權" : "解除停權"}</button><button class="btn sm" data-act="role" ${off}>${u.role === "admin" ? "取消管理員" : "設為管理員"}</button><button class="btn sm" data-act="reset" ${off}>重設密碼</button></div>
      ${self ? '<p class="muted small">這是你自己的帳號,不能變更狀態、角色或在此重設密碼。</p>' : ""}
      <div class="acc list" id="userLedger"></div><button class="btn ghost block" data-close>關閉</button>`;
    if (!$("#userModal").open) $("#userModal").showModal();
    onSubmit($("#ptsForm"), async f => { const r = await api("admin/points", { id: u.id, delta: Number(f.delta), note: f.note }); toast("點數已調整"); u.points = r.points; openUser(u); load(); });
    $$("[data-act]", $("#userBody")).forEach(b => b.addEventListener("click", () => act(u, b.dataset.act)));
    try {
      const l = await api("admin/ledger?id=" + u.id);
      $("#userLedger").innerHTML = l.rows.map(x => `<div class="item"><span>${esc(x.note)}<br><span class="muted small">${when(x.at)}</span></span><b class="${x.delta > 0 ? "plus" : ""}">${x.delta > 0 ? "+" : ""}${num(x.delta)}</b></div>`).join("") || '<p class="muted small">沒有點數紀錄。</p>';
    } catch (e) { failed(e); }
  }
  function act(u, kind) {
    if (kind === "reset") return ask("重設密碼", `${u.nick} 會立即被登出,並改用一組新的臨時密碼。`, async () => {
      const r = await api("admin/reset", { id: u.id });
      setTimeout(() => ask("臨時密碼", `${r.password} — 只會顯示這一次,請轉交給會員並提醒登入後修改。`, async () => {}), 50);
    });
    const next = kind === "status" ? (u.status === "active" ? "suspended" : "active") : (u.role === "admin" ? "member" : "admin");
    const title = { suspended: "停權這位會員?", active: "解除停權?", admin: "設為管理員?", member: "取消管理員權限?" }[next];
    const text = { suspended: "會立即登出,且無法再登入。", active: "會員可以重新登入。", admin: "可以查看所有會員資料並調整點數,需重新登入。", member: "將無法再進入後台,需重新登入。" }[next];
    ask(title, `${u.nick}(${u.email}):${text}`, async () => { await api("admin/user", { id: u.id, [kind]: next }); u[kind] = next; openUser(u); load(); });
  }

  // ---------- 主播 ----------
  function openHost(h) {
    const f = $("#hostForm"); f.reset(); f.dataset.id = h?.id || ""; $(".err", f).textContent = ""; $("#hostTitle").textContent = h ? "編輯主播" : "新增主播";
    f.cat.innerHTML = cats.map(c => `<option>${esc(c)}</option>`).join("");
    for (const k of ["name", "age", "city", "cat", "price", "status", "bio"]) if (h) f.elements[k].value = h[k];
    f.tags.value = h ? h.tags.join(",") : ""; f.is_new.checked = h ? !!h.is_new : true; f.visible.checked = h ? !!h.visible : true;
    $("#hostModal").showModal();
  }
  onSubmit($("#hostForm"), async (v, f) => {
    const b = { ...v, age: +v.age, price: +v.price, tags: v.tags.split(/[,,、]/).map(t => t.trim()).filter(Boolean), is_new: +f.is_new.checked, visible: +f.visible.checked };
    if (f.dataset.id) b.id = +f.dataset.id;
    await api("admin/host", b); $("#hostModal").close(); toast("已儲存"); load();
  });

  // ---------- 事件 ----------
  document.addEventListener("click", e => {
    const t = e.target.closest("[data-tab],[data-page],[data-user],[data-host],[data-order]"); if (!t) return;
    const d = t.dataset;
    if (d.tab) show(d.tab);
    else if (d.page) { page += +d.page; load(); }
    else if (d.user) openUser({ ...rows.find(u => u.id === +d.user) });
    else if (d.host) openHost(rows.find(h => h.id === +d.host));
    else if (d.order) {
      const o = rows.find(x => x.id === +d.order), ok = d.to === "approved";
      ask(ok ? "核准這筆儲值?" : "拒絕這筆儲值?", `#${o.id} ${o.nick}:NT$ ${num(o.nt)}。${ok ? `請先確認已收款,核准後立即入帳 ${num(o.points)} 點。` : "不會入帳,且無法復原。"}`, async () => {
        try { await api("admin/order", { id: o.id, status: d.to }); toast(ok ? "已核准並入帳" : "已拒絕"); } finally { load(); }
      });
    }
  });
  let wait;
  $("#filters").addEventListener("input", e => { if (!e.target.dataset.filter) return; clearTimeout(wait); wait = setTimeout(() => { filter[e.target.dataset.filter] = e.target.value; page = 1; load(); }, 250); });
  $("#demoAdmin").addEventListener("click", async () => { await api("demo-login", { role: "admin" }); start(); });

  async function start() {
    try {
      me = (await api("me")).user; cats = (await api("config")).cats;
      if (me?.role !== "admin") return gate(me ? "目前登入的帳號不是管理員。" : "請先以管理員帳號登入。");
      $("#gate").hidden = true; $("#panel").hidden = false; $("#who").textContent = me.nick; show("stats");
    } catch (e) { gate(e.message); }
  }
  start();
})();
