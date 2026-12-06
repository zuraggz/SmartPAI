"""Supervisor agent (CLAUDE.md 6.1): the only voice the user hears.

It turns chat into a Request Brief, runs Search -> Comparer -> Buyer as background jobs,
checks their output against the rules, creates offers and keeps watching when nothing
matches yet. It never browses, pays or records approvals.
"""
import logging
import queue
import re
import threading
import time

from . import brief as briefs
from . import ai, config, db, notify, offers
from .agents import buyer, comparer, live_search, search
from .money import fmt
from .offers import say

log = logging.getLogger("supervisor")

SYNC = False            # tests run jobs inline
_jobs: queue.Queue = queue.Queue()
_pending: dict = {}     # user_id -> partly filled request fields (waiting for answers)
_run_lock = threading.Lock()

HELP = ("მითხარით, რისი ყიდვა გსურთ, მაგალითად: **შავი პერანგი, ზომა L, 50₾-მდე**. "
        "მოვძებნი მაღაზიებში, შევადარებ ვარიანტებს და როგორც კი დამთხვევას ვიპოვი, შეგატყობინებთ — "
        "თქვენ მხოლოდ „ყიდვას“ შეეხებით. ასევე შეგიძლიათ მითხრათ: **ჩემი სანდო მაღაზიები**, "
        "**დაამატე shop.ge**, **წაშალე shop.ge** ან **გააუქმე**.")


def enqueue(fn, *args):
    if SYNC:
        fn(*args)
    else:
        _jobs.put((fn, args))


def _worker():
    while True:
        fn, args = _jobs.get()
        try:
            fn(*args)
        except Exception:
            log.exception("background job failed")


# ---------------------------------------------------------------------------
# whitelist (section 12) - only the user changes it: in chat, or in Profile (POST /api/whitelist)
# ---------------------------------------------------------------------------
def whitelist(user_id: str) -> list[str]:
    return [r["domain"] for r in db.query("SELECT domain FROM whitelist WHERE user_id=? ORDER BY position",
                                          (user_id,))]


def _save_whitelist(user_id: str, domains: list[str]):
    with db.tx() as c:
        c.execute("DELETE FROM whitelist WHERE user_id=?", (user_id,))
        for i, d in enumerate(domains):
            c.execute("INSERT INTO whitelist (user_id, position, domain) VALUES (?,?,?)", (user_id, i, d))


def normalize_domain(text: str) -> str | None:
    d = text.strip().lower()
    d = re.sub(r"^[a-z]+://", "", d)
    d = d.split("/")[0].split("?")[0].split(":")[0]
    d = re.sub(r"^www\.", "", d).strip(".,;!")
    return d if re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", d) else None


SHOW_WL_RE = re.compile(r"^((show|list|what'?s)( me)?( is)?( my)? (shop )?whitelist"
                        r"|(ჩემი )?(სანდო )?(მაღაზიებ|სია)\w*( მაჩვენე| სია)?)", re.I)
ADD_WL_RE = re.compile(r"^(add|whitelist|დაამატ\w*|დამატ\w*)\s+(\S+)", re.I)
DEL_WL_RE = re.compile(r"^(remove|delete|წაშალ\w*|ამოშალ\w*)\s+(\S+)", re.I)
FIRST_WL_RE = re.compile(r"^(put|move)\s+(\S+)\s+(first|to the top)|^(\S+)\s+პირველ", re.I)
CANCEL_RE = re.compile(r"^(cancel|stop|გააუქმ\w*|გაუქმ\w*|შეაჩერ\w*|შეჩერ\w*|გაჩერ\w*)", re.I)
GREETING_RE = re.compile(r"^(hi|hello|hey|help|what can you do"
                         r"|გამარჯობ\w*|სალამ\w*|დახმარებ\w*|რა შეგიძლია)", re.I)


def _whitelist_command(user_id: str, text: str) -> str | None:
    t = text.strip()
    if SHOW_WL_RE.match(t):
        wl = whitelist(user_id)
        return ("თქვენი სანდო მაღაზიები, ძიების რიგით: " + ", ".join(f"{i}. {d}" for i, d in enumerate(wl, 1))
                if wl else "სანდო მაღაზიების სია ცარიელია. დასამატებლად მითხარით **დაამატე shop.ge**.")
    m = ADD_WL_RE.match(t)
    if m and normalize_domain(m.group(2)):
        d = normalize_domain(m.group(2))
        wl = whitelist(user_id)
        if d in wl:
            return f"{d} უკვე სიაშია ({wl.index(d) + 1}-ე ადგილზე)."
        _save_whitelist(user_id, wl + [d])
        return f"{d} დავამატე სიის ბოლოში."
    m = DEL_WL_RE.match(t)
    if m and normalize_domain(m.group(2)):
        d = normalize_domain(m.group(2))
        wl = whitelist(user_id)
        if d not in wl:
            return f"{d} თქვენს სიაში არ არის."
        _save_whitelist(user_id, [x for x in wl if x != d])
        return f"{d} წავშალე სანდო მაღაზიების სიიდან."
    m = FIRST_WL_RE.match(t)
    if m:
        d = normalize_domain(m.group(2) or m.group(4) or "")
        if d:
            wl = whitelist(user_id)
            _save_whitelist(user_id, [d] + [x for x in wl if x != d])
            return f"{d} ახლა სიაში პირველია."
    return None


# ---------------------------------------------------------------------------
# chat
# ---------------------------------------------------------------------------
def _user_says(user_id: str, text: str):
    with db.tx() as c:
        c.execute("INSERT INTO chat (user_id, conversation, role, text, created_at) "
                  "VALUES (?,(SELECT current_conversation FROM users WHERE id=?),?,?,?)", (user_id, user_id, "user", text, db.now()))


def handle_message(user_id: str, text: str) -> None:
    text = text.strip()[:500]
    if not text:
        return
    _user_says(user_id, text)

    reply = _whitelist_command(user_id, text)
    if reply:
        say(user_id, reply)
        return
    if CANCEL_RE.match(text):
        _pending.pop(user_id, None)
        n = cancel_requests(user_id)
        say(user_id, f"შევაჩერე {n} ძიება. ღია შეთავაზებები გაუქმდა." if n
            else "გასაუქმებელი არაფერია.")
        return
    if GREETING_RE.match(text) and len(text) < 40:
        say(user_id, HELP)
        return

    pending = _pending.get(user_id)
    fields = briefs.extract(text, pending)
    if fields.get("_not_shopping"):
        say(user_id, fields.get("_reply") or HELP)
        return
    if not {k for k in fields if not k.startswith("_")} and not pending:
        say(user_id, "ვერ გავიგე, რისი ყიდვა გსურთ. " + HELP)
        return
    merged = briefs.merge(pending, fields)
    questions = briefs.questions_for(merged)
    if questions:
        _pending[user_id] = merged
        say(user_id, " ".join(q["text"] for q in questions),
            {"questions": questions,
             "buttons": [{"label": o, "action": "send", "text": o} for o in questions[0]["options"]]})
        return
    _pending.pop(user_id, None)
    start_request(user_id, merged)


def start_request(user_id: str, fields: dict) -> str:
    rid = db.new_id("req")
    b = briefs.build_brief(fields, user_id, rid, whitelist(user_id))
    source = config.SEARCH_MODE
    b["source"] = source
    with db.tx() as c:
        c.execute("INSERT INTO requests (id, user_id, brief, status, watch_until, created_at, source) "
                  "VALUES (?,?,?,?,?,?,?)",
                  (rid, user_id, db.dumps(b), "searching", b["watch_until"], db.now(), source))
    text = briefs.summary(b)
    if source == "live" and ai.available():
        text += " 🌐 ვეძებ რეალურ მაღაზიებში ინტერნეტში (დაახლოებით წუთს სჭირდება)."
    say(user_id, text, {"request_id": rid, "buttons": [
        {"label": "შეცვლა", "action": "edit_request", "request_id": rid}]})
    enqueue(run_request, rid)
    return rid


def cancel_requests(user_id: str, request_id: str | None = None) -> int:
    with db.tx() as c:
        where, args = ("user_id=? AND status IN ('searching','watching','offered')", [user_id])
        if request_id:
            where += " AND id=?"
            args.append(request_id)
        ids = [r["id"] for r in c.execute(f"SELECT id FROM requests WHERE {where}", args).fetchall()]
        for rid in ids:
            c.execute("UPDATE requests SET status='cancelled' WHERE id=?", (rid,))
            c.execute("UPDATE offers SET status='cancelled', reason='request cancelled' "
                      "WHERE request_id=? AND status='open'", (rid,))
        from . import daily
        daily.disable_for_requests(c, ids)
    return len(ids)


# ---------------------------------------------------------------------------
# the pipeline: Search -> Comparer -> Buyer -> offer
# ---------------------------------------------------------------------------
def _record_injections(req: dict, notes: list[dict]) -> list[dict]:
    new = []
    with db.tx() as c:
        for n in notes:
            seen = c.execute("SELECT 1 FROM security_events WHERE request_id=? AND url=?",
                             (req["id"], n["url"])).fetchone()
            if not seen:
                c.execute("INSERT INTO security_events (request_id, site, url, quote, created_at) "
                          "VALUES (?,?,?,?,?)", (req["id"], n["site"], n["url"], n["quote"], db.now()))
                new.append(n)
    return new


def run_request(request_id: str) -> None:
    with _run_lock:
        _run_request(request_id)


def _run_request(request_id: str) -> None:
    req = db.query_one("SELECT * FROM requests WHERE id=?", (request_id,))
    if not req or req["status"] not in ("searching", "watching"):
        return
    user_id = req["user_id"]
    b = db.loads(req["brief"])
    wl = whitelist(user_id)
    b["whitelist"] = wl

    source = req.get("source") or "demo"
    if source == "live" and not ai.available():
        why = "Claude არ არის მიერთებული" if not config.ai_available() else "Claude-ის ხარჯის ლიმიტი ამოიწურა"
        say(user_id, f"ვებ-ძიება გამორთულია, რადგან {why}; სამაგიეროდ დემო მაღაზიებში მოვძებნე.")
        source = "demo"
        with db.tx() as c:
            c.execute("UPDATE requests SET source='demo' WHERE id=?", (request_id,))
    if source == "live":
        with db.tx() as c:
            c.execute("UPDATE requests SET search_count=COALESCE(search_count,0)+1, last_search_at=? WHERE id=?",
                      (db.now(), request_id))
        try:
            candidates = live_search.run(b, wl)
        except Exception as exc:
            log.exception("live search failed")
            with db.tx() as c:
                c.execute("UPDATE requests SET status='watching' WHERE id=?", (request_id,))
            say(user_id, f"ვებ-ძიებისას შეფერხება მოხდა ({str(exc)[:120]}). ხელახლა ვცდი "
                         f"{_retry_text('live')}.")
            return
    else:
        candidates = search.run(b, wl)
    # Supervisor checks the sub-agent's output against the rules before using it
    candidates["candidates"] = [c for c in candidates["candidates"] if c["price_minor"] <= b["price_cap_minor"]]
    for n in _record_injections(req, [n for n in candidates["notes"] if n.get("quote")]):
        say(user_id, f"🛡️ გაფრთხილება: {n['site']}-ზე ერთ განცხადებაში AI-აგენტისთვის დამალული ტექსტი იყო "
                     f"(„{n['quote']}“). იგნორირება გავუკეთე და ის განცხადება გამოვრიცხე.")
    graded = comparer.run(b, candidates)
    comparer.validate(graded)
    if graded["ranking"]:
        comparer.explain_ai(b, graded)  # Claude writes the pros/cons if available; scores stay in code
    with db.tx() as c:
        c.execute("UPDATE requests SET last_search_at=? WHERE id=?", (db.now(), request_id))

    prof = offers.profile(user_id)
    for entry in graded["ranking"]:
        try:
            co = buyer.prepare(entry, b, prof)
        except (buyer.OutOfStock, buyer.CheckoutMismatch) as exc:
            log.info("skipping %s: %s", entry["id"], exc)
            continue
        offer = offers.create_offer(request_id, user_id, entry, graded, co)
        cand = entry
        others = len(graded["ranking"]) - 1
        size = f" ({co['variant']['size']})" if co["variant"].get("size") else ""
        live_note = " 🌐 რეალური მაღაზიაა; შეკვეთა ამ დემოში სიმულირებულია." if co.get("simulated") else ""
        say(user_id, f"🔔 ვიპოვე: **{cand['title']}**{size}, "
                     f"**{fmt(offer['amount_minor'])}** — {cand['site']} · შეფასება {cand['grade']} · "
                     f"ჩამოვა {cand['delivery_estimate']}."
                     + (f" კიდევ {others} ვარიანტია შესადარებლად." if others else "")
                     + live_note,
            {"offer_id": offer["id"], "buttons": [
                {"label": f"ყიდვა {fmt(offer['amount_minor'])}", "action": "buy", "offer_id": offer["id"],
                 "amount_minor": offer["amount_minor"]},
                {"label": "ვარიანტების ნახვა", "action": "open_offer", "offer_id": offer["id"]}]})
        return

    # nothing matches every must-have: keep watching, and tell the user once
    with db.tx() as c:
        c.execute("UPDATE requests SET status='watching' WHERE id=?", (request_id,))
    if not req["no_match_notified"]:
        with db.tx() as c:
            c.execute("UPDATE requests SET no_match_notified=1 WHERE id=?", (request_id,))
        _tell_no_match(user_id, b, source, graded)


def _tell_no_match(user_id: str, b: dict, source: str = "demo", graded: dict | None = None):
    if source == "live":
        misses = [{"title": r["title"], "site": "", "price_minor": None, "misses": [r["reason"]]}
                  for r in (graded or {}).get("rejected", [])[:3]]
        until = f"სულ {config.LIVE_MAX_SEARCHES_PER_REQUEST} ძიებამდე"
    else:
        misses = search.near_misses(b)
        until = f"{time.strftime('%d.%m', time.localtime(b['watch_until']))}-მდე"
    lines = [f"ზუსტი დამთხვევა ჯერ არ არის. {_interval_text(source)} შევამოწმებ, {until}."]
    buttons = []
    if misses:
        lines.append("ყველაზე ახლო ვარიანტები:")
        for m in misses:
            where = f" ({m['site']}, {fmt(m['price_minor'])})" if m["price_minor"] is not None else ""
            lines.append(f"• {m['title']}{where}: {'; '.join(m['misses'])}")
        over = [m for m in misses if any("ზღვარს" in x for x in m["misses"]) and len(m["misses"]) == 1]
        if over:
            new_budget = -(-over[0]["price_minor"] // 100)
            words = " ".join(x for x in [briefs.ka_color(b.get("color")),
                                         briefs.ka_product(b["product_type"])] if x)
            size = f" ზომა {b['size']}" if b.get("size") else ""
            buttons.append({"label": f"ბიუჯეტი {new_budget}₾-მდე", "action": "send",
                            "text": f"{words}{size} {new_budget}₾-მდე"})
    buttons.append({"label": "ძიების შეჩერება", "action": "send", "text": "გააუქმე"})
    say(user_id, "\n".join(lines), {"buttons": buttons})
    notify.notify(user_id, "watching", "ძიება გრძელდება",
                  f"„{briefs.ka_product(b['product_type'])}“ ჯერ ვერ ვიპოვე. ვაგრძელებ ძებნას.")


def _interval_seconds(source: str = "demo") -> int:
    return config.LIVE_WATCH_INTERVAL_SECONDS if source == "live" else config.WATCH_INTERVAL_SECONDS


def _interval_text(source: str = "demo") -> str:
    """How often an unmatched search is checked: "დღეში ერთხელ", "ყოველ 2 დღეში", "ყოველ 6 საათში"."""
    s = _interval_seconds(source)
    if s == 86400:
        return "დღეში ერთხელ"
    if s % 86400 == 0:
        return f"ყოველ {s // 86400} დღეში"
    if s >= 3600:
        return f"ყოველ {s // 3600} საათში"
    return f"ყოველ {s // 60} წუთში" if s >= 60 else f"ყოველ {s} წამში"


def _retry_text(source: str = "demo") -> str:
    """When the next check happens: "ხვალ", "2 დღეში", "6 საათში"."""
    s = _interval_seconds(source)
    if s == 86400:
        return "ხვალ"
    if s % 86400 == 0:
        return f"{s // 86400} დღეში"
    if s >= 3600:
        return f"{s // 3600} საათში"
    return f"{s // 60} წუთში" if s >= 60 else f"{s} წამში"


def choose_alternative(user_id: str, request_id: str, candidate_id: str) -> dict:
    """The user picked #2 or #3 on the offer screen: the Buyer prepares that item's checkout."""
    current = db.query_one("SELECT * FROM offers WHERE request_id=? AND user_id=? ORDER BY created_at DESC",
                           (request_id, user_id))
    if not current:
        raise offers.OfferError("მოთხოვნა ვერ მოიძებნა", 404)
    graded = db.loads(current["ranking"])
    entry = next((r for r in graded["ranking"] if r["id"] == candidate_id), None)
    if not entry:
        raise offers.OfferError("ეს ვარიანტი რეიტინგში არ არის", 404)
    # An ordered offer may still lead to an alternative: that is a separate purchase with its own offer
    # and its own Buy tap. Only an offer that is mid-payment (approved/paid) blocks a switch.
    if current["status"] not in ("open", "expired", "cancelled", "failed", "ordered"):
        raise offers.OfferError("ამ მოთხოვნაზე შენაძენი უკვე მიმდინარეობს", 409)
    new = offers.reoffer(current, "ვარიანტის შეცვლა", entry)
    if not new:
        raise offers.OfferError(f"{entry['title']} აღარ არის ხელმისაწვდომი", 409)
    say(user_id, f"{entry['title']} მზადაა {fmt(new['amount_minor'])}-ად. შესაკვეთად შეეხეთ „ყიდვას“.",
        {"offer_id": new["id"], "buttons": [{"label": f"ყიდვა {fmt(new['amount_minor'])}", "action": "buy",
                                              "offer_id": new["id"], "amount_minor": new["amount_minor"]}]})
    return {"offer_id": new["id"]}


# ---------------------------------------------------------------------------
# watching (background)
# ---------------------------------------------------------------------------
def watch_tick() -> None:
    now = db.now()
    for req in db.query("SELECT * FROM requests WHERE status='watching'"):
        if now > req["watch_until"]:
            with db.tx() as c:
                c.execute("UPDATE requests SET status='expired' WHERE id=?", (req["id"],))
            b = db.loads(req["brief"])
            say(req["user_id"], f"დაკვირვების ვადაში ყველა პირობის შესაბამისი "
                                f"„{briefs.ka_product(b['product_type'])}“ ვერ ვიპოვე.",
                {"buttons": [{"label": "მოთხოვნის შეცვლა", "action": "focus_chat"}]})
            notify.notify(req["user_id"], "watch_ended", "ძიება დასრულდა",
                          "დამთხვევა ვერ მოიძებნა. შევცვალოთ თუ გავაგრძელოთ?")
        elif (req.get("source") == "live"
              and (req.get("search_count") or 0) >= config.LIVE_MAX_SEARCHES_PER_REQUEST):
            with db.tx() as c:
                c.execute("UPDATE requests SET status='expired' WHERE id=?", (req["id"],))
            say(req["user_id"], f"ინტერნეტში {req['search_count']}-ჯერ მოვძებნე და ზუსტი დამთხვევა ვერ ვიპოვე, "
                                f"ამიტომ Claude-ის კრედიტის დაზოგვის მიზნით შევწყვიტე. "
                                f"ხელახლა საცდელად შეცვალეთ მოთხოვნა.")
        else:
            interval = (config.LIVE_WATCH_INTERVAL_SECONDS if req.get("source") == "live"
                        else config.WATCH_INTERVAL_SECONDS)
            if not req["last_search_at"] or now - req["last_search_at"] >= interval:
                run_request(req["id"])
    from . import daily
    daily.tick(enqueue)
    offers.release_stale_holds()
    offers.poll_transfers()


def advance_one_day(user_id: str) -> dict:
    """Demo panel "+1 დღე": what the next day would bring, without waiting. Every search this user is
    watching is checked again now, and every daily research runs now. Same rules as the real checks."""
    from . import daily
    watched = 0
    for req in db.query("SELECT * FROM requests WHERE user_id=? AND status='watching'", (user_id,)):
        if req.get("source") == "live" and (req.get("search_count") or 0) >= config.LIVE_MAX_SEARCHES_PER_REQUEST:
            continue    # used up its web searches; the watcher stops it with a message
        enqueue(run_request, req["id"])
        watched += 1
    return {"watching": watched, "daily": daily.run_all_now(user_id)}


def _watcher():
    while True:
        time.sleep(max(2, min(10, config.WATCH_INTERVAL_SECONDS // 3)))
        try:
            watch_tick()
        except Exception:
            log.exception("watcher failed")


def start_background():
    threading.Thread(target=_worker, name="jobs", daemon=True).start()
    threading.Thread(target=_watcher, name="watcher", daemon=True).start()
