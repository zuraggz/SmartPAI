// One-Tap Shopping demo client. Talks only to our backend; never to a bank.
// All server text is inserted with textContent (no innerHTML with data).
"use strict";

const $ = (s) => document.querySelector(s);
const el = (tag, attrs = {}, ...kids) => {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") n.className = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else if (v !== null && v !== undefined && v !== false) n.setAttribute(k, v);
  }
  for (const k of clean(kids)) n.append(k instanceof Node ? k : document.createTextNode(String(k)));
  return n;
};
function clean(list) { return list.flat(Infinity).filter((k) => k !== null && k !== undefined && k !== false); }
const fmt = (minor) => {
  const s = (minor / 100).toFixed(2);
  return (s.endsWith(".00") ? s.slice(0, -3) : s) + "₾";
};
// **bold** -> <strong>, safely
const rich = (text) => {
  const span = el("span");
  String(text).split("**").forEach((part, i) => span.append(i % 2 ? el("strong", {}, part) : document.createTextNode(part)));
  return span;
};
const gradeClass = (g) => "grade g-" + g[0];

let token = localStorage.getItem("token");
let S = null;               // last state
let lastHash = "";
let tab = "chat";
let openOfferId = null;
let waiting = false;
const deviceId = localStorage.getItem("device") || (() => {
  const d = "dev-" + Math.random().toString(36).slice(2, 10); localStorage.setItem("device", d); return d;
})();

async function api(method, path, body) {
  const res = await fetch(path, {
    method, headers: { "Content-Type": "application/json", ...(token ? { Authorization: "Bearer " + token } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (res.status === 401) { signOut(); throw new Error("Please sign in again"); }
  if (!res.ok) throw new Error(data.error || "Request failed");
  return data;
}

function toast(text, ms = 4200) {
  const t = $("#toast"); t.textContent = text; t.classList.remove("hidden");
  clearTimeout(toast._t); toast._t = setTimeout(() => t.classList.add("hidden"), ms);
}

// ---------------------------------------------------------------- sign in
function signOut() { token = null; localStorage.removeItem("token"); S = null; lastHash = "";
  $("#app").classList.add("hidden"); $("#login").classList.remove("hidden"); }

$("#login-btn").addEventListener("click", async () => {
  const name = $("#login-name").value.trim() || "Nika";
  const r = await api("POST", "/api/login", { name });
  token = r.token; localStorage.setItem("token", token);
  localStorage.setItem("seenNotif", "0");
  boot();
});
$("#login-name").addEventListener("keydown", (e) => { if (e.key === "Enter") $("#login-btn").click(); });

function boot() {
  $("#login").classList.add("hidden"); $("#app").classList.remove("hidden");
  const h = location.hash.slice(1); if (["chat", "offers", "wallet", "orders"].includes(h)) showTab(h);
  refresh();
}

// ---------------------------------------------------------------- tabs
const TITLES = { chat: "Assistant", offers: "Offers", wallet: "Wallet", orders: "Orders" };
function showTab(name) {
  tab = name;
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("hidden", t.id !== "tab-" + name));
  document.querySelectorAll(".tabbar button").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  $("#tab-title").textContent = TITLES[name];
  history.replaceState(null, "", "#" + name);
  if (name === "chat") scrollChat();
}
document.querySelectorAll("[data-tab]").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));

// ---------------------------------------------------------------- polling
async function refresh() {
  if (!token) return;
  try {
    const s = await api("GET", "/api/state");
    const h = JSON.stringify(s);
    if (h !== lastHash) { lastHash = h; S = s; render(); }
  } catch (e) { /* offline or signed out */ }
}
setInterval(refresh, 1500);
setInterval(() => { const d = new Date(); $("#clock").textContent = d.getHours() + ":" + String(d.getMinutes()).padStart(2, "0");
  tickTimer(); }, 1000);

function timerText(o) {
  const left = Math.max(0, Math.round(o.expires_at - Date.now() / 1000));
  return left ? `Offer valid for ${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}` : "Offer expired: tap to re-check the price";
}
function tickTimer() {
  const t = document.getElementById("offer-timer");
  const o = S && openOfferId && S.offers.find((x) => x.offer_id === openOfferId);
  if (t && o) t.textContent = timerText(o);
}

function render() {
  const w = S.wallet;
  $("#wallet-pill").textContent = w.mode === "wallet" ? "👛 " + fmt(w.available_minor) : (w.has_card ? "💳 " + w.card_mask.slice(-4) : "💳 add card");
  $("#mode-line").textContent = (S.mode.ai ? "Claude agents" : "Built-in agents") + " · " +
    (S.mode.search === "live" ? "real web search" : "demo shops") + " · " + S.mode.tbc + " payments";
  renderChat(); renderOffers(); renderWallet(); renderOrders(); renderDemo(); handleNotifications();
  if (openOfferId) renderSheet();
}

// ---------------------------------------------------------------- chat
function scrollChat() { const c = $("#chat"); c.scrollTop = c.scrollHeight; }

function msgButton(b) {
  const isBuy = b.action === "buy";
  return el("button", { class: isBuy ? "buy" : "", onclick: () => doAction(b) }, b.label);
}

function doAction(b) {
  if (b.action === "send") return sendChat(b.text);
  if (b.action === "buy") return buy(b.offer_id);
  if (b.action === "open_offer") return openOffer(b.offer_id);
  if (b.action === "open_wallet") return showTab("wallet");
  if (b.action === "open_orders") return showTab("orders");
  if (b.action === "edit_request" || b.action === "focus_chat") { showTab("chat"); $("#chat-input").focus(); }
}

function renderChat() {
  const c = $("#chat");
  const atBottom = c.scrollHeight - c.scrollTop - c.clientHeight < 60;
  c.replaceChildren();
  for (const m of S.chat) {
    const bubble = el("div", { class: "msg " + m.role }, rich(m.text));
    const btns = (m.meta && m.meta.buttons) || [];
    if (btns.length && m.role === "assistant") bubble.append(el("div", { class: "btns" }, btns.map(msgButton)));
    c.append(bubble);
  }
  const searching = S.requests.some((r) => r.status === "searching");
  if (waiting || searching) c.append(el("div", { class: "typing" }, "Assistant is working…"));
  if (atBottom || waiting) scrollChat();
}

async function sendChat(text) {
  text = (text || "").trim(); if (!text) return;
  showTab("chat"); waiting = true; renderChat();
  try { await api("POST", "/api/chat", { text }); } catch (e) { toast(e.message); }
  waiting = false; await refresh(); scrollChat();
}
$("#chat-form").addEventListener("submit", (e) => { e.preventDefault(); const i = $("#chat-input"); const t = i.value; i.value = ""; sendChat(t); });

// ---------------------------------------------------------------- buy
async function buy(offerId, confirmed = false) {
  const o = S.offers.find((x) => x.offer_id === offerId);
  if (!o) return toast("Offer not found");
  try {
    const r = await api("POST", `/api/offers/${offerId}/buy`, { amount_minor: o.amount_minor, device_id: deviceId, confirmed });
    if (r.status === "confirm_required") {
      if (confirm(`Confirm with Face ID / PIN: pay ${fmt(o.amount_minor)}?`)) return buy(offerId, true);
      return;
    }
    toast(r.message || r.status);
    await refresh();
    if (r.new_offer_id) openOffer(r.new_offer_id);
    else if (r.status === "ordered") { closeSheet(); showTab("orders"); }
    else if (r.status === "insufficient_funds") { closeSheet(); showTab("wallet"); }
  } catch (e) { toast(e.message); await refresh(); }
}

// ---------------------------------------------------------------- offers
function offerCard(o) {
  const live = o.status === "open" && !o.expired;
  return el("div", { class: "card" },
    el("div", { class: "between" },
      el("h4", {}, o.item.title),
      el("span", { class: "status " + (o.expired ? "expired" : o.status) }, o.expired ? "expired" : o.status)),
    el("div", { class: "row tiny muted" }, el("span", { class: gradeClass(o.grade) }, o.grade), `${o.score}/100 · ${o.item.site}`,
      o.item.whitelisted ? el("span", { class: "wl" }, "✓ whitelisted") : null,
      o.source === "live" ? el("span", { class: "live" }, "🌐 LIVE") : null),
    el("div", { class: "between", style: "margin-top:8px" },
      el("span", { class: "total" }, fmt(o.amount_minor)),
      el("div", { class: "row" },
        el("button", { class: "secondary", onclick: () => openOffer(o.offer_id) }, "Details"),
        live ? el("button", { class: "primary", onclick: () => buy(o.offer_id) }, "Buy " + fmt(o.amount_minor)) : null)),
    o.reason && !live ? el("div", { class: "tiny muted", style: "margin-top:6px" }, o.reason) : null);
}

function renderOffers() {
  const box = $("#offers"); box.replaceChildren();
  const open = S.offers.filter((o) => o.status === "open" && !o.expired);
  $("#offer-badge").textContent = open.length; $("#offer-badge").classList.toggle("hidden", !open.length);
  const watching = S.requests.filter((r) => ["searching", "watching"].includes(r.status));
  if (watching.length) {
    box.append(el("div", { class: "section-title" }, "Searching"));
    for (const r of watching) box.append(el("div", { class: "card between" },
      el("div", {}, el("div", {}, r.summary), el("div", { class: "tiny muted" }, r.status === "watching" ? "No exact match yet · watching" : "Searching…")),
      el("button", { class: "link danger", onclick: async () => { await api("POST", `/api/requests/${r.id}/cancel`); refresh(); } }, "Stop")));
  }
  box.append(el("div", { class: "section-title" }, "Ready to buy"));
  if (!open.length) box.append(el("div", { class: "empty" }, "No open offers. Tell the assistant what you want."));
  open.forEach((o) => box.append(offerCard(o)));
  const past = S.offers.filter((o) => !(o.status === "open" && !o.expired)).slice(0, 8);
  if (past.length) { box.append(el("div", { class: "section-title" }, "Earlier")); past.forEach((o) => box.append(offerCard(o))); }
}

function openOffer(id) { openOfferId = id; renderSheet(); $("#sheet").classList.remove("hidden"); }
function closeSheet() { openOfferId = null; $("#sheet").classList.add("hidden"); }
$("#sheet").addEventListener("click", (e) => { if (e.target.id === "sheet") closeSheet(); });

function bars(b) {
  const W = { preference_match: 40, price: 25, seller_trust: 20, delivery: 15 };
  const names = { preference_match: "Preference match", price: "Price", seller_trust: "Seller trust", delivery: "Delivery" };
  return el("div", { class: "bars" }, Object.keys(W).flatMap((k) => [
    el("span", {}, names[k]), el("div", { class: "bar" }, el("i", { style: `width:${(100 * b[k]) / W[k]}%` })),
    el("span", { class: "muted" }, `${b[k]}/${W[k]}`)]));
}

function renderSheet() {
  const o = S.offers.find((x) => x.offer_id === openOfferId);
  const body = $("#sheet-body");
  if (!o) { body.replaceChildren(el("div", { class: "grip" }), el("div", { class: "empty" }, "Loading offer…")); return; }
  const live = o.status === "open" && !o.expired;
  body.replaceChildren(...clean([
    el("div", { class: "grip" }),
    el("div", { class: "between" }, el("div", { class: "tiny muted" }, `#${o.rank} pick · ${o.item.site}`),
      el("button", { class: "link", onclick: closeSheet }, "Close")),
    el("h3", { style: "margin:4px 0" }, o.item.title),
    o.source === "live" ? el("div", { class: "row tiny" }, el("span", { class: "live" }, "🌐 Found on a real shop"),
      el("a", { href: o.item.url, target: "_blank", rel: "noopener noreferrer" }, "Open listing ↗")) : null,
    el("div", { class: "row" }, el("span", { class: gradeClass(o.grade) }, o.grade), el("b", {}, `${o.score}/100`),
      el("span", { class: "muted tiny" }, `size ${o.item.variant.size} · ${o.item.variant.color || ""}`),
      o.item.whitelisted ? el("span", { class: "wl" }, "✓ whitelisted") : el("span", { class: "tiny muted" }, "not whitelisted")),
    bars(o.breakdown_scores),
    el("ul", { class: "pc" }, o.pros.map((p) => el("li", {}, "✅ " + p)), o.cons.map((c) => el("li", {}, "⚠️ " + c))),
    o.margin_note ? el("div", { class: "tiny muted" }, o.margin_note) : null,
    el("div", { class: "card", style: "margin-top:10px" },
      el("div", { class: "between" }, el("span", {}, "Total"), el("span", { class: "total" }, fmt(o.amount_minor))),
      el("div", { class: "tiny muted" }, `item ${fmt(o.breakdown.item)} + delivery ${fmt(o.breakdown.delivery)} · arrives in ${o.delivery_estimate} · returns: ${o.return_policy}`),
      el("div", { class: "tiny muted" }, "Paid from: " + o.payment_method_label),
      o.simulated ? el("div", { class: "simnote" }, "Simulated checkout: this demo searches real shops but doesn't place real orders on them. " +
        (o.delivery_fee_known ? "" : "Delivery fee wasn't shown on the listing, so it isn't included.")) : null),
    live ? el("button", { class: "primary big", onclick: () => buy(o.offer_id) }, `Buy for ${fmt(o.amount_minor)}`)
         : el("div", { class: "status " + (o.expired ? "expired" : o.status), style: "display:block;text-align:center;padding:10px" },
             (o.expired ? "expired" : o.status) + (o.reason ? " · " + o.reason : "")),
    live ? el("div", { id: "offer-timer", class: "tiny muted", style: "text-align:center;margin-top:6px" }, timerText(o)) : null,
    o.expired ? el("button", { class: "secondary", style: "width:100%;margin-top:8px", onclick: () => buy(o.offer_id) }, "Re-check price") : null,
    o.why_first ? el("div", {}, el("div", { class: "section-title" }, "Why this pick"), el("div", { class: "tiny" }, o.why_first)) : null,
    o.alternatives.length ? el("div", { class: "section-title" }, "Other options") : null,
    o.alternatives.map((a) => el("div", { class: "card" },
      el("div", { class: "between" }, el("h4", {}, `#${a.rank} ${a.title}`), el("span", { class: gradeClass(a.grade) }, a.grade)),
      el("div", { class: "tiny muted" }, `${fmt(a.price_minor)} · ${a.site} · ${a.score}/100` + (a.within_budget ? "" : " · over budget, within your 10% margin")),
      el("ul", { class: "pc" }, a.pros.slice(0, 3).map((p) => el("li", {}, "✅ " + p)), a.cons.slice(0, 2).map((c) => el("li", {}, "⚠️ " + c))),
      live || ["expired", "cancelled", "failed"].includes(o.status) || o.expired
        ? el("button", { class: "secondary", onclick: () => choose(o.request_id, a.id) }, "Choose this instead") : null)),
    o.head_to_head.length ? el("div", { class: "section-title" }, "How they compare") : null,
    o.head_to_head.map((h) => el("div", { class: "tiny", style: "margin-bottom:6px" }, "• " + h.verdict)),
    o.rejected.length ? el("div", { class: "section-title" }, "Left out") : null,
    o.rejected.map((r) => el("div", { class: "tiny muted" }, `• ${r.title}: ${r.reason}`))]));
}

async function choose(requestId, candidateId) {
  try { const r = await api("POST", `/api/requests/${requestId}/choose`, { candidate_id: candidateId });
    await refresh(); openOffer(r.offer_id); toast("New offer ready"); } catch (e) { toast(e.message); }
}

// ---------------------------------------------------------------- notifications (push stand-in)
function handleNotifications() {
  const seen = Number(localStorage.getItem("seenNotif") || 0);
  const fresh = S.notifications.filter((n) => n.id > seen);
  if (!fresh.length) return;
  localStorage.setItem("seenNotif", String(Math.max(...fresh.map((n) => n.id))));
  if (seen === 0 && fresh.every((n) => n.kind !== "offer")) return;
  showBanner(fresh[0]);
}

function showBanner(n) {
  const b = $("#banner");
  const o = n.offer_id && S.offers.find((x) => x.offer_id === n.offer_id);
  const live = o && o.status === "open" && !o.expired;
  b.replaceChildren(...clean([
    el("div", { class: "b-app" }, "🛍️ One-Tap Shopping · now"),
    el("div", { class: "b-title" }, (n.kind === "offer" ? "🔔 " : "") + n.title),
    el("div", { class: "b-body" }, n.body),
    live && n.kind === "offer" ? el("div", { class: "btns" },
      el("button", { class: "primary", onclick: () => { hideBanner(); buy(o.offer_id); } }, "Buy " + fmt(o.amount_minor)),
      el("button", { class: "secondary", onclick: () => { hideBanner(); openOffer(o.offer_id); } }, "See options")) : null]));
  b.classList.remove("hidden");
  clearTimeout(showBanner._t); showBanner._t = setTimeout(hideBanner, 9000);
}
function hideBanner() { $("#banner").classList.add("hidden"); }

// ---------------------------------------------------------------- wallet
const KIND = { seed: "Demo balance", topup: "Top-up", hold: "Hold for purchase", hold_release: "Hold released",
  capture: "Purchase", refund: "Refund" };

function renderWallet() {
  const box = $("#wallet"); box.replaceChildren();
  const w = S.wallet;
  if (w.mode === "wallet") {
    box.append(el("div", { class: "card" },
      el("div", { class: "tiny muted" }, "Available"),
      el("div", { class: "balance" }, fmt(w.available_minor)),
      w.held_minor ? el("div", { class: "tiny muted" }, `${fmt(w.held_minor)} on hold for a purchase in progress`) : null,
      el("div", { class: "section-title" }, "Top up"),
      el("div", { class: "row" }, [20, 50, 100].map((a) => el("button", { class: "secondary", onclick: () => topUp(a) }, "+" + a + "₾"))),
      el("div", { class: "tiny muted", style: "margin-top:8px" },
        S.mode.mock_bank ? "Opens a MOCK payment page (no real money)." : "Opens the bank's payment page.")));
    box.append(el("div", { class: "section-title" }, "Activity"));
    const led = el("div", { class: "card ledger" });
    for (const e of S.ledger) led.append(el("div", {},
      el("span", {}, KIND[e.kind] || e.kind, e.offer_id ? el("span", { class: "muted tiny" }, " · " + e.offer_id) : null),
      el("span", { class: e.amount_minor > 0 ? "pos" : "neg" }, (e.amount_minor > 0 ? "+" : "−") + fmt(Math.abs(e.amount_minor)))));
    box.append(led);
  } else {
    box.append(el("div", { class: "card" },
      el("div", { class: "tiny muted" }, "Payment card"),
      el("div", { class: "balance", style: "font-size:24px" }, w.has_card ? "💳 " + w.card_mask : "No card saved"),
      el("button", { class: "primary", onclick: saveCard }, w.has_card ? "Replace card" : "Save a card"),
      el("div", { class: "tiny muted", style: "margin-top:8px" }, "Card details are typed only on the payment page, never in this app.")));
  }
  box.append(el("div", { class: "section-title" }, "Shop whitelist (searched first)"));
  box.append(el("div", { class: "card" }, S.whitelist.length ? S.whitelist.map((d, i) => el("div", {}, `${i + 1}. ${d}`))
    : el("div", { class: "muted" }, "Empty"), el("div", { class: "tiny muted", style: "margin-top:6px" }, "Change it in chat: “add shop.ge”, “remove shop.ge”, “put shop.ge first”.")));
  box.append(el("div", { class: "section-title" }, "Delivery"));
  box.append(el("div", { class: "card tiny" }, `${S.user.name} · ${S.user.phone}`, el("br"), `${S.user.address}, ${S.user.city}`));
  box.append(el("button", { class: "link danger", onclick: signOut }, "Sign out"));
}

async function topUp(a) {
  try { const r = await api("POST", "/api/wallet/topups", { amount: a }); location.href = r.approval_url; }
  catch (e) { toast(e.message); }
}
async function saveCard() {
  try { const r = await api("POST", "/api/cards"); location.href = r.approval_url; } catch (e) { toast(e.message); }
}

// ---------------------------------------------------------------- orders
function renderOrders() {
  const box = $("#orders"); box.replaceChildren();
  if (!S.orders.length) { box.append(el("div", { class: "empty" }, "No orders yet.")); return; }
  for (const o of S.orders) box.append(el("div", { class: "card" },
    el("div", { class: "between" }, el("h4", {}, o.title), el("span", { class: "status " + o.status }, o.status.replace("_", " "))),
    el("div", { class: "tiny muted" }, `#${o.shop_order_number} · ${o.shop_domain}`),
    el("div", { class: "between", style: "margin-top:6px" }, el("b", {}, fmt(o.total_minor)), el("span", { class: "tiny" }, "arrives in " + o.delivery_estimate)),
    el("div", { class: "tiny muted" }, "Shop paid by " + (o.shop_payment_ref.startsWith("bis:") ? "bank transfer" : "company card")),
    o.status === "confirmed" && S.demo ? el("button", { class: "link danger tiny", onclick: () => demo("shop-cancel", { order_id: o.id }) }, "Demo: shop cancels this order") : null));
}

// ---------------------------------------------------------------- demo panel
function renderDemo() {
  const panel = $("#demo");
  panel.classList.toggle("hidden", !S.demo);
  if (!S.demo) return;
  const sel = $("#price-listing");
  if (!sel.options.length) for (const [id, l] of Object.entries(S.demo.listings))
    sel.append(el("option", { value: id }, `${l.title} (${l.shop})`));
  const sec = $("#security"); sec.replaceChildren();
  if (!S.security_events.length) sec.textContent = "No prompt-injection attempts seen yet.";
  const seen = new Map();
  for (const e of S.security_events) { const k = e.url + e.quote; seen.set(k, { ...e, n: (seen.get(k)?.n || 0) + 1 }); }
  for (const e of seen.values()) sec.append(el("div", { class: "sec-item" }, el("b", {}, e.site), el("br"),
    `“${e.quote}” · ignored, listing dropped` + (e.n > 1 ? ` · seen in ${e.n} searches` : "")));
  document.querySelectorAll("#search-mode button").forEach((x) => x.classList.toggle("on", x.dataset.mode === S.mode.search));
  const a = S.ai, pct = Math.min(100, (100 * a.spent_usd) / a.budget_usd);
  $("#ai-meter").replaceChildren(
    el("div", { class: "meter" }, el("i", { style: `width:${pct}%` })),
    a.enabled ? `Claude spend: $${a.spent_usd.toFixed(3)} of $${a.budget_usd.toFixed(2)} cap · search ${a.models.search}, others ${a.models.supervisor}`
      : "Claude not set up: agents run on built-in rules (see README).");
  $("#mode-info").textContent = `TBC_MODE=${S.mode.tbc} · USER_PAYMENT_MODE=${S.mode.payment} · request parsing: ${S.mode.ai ? "Claude" : "built-in rules"}`;
}

function showBis(r) {
  const box = $("#bis-result"); box.replaceChildren(el("div", {}, el("b", {}, r.message)));
  for (const st of (r.report && r.report.steps) || []) box.append(el("div", { class: "bis-step " + (st.ok ? "ok" : "bad") },
    st.step, el("br"), el("code", {}, JSON.stringify(st.result).slice(0, 220))));
}
document.querySelectorAll("#search-mode button").forEach((b) => b.addEventListener("click", () => {
  if (!token) return toast("Start the demo first");
  demo("search-mode", { mode: b.dataset.mode });
}));

async function demo(action, body = {}) {
  try {
    if (action === "bis-check") $("#bis-result").textContent = "Calling the TBC sandbox…";
    const r = await api("POST", "/api/demo/" + action, body);
    if (action === "bis-check") showBis(r);
    toast(r.message || "Done");
    if (action === "reset") { signOut(); return; }
    refresh();
  } catch (e) { toast(e.message); }
}
document.querySelectorAll("[data-demo]").forEach((b) => b.addEventListener("click", () => {
  const a = b.dataset.demo;
  if (a === "price") return demo("price", { listing_id: $("#price-listing").value, price: $("#price-value").value });
  if (a === "reset" && !confirm("Reset the demo? This clears all data.")) return;
  demo(a);
}));
document.querySelectorAll("[data-say]").forEach((b) => b.addEventListener("click", () => {
  if (!token) return toast("Start the demo first");
  sendChat(b.dataset.say);
}));

if (token) boot();
