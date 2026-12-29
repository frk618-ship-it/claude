// 前台與後台共用:API 呼叫、跳脫字元、提示訊息、深淺色。
"use strict";
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
// 由 server.py 送出時是 live;直接開檔案或靜態預覽時是 demo,改用 demo-api.js 的模擬資料。
const LIVE = document.documentElement.dataset.mode === "live";

const store = {
  get(k, d) { try { const v = localStorage.getItem("lumi:" + k); return v == null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem("lumi:" + k, JSON.stringify(v)); } catch {} },
};

async function api(path, body) {
  if (!LIVE) return demoApi(path, body);
  let res, data;
  try {
    res = await fetch("/api/" + path, body === undefined ? {} : {
      method: "POST", headers: { "Content-Type": "application/json", "X-Lumi": "1" }, body: JSON.stringify(body),
    });
    data = await res.json();
  } catch { throw new Error("連線失敗,請檢查網路後再試"); }
  if (!res.ok) throw Object.assign(new Error(data.error || "發生錯誤"), { code: res.status });
  return data;
}

const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const num = n => Number(n).toLocaleString("zh-TW");
const when = t => t ? new Date(t * 1000).toLocaleString("zh-TW", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false }) : "—";
const bg = h => `linear-gradient(160deg, hsl(${+h.hue1} 75% 70%), hsl(${+h.hue2} 70% 50%))`;
const GENDER = { m: "男", f: "女", x: "不透露" };
const ORDER_TXT = { pending: "待審核", approved: "已入帳", rejected: "未通過" };

function toast(msg) {
  const t = $("#toast"); t.textContent = msg; t.classList.add("show");
  // 用 modal 開啟的 dialog 會蓋住一般元素,所以把提示放進目前開啟的 dialog
  ($$("dialog[open]").pop() || document.body).append(t);
  clearTimeout(toast.t); toast.t = setTimeout(() => t.classList.remove("show"), 2600);
}

// 表單送出:擋重複點擊,錯誤顯示在表單內的 .err
function onSubmit(form, fn) {
  form.addEventListener("submit", async e => {
    e.preventDefault();
    const btn = $("button:not([type=button])", form), err = $(".err", form);
    btn.disabled = true; if (err) err.textContent = "";
    try { await fn(Object.fromEntries(new FormData(form)), form); }
    catch (x) { if (err) err.textContent = x.message; else toast(x.message); }
    finally { btn.disabled = false; }
  });
}

document.addEventListener("click", e => {
  if (e.target.closest("[data-close]")) e.target.closest("dialog").close();
  else if (e.target.matches("dialog")) e.target.close();
});
{
  const root = document.documentElement, saved = store.get("theme");
  if (saved) root.dataset.theme = saved;
  $("#themeBtn")?.addEventListener("click", () => {
    const dark = root.dataset.theme ? root.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
    root.dataset.theme = dark ? "light" : "dark"; store.set("theme", root.dataset.theme);
  });
  $$(".demo-only").forEach(x => (x.hidden = LIVE));
  $$(".live-only").forEach(x => { x.hidden = !LIVE; $$("input", x).forEach(i => (i.disabled = !LIVE)); });
}
