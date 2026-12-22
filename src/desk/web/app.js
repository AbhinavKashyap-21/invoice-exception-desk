"use strict";
// The review screen. Text from invoices is only ever set as text, never as HTML.

const TITLES = {
  MISSING_FIELD: "Something is missing", LOW_CONFIDENCE: "The readers were not sure", VALUE_IN_NOTE: "A note changes a value",
  ARITHMETIC_ERROR: "The sums are wrong", VENDOR_NOT_FOUND: "Unknown vendor",
  VENDOR_AMBIGUOUS: "Vendor has two records", VENDOR_BLOCKED: "Vendor is blocked",
  BANK_CHANGED: "Bank account changed", DUPLICATE_INVOICE: "Already posted", PO_MISSING: "No purchase order",
  PO_NOT_FOUND: "Unknown purchase order", PO_CLOSED: "Purchase order is closed",
  PO_VENDOR_MISMATCH: "Order belongs to another vendor", CURRENCY_MISMATCH: "Wrong currency",
  LINE_NOT_ON_PO: "Not on the order", PRICE_VARIANCE: "Price above the order",
  QTY_OVER_RECEIVED: "Billed for more than arrived", OVER_LIMIT: "Large invoice", APPROVAL_OFF: "Approval by a person is on",
};
const QUEUES = [
  ["in_review", "To review"], ["failed", "Not readable"], ["post_failed", "Not posted"],
  ["posted", "Posted"], ["rejected", "Rejected"],
];
const FIELDS = [
  ["invoice_number", "Invoice no."], ["invoice_date", "Date"], ["vendor_name", "Vendor"],
  ["vendor_tax_id", "Tax ID"], ["bank_account", "Bank account"], ["po_number", "Order no."],
  ["currency", "Currency"], ["subtotal", "Subtotal"], ["tax", "Tax"], ["total", "Total"],
];
const COLUMNS = [["description", "Item"], ["quantity", "Qty"], ["unit_price", "Price"], ["amount", "Amount"]];
const RANK = { critical: 0, high: 1, medium: 2, low: 3 };

const $ = (id) => document.getElementById(id);
const DEMO = "demo" in document.body.dataset; // no accounts: a visitor plays each role in a copy of their own
let token = sessionStorage.getItem("token");
let me = null, state = "in_review", cases = [], open = null, edited = null, zoom = 100, opening = 0;
let counted = {}, listed = null; // what the last drawing showed, so that only changes move

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key in node && key !== "list") node[key] = value;
    else node.setAttribute(key, value);
  }
  node.append(...children.filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}

class Refused extends Error {
  constructor(status, message) { super(message); this.status = status; }
}

async function call(path, options = {}) {
  let answer;
  try {
    answer = await fetch(path, { ...options, headers: { Authorization: `Bearer ${token}`, ...options.headers } });
  } catch {
    throw new Refused(0, "The desk cannot be reached. Check your connection.");
  }
  if (answer.status === 401) signOut(DEMO ? "Your copy has ended. Open a new one." : "Sign in again. The token was not accepted.");
  if (!answer.ok) {
    const body = await answer.json().catch(() => ({}));
    const detail = Array.isArray(body.detail) ? body.detail.map((d) => d.msg).join("; ") : body.detail;
    throw new Refused(answer.status, detail || `The desk answered ${answer.status}.`);
  }
  return answer;
}
const get = async (path) => (await call(path)).json();
const post = async (path, body) =>
  (await call(path, { method: "POST", body: JSON.stringify(body), headers: { "Content-Type": "application/json" } })).json();

let noticeTimer;
function say(text) {
  $("notice").textContent = text;
  $("notice").classList.add("on");
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => $("notice").classList.remove("on"), 6000);
}
const guarded = (work) => (...args) => work(...args).catch((e) => { if (e.status !== 401) say(sentence(e.message)); });
const sentence = (text) => text.charAt(0).toUpperCase() + text.slice(1);
const plain = (code) => (TITLES[code] || code).toLowerCase();
const words = (text) => text.replace(/\b[A-Z]+(_[A-Z]+)+\b/g, plain);
const money = (value, currency = "") =>
  value === null || value === undefined || value === "" || isNaN(value) ? "-"
    : `${Number(value).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} ${currency || ""}`.trim();
const same = (a, b) => String(a ?? "").replace(/[^a-z0-9]/gi, "").toUpperCase() === String(b ?? "").replace(/[^a-z0-9]/gi, "").toUpperCase();

function signOut(problem = "") {
  sessionStorage.removeItem("token");
  token = me = open = edited = listed = null;
  counted = {};
  tie(null);
  $("desk").hidden = true;
  $("login").hidden = DEMO;
  $("welcome").hidden = !DEMO;
  $(DEMO ? "welcome-problem" : "login-problem").textContent = problem;
  $("side").replaceChildren(); $("paper").replaceChildren(); $("queue").replaceChildren();
  if (!DEMO) $("token").focus();
}

async function begin(wanted) {
  const buttons = document.querySelectorAll("#welcome button");
  buttons.forEach((b) => (b.disabled = true));
  $("begin").textContent = "Opening";
  $("welcome-problem").textContent = "";
  state = "in_review";
  try {
    const people = await post("/demo", {});
    sessionStorage.setItem("people", JSON.stringify(people));
    $("desk").classList.add("arriving");
    scrollTo(0, 0);
    await crossOver(() => become("clerk", wanted));
  } catch (e) {
    $("welcome-problem").textContent = e.message;
  } finally {
    $("desk").classList.remove("arriving");
    $("begin").textContent = "Open the desk";
    buttons.forEach((b) => (b.disabled = false));
  }
}

async function become(role, wanted) {
  token = JSON.parse(sessionStorage.getItem("people"))[role];
  sessionStorage.setItem("token", token);
  const at = open?.id;
  me = await get("/me");
  $("welcome").hidden = true;
  $("desk").hidden = false;
  drawRoles();
  await load(!at, wanted);
  if (at) await show(at); // the same case, seen by someone else
}

function drawRoles() {
  $("who").hidden = DEMO;
  $("roles").hidden = !DEMO;
  if (DEMO) $("roles").replaceChildren(...["clerk", "manager", "auditor"].map((role) => el("button", {
    "aria-pressed": String(role === me.role), onclick: () => { if (leaveEdits()) guarded(become)(role); },
  }, sentence(role))));
  if (DEMO) mark($("roles"), $("roles").querySelector("[aria-pressed=true]"));
}

async function start() {
  const link = new URLSearchParams(location.hash.slice(1)).get("token"); // stays in the browser: never sent in a URL
  if (link) { token = link; sessionStorage.setItem("token", link); history.replaceState(null, "", "/"); }
  if (!token) return signOut();
  try { me = await get("/me"); } catch (e) { if (e.status !== 401) signOut(e.message); return; }
  $("login").hidden = $("welcome").hidden = true;
  $("desk").hidden = false;
  drawRoles();
  $("who").textContent = `${me.name}, ${me.role}`;
  await load(true);
}

async function load(pickFirst, wanted) {
  const [counts, found] = await Promise.all([get("/summary"), get(`/cases?state=${state}&limit=200`)]);
  cases = found;
  $("states").replaceChildren(...QUEUES.map(([key, label]) => el("button", {
    "aria-current": key === state, onclick: () => { if (leaveEdits()) { state = key; guarded(load)(true); } },
  }, label, el("b", {}, String(counts[key])))));
  mark($("states"), $("states").querySelector("[aria-current=true]"));
  $("states").querySelectorAll("b").forEach((b, n) => roll(b, counted[QUEUES[n][0]], counts[QUEUES[n][0]]));
  counted = counts;
  drawQueue();
  if (pickFirst) {
    const asked = wanted && (cases.find((c) => findings(c)[0]?.code === wanted) || cases.find((c) => findings(c).some((f) => f.code === wanted)));
    if (cases.length) await show((asked || cases[0]).id);
    else { open = null; tie(null); drawQueue(); $("paper").replaceChildren(); $("side").replaceChildren(el("p", { className: "empty" }, state === "in_review" ? "Nothing to review." : "No cases here.")); }
  }
}

const findings = (item) => (item.decision && item.state !== "posted" ? item.decision.findings : [])
  .slice().sort((a, b) => RANK[a.severity] - RANK[b.severity]);

function drawQueue() {
  const first = listed !== state;
  listed = state;
  settleRows($("queue"), () => {
    $("queue").replaceChildren(...cases.map((item) => {
      const found = findings(item);
      const reasons = [...new Set(found.map((f) => TITLES[f.code] || f.code))];
      return el("button", { "data-id": String(item.id), "aria-current": open?.id === item.id, onclick: () => { if (leaveEdits()) guarded(show)(item.id); } },
        el("div", { className: "top" }, el("span", {}, item.invoice?.vendor_name || `Case ${item.id}`),
          el("span", { className: "money" }, item.invoice ? money(item.invoice.total, item.invoice.currency) : "")),
        el("div", { className: "why" }, reasons.length ? el("b", { className: found[0].severity }, reasons[0]) : item.problem || age(item.received_at),
          reasons.length > 1 ? ` and ${reasons.length - 1} more` : ""));
    }));
    if (cases.length === 200) $("queue").append(el("p", { className: "empty" }, "Showing the oldest 200."));
  }, first);
  mark($("queue"), $("queue").querySelector("[aria-current=true]"));
}
function age(seconds) {
  return new Date(seconds * 1000).toLocaleString("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

const isEdited = () => open && edited && JSON.stringify(edited) !== JSON.stringify(original());
const leaveEdits = () => !isEdited() || confirm("Leave without saving your corrections?");
const blankLine = () => ({ description: "", quantity: "", unit_price: "", amount: "", sku: null });
function original() {
  const invoice = open.invoice || {};
  const out = Object.fromEntries(FIELDS.map(([k]) => [k, invoice[k] ?? ""]));
  const lines = invoice.lines?.length ? invoice.lines : open.state === "failed" ? [blankLine()] : [];
  out.lines = lines.map((x) => Object.fromEntries(Object.entries(x).map(([k, v]) => [k, v ?? (k === "sku" ? null : "")])));
  return out;
}

async function show(id) {
  const turn = ++opening;
  const found = await get(`/cases/${id}/review`);
  if (turn !== opening) return; // another case was opened meanwhile
  const again = open?.id === id && $("page-0"); // the same page, after a correction or seen by someone else
  open = found;
  edited = original();
  drawQueue();
  bringIntoView($("queue"), $("queue").querySelector("[aria-current=true]"));
  drawSide(!again);
  if (again) drawSpots(); else await drawPaper();
  const about = findings(open).findIndex((f) => open.places[f.where]);
  if (turn === opening && about >= 0) drawSpots(findings(open)[about].where, document.querySelectorAll("#side button.reason")[about], "stay");
}

async function drawPaper() {
  const id = open.id;
  const bar = el("div", { className: "bar" },
    el("span", {}, open.route === "scan" ? "Scanned: positions on the page are not known" : open.pages.length ? "Click a reason or a field to find it here" : "No preview"),
    el("button", { title: "Smaller", "aria-label": "Smaller", onclick: () => resize(-25) }, "\u2212"),
    el("button", { title: "Larger", "aria-label": "Larger", onclick: () => resize(25) }, "+"),
    el("button", { onclick: guarded(original_file) }, "Open file"));
  const sheets = open.pages.map((size, n) => {
    const sheet = el("div", { className: "sheet", id: `page-${n}` });
    sheet.style.width = `${zoom}%`;
    sheet.style.aspectRatio = `${size.width} / ${size.height}`;
    return sheet;
  });
  $("paper").replaceChildren(bar, ...sheets);
  $("paper").scrollTop = 0;
  drawSpots();
  document.querySelectorAll(".spot").forEach((s, n) => { s.style.setProperty("--i", n); s.classList.add("enter"); });
  if (!$("desk").classList.contains("arriving"))
    sheets.forEach((sheet, n) => move(sheet, [{ opacity: 0, transform: "translateY(36px) rotate(.8deg)" }, { opacity: 1, transform: "none" }], { delay: n * 45 }));
  await Promise.all(sheets.map(async (sheet, n) => {
    const url = URL.createObjectURL(await (await call(`/cases/${id}/pages/${n}`)).blob());
    if (!sheet.isConnected) return URL.revokeObjectURL(url);
    const image = el("img", { alt: `Page ${n + 1} of the invoice`, onload: () => { URL.revokeObjectURL(url); sheet.classList.add("ready"); } });
    image.src = url;
    await image.decode().catch(() => {}); // so the page never arrives blank
    sheet.prepend(image);
  }));
}
function resize(by) {
  zoom = Math.min(250, Math.max(50, zoom + by));
  document.querySelectorAll(".sheet").forEach((s) => (s.style.width = `${zoom}%`));
  follow();
}
async function original_file() {
  const tab = window.open("", "_blank");
  try {
    const url = URL.createObjectURL(await (await call(`/cases/${open.id}/document`)).blob());
    if (tab) tab.location = url;
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  } catch (e) { tab?.close(); throw e; }
}
function drawSpots(now, from, stay) {
  const entering = stay && document.querySelector(".spot.enter");
  document.querySelectorAll(".spot").forEach((s) => s.remove());
  const marked = new Map(findings(open).filter((f) => f.where).reverse().map((f) => [f.where, f.severity]));
  if (now && !marked.has(now)) marked.set(now, "");
  for (const [where, severity] of marked) {
    const place = open.places[where];
    const sheet = place && $(`page-${place.page}`);
    if (!sheet) continue;
    const [x0, y0, x1, y1] = place.box;
    const spot = el("div", { className: `spot ${severity} ${where === now ? "now" : ""}` });
    Object.assign(spot.style, { left: `${x0 * 100}%`, top: `${y0 * 100}%`, width: `${(x1 - x0) * 100}%`, height: `${(y1 - y0) * 100}%` });
    sheet.append(spot);
    if (entering) { spot.style.setProperty("--i", 0); spot.classList.add("enter"); }
    if (where === now && !stay) spot.scrollIntoView({ block: "center", inline: "nearest", behavior: calm.matches ? "auto" : "smooth" });
  }
  tie(now ? from : null);
}

const may = (what) => me.may.includes(what);
const canEdit = () => may("correct") && ["in_review", "failed"].includes(open.state);

function drawSide(fresh) {
  tie(null);
  const invoice = open.invoice || {};
  const parts = [el("div", {}, el("div", { className: "title" }, el("h2", {}, invoice.vendor_name || `Case ${open.id}`),
    el("h2", { className: "money" }, open.invoice ? money(invoice.total, invoice.currency) : "")),
  el("p", { className: "sub" }, `Case ${open.id}, received ${age(open.received_at)}${open.erp_id ? `, posted as ${open.erp_id}` : ""}`))];
  parts.push(drawReasons(), drawFields(), drawLines(), drawActions());
  $("side").replaceChildren(...parts.filter(Boolean));
  $("side").classList.toggle("enter", Boolean(fresh));
  $("side").scrollTop = 0;
  if (may("audit")) guarded(drawLog)(open.id);
}

function drawReasons() {
  const box = el("div", { className: "reasons" });
  if (open.problem) box.append(el("div", { className: "reason high" }, el("b", {}, open.state === "failed" ? "Could not be read" : "The ERP did not take it"), open.problem));
  for (const f of findings(open))
    box.append(el("button", { className: `reason ${f.severity}`, onclick: (e) => drawSpots(f.where, e.currentTarget) }, el("b", {}, TITLES[f.code] || f.code), f.message));
  if (!box.childElementCount && open.state === "in_review") box.append(el("div", { className: "reason good" }, "No problems are left. It needs a person's approval."));
  return box.childElementCount ? el("div", {}, el("h3", {}, open.state === "failed" ? "What happened" : "Why it is here"), box) : null;
}

const doubtful = (name) => ["", "told: "].some((p) => open.doubts.includes(p + name.replaceAll("_", " ")));
const flagged = (where) => findings(open).some((f) => f.where === where && f.code !== "LOW_CONFIDENCE");

function box(where, value, label, onchange) {
  const input = el("input", {
    value, readOnly: !canEdit(), autocomplete: "off", spellcheck: false, "aria-label": label, onfocus: () => drawSpots(where, input),
    oninput: () => { onchange(input.value); input.classList.toggle("changed", input.value !== value); drawActions(true); },
  });
  return input;
}

function drawFields() {
  const grid = el("div", { className: "fields" });
  const vendor = open.erp?.vendors.length === 1 ? open.erp.vendors[0] : null;
  for (const [name, label] of FIELDS) {
    const input = box(name, edited[name], label, (v) => (edited[name] = v));
    input.id = `field-${name}`;
    const cell = el("div", {}, input);
    if (doubtful(name)) {
      input.classList.add("doubt");
      const seen = open.readings.map((r, i) => `reader ${i + 1} saw ${r[name] || "nothing"}`).join(", ");
      cell.append(el("p", { className: "note doubt" }, `Check this: ${seen || "not found on the page"}`));
    }
    if (flagged(name)) input.classList.add("bad");
    if (name === "bank_account" && vendor && !same(vendor.bank_account, edited[name]))
      cell.append(el("p", { className: "note bad" }, `On record: ${vendor.bank_account}`));
    if (name === "vendor_name" && open.erp?.vendors.length > 1) {
      for (const v of open.erp.vendors) cell.append(el("p", { className: "note bad" }, `${v.id}: ${v.name}, account ${v.bank_account}`));
      cell.append(el("p", { className: "note" }, "Ask whoever keeps the vendor list to close one of these, then approve here."));
    }
    if (name === "vendor_name" && vendor && !same(vendor.name, edited[name])) cell.append(el("p", { className: "note" }, `On record: ${vendor.name}`));
    if (name === "currency" && open.erp?.order && open.erp.order.currency !== edited[name])
      cell.append(el("p", { className: "note bad" }, `Order is in ${open.erp.order.currency}`));
    grid.append(el("label", { htmlFor: input.id }, label), cell);
  }
  return el("div", {}, el("h3", {}, "On the invoice"), grid);
}

function drawLines() {
  const rows = edited.lines.map((line, n) => {
    const ordered = open.erp?.lines[n];
    return el("tr", {}, ...COLUMNS.map(([name, label]) => {
      const where = `lines.${n}.${name}`;
      const input = box(name === "description" ? `lines.${n}` : where, line[name], `Line ${n + 1} ${label}`, (v) => (line[name] = v));
      if (doubtful(`line ${n + 1} ${name}`)) input.classList.add("doubt");
      if (flagged(where) || (name === "description" && flagged(`lines.${n}`))) input.classList.add("bad");
      const cell = el("td", {}, input);
      const bad = flagged(where) ? "note bad" : "note";
      if (ordered && name === "unit_price") cell.append(el("p", { className: bad }, `order ${money(ordered.unit_price)}`));
      if (ordered && name === "quantity") cell.append(el("p", { className: bad }, `received ${ordered.received}${Number(ordered.billed) ? `, ${ordered.billed} billed` : ""}`));
      if (name === "description" && open.erp?.order && !ordered) cell.append(el("p", { className: "note bad" }, "not on the order"));
      return cell;
    }));
  });
  const again = (change) => { change(); const old = $("lines"); old.replaceWith(drawLines()); drawActions(true); };
  return el("div", { id: "lines" }, el("h3", {}, "Lines"),
    doubtful("number of lines") && el("p", { className: "note doubt" }, `Count the lines: ${open.readings.map((r, i) => `reader ${i + 1} saw ${r.lines?.length ?? 0}`).join(", ")}`),
    el("table", {}, el("thead", {}, el("tr", {}, ...COLUMNS.map(([, label]) => el("th", {}, label)))), el("tbody", {}, ...rows)),
    canEdit() && el("div", {},
      el("button", { className: "quiet", onclick: () => again(() => edited.lines.push(blankLine())) }, "Add a line"),
      edited.lines.length > 0 && el("button", { className: "quiet", onclick: () => again(() => edited.lines.pop()) }, "Remove the last line")));
}

function drawActions(replace) {
  const old = $("act");
  const reason = old?.querySelector("textarea")?.value || "";
  let content = null;
  if (canEdit()) {
    const changed = isEdited();
    const stops = changed ? [] : open.cannot_approve;
    const why = el("textarea", { rows: 2, id: "reason", placeholder: changed ? "What did you check?" : "Why? This is kept in the audit log." });
    if (replace) why.value = reason;
    content = el("div", { className: "act", id: "act" },
      ...stops.map((s) => el("p", { className: "stop" }, `${sentence(words(s))}.`)),
      el("label", { htmlFor: "reason" }, "Reason"), why,
      el("div"));
    const row = content.lastChild;
    row.replaceChildren(...(changed
      ? [el("button", { className: "primary", onclick: guarded(save) }, "Save corrections"), el("button", { onclick: () => { edited = original(); drawSide(); } }, "Undo")]
      : open.state === "in_review"
        ? [el("button", { className: "primary", disabled: stops.length > 0, onclick: guarded(() => settle("approve")) }, "Approve"),
          el("button", { className: "danger", onclick: guarded(() => settle("reject")) }, "Reject")]
        : [el("p", { className: "sub grow" }, "Type in what the invoice shows, or reject the file."),
          el("button", { className: "danger", onclick: guarded(() => settle("reject")) }, "Reject")]));
  } else if (open.state === "post_failed" && may("retry")) {
    content = el("div", { className: "act", id: "act" }, el("div", {}, el("button", {
      className: "primary", onclick: guarded(async () => { await post(`/cases/${open.id}/retry`, { version: open.version }); say("Sent to the ERP again."); await load(true); }),
    }, "Post again")));
  }
  if (replace && old && content) old.replaceWith(content);
  return content;
}

function giveReason() {
  const text = $("reason").value.trim();
  if (text.length >= 3) return text;
  $("reason").focus();
  shake($("reason"));
  say("Write a short reason first.");
  return null;
}
async function busy(work) {
  const buttons = document.querySelectorAll("#act button");
  buttons.forEach((b) => (b.disabled = true));
  try { await work(); } catch (e) {
    if (e.status === 409) { say(`${sentence(words(e.message))}. The case was reloaded.`); await load(false); await show(open.id); }
    else { buttons.forEach((b) => (b.disabled = false)); throw new Refused(e.status, words(e.message)); }
  }
}
const settle = async (action) => {
  const reason = giveReason();
  if (!reason) return;
  await busy(async () => {
    const at = cases.findIndex((c) => c.id === open.id);
    await post(`/cases/${open.id}/${action}`, { version: open.version, reason });
    say(action === "approve" ? "Approved. It will be posted to the ERP." : "Rejected.");
    tie(null);
    await Promise.all([stamp(action === "approve" ? "Approved" : "Rejected", action, `by the ${me.role}`), load(false)]);
    const next = cases[Math.min(Math.max(at, 0), cases.length - 1)];
    if (next) await show(next.id); else await load(true);
  });
};
const save = async () => {
  const reason = giveReason();
  if (!reason) return;
  await busy(async () => {
    const before = original();
    const changes = {};
    for (const key of Object.keys(edited))
      if (JSON.stringify(edited[key]) !== JSON.stringify(before[key])) changes[key] = edited[key];
    await post(`/cases/${open.id}/correct`, { version: open.version, changes, reason });
    say("Saved. The rules were run again.");
    const id = open.id;
    if (state !== "in_review") state = "in_review";
    await load(false);
    await show(id);
  });
};

async function drawLog(id) {
  const events = await get(`/cases/${id}/audit`);
  if (open?.id !== id) return;
  $("side").append(el("div", {}, el("h3", {}, "History"), el("div", { className: "log" }, ...events.map((e) =>
    el("p", {}, el("b", {}, `${sentence(e.action.replaceAll("_", " "))} by ${e.actor}`), ` ${age(e.at)}`,
      e.detail.reason ? el("span", {}, `: ${e.detail.reason}`) : null)))));
}

$("login").addEventListener("submit", (event) => {
  event.preventDefault();
  token = $("token").value.trim();
  $("token").value = "";
  sessionStorage.setItem("token", token);
  start();
});
$("begin").addEventListener("click", () => begin());
document.querySelectorAll("[data-try]").forEach((b) => b.addEventListener("click", () => begin(b.dataset.try)));
if (DEMO) $("leave").textContent = "Start over";
$("leave").addEventListener("click", () => { if (!open || leaveEdits()) signOut(); });
window.addEventListener("beforeunload", (event) => { if (open && isEdited()) event.preventDefault(); });
setInterval(() => { if (me && !document.hidden) guarded(load)(!open); }, 15000); // new cases appear by themselves
start();
