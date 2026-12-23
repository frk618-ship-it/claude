// Runs subscribe_backend/Code.gs against in-memory stand-ins for the Google services.
const fs = require('fs'), vm = require('vm'), assert = require('assert');
let grid = null; const mails = [], props = {}; let uuid = 0;
const cell = {
  getLastRow: () => grid.length, appendRow: r => grid.push([...r]), deleteRow: n => grid.splice(n - 1, 1),
  getRange: (r, c, h = 1, w = 1) => ({
    setNumberFormat() {}, setValue: v => { grid[r - 1][c - 1] = v; },
    setValues: vs => vs.forEach((row, i) => row.forEach((v, j) => { grid[r - 1 + i][c - 1 + j] = v; })),
    getValues: () => grid.slice(r - 1, r - 1 + h).map(x => x.slice(c - 1, c - 1 + w)) })
};
const P = { getProperty: k => props[k] ?? null, setProperty: (k, v) => { props[k] = v; }, setProperties: o => Object.assign(props, o) };
const ctx = {
  Logger: { log() {} }, PropertiesService: { getScriptProperties: () => P },
  SpreadsheetApp: { getActiveSpreadsheet: () => ({ getSheetByName: () => (grid ? cell : null), insertSheet: () => { grid = []; return cell; } }) },
  LockService: { getScriptLock: () => ({ waitLock() {}, releaseLock() {} }) },
  MailApp: { getRemainingDailyQuota: () => 100, sendEmail: m => mails.push(m) },
  ScriptApp: { getService: () => ({ getUrl: () => 'https://script.google.com/macros/s/X/exec' }) },
  Utilities: { getUuid: () => (++uuid).toString(16).padStart(32, '0').replace(/^(.{8})(.{4})(.{4})(.{4})/, '$1-$2-$3-$4-') },
  ContentService: { MimeType: { JSON: 1 }, createTextOutput: t => ({ setMimeType: () => JSON.parse(t) }) },
  HtmlService: { createHtmlOutput: h => ({ setTitle: () => h }) },
};
vm.createContext(ctx); vm.runInContext(fs.readFileSync(process.argv[2], 'utf8'), ctx);
const post = p => ctx.doPost({ parameter: p });
ctx.setup(); const key = props.LIST_KEY; const list = d => post({ action: 'list', key, issue: d }).subscribers;
for (const bad of ['', 'x', '=cmd@a.com', 'a@b', 'a b@c.com', 'a@c.com,b@c.com', 'a@c.com\nBcc: z@z.com']) assert(!post({ action: 'subscribe', email: bad }).ok, bad);
assert(post({ action: 'subscribe', email: 'bot@x.com', website: 'y' }).ok); assert.equal(mails.length, 0);
const first = post({ action: 'subscribe', email: ' Ann@Example.com ' }); assert(first.ok); assert.equal(mails[0].to, 'ann@example.com');
post({ action: 'subscribe', email: 'ann@example.com' }); assert.equal(mails.length, 1);       // cooldown
assert.equal(list('d1').length, 0);                                                          // pending: no mail yet
const t = mails[0].body.match(/t=([0-9a-f]+)/)[1];
assert(ctx.doGet({ parameter: { a: 'confirm', t } }).includes(t)); assert.equal(list('d1').length, 0); // opening the link changes nothing
assert(!ctx.doGet({ parameter: { a: 'confirm', t: '");alert(1)//' } }).includes('alert(1)'));
assert(ctx.setStatus('confirm', t).ok); assert.equal(list('d1')[0].email, 'ann@example.com');
assert.deepEqual({ ...post({ action: 'subscribe', email: 'ann@example.com' }) }, { ...first }); assert.equal(mails.length, 1); // does not reveal membership
assert(!post({ action: 'list', key: 'wrong' }).ok); assert(!post({ action: 'list' }).ok);
assert.equal(post({ action: 'sent', key, issue: 'd1', tokens: t }).marked, 1); assert.equal(list('d1').length, 0); assert.equal(list('d2').length, 1);
assert(!ctx.setStatus('confirm', 'f'.repeat(64)).ok);
assert(post({ action: 'unsubscribe', t }).ok); assert.equal(grid.length, 1);                  // address removed
for (let i = 0; i < 60; i++) post({ action: 'subscribe', email: `u${i}@x.com` }); assert.equal(mails.length, 50);
console.log('ok');
