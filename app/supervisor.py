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

HELP = ("Tell me what you'd like to buy, for example: **black shirt, size L, up to 50₾**. "
        "I'll search the shops, compare the options and notify you when I find a match; you just tap Buy. "
        "You can also say **show my whitelist**, **add shop.ge**, **remove shop.ge** or **cancel**.")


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
# whitelist (section 12) - only the user changes it, only through chat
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


def _whitelist_command(user_id: str, text: str) -> str | None:
    t = text.strip()
    if re.match(r"^(show|list|what'?s)( me)?( is)?( my)? (shop )?whitelist", t, re.I):
        wl = whitelist(user_id)
        return ("Your whitelist, in search order: " + ", ".join(f"{i}. {d}" for i, d in enumerate(wl, 1))
                if wl else "Your whitelist is empty. Say **add shop.ge** to add one.")
    m = re.match(r"^(add|whitelist)\s+(\S+)", t, re.I)
    if m and normalize_domain(m.group(2)):
        d = normalize_domain(m.group(2))
        wl = whitelist(user_id)
        if d in wl:
            return f"{d} is already on your whitelist (position {wl.index(d) + 1})."
        _save_whitelist(user_id, wl + [d])
        return f"Added {d} to the end of your whitelist."
    m = re.match(r"^(remove|delete)\s+(\S+)", t, re.I)
    if m and normalize_domain(m.group(2)):
        d = normalize_domain(m.group(2))
        wl = whitelist(user_id)
        if d not in wl:
            return f"{d} isn't on your whitelist."
        _save_whitelist(user_id, [x for x in wl if x != d])
        return f"Removed {d} from your whitelist."
    m = re.match(r"^(put|move)\s+(\S+)\s+(first|to the top)", t, re.I)
    if m and normalize_domain(m.group(2)):
        d = normalize_domain(m.group(2))
        wl = whitelist(user_id)
        _save_whitelist(user_id, [d] + [x for x in wl if x != d])
        return f"{d} is now first on your whitelist."
    return None


# ---------------------------------------------------------------------------
# chat
# ---------------------------------------------------------------------------
def _user_says(user_id: str, text: str):
    with db.tx() as c:
        c.execute("INSERT INTO chat (user_id, role, text, created_at) VALUES (?,?,?,?)",
                  (user_id, "user", text, db.now()))


def handle_message(user_id: str, text: str) -> None:
    text = text.strip()[:500]
    if not text:
        return
    _user_says(user_id, text)

    reply = _whitelist_command(user_id, text)
    if reply:
        say(user_id, reply)
        return
    if re.match(r"^(cancel|stop)\b", text, re.I):
        _pending.pop(user_id, None)
        n = cancel_requests(user_id)
        say(user_id, f"Stopped {n} search{'es' if n != 1 else ''}. Open offers were cancelled." if n
            else "Nothing to cancel.")
        return
    if re.match(r"^(hi|hello|hey|help|what can you do)\b", text, re.I) and len(text) < 30:
        say(user_id, HELP)
        return

    pending = _pending.get(user_id)
    fields = briefs.extract(text, pending)
    if fields.get("_not_shopping"):
        say(user_id, fields.get("_reply") or HELP)
        return
    if not {k for k in fields if not k.startswith("_")} and not pending:
        say(user_id, "I didn't catch what you'd like to buy. " + HELP)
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
        text += " 🌐 Searching real shops on the web (takes about a minute)."
    say(user_id, text, {"request_id": rid, "buttons": [
        {"label": "Edit", "action": "edit_request", "request_id": rid}]})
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
        why = "Claude isn't set up" if not config.ai_available() else "the Claude spending cap is reached"
        say(user_id, f"Live web search is off because {why}, so I searched the demo shops instead.")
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
            say(user_id, f"Live search hit a problem ({str(exc)[:120]}). I'll try again in "
                         f"{_interval_text('live')}.")
            return
    else:
        candidates = search.run(b, wl)
    # Supervisor checks the sub-agent's output against the rules before using it
    candidates["candidates"] = [c for c in candidates["candidates"] if c["price_minor"] <= b["price_cap_minor"]]
    for n in _record_injections(req, [n for n in candidates["notes"] if n.get("quote")]):
        say(user_id, f"🛡️ Heads-up: a listing on {n['site']} contained hidden text aimed at AI agents "
                     f"(\"{n['quote']}\"). I ignored it and left that listing out.")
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
        live_note = " 🌐 Real shop; the checkout in this demo is simulated." if co.get("simulated") else ""
        say(user_id, f"🔔 Found it: **{cand['title']}**{size}, "
                     f"**{fmt(offer['amount_minor'])}** at {cand['site']} · {cand['grade']} match · "
                     f"arrives in {cand['delivery_estimate']}."
                     + (f" {others} other option{'s' if others > 1 else ''} to compare." if others else "")
                     + live_note,
            {"offer_id": offer["id"], "buttons": [
                {"label": f"Buy {fmt(offer['amount_minor'])}", "action": "buy", "offer_id": offer["id"],
                 "amount_minor": offer["amount_minor"]},
                {"label": "See options", "action": "open_offer", "offer_id": offer["id"]}]})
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
        until = f"up to {config.LIVE_MAX_SEARCHES_PER_REQUEST} searches in total"
    else:
        misses = search.near_misses(b)
        until = f"until {time.strftime('%b %d', time.localtime(b['watch_until']))}"
    lines = [f"No exact match yet. I'll keep checking every {_interval_text(source)}, {until}."]
    buttons = []
    if misses:
        lines.append("Closest options:")
        for m in misses:
            where = f" ({m['site']}, {fmt(m['price_minor'])})" if m["price_minor"] is not None else ""
            lines.append(f"• {m['title']}{where}: {'; '.join(m['misses'])}")
        over = [m for m in misses if any("over your" in x for x in m["misses"]) and len(m["misses"]) == 1]
        if over:
            new_budget = -(-over[0]["price_minor"] // 100)
            words = " ".join(x for x in [b.get("color"), b["product_type"]] if x)
            size = f" size {b['size']}" if b.get("size") else ""
            buttons.append({"label": f"Raise budget to {new_budget}₾", "action": "send",
                            "text": f"{words}{size} up to {new_budget}₾"})
    buttons.append({"label": "Stop watching", "action": "send", "text": "cancel"})
    say(user_id, "\n".join(lines), {"buttons": buttons})
    notify.notify(user_id, "watching", "Still looking",
                  f"No exact match for your {b['product_type']} yet. I'll keep watching.")


def _interval_text(source: str = "demo"):
    s = config.LIVE_WATCH_INTERVAL_SECONDS if source == "live" else config.WATCH_INTERVAL_SECONDS
    if s >= 3600:
        return f"{s // 3600} hour{'s' if s >= 7200 else ''}"
    return f"{s // 60} min" if s >= 60 else f"{s} seconds (demo speed)"


def choose_alternative(user_id: str, request_id: str, candidate_id: str) -> dict:
    """The user picked #2 or #3 on the offer screen: the Buyer prepares that item's checkout."""
    current = db.query_one("SELECT * FROM offers WHERE request_id=? AND user_id=? ORDER BY created_at DESC",
                           (request_id, user_id))
    if not current:
        raise offers.OfferError("request not found", 404)
    graded = db.loads(current["ranking"])
    entry = next((r for r in graded["ranking"] if r["id"] == candidate_id), None)
    if not entry:
        raise offers.OfferError("that option isn't in the ranking", 404)
    if current["status"] not in ("open", "expired", "cancelled", "failed"):
        raise offers.OfferError("this request already has a purchase in progress", 409)
    new = offers.reoffer(current, "Switching option", entry)
    if not new:
        raise offers.OfferError(f"{entry['title']} isn't available any more", 409)
    say(user_id, f"Prepared {entry['title']} for {fmt(new['amount_minor'])}. Tap Buy to order it.",
        {"offer_id": new["id"], "buttons": [{"label": f"Buy {fmt(new['amount_minor'])}", "action": "buy",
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
            say(req["user_id"], f"I couldn't find a {b['product_type']} that matches everything before the "
                                f"watch ended.", {"buttons": [{"label": "Change request", "action": "focus_chat"}]})
            notify.notify(req["user_id"], "watch_ended", "Search ended", "No match found. Change or extend?")
        elif (req.get("source") == "live"
              and (req.get("search_count") or 0) >= config.LIVE_MAX_SEARCHES_PER_REQUEST):
            with db.tx() as c:
                c.execute("UPDATE requests SET status='expired' WHERE id=?", (req["id"],))
            say(req["user_id"], f"I searched the web {req['search_count']} times without an exact match, "
                                f"so I stopped to save Claude credit. Change the request to try again.")
        else:
            interval = (config.LIVE_WATCH_INTERVAL_SECONDS if req.get("source") == "live"
                        else config.WATCH_INTERVAL_SECONDS)
            if not req["last_search_at"] or now - req["last_search_at"] >= interval:
                run_request(req["id"])
    offers.release_stale_holds()
    offers.poll_transfers()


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
