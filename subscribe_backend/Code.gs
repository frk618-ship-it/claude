/**
 * Subscriber list for the daily digest email: a Google Apps Script bound to a private Google Sheet.
 *
 * The website posts {action: subscribe, email}; the address stays "pending" until its owner opens the
 * confirmation link and presses the button (nobody can sign up someone else). The daily GitHub Actions
 * job reads the active list with LIST_KEY and reports whom it has mailed, so nobody gets an issue twice.
 * Setup steps: subscribe_backend/README.md. Addresses never leave the Sheet except to that job.
 */
var SHEET = 'subscribers';
var HEAD = ['email', 'status', 'token', 'created', 'confirmed', 'last_mail', 'last_issue'];
var COL = {email: 1, status: 2, token: 3, created: 4, confirmed: 5, last_mail: 6, last_issue: 7};
var MAIL_GAP_MS = 10 * 60 * 1000;     // at most one confirmation mail per address in 10 minutes
var MAX_CONFIRM_PER_DAY = 50;
var MAX_ROWS = 1000;

/** Run once from the editor: creates the sheet and the key, then prints the key in the log. */
function setup() {
  sheet_();
  var p = PropertiesService.getScriptProperties();
  if (!p.getProperty('LIST_KEY')) p.setProperty('LIST_KEY', newToken_());
  Logger.log('SUBSCRIBE_KEY = ' + p.getProperty('LIST_KEY'));
}

function doPost(e) {
  var q = (e && e.parameter) || {};
  if (q.action === 'subscribe') return json_(subscribe_(q));
  if (q.action === 'unsubscribe') return json_(setStatus('unsubscribe', q.t));   // one-click (RFC 8058)
  var key = PropertiesService.getScriptProperties().getProperty('LIST_KEY');
  if (!key || q.key !== key) return json_({ok: false, error: 'forbidden'});
  if (q.action === 'list') return json_(list_(String(q.issue || '')));
  if (q.action === 'sent') return json_(sent_(String(q.issue || ''), String(q.tokens || '').split(',')));
  return json_({ok: false, error: 'unknown action'});
}

/** Links in mails open a page with a button: mail scanners that follow links must not change anything. */
function doGet(e) {
  var q = (e && e.parameter) || {};
  var act = q.a === 'unsubscribe' ? 'unsubscribe' : 'confirm';
  var token = /^[0-9a-f]{32,64}$/.test(q.t || '') ? q.t : '';
  var label = act === 'confirm' ? '確認訂閱' : '取消訂閱';
  var html = '<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1">' +
    '<div style="font:16px/1.7 sans-serif;max-width:420px;margin:12vh auto;padding:24px;text-align:center">' +
    '<h1 style="font-size:22px">靶材產業每日摘要</h1><p id="m">請按下按鈕' + label + '。</p>' +
    '<button id="b" style="font:inherit;font-weight:600;padding:12px 28px;border:0;border-radius:6px;background:#173c66;color:#fff">' + label + '</button></div>' +
    '<script>var b=document.getElementById("b"),m=document.getElementById("m");b.onclick=function(){b.disabled=true;m.textContent="處理中…";' +
    'google.script.run.withSuccessHandler(function(r){m.textContent=r.message;b.style.display="none";})' +
    '.withFailureHandler(function(){m.textContent="暫時無法處理,請稍後再試。";b.disabled=false;}).setStatus("' + act + '","' + token + '");};</script>';
  return HtmlService.createHtmlOutput(html).setTitle(label);
}

function subscribe_(q) {
  var done = {ok: true, message: '確認信已寄出,請到信箱點開連結完成訂閱。沒收到請看垃圾信件匣。'};
  if (q.website) return done;                                   // honeypot field, filled in by bots only
  var email = String(q.email || '').trim().toLowerCase();
  if (email.length > 200 || !/^[a-z0-9][a-z0-9._%+-]*@[a-z0-9-]+(\.[a-z0-9-]+)+$/.test(email)) {
    return {ok: false, message: 'Email 格式不正確,請再檢查一次。'};
  }
  var lock = LockService.getScriptLock();
  lock.waitLock(20000);
  try {
    var sh = sheet_(), rows = rows_(sh), now = new Date(), i = find_(rows, COL.email, email);
    // Same answer for an address already on the list: the form must not reveal who subscribed.
    if (i >= 0 && rows[i][COL.status - 1] === 'active') return done;
    if (i >= 0 && rows[i][COL.last_mail - 1] && now - new Date(rows[i][COL.last_mail - 1]) < MAIL_GAP_MS) return done;
    if (i < 0 && rows.length >= MAX_ROWS) return {ok: false, message: '訂閱人數已滿,請聯絡網站管理者。'};
    if (!takeQuota_(now)) return {ok: false, message: '今天的申請太多,請明天再試。'};
    var token = newToken_(), row = i + 2;
    if (i < 0) {
      sh.appendRow([email, 'pending', token, now.toISOString(), '', now.toISOString(), '']);
    } else {
      sh.getRange(row, COL.status, 1, 2).setValues([['pending', token]]);
      sh.getRange(row, COL.last_mail).setValue(now.toISOString());
    }
    var link = ScriptApp.getService().getUrl() + '?a=confirm&t=' + token;
    MailApp.sendEmail({to: email, name: '靶材產業新聞', subject: '請確認訂閱靶材產業每日摘要',
      body: '您好:\n\n有人用這個信箱訂閱「靶材產業每日摘要」。請開啟以下連結並按「確認訂閱」:\n' + link +
        '\n\n如果不是您本人申請,請忽略這封信,不會再收到任何信件。'});
    return done;
  } finally {
    lock.releaseLock();
  }
}

/** Also called from the pages of doGet through google.script.run (so no trailing underscore). */
function setStatus(act, token) {
  var bad = {ok: false, message: '連結已失效,請重新訂閱。'};
  if (!/^[0-9a-f]{32,64}$/.test(String(token || ''))) return bad;
  var lock = LockService.getScriptLock();
  lock.waitLock(20000);
  try {
    var sh = sheet_(), rows = rows_(sh), i = find_(rows, COL.token, String(token));
    if (act === 'unsubscribe') {
      if (i >= 0) sh.deleteRow(i + 2);                          // the address is removed, not just switched off
      return {ok: true, message: '已取消訂閱,您的 Email 也已從名單刪除。'};
    }
    if (i < 0) return bad;
    if (rows[i][COL.status - 1] !== 'active') {
      sh.getRange(i + 2, COL.status).setValue('active');
      sh.getRange(i + 2, COL.confirmed).setValue(new Date().toISOString());
    }
    return {ok: true, message: '訂閱完成,之後每天會收到摘要。'};
  } finally {
    lock.releaseLock();
  }
}

/** Active subscribers who have not received this issue yet. */
function list_(issue) {
  var out = rows_(sheet_()).filter(function (r) {
    return r[COL.status - 1] === 'active' && String(r[COL.last_issue - 1]) !== issue;
  }).map(function (r) { return {email: r[COL.email - 1], token: r[COL.token - 1]}; });
  return {ok: true, subscribers: out};
}

function sent_(issue, tokens) {
  var lock = LockService.getScriptLock();
  lock.waitLock(20000);
  try {
    var sh = sheet_(), n = 0;
    rows_(sh).forEach(function (r, i) {
      if (tokens.indexOf(r[COL.token - 1]) >= 0) { sh.getRange(i + 2, COL.last_issue).setValue(issue); n++; }
    });
    return {ok: true, marked: n};
  } finally {
    lock.releaseLock();
  }
}

function takeQuota_(now) {
  var p = PropertiesService.getScriptProperties(), day = now.toISOString().slice(0, 10);
  var n = p.getProperty('DAY') === day ? Number(p.getProperty('COUNT') || 0) : 0;
  if (n >= MAX_CONFIRM_PER_DAY || MailApp.getRemainingDailyQuota() < 1) return false;
  p.setProperties({DAY: day, COUNT: String(n + 1)});
  return true;
}

function sheet_() {
  var ss = SpreadsheetApp.getActiveSpreadsheet(), sh = ss.getSheetByName(SHEET);
  if (!sh) {
    sh = ss.insertSheet(SHEET);
    sh.getRange(1, 1, 1000, HEAD.length).setNumberFormat('@');  // plain text: no date or formula conversion
    sh.appendRow(HEAD);
  }
  return sh;
}
function rows_(sh) { var n = sh.getLastRow() - 1; return n > 0 ? sh.getRange(2, 1, n, HEAD.length).getValues() : []; }
function find_(rows, col, v) { for (var i = 0; i < rows.length; i++) if (rows[i][col - 1] === v) return i; return -1; }
function newToken_() { return (Utilities.getUuid() + Utilities.getUuid()).replace(/-/g, ''); }
function json_(o) { return ContentService.createTextOutput(JSON.stringify(o)).setMimeType(ContentService.MimeType.JSON); }
