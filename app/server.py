"""Backend API (CLAUDE.md 2 and 15). Standard library only.

The browser app only ever talks to these endpoints. Every bank call happens here.
"""
import html
import json
import logging
import mimetypes
import re
import secrets
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import ai, bis_check, config, daily, db, offers, payments, shops, supervisor, tbc
from . import brief as briefs
from .money import fmt, to_minor
from .agents import buyer

log = logging.getLogger("server")
WEB = config.ROOT / "web"
TPAY_CALLBACK_IPS = {"193.104.20.44", "193.104.20.45", "185.52.80.44", "185.52.80.45"}



# ---------------------------------------------------------------------------
# chat history: each "New chat" starts the next conversation number; old ones are kept read-only
# ---------------------------------------------------------------------------
def _current_conversation(uid: str) -> int:
    row = db.query_one("SELECT current_conversation FROM users WHERE id=?", (uid,))
    return (row and row["current_conversation"]) or 1


def new_conversation(uid: str) -> dict:
    with db.tx() as c:
        cur = c.execute("SELECT current_conversation FROM users WHERE id=?", (uid,)).fetchone()[0] or 1
        used = c.execute("SELECT COUNT(*) FROM chat WHERE user_id=? AND conversation=?", (uid, cur)).fetchone()[0]
        if used:            # an empty chat isn't saved to history; tapping New chat twice changes nothing
            cur += 1
            c.execute("UPDATE users SET current_conversation=? WHERE id=?", (cur, uid))
    supervisor._pending.pop(uid, None)   # a half-answered question belongs to the old chat
    return {"ok": True, "conversation": cur, "archived": bool(used)}


def _chat_title(text: str | None) -> str:
    text = re.sub(r"\s+", " ", (text or "")).strip()
    return (text[:38].rstrip() + "…") if len(text) > 40 else (text or "საუბარი")


def conversation_list(uid: str) -> list[dict]:
    cur = _current_conversation(uid)
    rows = db.query(
        "SELECT conversation AS id, COUNT(*) AS messages, MIN(created_at) AS started_at, "
        "MAX(created_at) AS last_at, "
        "(SELECT text FROM chat f WHERE f.user_id=c.user_id AND f.conversation=c.conversation AND f.role='user' "
        " ORDER BY f.id LIMIT 1) AS first_user_text "
        "FROM chat c WHERE user_id=? GROUP BY conversation ORDER BY conversation DESC LIMIT 100", (uid,))
    return [{"id": r["id"], "title": _chat_title(r["first_user_text"]), "messages": r["messages"],
             "started_at": r["started_at"], "last_at": r["last_at"], "current": r["id"] == cur} for r in rows]


def conversation(uid: str, number: int) -> dict:
    msgs = [{**m, "meta": db.loads(m["meta"])} for m in db.query(
        "SELECT id, role, text, meta, created_at FROM chat WHERE user_id=? AND conversation=? ORDER BY id LIMIT 500",
        (uid, number))]
    if not msgs:
        raise ApiError("ჩატი ვერ მოიძებნა", 404)
    # the offer cards shown in that chat, even if they are older than the 30 the main screen loads
    ids = sorted({m["meta"]["offer_id"] for m in msgs if m["meta"] and m["meta"].get("offer_id")})
    rows = db.query(f"SELECT * FROM offers WHERE user_id=? AND id IN ({','.join('?' * len(ids))})",
                    (uid, *ids)) if ids else []
    first = next((m["text"] for m in msgs if m["role"] == "user"), None)
    return {"id": number, "title": _chat_title(first), "current": number == _current_conversation(uid),
            "messages": msgs, "offers": [offers.view(o) for o in rows]}

class ApiError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


# ---------------------------------------------------------------------------
# users and state
# ---------------------------------------------------------------------------
DEMO_WHITELIST = ["modashop.demo", "tbilisi-wear.demo"]


EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s.]{2,24}$")
PHONE_RE = re.compile(r"^[0-9+()\-\s]{6,24}$")
PROFILE_LIMITS = {"name": 40, "email": 254, "phone": 24, "address": 120, "city": 60}


def clean_email(value) -> str:
    email = str(value or "").strip()
    if email and not EMAIL_RE.match(email):
        raise ApiError("მეილის ფორმატი არასწორია (მაგ.: name@example.com)")
    return email[:PROFILE_LIMITS["email"]]


def create_demo_user(name: str, email: str = "") -> dict:
    uid, token = db.new_id("u"), secrets.token_urlsafe(24)
    email = clean_email(email)
    with db.tx() as c:
        c.execute("INSERT INTO users (id, name, session_token, phone, address, city, created_at, email) "
                  "VALUES (?,?,?,?,?,?,?,?)",
                  (uid, name[:40] or "მომხმარებელი", token, "+995 555 12 34 56", "რუსთაველის გამზ. 12, ბინა 4",
                   "Tbilisi", db.now(), email or None))
        for i, d in enumerate(DEMO_WHITELIST):
            c.execute("INSERT INTO whitelist (user_id, position, domain) VALUES (?,?,?)", (uid, i, d))
    payments.seed_wallet(uid)
    offers.say(uid, f"გამარჯობა, {name or 'მეგობარო'}! მე ვარ **SMARTPAI** — თქვენი AI სავაჭრო აგენტი. {supervisor.HELP}")
    return {"user_id": uid, "token": token}


def _orders_with_art(uid: str) -> list[dict]:
    """Orders plus what the app needs to draw the item (type and colour from the offer)."""
    rows = db.query("SELECT o.*, f.candidate, f.checkout FROM orders o JOIN offers f ON f.id=o.offer_id "
                    "WHERE o.user_id=? ORDER BY o.created_at DESC", (uid,))
    out = []
    for r in rows:
        cand, co = db.loads(r.pop("candidate")), db.loads(r.pop("checkout"))
        out.append({**r, "product_type": cand.get("product_type"), "image_url": cand.get("image_url"),
                    "color": co.get("variant", {}).get("color") or cand.get("variant", {}).get("color"),
                    "size": co.get("variant", {}).get("size"), "site": r["shop_domain"]})
    return out


def state(user: dict) -> dict:
    uid = user["id"]
    pay = payments.user_payments()
    offer_rows = db.query("SELECT * FROM offers WHERE user_id=? ORDER BY created_at DESC LIMIT 30", (uid,))
    reqs = []
    for r in db.query("SELECT * FROM requests WHERE user_id=? ORDER BY created_at DESC LIMIT 20", (uid,)):
        b = db.loads(r["brief"])
        reqs.append({"id": r["id"], "status": r["status"], "summary": " ".join(
            x for x in [briefs.ka_color(b.get("color")), briefs.ka_product(b["product_type"]),
                        f"ზომა {b['size']}" if b.get("size") else None,
                        f"≤ {fmt(b['budget_minor'])}"] if x), "watch_until": r["watch_until"]})
    out = {
        "user": {"id": uid, "name": user["name"], "email": user.get("email") or "", "phone": user["phone"],
                 "address": user["address"], "city": user["city"]},
        "mode": {"tbc": config.TBC_MODE, "payment": config.USER_PAYMENT_MODE, "ai": ai.available(),
                 "search": config.SEARCH_MODE, "mock_bank": isinstance(tbc.tpay(), tbc.MockTpay),
                 "bis_keys": bool(config.TBC_BIS_CLIENT_ID and config.TBC_BIS_CLIENT_SECRET),
                 "sim_payout": buyer.sim_payout_enabled()},
        "ai": ai.status(),
        "wallet": pay.summary(uid),
        "chat": [{**m, "meta": db.loads(m["meta"])} for m in db.query(
            "SELECT * FROM (SELECT id, role, text, meta, created_at FROM chat WHERE user_id=? AND conversation="
            "(SELECT current_conversation FROM users WHERE id=?) ORDER BY id DESC LIMIT 120) ORDER BY id",
            (uid, uid))],
        "offers": [offers.view(o) for o in offer_rows],
        "requests": reqs,
        "orders": _orders_with_art(uid),
        "notifications": db.query("SELECT * FROM notifications WHERE user_id=? ORDER BY id DESC LIMIT 30", (uid,)),
        "whitelist": supervisor.whitelist(uid),
        "daily": daily.list_for(uid),
        "daily_limits": {"max_active": config.DAILY_RESEARCH_MAX_ACTIVE, "days": config.DAILY_RESEARCH_DAYS,
                         "default_time": config.DAILY_RESEARCH_DEFAULT_TIME},
        "ledger": db.query("SELECT amount_minor, kind, offer_id, created_at FROM ledger_entries WHERE user_id=? "
                           "ORDER BY id DESC LIMIT 25", (uid,)),
        "security_events": db.query(
            "SELECT s.site, s.url, s.quote, s.created_at FROM security_events s JOIN requests r "
            "ON r.id=s.request_id WHERE r.user_id=? ORDER BY s.id DESC LIMIT 10", (uid,)),
    }
    if config.TBC_MODE != "production":
        out["demo"] = shops.demo_status()
    return out


# ---------------------------------------------------------------------------
# mock bank page (stands in for the bank's hosted payment page in mock mode)
# ---------------------------------------------------------------------------
def mock_bank_page(pay_id: str) -> str:
    p = tbc.tpay().get_payment(pay_id)
    raw = tbc.tpay().payments[pay_id]
    what = "ბარათის შენახვა ერთშეხებიანი გადახდისთვის" if raw["save_card"] else f"გადახდა {fmt(p['amount_minor'])}"
    pid = html.escape(pay_id)
    return f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>გადახდის გვერდი</title><link rel="stylesheet" href="/static/style.css"></head>
<body class="mockbank"><div class="mb-card">
<div class="mb-ribbon">სადემონსტრაციო გადახდის გვერდი · რეალური ფული არ მოძრაობს</div>
<p class="mb-note">რეალურ გარემოში მომხმარებელი აქ ბანკის საკუთარ გვერდზე გადადის და ბარათს იქ შეიყვანს.
ეს აპლიკაცია ბარათის მონაცემებს არასდროს ხედავს.</p>
<h2>{html.escape(what)}</h2>
<p class="muted">გადახდა {pid} · {html.escape(raw['description'])}</p>
<label>ბარათის ნომერი<input value="4000 0000 0000 0002 (სატესტო)" disabled></label>
<div class="row"><label>ვადა<input value="12/29" disabled></label><label>CVC<input value="•••" disabled></label></div>
<form method="post"><input type="hidden" name="action" value="pay">
<button class="primary big">{html.escape(what)}</button></form>
<form method="post"><input type="hidden" name="action" value="cancel"><button class="link">გაუქმება</button></form>
</div></body></html>"""


# ---------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    server_version = "OneTapDemo/1.0"

    def log_message(self, fmt_, *args):  # quiet; never logs bodies (no secrets in logs)
        log.debug("%s %s", self.address_string(), fmt_ % args)

    # ---- helpers
    def _send(self, status, body: bytes, ctype="application/json; charset=utf-8", headers=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status, obj):
        self._send(status, json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8"))

    def _redirect(self, location):
        self._send(303, b"", "text/plain", {"Location": location})

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > 64_000:
            raise ApiError("მოთხოვნა ძალიან დიდია", 413)
        raw = self.rfile.read(n) if n else b""
        if not raw:
            return {}
        if "application/x-www-form-urlencoded" in (self.headers.get("Content-Type") or ""):
            return {k: v[0] for k, v in parse_qs(raw.decode()).items()}
        try:
            data = json.loads(raw.decode("utf-8"))
        except ValueError:
            raise ApiError("არასწორი JSON")
        if not isinstance(data, dict):
            raise ApiError("მოსალოდნელია JSON ობიექტი")
        return data

    def _user(self) -> dict:
        auth = self.headers.get("Authorization", "")
        token = auth[7:] if auth.startswith("Bearer ") else ""
        user = db.query_one("SELECT * FROM users WHERE session_token=?", (token,)) if token else None
        if not user:
            raise ApiError("ჯერ გაიარეთ ავტორიზაცია", 401)
        return user

    def _static(self, rel: str):
        path = (WEB / rel).resolve()
        if WEB.resolve() not in path.parents or not path.is_file():
            raise ApiError("ვერ მოიძებნა", 404)
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript",):
            ctype += "; charset=utf-8"
        self._send(200, path.read_bytes(), ctype)

    def _dispatch(self, method):
        url = urlparse(self.path)
        path = url.path.rstrip("/") or "/"
        try:
            self._route(method, path, parse_qs(url.query))
        except ApiError as e:
            self._json(e.status, {"error": str(e)})
        except (offers.OfferError, daily.DailyError) as e:
            self._json(e.http_status, {"error": str(e)})
        except ValueError as e:
            self._json(400, {"error": str(e)})
        except Exception:
            log.error("unhandled error on %s %s\n%s", method, path, traceback.format_exc())
            self._json(500, {"error": "შიდა შეცდომა"})

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    # ---- routes
    def _route(self, method, path, qs):
        demo_allowed = config.TBC_MODE != "production"

        if method == "GET" and path == "/":
            return self._static("index.html")
        if method == "GET" and path.startswith("/static/"):
            return self._static(path[len("/static/"):])

        if method == "POST" and path == "/api/login":
            body = self._body()
            name = str(body.get("name", "")).strip()
            email = str(body.get("email", "")).strip()
            # Both fields are required to sign in (the browser checks too, but the server is the real gate).
            if not name and not email:
                raise ApiError("შეიყვანეთ სახელი და მეილი")
            if not name:
                raise ApiError("სახელი ცარიელი ვერ იქნება")
            if not email:
                raise ApiError("მეილი ცარიელი ვერ იქნება")
            return self._json(200, create_demo_user(name, email))
        if method == "POST" and path == "/api/profile":
            # The user edits their own account. Delivery uses these values from the next checkout on.
            user, body = self._user(), self._body()
            changes = {}
            for field, limit in PROFILE_LIMITS.items():
                if field not in body:
                    continue
                value = str(body[field] or "").strip()
                if field == "email":
                    value = clean_email(value)
                elif field == "phone" and value and not PHONE_RE.match(value):
                    raise ApiError("ტელეფონის ნომერი არასწორია")
                elif field in ("name", "address", "city") and not value:
                    raise ApiError({"name": "სახელი", "address": "მისამართი", "city": "ქალაქი"}[field]
                                   + " ცარიელი ვერ იქნება")
                changes[field] = value[:limit] or None
            if changes:
                with db.tx() as c:
                    c.execute("UPDATE users SET " + ", ".join(f"{k}=?" for k in changes) + " WHERE id=?",
                              (*changes.values(), user["id"]))
            return self._json(200, {"ok": True, "user": state(self._user())["user"]})
        if method == "POST" and path == "/api/whitelist":
            # The user's own tap in Profile (CLAUDE.md section 12: only the user changes the whitelist).
            user, body = self._user(), self._body()
            action = str(body.get("action", "add"))
            domain = supervisor.normalize_domain(str(body.get("url", "")))
            if not domain:
                raise ApiError("ბმული ვერ გავიგე. ჩაწერეთ მაგ.: https://www.zoommer.ge ან zoommer.ge")
            domains = supervisor.whitelist(user["id"])
            if action == "add":
                if domain in domains:
                    raise ApiError(f"{domain} უკვე სიაშია")
                if len(domains) >= 20:
                    raise ApiError("სიაში მაქსიმუმ 20 მაღაზია ეტევა")
                domains.append(domain)
            elif action == "remove":
                domains = [d for d in domains if d != domain]
            elif action == "first":
                domains = [domain] + [d for d in domains if d != domain] if domain in domains else domains
            else:
                raise ApiError("უცნობი მოქმედება")
            supervisor._save_whitelist(user["id"], domains)
            return self._json(200, {"ok": True, "domain": domain, "whitelist": domains})
        if method == "GET" and path == "/api/state":
            return self._json(200, state(self._user()))
        if method == "POST" and path in ("/api/chat/new", "/api/chat/clear"):
            # "New chat": the current conversation moves to history and an empty one starts.
            # Nothing is deleted. Offers, orders, wallet and searches stay.
            return self._json(200, new_conversation(self._user()["id"]))
        if method == "POST" and path == "/api/daily":
            # daily research: {request_id | id, action: on|off|time|run|delete, time?, from?: chat|profile}
            user, body = self._user(), self._body()
            action, rid, req_id = str(body.get("action", "")), body.get("id"), body.get("request_id")
            rid = str(rid) if rid else None
            req_id = str(req_id) if req_id else None
            if action in ("on", "off"):
                if not (rid or req_id):
                    raise ApiError("მიუთითეთ მოთხოვნა")
                out = daily.set_enabled(user["id"], research_id=rid, request_id=req_id, enabled=action == "on",
                                        announce=body.get("from") == "chat")
                return self._json(200, {"ok": True, "daily": out})
            if not rid:
                raise ApiError("მიუთითეთ ყოველდღიური ძიება")
            if action == "time":
                return self._json(200, {"ok": True, "daily": daily.set_time(user["id"], rid, body.get("time"))})
            if action == "run":
                daily.run_now(user["id"], rid)
                return self._json(200, {"ok": True, "message": "ვეძებ ახალ ვარიანტებს…"})
            if action == "delete":
                daily.delete(user["id"], rid)
                return self._json(200, {"ok": True})
            raise ApiError("უცნობი მოქმედება")
        if method == "GET" and path == "/api/chats":
            return self._json(200, {"chats": conversation_list(self._user()["id"])})
        m = re.fullmatch(r"/api/chats/(\d{1,9})", path)
        if method == "GET" and m:
            return self._json(200, conversation(self._user()["id"], int(m.group(1))))
        if method == "POST" and path == "/api/chat":
            user = self._user()
            supervisor.handle_message(user["id"], str(self._body().get("text", "")))
            return self._json(200, {"ok": True})

        m = re.fullmatch(r"/api/offers/([\w-]+)/buy", path)
        if method == "POST" and m:
            user, body = self._user(), self._body()
            amount = body.get("amount_minor")
            result = offers.tap_buy(user["id"], m.group(1),
                                    client_amount_minor=int(amount) if amount is not None else None,
                                    device_id=str(body.get("device_id", ""))[:64] or None,
                                    confirmed=bool(body.get("confirmed")))
            return self._json(200, result)

        m = re.fullmatch(r"/api/requests/([\w-]+)/(choose|cancel)", path)
        if method == "POST" and m:
            user = self._user()
            if m.group(2) == "choose":
                cid = str(self._body().get("candidate_id", ""))
                return self._json(200, supervisor.choose_alternative(user["id"], m.group(1), cid))
            n = supervisor.cancel_requests(user["id"], m.group(1))
            offers.say(user["id"], "ძიება შეჩერებულია." if n else "ეს ძიება უკვე დასრულებული იყო.")
            return self._json(200, {"cancelled": n})

        if method == "POST" and path == "/api/notifications/read":
            user = self._user()
            with db.tx() as c:
                c.execute("UPDATE notifications SET read=1 WHERE user_id=?", (user["id"],))
            return self._json(200, {"ok": True})

        if method == "POST" and path == "/api/wallet/topups":
            user = self._user()
            amount = to_minor(str(self._body().get("amount", "")) or "0")
            return self._json(200, payments.start_topup(user["id"], amount))
        if method == "POST" and path == "/api/cards":
            return self._json(200, payments.start_save_card(self._user()["id"]))

        # tpay callback: {"PaymentId": "..."}. Answer 200 quickly, then always check the status.
        if method == "POST" and path == "/tpay/callback":
            if config.TBC_MODE == "production" and self.client_address[0] not in TPAY_CALLBACK_IPS:
                raise ApiError("აკრძალულია", 403)
            pay_id = str(self._body().get("PaymentId", ""))
            if pay_id:
                payments.handle_tpay_notification(pay_id)
            return self._json(200, {"ok": True})
        if method == "GET" and path == "/payments/return":
            ref = (qs.get("ref") or [""])[0]
            row = db.query_one("SELECT provider_ref FROM payments WHERE external_id=?", (ref,))
            if row and row["provider_ref"]:
                payments.handle_tpay_notification(row["provider_ref"])
            return self._redirect("/#wallet")

        m = re.fullmatch(r"/mock-bank/pay/([\w-]+)", path)
        if m and isinstance(tbc.tpay(), tbc.MockTpay):
            pay_id = m.group(1)
            if pay_id not in tbc.tpay().payments:
                raise ApiError("უცნობი გადახდა", 404)
            if method == "GET":
                return self._send(200, mock_bank_page(pay_id).encode(), "text/html; charset=utf-8")
            action = self._body().get("action")
            p = tbc.tpay().simulate_customer_pays(pay_id, succeed=(action == "pay"))
            payments.handle_tpay_notification(pay_id)  # what the bank's callback would trigger
            return self._redirect(p["returnurl"])

        # ---- demo controls (never in production)
        if demo_allowed and method == "POST" and path.startswith("/api/demo/"):
            user = self._user()
            body = self._body()
            action = path.rsplit("/", 1)[1]
            if action == "restock":
                l = shops.demo_restock(body.get("listing_id", "k3"), body.get("size", "L"), 2)
                return self._json(200, {"ok": True, "message": f"{l['title']} შეივსო მაღაზიაში {l['shop']}"})
            if action == "price":
                lid = body.get("listing_id")
                l = shops.demo_change_price(lid, body.get("price"))
                return self._json(200, {"ok": True, "message": f"{l['title']} ახლა ღირს {fmt(l['price_minor'])}"})
            if action == "daily-new-item":
                l = shops.demo_add_new_item()
                return self._json(200, {"ok": True, "message": f"ახალი ნივთი: {l['title']} · "
                                        f"{fmt(l['price_minor'])} · {l['shop']}"})
            if action in ("next-day", "daily-next-day"):
                r = supervisor.advance_one_day(user["id"])
                parts = [f"{r['watching']} დაკვირვება" if r["watching"] else None,
                         f"{r['daily']} ყოველდღიური ძიება" if r["daily"] else None]
                parts = [p for p in parts if p]
                return self._json(200, {"ok": True, "message": ("+1 დღე: შემოწმდა " + " და ".join(parts)) if parts
                                        else "+1 დღე: შესამოწმებელი არაფერია (დაკვირვება და ყოველდღიური ძიება არ არის)",
                                        **r})
            if action == "fail":
                shops.demo_fail_next_order(True)
                return self._json(200, {"ok": True, "message": "შემდეგი შეკვეთა მაღაზიაში ჩაიშლება"})
            if action == "expire":
                with db.tx() as c:
                    n = c.execute("UPDATE offers SET expires_at=? WHERE user_id=? AND status='open'",
                                  (db.now() - 1, user["id"])).rowcount
                return self._json(200, {"ok": True, "message": f"{n} ღია შეთავაზებას ვადა გაუვიდა"})
            if action == "search-mode":
                mode = str(body.get("mode", ""))
                if mode not in ("demo", "live"):
                    raise ApiError("რეჟიმი უნდა იყოს demo ან live")
                config.SEARCH_MODE = mode
                note = "" if mode == "demo" or ai.available() else (
                    " Claude მიუწვდომელია, ამიტომ ძიება დემო მაღაზიებზე გადაერთვება.")
                return self._json(200, {"ok": True, "message": f"ახალი მოთხოვნები მოიძებნება: "
                                        f"{'რეალურ მაღაზიებში ინტერნეტში' if mode == 'live' else 'დემო მაღაზიებში'}.{note}"})
            if action == "bis-check":
                report = bis_check.run_sandbox_check()
                return self._json(200, {"ok": report["ok"], "message": report["message"], "report": report})
            if action == "shop-cancel":
                return self._json(200, offers.cancel_order_and_refund(user["id"], str(body.get("order_id"))))
            if action == "reset":
                shops.reset()
                tbc.reset_mocks()
                with db.tx() as c:
                    for t in ("chat", "requests", "offers", "approvals", "ledger_entries", "payments",
                              "daily_research", "research_seen",
                              "payment_methods", "orders", "notifications", "security_events", "whitelist",
                              "users"):
                        c.execute(f"DELETE FROM {t}")
                return self._json(200, {"ok": True, "message": "დემო განულდა"})
        raise ApiError("ვერ მოიძებნა", 404)


def serve():
    db.connect(config.DB_PATH)
    supervisor.start_background()
    httpd = ThreadingHTTPServer((config.HOST, config.PORT), Handler)
    print(f"SMARTPAI on {config.PUBLIC_BASE_URL}  (TBC_MODE={config.TBC_MODE}, "
          f"payments={config.USER_PAYMENT_MODE}, search={config.SEARCH_MODE}, "
          f"Claude={'on' if config.ai_available() else 'off'})",
          flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
