// SMARTPAI — კლიენტი. ესაუბრება მხოლოდ ჩვენს backend-ს, არასდროს ბანკს.
// სერვერიდან მოსული ტექსტი ყოველთვის textContent-ით ჩაისმება (არასდროს innerHTML).
"use strict";

const $ = (s) => document.querySelector(s);
const SVGNS = "http://www.w3.org/2000/svg";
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
const icon = (name, cls = "ic") => {
  const svg = document.createElementNS(SVGNS, "svg");
  svg.setAttribute("class", cls);
  const use = document.createElementNS(SVGNS, "use");
  use.setAttribute("href", "#i-" + name);
  svg.append(use);
  return svg;
};
const fmt = (minor) => {
  const s = (minor / 100).toFixed(2);
  return (s.endsWith(".00") ? s.slice(0, -3) : s) + "₾";
};
const rich = (text) => {           // **bold** -> <strong>, უსაფრთხოდ
  const span = el("span");
  String(text).split("**").forEach((part, i) => span.append(i % 2 ? el("strong", {}, part) : document.createTextNode(part)));
  return span;
};
const gradeClass = (g) => "grade g-" + g[0];

// ---------------------------------------------------------------- პროდუქტის გამოსახულება
const PAINT = { black: "#23262f", white: "#fbfaf7", grey: "#98a1b4", navy: "#2b4794", blue: "#3b82f6",
  red: "#e8424f", green: "#2fb978", beige: "#d9c7a4", brown: "#7d5536" };
const SHAPE = {
  shirt: ["M44 20 30 26 18 47l13 8 6-9v57h46V46l6 9 13-8-12-21-14-6-16 11-16-11Z", "M44 20l16 11 16-11"],
  "t-shirt": ["M44 22 26 30 16 50l13 8 7-9v54h48V49l7 9 13-8-10-20-18-8-15 10-17-10Z", "M44 22l15 10 17-10"],
  hoodie: ["M43 24 28 31 17 52l13 8 6-9v52h48V51l6 9 13-8-11-21-15-7-18 12-16-12Z",
           "M43 24c4 9 12 13 17 13s13-4 17-13M56 70h10"],
  jeans: ["M36 22h48l5 80H68L60 58l-8 44H31l5-80Z", "M36 34h48"],
  sneakers: ["M18 80c4-18 14-28 26-26l10 2 10 12c6 7 22 5 30 11 4 3 6 6 6 11H18v-10Z", "M44 56l-8 9M56 62l-7 8"],
  jacket: ["M44 20 30 26 18 47l13 8 6-9v57h46V46l6 9 13-8-12-21-14-6-16 11-16-11Z",
           "M60 31v63M44 20l16 11 16-11"],
};
function productArt(type, color, size = "md", state = "", img = null) {
  const paint = PAINT[color] || "#6f7a90";
  const paths = SHAPE[type] || SHAPE.shirt;
  const box = el("div", { class: `art ${size} ${state}` });
  const svg = document.createElementNS(SVGNS, "svg");
  svg.setAttribute("viewBox", "0 0 120 120");
  const halo = document.createElementNS(SVGNS, "circle");
  halo.setAttribute("cx", "60"); halo.setAttribute("cy", "58"); halo.setAttribute("r", "40");
  halo.setAttribute("fill", paint); halo.setAttribute("opacity", ".14");
  const light = ["white", "beige", "grey"].includes(color);
  svg.append(halo);
  const body = document.createElementNS(SVGNS, "path");
  body.setAttribute("d", paths[0]); body.setAttribute("fill", paint);
  body.setAttribute("stroke", light ? "rgba(22,24,29,.38)" : "rgba(22,24,29,.22)"); body.setAttribute("stroke-width", "1.6");
  body.setAttribute("stroke-linejoin", "round");
  svg.append(body);
  if (paths[1]) {
    const det = document.createElementNS(SVGNS, "path");
    det.setAttribute("d", paths[1]); det.setAttribute("fill", "none");
    det.setAttribute("stroke", light ? "rgba(22,24,29,.34)" : "rgba(255,255,255,.4)"); det.setAttribute("stroke-width", "1.6");
    det.setAttribute("stroke-linecap", "round");
    svg.append(det);
  }
  box.append(svg);
  if (img) {                        // მაღაზიის განცხადების ფოტო; ჩავარდნისას რჩება სილუეტი
    const photo = el("img", { src: img, alt: "", loading: "lazy", decoding: "async" });
    photo.addEventListener("error", () => { photo.remove(); box.classList.remove("photo"); });
    box.classList.add("photo");
    box.append(photo);
  }
  if (state === "ok") box.append(el("div", { class: "stamp ok" }, icon("check")));
  return box;
}

// სტატუსები: ხატულა + ქართული სახელი
const OFFER_STATUS = { open: ["bell", "ღია"], approved: ["clock", "დადასტურებული"], paying: ["clock", "გადახდა"],
  paid: ["clock", "გადახდილი"], ordered: ["check", "შეკვეთილი"], expired: ["clock", "ვადაგასული"],
  cancelled: ["x", "გაუქმებული"], failed: ["x", "ჩაიშალა"] };
const ORDER_STATUS = { confirmed: ["check", "დადასტურებული"], awaiting_transfer: ["clock", "გადარიცხვა"],
  cancelled: ["x", "გაუქმებული"], failed: ["x", "ჩაიშალა"] };
const statusChip = (map, key, expired) => {
  const k = expired ? "expired" : key;
  const [ic, label] = map[k] || ["clock", k];
  return el("span", { class: "status " + k }, icon(ic, "ic xs"), label);
};

// The sign-in is kept across page reloads only if the user ticked "დამიმახსოვრე" (remember me).
// Otherwise the token lives in memory only, so reloading the page shows the login screen again.
if (localStorage.getItem("remember") !== "1") localStorage.removeItem("token");
let token = localStorage.getItem("token");
let S = null, lastHash = "", tab = "chat", openOfferId = null, waiting = false;
const buyState = new Map();        // offer_id -> pending | ok | fail | blank
const deviceId = localStorage.getItem("device") || (() => {
  const d = "dev-" + Math.random().toString(36).slice(2, 10); localStorage.setItem("device", d); return d;
})();

async function api(method, path, body) {
  const res = await fetch(path, {
    method, headers: { "Content-Type": "application/json", ...(token ? { Authorization: "Bearer " + token } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (res.status === 401) { signOut(); throw new Error("გთხოვთ, თავიდან შეხვიდეთ"); }
  if (!res.ok) throw new Error(data.error || "მოთხოვნა ვერ შესრულდა");
  return data;
}

function toast(text, ms = 4200) {
  const t = $("#toast"); t.textContent = text; t.classList.remove("hidden");
  clearTimeout(toast._t); toast._t = setTimeout(() => t.classList.add("hidden"), ms);
}

// ---------------------------------------------------------------- შესვლა
function signOut() { token = null; localStorage.removeItem("token"); localStorage.removeItem("remember"); S = null; lastHash = "";
  $("#app").classList.add("hidden"); $("#login").classList.remove("hidden"); }

$("#login-btn").addEventListener("click", async () => {
  const nameEl = $("#login-name"), emailEl = $("#login-email");
  const name = nameEl.value.trim();
  const email = emailEl.value.trim();
  // Both fields are required: mark the empty ones and don't sign in.
  nameEl.classList.toggle("invalid", !name);
  emailEl.classList.toggle("invalid", !email);
  if (!name || !email) {
    toast(!name && !email ? "შეიყვანეთ სახელი და მეილი" : !name ? "სახელი ცარიელი ვერ იქნება" : "მეილი ცარიელი ვერ იქნება");
    (!name ? nameEl : emailEl).focus();
    return;
  }
  let r;
  try { r = await api("POST", "/api/login", { name, email }); } catch (e) { return toast(e.message); }
  token = r.token;
  if ($("#login-remember").checked) { localStorage.setItem("token", token); localStorage.setItem("remember", "1"); }
  else { localStorage.removeItem("token"); localStorage.removeItem("remember"); }
  localStorage.setItem("seenNotif", "0");
  boot();
});
["#login-name", "#login-email"].forEach((s) =>
  $(s).addEventListener("keydown", (e) => { if (e.key === "Enter") $("#login-btn").click(); }));
["#login-name", "#login-email"].forEach((s) =>
  $(s).addEventListener("input", (e) => { if (e.target.value.trim()) e.target.classList.remove("invalid"); }));

function boot() {
  $("#login").classList.add("hidden"); $("#app").classList.remove("hidden");
  const h = location.hash.slice(1);
  if (h === "wallet" || h === "finance") openProfile("finance");   // back from the bank page after a top-up
  else if (["chat", "offers", "profile", "orders"].includes(h)) showTab(h);
  refresh();
}
// The browser jumps to the element whose id matches the URL hash (#wallet...), which can scroll the
// phone frame and hide its top bar. CSS overflow: clip prevents that; this resets it on older browsers.
window.addEventListener("load", () => { const p = $("#phone"); if (p) p.scrollTop = 0; });

// ---------------------------------------------------------------- ახალი ჩატი
// The current chat moves to history (nothing is deleted), so one tap is enough.
$("#new-chat").addEventListener("click", async () => {
  try {
    const r = await api("POST", "/api/chat/new");
    if (S) S.chat = [];
    lastHash = ""; renderChat(); refresh();
    toast(r.archived ? "წინა ჩატი ისტორიაში შეინახა" : "უკვე ახალ ჩატში ხართ");
    $("#chat-input").focus();
  } catch (e) { toast(e.message); }
});
$("#chat-history").addEventListener("click", () => openHistory());

// ---------------------------------------------------------------- ტაბები
const TITLES = { chat: "ასისტენტი", offers: "შეთავაზებები", profile: "პროფილი", orders: "შეკვეთები" };
// SMARTP + "AI" in the accent colour.
const brand = () => el("span", { class: "brand" }, "SMARTP", el("b", { class: "ai" }, "AI"));
function showTab(name) {
  tab = name;
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("hidden", t.id !== "tab-" + name));
  document.querySelectorAll(".tabbar button").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  $("#tab-title").replaceChildren(name === "chat" ? brand() : TITLES[name]);
  $("#new-chat").classList.toggle("hidden", name !== "chat");
  $("#chat-history").classList.toggle("hidden", name !== "chat");
  history.replaceState(null, "", "#" + name);
  if (name === "chat") scrollChat();
}
document.querySelectorAll("[data-tab]").forEach((b) => b.addEventListener("click", () =>
  b.dataset.tab === "profile" ? openProfile(b.dataset.view || "menu") : showTab(b.dataset.tab)));

// ---------------------------------------------------------------- განახლება
async function refresh() {
  if (!token) return;
  try {
    const s = await api("GET", "/api/state");
    const h = JSON.stringify(s);
    if (h !== lastHash) { lastHash = h; S = s; render(); }
  } catch (e) { /* ოფლაინი ან სესია დასრულდა */ }
}
setInterval(refresh, 1500);
setInterval(() => { const d = new Date();
  $("#clock").textContent = d.getHours() + ":" + String(d.getMinutes()).padStart(2, "0"); tickTimer(); }, 1000);

function timerText(o) {
  const left = Math.max(0, Math.round(o.expires_at - Date.now() / 1000));
  return left ? `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}` : "ვადა გავიდა";
}
function tickTimer() {
  const t = document.getElementById("offer-timer");
  const o = S && openOfferId && S.offers.find((x) => x.offer_id === openOfferId);
  if (t && o) t.textContent = timerText(o);
}

function render() {
  const w = S.wallet;
  $("#wallet-pill").replaceChildren(icon("wallet", "ic sm"),
    w.mode === "wallet" ? fmt(w.available_minor) : (w.has_card ? w.card_mask.slice(-4) : "+"));
  $("#mode-line").textContent = "AI აგენტები";
  renderChat(); renderOffers(); renderProfile(); renderOrders(); renderDemo(); handleNotifications();
  if (openOfferId) renderSheet();
}

// ---------------------------------------------------------------- ჩატი
function scrollChat() { const c = $("#chat"); c.scrollTop = c.scrollHeight; }

function doAction(b) {
  if (b.action === "send") return sendChat(b.text);
  if (b.action === "buy") return buy(b.offer_id);
  if (b.action === "open_offer") return openOffer(b.offer_id);
  if (b.action === "open_wallet") return openProfile("finance");
  if (b.action === "open_daily") return openProfile("daily");
  if (b.action === "open_orders") return showTab("orders");
  if (b.action === "edit_request" || b.action === "focus_chat") { showTab("chat"); $("#chat-input").focus(); }
}

// შეტყობინების დასაწყისში მოსული emoji -> ხატულა
const LEADS = [["🔔", "bell", "m-find", "ნაპოვნია"], ["✅", "check", "m-ok", "შესრულდა"],
  ["❌", "x", "m-bad", "ვერ მოხერხდა"], ["⚠️", "alert", "m-warn", "ყურადღება"],
  ["🛡️", "shield", "m-warn", "უსაფრთხოება"], ["🌐", "globe", "m-find", "ვები"],
  ["🔄", "repeat", "m-find", "ყოველდღიური ძიება"]];

// live = the current chat (offer cards with Buy, reply buttons); otherwise an old chat, read-only
function chatNodes(messages, live) {
  const out = [];
  for (const m of messages) {
    const offerId = m.meta && m.meta.offer_id;
    const offer = offerId && findOffer(offerId);
    if (offer && m.role === "assistant" && !m.text.startsWith("🔄")) {
      out.push(live ? offerCard(offer, true) : historyOfferCard(offer)); continue; }

    let text = m.text, head = null;
    if (m.role === "assistant") {
      const lead = LEADS.find((l) => text.startsWith(l[0]));
      if (lead) { text = text.slice(lead[0].length).trim();
        head = el("div", { class: "msg-head " + lead[2] }, icon(lead[1], "ic sm"), lead[3]); }
    }
    const bubble = el("div", { class: "msg " + m.role }, head, rich(text));
    const btns = (m.meta && m.meta.buttons || []).filter((b) => b.action !== "buy" && b.action !== "open_offer");
    if (live && btns.length && m.role === "assistant")
      bubble.append(el("div", { class: "btns" }, btns.map((b) => el("button", { onclick: () => doAction(b) }, b.label))));
    out.push(bubble);
    if (offer && m.role === "assistant") out.push(live ? offerCard(offer, true) : historyOfferCard(offer));
  }
  return out;
}

function renderChat() {
  const c = $("#chat");
  const atBottom = c.scrollHeight - c.scrollTop - c.clientHeight < 70;
  c.replaceChildren(...chatNodes(S.chat, true));
  const searching = S.requests.some((r) => r.status === "searching");
  if (!S.chat.length && !waiting && !searching)
    c.append(el("div", { class: "chat-empty" },
      el("div", { class: "ce-logo" }, icon("spark")),
      el("div", { class: "ce-title" }, "ახალი ჩატი"),
      el("div", { class: "tiny muted" }, "დაწერეთ, რა გსურთ — მაგ.: მინდა შარვალი, ზომა 32, 100 ლარამდე")));
  if (waiting || searching) c.append(el("div", { class: "typing" }, el("span"), el("span"), el("span")));
  if (atBottom || waiting) scrollChat();
}

async function sendChat(text) {
  text = (text || "").trim(); if (!text) return;
  showTab("chat"); waiting = true; renderChat();
  try { await api("POST", "/api/chat", { text }); } catch (e) { toast(e.message); }
  waiting = false; await refresh(); scrollChat();
}
$("#chat-form").addEventListener("submit", (e) => {
  e.preventDefault(); const i = $("#chat-input"); const t = i.value; i.value = ""; sendChat(t); });

// ---------------------------------------------------------------- ჩატების ისტორია
let sheetView = null;              // null | {kind: "history", chats} | {kind: "conv", conv}
const histOffers = new Map();      // offers shown in old chats (can be older than the 30 in S.offers)
function findOffer(id) { return (S && S.offers.find((x) => x.offer_id === id)) || histOffers.get(id); }

function fmtWhen(ts) {
  const d = new Date(ts * 1000), now = new Date(), y = new Date(now);
  y.setDate(now.getDate() - 1);
  const hm = d.getHours() + ":" + String(d.getMinutes()).padStart(2, "0");
  if (d.toDateString() === now.toDateString()) return "დღეს, " + hm;
  if (d.toDateString() === y.toDateString()) return "გუშინ, " + hm;
  const t = new Date(now); t.setDate(now.getDate() + 1);
  if (d.toDateString() === t.toDateString()) return "ხვალ, " + hm;
  return `${d.getDate()}.${String(d.getMonth() + 1).padStart(2, "0")}.${d.getFullYear()}, ${hm}`;
}

async function openHistory() {
  openOfferId = null; sheetView = { kind: "history", chats: null };
  renderSheet(); $("#sheet").classList.remove("hidden"); $("#sheet-body").scrollTop = 0;
  let chats = [];
  try { chats = (await api("GET", "/api/chats")).chats; } catch (e) { toast(e.message); }
  if (sheetView && sheetView.kind === "history") { sheetView.chats = chats; renderSheet(); }
}

async function openConversation(chat) {
  if (chat.current) { closeSheet(); showTab("chat"); return; }
  try {
    const conv = await api("GET", `/api/chats/${chat.id}`);
    conv.offers.forEach((o) => histOffers.set(o.offer_id, o));
    sheetView = { kind: "conv", conv }; renderSheet(); $("#sheet-body").scrollTop = 0;
  } catch (e) { toast(e.message); }
}

function historyOfferCard(o) {
  return el("button", { class: "card order-card alt pickable", "aria-label": `${o.item.title} — დეტალები`,
      onclick: () => openOffer(o.offer_id) },
    productArt(o.item.product_type, o.item.variant.color, "sm", "", o.item.image_url),
    el("div", { style: "flex:1;min-width:0;text-align:left" },
      el("div", { style: "font-size:13px" }, o.item.title),
      el("div", { class: "row tiny muted" }, el("span", { class: "mono" }, fmt(o.amount_minor)), "·", o.item.site)),
    statusChip(OFFER_STATUS, o.status, o.expired), icon("chev", "ic sm chev"));
}

function historySheet() {
  if (sheetView.kind === "conv") {
    const c = sheetView.conv;
    return [
      el("div", { class: "sub-head" },
        el("button", { class: "back", "aria-label": "უკან", onclick: () => openHistory() }, icon("back", "ic sm"), "ისტორია"),
        el("div", { class: "sub-title tiny" }, icon("clock", "ic sm"), fmtWhen(c.messages[0].created_at))),
      el("div", { class: "hist-title" }, c.title),
      el("div", { class: "chat hist-chat" }, chatNodes(c.messages, false)),
      el("div", { class: "tiny muted hist-note" }, icon("chat", "ic xs"), "ძველი ჩატი მხოლოდ სანახავია"),
    ];
  }
  const head = el("div", { class: "sub-head" },
    el("div", { class: "sub-title" }, icon("clock", "ic sm"), "ჩატების ისტორია"),
    el("button", { class: "icon-btn", "aria-label": "დახურვა", onclick: closeSheet }, icon("x", "ic sm")));
  const chats = sheetView.chats;
  if (!chats) return [head, el("div", { class: "empty" }, icon("clock"), "იტვირთება…")];
  if (!chats.some((c) => !c.current))
    return [head, el("div", { class: "empty" }, icon("chat"),
      "ძველი ჩატები ჯერ არ არის. „ახალი ჩატი“ ამ საუბარს აქ შეინახავს.")];
  return [head, el("div", { class: "card menu" }, chats.map((c) =>
    el("button", { class: "menu-row", "aria-label": c.title, onclick: () => openConversation(c) },
      el("div", { class: "ir" }, icon("chat", "ic sm")),
      el("div", { class: "mt-txt" },
        el("div", { class: "t hist-row-title" }, c.title),
        el("div", { class: "s tiny muted" }, `${fmtWhen(c.last_at)} · ${c.messages} შეტყობინება`)),
      c.current ? el("span", { class: "meta live" }, "მიმდინარე") : icon("chev", "ic sm chev"))))];
}

// ---------------------------------------------------------------- ყიდვა + ანიმაცია
function setBuyState(offerId, state, ms) {
  buyState.set(offerId, state);
  renderChat(); renderOffers(); if (openOfferId) renderSheet();
  if (ms) setTimeout(() => {
    if (buyState.get(offerId) !== state) return;
    if (state === "fail") { buyState.set(offerId, "blank"); setTimeout(() => { buyState.delete(offerId); render(); }, 600); }
    else buyState.delete(offerId);
    render();
  }, ms);
}

async function buy(offerId, confirmed = false) {
  const o = S.offers.find((x) => x.offer_id === offerId);
  if (!o) return toast("შეთავაზება ვერ მოიძებნა");
  if (o.biometric_required && !confirmed) {
    if (!confirm(`დაადასტურეთ Face ID-ით ან PIN-ით: ${fmt(o.amount_minor)}?`)) return;
    confirmed = true;
  }
  setBuyState(offerId, "pending");
  try {
    const r = await api("POST", `/api/offers/${offerId}/buy`,
      { amount_minor: o.amount_minor, device_id: deviceId, confirmed });
    if (r.status === "confirm_required") {
      buyState.delete(offerId);
      if (confirm(`დაადასტურეთ Face ID-ით ან PIN-ით: ${fmt(o.amount_minor)}?`)) return buy(offerId, true);
      return render();
    }
    const good = r.status === "ordered" || r.status === "awaiting_transfer";
    toast(r.message || r.status);
    setBuyState(offerId, good ? "ok" : "fail", good ? 2200 : 900);
    await refresh();
    if (r.new_offer_id) openOffer(r.new_offer_id);
    else if (good) { closeSheet(); setTimeout(() => showTab("orders"), 1400); }
    else if (r.status === "insufficient_funds") { closeSheet(); openProfile("finance"); }
  } catch (e) {
    toast(e.message); setBuyState(offerId, "fail", 900); await refresh();
  }
}

// ---------------------------------------------------------------- შეთავაზებები
function offerCard(o, inChat = false) {
  const live = o.status === "open" && !o.expired;
  const state = buyState.get(o.offer_id) || "";
  const art = productArt(o.item.product_type, o.item.variant.color, "lg", state, o.item.image_url);
  const card = el("div", { class: "card offer linked", onclick: (e) => { if (!e.target.closest("button")) openOffer(o.offer_id); } },
    art,
    el("div", { class: "offer-body" },
      el("div", { class: "between" },
        el("h4", {}, o.item.title),
        el("span", { class: gradeClass(o.grade) }, o.grade)),
      el("div", { class: "chipline" },
        el("span", { class: "meta" }, icon("store", "ic xs"), o.item.site),
        o.item.whitelisted ? el("span", { class: "meta good" }, icon("shield", "ic xs"), "სანდო") : null,
        el("span", { class: "meta" }, icon("truck", "ic xs"), o.delivery_estimate),
        o.item.variant.size ? el("span", { class: "meta" }, icon("tag", "ic xs"), o.item.variant.size) : null,
        o.source === "live" ? el("span", { class: "meta live" }, icon("globe", "ic xs"), "ვები") : null),
      el("div", { class: "between", style: "margin-top:4px" },
        el("span", { class: "total" }, fmt(o.amount_minor)),
        live
          ? el("button", { class: "primary buy", onclick: () => buy(o.offer_id) },
              icon("bag", "ic sm"), state === "pending" ? "..." : "ყიდვა")
          : statusChip(OFFER_STATUS, o.status, o.expired))));
  if (inChat) { card.classList.add("in-chat"); const t = dailyToggle(o.request_id); if (t) card.append(t); }
  return card;
}

function renderOffers() {
  const box = $("#offers"); box.replaceChildren();
  const open = S.offers.filter((o) => o.status === "open" && !o.expired);
  $("#offer-badge").textContent = open.length; $("#offer-badge").classList.toggle("hidden", !open.length);
  const watching = S.requests.filter((r) => ["searching", "watching"].includes(r.status));
  if (watching.length) {
    box.append(el("div", { class: "section-title" }, icon("search", "ic sm"), "ძიება"));
    for (const r of watching) box.append(el("div", { class: "card between" },
      el("div", { class: "row" }, icon(r.status === "watching" ? "clock" : "search"),
        el("div", {}, el("div", { style: "font-size:13.5px" }, r.summary),
          el("div", { class: "tiny muted" }, r.status === "watching" ? "ვაკვირდები" : "ვეძებ…"))),
      el("button", { class: "iconbtn danger", "aria-label": "შეჩერება",
        onclick: async () => { await api("POST", `/api/requests/${r.id}/cancel`); refresh(); } }, icon("x", "ic sm"))));
  }
  box.append(el("div", { class: "section-title" }, icon("bell", "ic sm"), "მზადაა"));
  if (!open.length) box.append(el("div", { class: "empty" }, icon("bell"), "ღია შეთავაზება არ არის"));
  open.forEach((o) => box.append(offerCard(o)));
  const past = S.offers.filter((o) => !(o.status === "open" && !o.expired)).slice(0, 6);
  if (past.length) {
    box.append(el("div", { class: "section-title" }, icon("clock", "ic sm"), "ადრინდელი"));
    past.forEach((o) => box.append(el("div", { class: "card order-card linked", onclick: () => openOffer(o.offer_id) },
      productArt(o.item.product_type, o.item.variant.color, "sm", buyState.get(o.offer_id) || "", o.item.image_url),
      el("div", { style: "flex:1;min-width:0" },
        el("div", { style: "font-size:13px" }, o.item.title),
        el("div", { class: "tiny muted mono" }, fmt(o.amount_minor))),
      statusChip(OFFER_STATUS, o.status, o.expired))));
  }
}

function openOffer(id) { openOfferId = id; renderSheet(); $("#sheet").classList.remove("hidden"); }
function closeSheet() { openOfferId = null; sheetView = null; $("#sheet").classList.add("hidden"); }
$("#sheet").addEventListener("click", (e) => { if (e.target.id === "sheet") closeSheet(); });

const CRIT = { preference_match: ["spark", 40], price: ["tag", 25], seller_trust: ["shield", 20], delivery: ["truck", 15] };
function bars(b) {
  return el("div", { class: "bars" }, Object.entries(CRIT).map(([k, [ic, max]]) =>
    el("div", { class: "b" }, icon(ic, "ic xs"),
      el("div", { class: "bar" }, el("i", { style: `width:${(100 * b[k]) / max}%` })),
      el("span", { class: "mono" }, `${b[k]}/${max}`))));
}

function renderSheet() {
  const body = $("#sheet-body");
  if (!openOfferId && sheetView) { body.replaceChildren(el("div", { class: "grip" }), ...historySheet()); return; }
  const o = findOffer(openOfferId);
  if (!o) { body.replaceChildren(el("div", { class: "grip" }), el("div", { class: "empty" }, icon("clock"), "იტვირთება…")); return; }
  const live = o.status === "open" && !o.expired;
  const state = buyState.get(o.offer_id) || "";
  body.replaceChildren(...clean([
    el("div", { class: "grip" }),
    productArt(o.item.product_type, o.item.variant.color, "lg", state, o.item.image_url),
    el("div", { class: "between" },
      el("h3", { style: "margin:0;font-size:17px;font-weight:600" }, o.item.title),
      el("span", { class: gradeClass(o.grade) }, o.grade)),
    el("div", { class: "chipline" },
      el("span", { class: "meta" }, icon("store", "ic xs"), o.item.site),
      o.item.whitelisted ? el("span", { class: "meta good" }, icon("shield", "ic xs"), "სანდო") : null,
      el("span", { class: "meta" }, icon("truck", "ic xs"), o.delivery_estimate),
      el("span", { class: "meta" }, icon("undo", "ic xs"), o.return_policy),
      o.item.variant.size ? el("span", { class: "meta" }, icon("tag", "ic xs"), o.item.variant.size) : null,
      o.source === "live" ? el("a", { class: "meta live", href: o.item.url, target: "_blank", rel: "noopener noreferrer" },
        icon("globe", "ic xs"), "გვერდი") : null),
    bars(o.breakdown_scores),
    el("ul", { class: "pros" },
      o.pros.slice(0, 4).map((p) => el("li", {}, icon("check", "ic xs"), p)),
      o.cons.slice(0, 3).map((c) => el("li", { class: "con" }, icon("alert", "ic xs"), c))),
    el("div", { class: "price-box" },
      el("div", { class: "lines" },
        el("span", {}, `${fmt(o.breakdown.item)} + ${fmt(o.breakdown.delivery)}`),
        el("span", { class: "row" }, icon("wallet", "ic xs"), o.payment_method_label)),
      el("span", { class: "total" }, fmt(o.amount_minor))),
    o.simulated ? el("div", { class: "meta live", style: "display:flex" }, icon("globe", "ic xs"),
      "რეალური მაღაზია, სიმულირებული შეკვეთა" +
      (S.mode.sim_payout ? " · მაღაზიას ვუხდით TBC BIS სატესტო გადარიცხვით" : "")) : null,
    live ? el("button", { class: "primary buy big", onclick: () => buy(o.offer_id) },
            icon("bag", "ic sm"), state === "pending" ? "მიმდინარეობს…" : `ყიდვა ${fmt(o.amount_minor)}`)
         : el("div", { class: "between", style: "justify-content:center;padding:10px" },
             statusChip(OFFER_STATUS, o.status, o.expired)),
    live ? el("div", { class: "row tiny muted", style: "justify-content:center" },
            icon("clock", "ic xs"), el("span", { id: "offer-timer", class: "mono" }, timerText(o))) : null,
    o.expired ? el("button", { class: "secondary", style: "width:100%", onclick: () => buy(o.offer_id) },
      icon("undo", "ic sm"), "ფასის შემოწმება") : null,
    dailyToggle(o.request_id),
    o.alternatives.length ? el("div", { class: "section-title" }, icon("search", "ic sm"), "სხვა ვარიანტები") : null,
    o.alternatives.map((a) => {
      // mid-payment (approved / paid) is the only time another option can't be opened
      const pickable = (live || o.expired || ["expired", "cancelled", "failed", "ordered"].includes(o.status));
      return el(pickable ? "button" : "div", {
          class: "card order-card alt" + (pickable ? " pickable" : ""),
          "aria-label": pickable ? `${a.title} — დეტალები და ყიდვა` : null,
          onclick: pickable ? (e) => openAlternative(e.currentTarget, o.request_id, a.id) : null },
        productArt(a.product_type, a.color, "sm", "", a.image_url),
        el("div", { style: "flex:1;min-width:0;text-align:left" },
          el("div", { style: "font-size:13px" }, a.title),
          el("div", { class: "row tiny muted" }, el("span", { class: "mono" }, fmt(a.price_minor)), "·", a.site,
            a.within_budget ? null : el("span", { class: "meta", style: "padding:1px 6px" }, "+10%"))),
        el("span", { class: gradeClass(a.grade) }, a.grade),
        pickable ? icon("chev", "ic sm chev") : null);
    }),
    o.rejected.length ? el("div", { class: "section-title" }, icon("x", "ic sm"), "გამოირიცხა") : null,
    o.rejected.slice(0, 4).map((r) => el("div", { class: "row tiny muted", style: "margin-bottom:5px" },
      icon("x", "ic xs"), `${r.title}: ${r.reason}`))]));
}

// Tapping another option: the Buyer prepares that item's checkout (exact total), which becomes a new
// offer; its page opens with its own Buy button. The previous option stays in "სხვა ვარიანტები".
async function openAlternative(card, requestId, candidateId) {
  if (card.classList.contains("loading")) return;
  card.classList.add("loading");
  const sub = card.querySelector(".row.tiny");
  if (sub) sub.replaceChildren("ვამზადებ ზუსტ ფასს…");
  try {
    const r = await api("POST", `/api/requests/${requestId}/choose`, { candidate_id: candidateId });
    await refresh(); openOffer(r.offer_id);
    $("#sheet-body").scrollTop = 0;
  } catch (e) { toast(e.message); card.classList.remove("loading"); renderSheet(); }
}

async function choose(requestId, candidateId) {
  try { const r = await api("POST", `/api/requests/${requestId}/choose`, { candidate_id: candidateId });
    await refresh(); openOffer(r.offer_id); toast("ახალი შეთავაზება მზადაა"); } catch (e) { toast(e.message); }
}

// ---------------------------------------------------------------- შეტყობინებები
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
    el("div", { class: "b-app" }, icon("spark", "ic xs"), "SMARTPAI"),
    el("div", { class: "b-row" },
      o ? productArt(o.item.product_type, o.item.variant.color, "sm", "", o.item.image_url) : icon("bell"),
      el("div", { style: "flex:1;min-width:0" },
        el("div", { class: "b-title" }, n.title),
        el("div", { class: "b-body" }, n.body))),
    live && n.kind === "offer" ? el("div", { class: "btns" },
      el("button", { class: "primary buy", onclick: () => { hideBanner(); buy(o.offer_id); } },
        icon("bag", "ic sm"), fmt(o.amount_minor)),
      el("button", { class: "secondary", onclick: () => { hideBanner(); openOffer(o.offer_id); } },
        icon("search", "ic sm"), "ნახვა")) : null]));
  b.classList.remove("hidden");
  clearTimeout(showBanner._t); showBanner._t = setTimeout(hideBanner, 9000);
}
function hideBanner() { $("#banner").classList.add("hidden"); }

// ---------------------------------------------------------------- საფულე
const KIND = { seed: ["spark", "საწყისი ბალანსი", "in"], topup: ["plus", "შევსება", "in"],
  hold: ["lock", "დაჯავშნა", "hold"], hold_release: ["undo", "ჯავშნის მოხსნა", "hold"],
  capture: ["bag", "შენაძენი", "out"], refund: ["undo", "დაბრუნება", "in"] };

// Profile: one tab with three sections (finances, trusted shops, account).
// The tab is rebuilt only when the data its current view shows changes, and never while the user is
// typing, so a background refresh can't wipe a half-typed URL or address.
let profileView = "menu", editingAccount = false, profileSig = "";

function openProfile(view = "menu") {
  profileView = view; editingAccount = false; profileSig = "";
  showTab("profile");
  if (S) renderProfile(true);
}

function renderProfile(force = false) {
  if (!S) return;
  if (editingAccount && !force) return;
  // don't rebuild under the user's fingers while they pick a time
  if (!force && document.activeElement && document.activeElement.classList.contains("daily-time")) return;
  const v = profileView;
  const sig = JSON.stringify([v, editingAccount,
    v === "menu" ? [S.user, S.wallet.available_minor, S.wallet.mode, S.whitelist.length, dailyMenuText()] : null,
    v === "daily" ? S.daily : null,
    v === "finance" ? [S.wallet, S.ledger] : null,
    v === "shops" ? S.whitelist : null,
    v === "account" ? S.user : null]);
  if (!force && sig === profileSig) return;
  profileSig = sig;
  const typed = $("#shop-url") ? $("#shop-url").value : "";
  const box = $("#profile");
  box.replaceChildren(...clean([
    v === "finance" ? financeView() : v === "shops" ? shopsView(typed) : v === "account" ? accountView()
      : v === "daily" ? dailyView() : v === "visual" ? visualView() : profileMenu(),
  ]));
}

function subHeader(title, ic) {
  return el("div", { class: "sub-head" },
    el("button", { class: "back", "aria-label": "უკან", onclick: () => openProfile("menu") }, icon("back", "ic sm"), "პროფილი"),
    el("div", { class: "sub-title" }, icon(ic, "ic sm"), title));
}

function profileMenu() {
  const u = S.user, w = S.wallet;
  const initial = (u.name || "?").trim().charAt(0).toUpperCase();
  const row = (view, ic, title, sub) => el("button", { class: "menu-row", "aria-label": title, onclick: () => openProfile(view) },
    el("div", { class: "ir" }, icon(ic, "ic sm")),
    el("div", { class: "mt-txt" }, el("div", { class: "t" }, title), el("div", { class: "s tiny muted" }, sub)),
    icon("chev", "ic sm chev"));
  const n = S.whitelist.length;
  return [
    el("div", { class: "card profile-card" },
      el("div", { class: "avatar" }, initial),
      el("div", { class: "pc-txt" },
        el("div", { class: "pc-name" }, u.name),
        el("div", { class: "tiny muted" }, u.email || "მეილი არ არის მითითებული"),
        el("div", { class: "tiny muted row" }, icon("pin", "ic xs"), u.city))),
    el("div", { class: "card menu" },
      row("finance", "wallet", "ფინანსები",
        w.mode === "wallet" ? `ბალანსი ${fmt(w.available_minor)} · ტრანზაქციები` : "ბარათი · ტრანზაქციები"),
      row("shops", "store", "სანდო მაღაზიები",
        n ? `${n} მაღაზია · AI აქ ეძებს პირველად` : "დაამატეთ მაღაზია ბმულით"),
      row("daily", "repeat", "ყოველდღიური ძიება", dailyMenuText()),
      row("account", "user", "ექაუნთი", "მეილი, ტელეფონი, მისამართი"),
      row("visual", "eye", "ვიზუალი", isDark() ? "მუქი რეჟიმი" : "ღია რეჟიმი")),
    el("button", { class: "link danger", style: "margin:6px 0 0", onclick: signOut }, icon("logout", "ic sm"), "გასვლა"),
  ];
}

// ---------------------------------------------------------------- ვიზუალი (ღია / მუქი რეჟიმი)
// A device preference: kept in localStorage and applied in <head> before the first paint.
const isDark = () => document.documentElement.dataset.theme === "dark";
function setTheme(theme) {
  const dark = theme === "dark";
  if (dark) document.documentElement.dataset.theme = "dark"; else delete document.documentElement.dataset.theme;
  try { localStorage.setItem("theme", dark ? "dark" : "light"); } catch (e) { /* private mode: this visit only */ }
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.content = dark ? "#15171B" : "#F6F5F2";
  renderProfile(true);
}

function visualView() {
  const dark = isDark();
  const opt = (theme, label) => el("button", { class: "theme-opt" + ((theme === "dark") === dark ? " on" : ""),
      "aria-pressed": (theme === "dark") === dark ? "true" : "false", onclick: () => setTheme(theme) },
    el("span", { class: "sw " + theme }, el("i"), el("i"), el("i")), label);
  return [
    subHeader("ვიზუალი", "eye"),
    el("div", { class: "card acc-card" },
      el("div", { class: "setting-row" },
        el("div", { class: "ir" }, icon(dark ? "moon" : "sun", "ic sm")),
        el("div", { class: "mt-txt" }, el("div", { class: "t" }, "მუქი რეჟიმი"),
          el("div", { class: "tiny muted" }, dark ? "ჩართულია · თვალისთვის მსუბუქი ღამით" : "გამორთულია · ღია ფონი")),
        switchBtn(dark, "მუქი რეჟიმი", (on) => setTheme(on ? "dark" : "light")))),
    el("div", { class: "theme-preview" }, opt("light", "ღია"), opt("dark", "მუქი")),
    el("div", { class: "row tiny muted", style: "padding:12px 4px 0" }, icon("lock", "ic xs"),
      "ეს პარამეტრი ამ მოწყობილობაზე ინახება."),
  ];
}

// ---------------------------------------------------------------- ყოველდღიური ძიება
function switchBtn(on, label, onToggle) {
  return el("button", { class: "switch" + (on ? " on" : ""), role: "switch", "aria-checked": on ? "true" : "false",
    "aria-label": label, title: label, onclick: (e) => { e.stopPropagation(); onToggle(!on); } }, el("i"));
}

async function dailyAction(body, okText) {
  try {
    const r = await api("POST", "/api/daily", body);
    if (okText || r.message) toast(okText || r.message);
    await refresh(); renderProfile(true);
    return r;
  } catch (e) { toast(e.message); }
}

// the switch under a search result (one per request)
function dailyToggle(requestId) {
  if (!S || !requestId) return null;
  const req = S.requests.find((r) => r.id === requestId);
  if (req && req.status === "cancelled") return null;
  const d = S.daily.find((x) => x.request_id === requestId), on = !!(d && d.enabled);
  return el("div", { class: "daily-row", onclick: (e) => e.stopPropagation() },
    el("div", { class: "dr-txt" }, icon("repeat", "ic sm"),
      el("div", {}, el("div", { class: "dr-t" }, "ყოველდღიური ძიება"),
        el("div", { class: "tiny muted" }, on ? `ყოველდღე ${d.run_at}-ზე · მხოლოდ ახალი ვარიანტები`
          : "ყოველდღე მოვძებნი და გაცნობებთ ახალზე"))),
    switchBtn(on, "ყოველდღიური ძიება", (next) =>
      dailyAction({ request_id: requestId, action: next ? "on" : "off", from: "chat" },
        next ? null : "ყოველდღიური ძიება გამოირთო")));
}

function dailyMenuText() {
  const n = S.daily.filter((d) => d.enabled).length;
  return n ? `${n} აქტიური · ახალ ვარიანტებს ყოველდღე ეძებს` : "ჩართეთ ჩატში, ძიების შედეგის ქვეშ";
}

function dailyView() {
  const L = S.daily_limits, list = S.daily, active = list.filter((d) => d.enabled).length;
  const out = [subHeader("ყოველდღიური ძიება", "repeat"),
    el("div", { class: "tiny muted daily-intro" },
      `ყოველდღე ეძებს თქვენს მოთხოვნას და გატყობინებთ მხოლოდ ახალ ვარიანტებზე ან ფასის კლებაზე. ` +
      `თავისით არაფერს ყიდულობს. აქტიური ${active}/${L.max_active} · თითო ${L.days} დღე.`)];
  if (!list.length) {
    out.push(el("div", { class: "empty" }, icon("repeat"),
      "ჯერ არაფერია. ჩატში, ძიების შედეგის ქვეშ ჩართეთ „ყოველდღიური ძიება“."));
    return out;
  }
  for (const d of list) out.push(dailyCard(d));
  return out;
}

function dailyCard(d) {
  const L = S.daily_limits;
  const status = d.enabled ? `შემდეგი: ${fmtWhen(d.next_run_at)}`
    : d.expired ? `${L.days} დღე გავიდა — შეჩერდა` : "გამორთულია";
  const last = d.last_run_at ? `ბოლო: ${fmtWhen(d.last_run_at)} · ${d.last_result}` : "ჯერ არ გაშვებულა";
  const time = el("input", { type: "time", class: "daily-time", value: d.run_at, "aria-label": "გაშვების დრო",
    onchange: (e) => { if (e.target.value && e.target.value !== d.run_at)
      dailyAction({ id: d.id, action: "time", time: e.target.value }, `დრო შეიცვალა: ${e.target.value}`); } });
  return el("div", { class: "card daily-card" + (d.enabled ? "" : " off") },
    el("div", { class: "between" },
      el("div", { class: "dc-title" }, d.summary),
      switchBtn(d.enabled, d.enabled ? "გამორთვა" : "ჩართვა",
        (next) => dailyAction({ id: d.id, action: next ? "on" : "off" }, next ? "ჩაირთო" : "გამოირთო"))),
    el("div", { class: "dc-line" }, icon("clock", "ic xs"), "ყოველდღე", time,
      el("span", { class: "tiny muted" }, "თბილისის დროით")),
    el("div", { class: "tiny muted dc-status" }, status),
    el("div", { class: "tiny muted" }, last),
    d.source === "live" ? el("div", { class: "tiny muted row" }, icon("globe", "ic xs"),
      "ვები · თითო ძიება Claude-ის კრედიტს იყენებს") : null,
    el("div", { class: "dc-actions" },
      d.enabled ? el("button", { class: "secondary", onclick: () => dailyAction({ id: d.id, action: "run" }) },
        icon("search", "ic sm"), "ახლავე მოძებნე")
        : el("button", { class: "secondary", onclick: () => dailyAction({ id: d.id, action: "on" }, "ჩაირთო") },
          icon("repeat", "ic sm"), d.expired ? "გაგრძელება" : "ჩართვა"),
      d.latest_offer_id && findOffer(d.latest_offer_id)
        ? el("button", { class: "secondary", onclick: () => openOffer(d.latest_offer_id) }, icon("bag", "ic sm"), "ბოლო შედეგი")
        : null,
      el("button", { class: "icon-btn danger", "aria-label": "წაშლა", title: "წაშლა",
        onclick: () => { if (confirm(`წავშალო „${d.summary}“-ის ყოველდღიური ძიება?`))
          dailyAction({ id: d.id, action: "delete" }, "წაიშალა"); } }, icon("trash", "ic sm"))));
}

function financeView() {
  const w = S.wallet, out = [subHeader("ფინანსები", "wallet")];
  if (w.mode === "wallet") {
    out.push(el("div", { class: "card balance-card" },
      el("div", { class: "lbl" }, icon("wallet", "ic sm"), "ბალანსი"),
      el("div", { class: "balance" }, fmt(w.available_minor)),
      w.held_minor ? el("div", { class: "row tiny held" }, icon("lock", "ic xs"),
        `${fmt(w.held_minor)} დაჯავშნილია`) : null,
      el("div", { class: "topup-row" }, [20, 50, 100].map((a) =>
        el("button", { onclick: () => topUp(a) }, icon("plus", "ic xs"), a + "₾")))));
    out.push(el("div", { class: "section-title" }, icon("clock", "ic sm"), "ტრანზაქციები"));
    const led = el("div", { class: "card" });
    for (const e of S.ledger) {
      const [ic, label, tone] = KIND[e.kind] || ["tag", e.kind, "out"];
      led.append(el("div", { class: "led" },
        el("div", { class: "ir " + tone }, icon(ic, "ic sm")),
        el("div", { class: "t" }, label),
        el("div", { class: "a " + (e.amount_minor > 0 ? "pos" : "neg") },
          (e.amount_minor > 0 ? "+" : "−") + fmt(Math.abs(e.amount_minor)))));
    }
    if (!S.ledger.length) led.append(el("div", { class: "muted tiny" }, "ჯერ ტრანზაქციები არ არის"));
    out.push(led);
  } else {
    out.push(el("div", { class: "card balance-card" },
      el("div", { class: "lbl" }, icon("card", "ic sm"), "ბარათი"),
      el("div", { class: "balance", style: "font-size:24px" }, w.has_card ? w.card_mask : "—"),
      el("div", { class: "topup-row" },
        el("button", { onclick: saveCard }, icon("plus", "ic xs"), w.has_card ? "შეცვლა" : "დამატება"))));
    out.push(el("div", { class: "row tiny muted", style: "padding:0 4px" }, icon("shield", "ic xs"),
      "ბარათს მხოლოდ ბანკის გვერდზე წერთ"));
  }
  return out;
}

function shopsView(typed = "") {
  const input = el("input", { id: "shop-url", type: "url", inputmode: "url", autocomplete: "off",
    placeholder: "https://www.shop.ge", maxlength: "300" });
  input.value = typed;
  const form = el("form", { class: "shop-add", onsubmit: (e) => { e.preventDefault(); whitelistAction("add", input.value); } },
    input, el("button", { class: "primary", type: "submit" }, icon("plus", "ic xs"), "დამატება"));
  const list = el("div", { class: "card" });
  S.whitelist.forEach((d, i) => list.append(el("div", { class: "wl-row" },
    el("span", { class: "n" }, i + 1),
    icon("store", "ic sm"),
    el("a", { class: "wl-domain", href: "https://" + d, target: "_blank", rel: "noopener noreferrer" }, d),
    i > 0 ? el("button", { class: "icon-btn", title: "პირველ ადგილზე", "aria-label": "პირველ ადგილზე",
      onclick: () => whitelistAction("first", d) }, icon("up", "ic sm")) : null,
    el("button", { class: "icon-btn danger", title: "წაშლა", "aria-label": "წაშლა " + d,
      onclick: () => whitelistAction("remove", d) }, icon("trash", "ic sm")))));
  if (!S.whitelist.length) list.append(el("div", { class: "muted tiny" }, "სია ცარიელია. ჩასვით მაღაზიის ბმული ზემოთ."));
  return [
    subHeader("სანდო მაღაზიები", "store"),
    el("div", { class: "row tiny muted", style: "padding:0 4px 10px" }, icon("spark", "ic xs"),
      "AI აგენტი ჯერ ამ მაღაზიებში ეძებს, თანმიმდევრობით, მერე — დანარჩენ ვებში."),
    form, list,
  ];
}

async function whitelistAction(action, url) {
  if (!String(url || "").trim()) return toast("ჩასვით მაღაზიის ბმული, მაგ.: https://www.shop.ge");
  try {
    const r = await api("POST", "/api/whitelist", { action, url });
    S.whitelist = r.whitelist;
    if (action === "add" && $("#shop-url")) $("#shop-url").value = "";
    renderProfile(true);
    toast(action === "add" ? `${r.domain} დაემატა სანდო მაღაზიებში` :
          action === "remove" ? `${r.domain} წაიშალა სიიდან` : `${r.domain} ახლა პირველია`);
  } catch (e) { toast(e.message); }
}

const ACCOUNT_FIELDS = [
  ["name", "user", "სახელი", "text"], ["email", "mail", "მეილი", "email"], ["phone", "phone", "ტელეფონი", "tel"],
  ["city", "pin", "ქალაქი", "text"], ["address", "truck", "მისამართი", "text"],
];

function accountView() {
  const u = S.user, out = [subHeader("ექაუნთი", "user")];
  if (!editingAccount) {
    out.push(el("div", { class: "card acc-card" }, ACCOUNT_FIELDS.map(([k, ic, label]) => el("div", { class: "acc-row" },
      el("div", { class: "ir" }, icon(ic, "ic sm")),
      el("div", {}, el("div", { class: "tiny muted" }, label), el("div", { class: "acc-val" }, u[k] || "—"))))));
    out.push(el("div", { class: "acc-actions" },
      el("button", { class: "primary acc-edit", onclick: () => { editingAccount = true; renderProfile(true); } },
        "შეცვლა")));
  } else {
    const form = el("form", { class: "card acc-card acc-form", onsubmit: (e) => { e.preventDefault(); saveAccount(form); } },
      ACCOUNT_FIELDS.map(([k, ic, label, type]) => el("label", {},
        el("span", { class: "tiny muted row" }, icon(ic, "ic xs"), label),
        el("input", { name: k, type, value: u[k] || "", maxlength: k === "address" ? "120" : "254",
          autocomplete: { name: "name", email: "email", phone: "tel", city: "address-level2", address: "street-address" }[k] }))),
      el("div", { class: "row", style: "gap:8px;margin-top:6px" },
        el("button", { class: "primary", type: "submit", style: "flex:1" }, "შენახვა"),
        el("button", { class: "secondary", type: "button", style: "flex:1",
          onclick: () => { editingAccount = false; renderProfile(true); } }, "გაუქმება")));
    out.push(form);
  }
  out.push(el("div", { class: "row tiny muted", style: "padding:8px 4px 0" }, icon("shield", "ic xs"),
    "მონაცემები მხოლოდ ამ აპის ბაზაში ინახება. შეკვეთა ამ მისამართზე მოგივათ."));
  return out;
}

async function saveAccount(form) {
  const body = Object.fromEntries(new FormData(form).entries());
  try {
    const r = await api("POST", "/api/profile", body);
    S.user = r.user; editingAccount = false; renderProfile(true);
    toast("ექაუნთი განახლდა");
  } catch (e) { toast(e.message); }
}

async function topUp(a) {
  try { const r = await api("POST", "/api/wallet/topups", { amount: a }); location.href = r.approval_url; }
  catch (e) { toast(e.message); }
}
async function saveCard() {
  try { const r = await api("POST", "/api/cards"); location.href = r.approval_url; } catch (e) { toast(e.message); }
}

// ---------------------------------------------------------------- შეკვეთები
function renderOrders() {
  const box = $("#orders"); box.replaceChildren();
  if (!S.orders.length) {
    box.append(el("div", { class: "empty" }, icon("box"), "ჯერ შეკვეთა არ გაქვთ"));
    return;
  }
  for (const o of S.orders) {
    const bad = o.status === "cancelled" || o.status === "failed";
    const done = o.status === "confirmed";
    box.append(el("div", { class: "card" },
      el("div", { class: "order-card" },
        productArt(o.product_type, o.color, "md", bad ? "" : done ? "ok" : "", o.image_url),
        el("div", { style: "flex:1;min-width:0;display:flex;flex-direction:column;gap:6px" },
          el("div", { class: "between order-head" }, el("h4", {}, o.title), statusChip(ORDER_STATUS, o.status)),
          el("div", { class: "chipline" },
            el("span", { class: "meta" }, icon("store", "ic xs"), o.shop_domain),
            el("span", { class: "meta" }, icon("truck", "ic xs"), o.delivery_estimate),
            el("span", { class: "meta" }, icon("tag", "ic xs"), o.size || "—")),
          (o.shop_payment_ref || "").startsWith("bis:")
            ? el("span", { class: "meta tbc", title: "მაღაზიას გადაეხადა TBC Business Integration Services-ით" },
                icon("card", "ic xs"),
                `TBC BIS${S.mode.tbc === "sandbox" ? " sandbox" : S.mode.tbc === "mock" ? " (mock)" : ""} · გადარიცხვა #${o.shop_payment_ref.slice(4)}`)
            : null,
          el("div", { class: "between" },
            el("span", { class: "total", style: "font-size:17px" }, fmt(o.total_minor)),
            el("span", { class: "meta" },
              icon(o.shop_payment_ref.startsWith("bis:") ? "card" : "wallet", "ic xs"),
              el("span", { class: "mono" }, "#" + o.shop_order_number))))),
      el("div", { class: "track" },
        el("div", { class: "step on" }), el("div", { class: "step " + (bad ? "bad" : "on") }),
        el("div", { class: "step " + (done ? "on" : bad ? "bad" : "") }))));
  }
}

// ---------------------------------------------------------------- დემო პანელი
function renderDemo() {
  const panel = $("#demo");
  panel.classList.toggle("hidden", !S.demo);
  if (!S.demo) return;
  const sel = $("#price-listing");
  const listings = Object.entries(S.demo.listings);
  if (sel.options.length !== listings.length) {
    const keep = sel.value; sel.replaceChildren();
    for (const [id, l] of listings) sel.append(el("option", { value: id }, `${l.title} (${l.shop})`));
    if (keep) sel.value = keep;
  }
  // "მაღაზია აუქმებს": only confirmed orders can be cancelled by the shop
  const cancelSel = $("#cancel-order"), cancelBtn = $('[data-demo="shop-cancel"]');
  const cancellable = (S.orders || []).filter((o) => o.status === "confirmed");
  const sig = cancellable.map((o) => o.id).join(",");
  if (cancelSel.dataset.sig !== sig) {
    const keep = cancelSel.value; cancelSel.dataset.sig = sig; cancelSel.replaceChildren();
    if (!cancellable.length) cancelSel.append(el("option", { value: "" }, "დადასტურებული შეკვეთა არ არის"));
    for (const o of cancellable) cancelSel.append(el("option", { value: o.id }, `#${o.shop_order_number} · ${o.title}`));
    if (keep && cancellable.some((o) => String(o.id) === keep)) cancelSel.value = keep;
  }
  cancelSel.disabled = cancelBtn.disabled = !cancellable.length;
  const sec = $("#security"); sec.replaceChildren();
  if (!S.security_events.length) sec.textContent = "ჯერ მავნე ტექსტი არ შეგვხვედრია.";
  const seen = new Map();
  for (const e of S.security_events) { const k = e.url + e.quote; seen.set(k, { ...e, n: (seen.get(k)?.n || 0) + 1 }); }
  for (const e of seen.values()) sec.append(el("div", { class: "sec-item" }, el("b", {}, e.site), el("br"),
    `„${e.quote}“ · იგნორირებულია` + (e.n > 1 ? ` · ${e.n}×` : "")));
  document.querySelectorAll("#search-mode button").forEach((x) => x.classList.toggle("on", x.dataset.mode === S.mode.search));
  const a = S.ai, pct = Math.min(100, (100 * a.spent_usd) / a.budget_usd);
  $("#ai-meter").replaceChildren(
    el("div", { class: "meter" }, el("i", { style: `width:${pct}%` })),
    a.enabled ? `$${a.spent_usd.toFixed(3)} / $${a.budget_usd.toFixed(2)}`
      : "Claude არ არის მიერთებული — აგენტები ჩაშენებულ წესებზე მუშაობენ.");
  $("#mode-info").textContent = `TBC_MODE=${S.mode.tbc} · ${S.mode.payment} · ${S.mode.ai ? "Claude" : "rules"}`;
}

function showBis(r) {
  const box = $("#bis-result"); box.replaceChildren(el("div", {}, el("b", {}, r.message)));
  for (const st of (r.report && r.report.steps) || []) box.append(el("div", { class: "bis-step " + (st.ok ? "ok" : "bad") },
    st.step, el("br"), el("code", {}, JSON.stringify(st.result).slice(0, 180))));
}
document.querySelectorAll("#search-mode button").forEach((b) => b.addEventListener("click", () => {
  if (!token) return toast("ჯერ დაიწყეთ დემო");
  demo("search-mode", { mode: b.dataset.mode });
}));

async function demo(action, body = {}) {
  try {
    if (action === "bis-check") $("#bis-result").textContent = "მიმდინარეობს…";
    const r = await api("POST", "/api/demo/" + action, body);
    if (action === "bis-check") showBis(r);
    toast(r.message || "შესრულდა");
    if (action === "reset") { signOut(); return; }
    refresh();
  } catch (e) { toast(e.message); }
}
document.querySelectorAll("[data-demo]").forEach((b) => b.addEventListener("click", () => {
  const a = b.dataset.demo;
  if (a === "price") return demo("price", { listing_id: $("#price-listing").value, price: $("#price-value").value });
  if (a === "shop-cancel") {
    const id = $("#cancel-order").value;
    return id ? demo("shop-cancel", { order_id: id }) : toast("დადასტურებული შეკვეთა არ არის");
  }
  // Reset asks for a second tap inside the page instead of a browser confirm() pop-up,
  // which some browsers (such as the Claude app's browser pane) block, so the reset never ran.
  if (a === "reset" && !b.classList.contains("confirming")) {
    b.classList.add("confirming"); b._label = b._label || b.textContent;
    b.textContent = "დააჭირეთ ისევ დასადასტურებლად";
    clearTimeout(b._t);
    b._t = setTimeout(() => { b.classList.remove("confirming"); b.textContent = b._label; }, 4000);
    return;
  }
  if (a === "reset") { clearTimeout(b._t); b.classList.remove("confirming"); b.textContent = b._label; }
  demo(a);
}));
document.querySelectorAll("[data-say]").forEach((b) => b.addEventListener("click", () => {
  if (!token) return toast("ჯერ დაიწყეთ დემო");
  sendChat(b.dataset.say);
}));

if (token) boot();
