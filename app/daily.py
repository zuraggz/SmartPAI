"""Daily research (ყოველდღიური ძიება): re-run a request once a day and tell the user only about
items they haven't been shown yet, or about a price drop on one they have.

- The user switches it on under a search result, and manages it in Profile.
- It runs at a time of day the user picks (default 10:00 Tbilisi time).
- Nothing new means silence: only the Profile shows "last check, nothing new".
- It never buys: a find becomes a normal offer that still needs a Buy tap, under all the usual
  rules (price cap, trusted shops first, injection checks).
- At most DAILY_RESEARCH_MAX_ACTIVE per user, each stops by itself after DAILY_RESEARCH_DAYS.
"""
import logging
import re
from datetime import datetime, timedelta, timezone

from . import brief as briefs
from . import ai, config, db, offers
from .agents import buyer, comparer, live_search, search
from .money import fmt
from .offers import say

log = logging.getLogger("daily")

TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_TZ = timezone(timedelta(hours=config.DAILY_RESEARCH_TZ_OFFSET_HOURS))   # Georgia: UTC+4, no DST


class DailyError(Exception):
    def __init__(self, message: str, http_status: int = 400):
        super().__init__(message)
        self.http_status = http_status


# ---------------------------------------------------------------------------
# time
# ---------------------------------------------------------------------------
def next_run_at(run_at: str, after: float) -> float:
    """The next moment it's `run_at` (HH:MM, Tbilisi time) strictly after `after`."""
    h, m = (int(x) for x in run_at.split(":"))
    local = datetime.fromtimestamp(after, _TZ)
    at = local.replace(hour=h, minute=m, second=0, microsecond=0)
    if at.timestamp() <= after:
        at += timedelta(days=1)
    return at.timestamp()


def _clean_time(value) -> str:
    value = str(value or "").strip()
    if not TIME_RE.match(value):
        raise DailyError("დრო უნდა იყოს სსს:წწ ფორმატში, მაგ. 10:00")
    return value


# ---------------------------------------------------------------------------
# what the user has already been shown
# ---------------------------------------------------------------------------
def item_key(c: dict) -> str:
    """Same listing in the same size = same item, whatever its rank or price today."""
    where = (c.get("url") or "").strip().lower() or f"{c.get('site', '')}/{c.get('title', '')}".lower()
    size = (c.get("variant") or {}).get("size") or ""
    return f"{where}|{size}"


def _seen(research_id: str) -> dict[str, int]:
    return {r["item_key"]: r["price_minor"] for r in
            db.query("SELECT item_key, price_minor FROM research_seen WHERE research_id=?", (research_id,))}


def _mark_seen(c, research_id: str, items: list[dict]) -> None:
    for it in items:
        # keep the lowest price shown, so "price dropped" means cheaper than anything the user saw
        c.execute("INSERT INTO research_seen (research_id, item_key, price_minor, created_at) VALUES (?,?,?,?) "
                  "ON CONFLICT(research_id, item_key) DO UPDATE SET price_minor=MIN(price_minor, excluded.price_minor)",
                  (research_id, item_key(it), it["price_minor"], db.now()))


def _shown_for_request(request_id: str) -> list[dict]:
    """Every graded item the user was offered or could see as an alternative for this request."""
    items = []
    for o in db.query("SELECT ranking FROM offers WHERE request_id=?", (request_id,)):
        items.extend(db.loads(o["ranking"]).get("ranking", []))
    return items


# ---------------------------------------------------------------------------
# switching on and off, settings
# ---------------------------------------------------------------------------
def _active_count(user_id: str) -> int:
    return db.query_one("SELECT COUNT(*) AS n FROM daily_research WHERE user_id=? AND enabled=1",
                        (user_id,))["n"]


def _get(user_id: str, research_id: str | None = None, request_id: str | None = None) -> dict | None:
    if research_id:
        return db.query_one("SELECT * FROM daily_research WHERE id=? AND user_id=?", (research_id, user_id))
    return db.query_one("SELECT * FROM daily_research WHERE request_id=? AND user_id=?", (request_id, user_id))


def set_enabled(user_id: str, *, request_id: str | None = None, research_id: str | None = None,
                enabled: bool, announce: bool = False) -> dict:
    row = _get(user_id, research_id, request_id)
    if not row and research_id:
        raise DailyError("ყოველდღიური ძიება ვერ მოიძებნა", 404)
    req = db.query_one("SELECT * FROM requests WHERE id=? AND user_id=?",
                       (row["request_id"] if row else request_id, user_id))
    if not req:
        raise DailyError("მოთხოვნა ვერ მოიძებნა", 404)
    if enabled and req["status"] == "cancelled":
        raise DailyError("ეს მოთხოვნა გაუქმებულია. დაიწყეთ ახალი ძიება.")
    if not row and not enabled:
        raise DailyError("ყოველდღიური ძიება ჯერ არ არის ჩართული", 404)
    if enabled and not (row and row["enabled"]) and _active_count(user_id) >= config.DAILY_RESEARCH_MAX_ACTIVE:
        raise DailyError(f"ერთდროულად მაქსიმუმ {config.DAILY_RESEARCH_MAX_ACTIVE} ყოველდღიური ძიება შეიძლება. "
                         f"ჯერ გამორთეთ რომელიმე პროფილში.", 409)
    now = db.now()
    with db.tx() as c:
        if not row:
            rid = db.new_id("dr")
            run_at = config.DAILY_RESEARCH_DEFAULT_TIME
            c.execute("INSERT INTO daily_research (id, user_id, request_id, enabled, run_at, next_run_at, runs, "
                      "expires_at, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                      (rid, user_id, req["id"], 1, run_at, next_run_at(run_at, now), 0,
                       now + config.DAILY_RESEARCH_DAYS * 86400, now))
            _mark_seen(c, rid, _shown_for_request(req["id"]))   # what's on screen today isn't "new" tomorrow
        else:
            rid = row["id"]
            if enabled and not row["enabled"]:
                # switching back on (or after the 30 days) starts a fresh period
                c.execute("UPDATE daily_research SET enabled=1, next_run_at=?, expires_at=?, expired_notified=0 "
                          "WHERE id=?", (next_run_at(row["run_at"], now), now + config.DAILY_RESEARCH_DAYS * 86400, rid))
                _mark_seen(c, rid, _shown_for_request(req["id"]))
            elif not enabled:
                c.execute("UPDATE daily_research SET enabled=0 WHERE id=?", (rid,))
    out = view(db.query_one("SELECT * FROM daily_research WHERE id=?", (rid,)))
    if announce:
        if enabled:
            say(user_id, f"🔄 კარგი — ყოველდღე {out['run_at']}-ზე მოვძებნი „{out['summary']}“-ს და შეგატყობინებთ "
                         f"მხოლოდ ახალ ვარიანტებზე ან ფასის კლებაზე. ახალი თუ არაფერია, არ შეგაწუხებთ. "
                         f"დროის შეცვლა და მართვა: პროფილი → ყოველდღიური ძიება.",
                {"buttons": [{"label": "მართვა", "action": "open_daily"}]})
        else:
            say(user_id, f"🔄 ყოველდღიური ძიება გამოირთო: „{out['summary']}“.")
    return out


def set_time(user_id: str, research_id: str, run_at) -> dict:
    row = _get(user_id, research_id)
    if not row:
        raise DailyError("ყოველდღიური ძიება ვერ მოიძებნა", 404)
    run_at = _clean_time(run_at)
    with db.tx() as c:
        c.execute("UPDATE daily_research SET run_at=?, next_run_at=? WHERE id=?",
                  (run_at, next_run_at(run_at, db.now()), research_id))
    return view(db.query_one("SELECT * FROM daily_research WHERE id=?", (research_id,)))


def delete(user_id: str, research_id: str) -> None:
    if not _get(user_id, research_id):
        raise DailyError("ყოველდღიური ძიება ვერ მოიძებნა", 404)
    with db.tx() as c:
        c.execute("DELETE FROM research_seen WHERE research_id=?", (research_id,))
        c.execute("DELETE FROM daily_research WHERE id=?", (research_id,))


def disable_for_requests(c, request_ids: list[str]) -> None:
    """A cancelled request takes its daily research with it (called inside the cancel transaction)."""
    for rid in request_ids:
        c.execute("UPDATE daily_research SET enabled=0 WHERE request_id=?", (rid,))


# ---------------------------------------------------------------------------
# views for the app
# ---------------------------------------------------------------------------
def short_summary(b: dict) -> str:
    return " ".join(x for x in [briefs.ka_color(b.get("color")), briefs.ka_product(b["product_type"]),
                                f"ზომა {b['size']}" if b.get("size") else None,
                                f"≤ {fmt(b['budget_minor'])}"] if x)


def view(row: dict) -> dict:
    req = db.query_one("SELECT brief, source, status FROM requests WHERE id=?", (row["request_id"],))
    b = db.loads(req["brief"]) if req else {}
    latest = db.query_one("SELECT id FROM offers WHERE request_id=? ORDER BY rowid DESC LIMIT 1",
                          (row["request_id"],))
    return {"id": row["id"], "request_id": row["request_id"], "summary": short_summary(b) if b else "?",
            "enabled": bool(row["enabled"]), "run_at": row["run_at"], "next_run_at": row["next_run_at"],
            "last_run_at": row["last_run_at"], "last_result": row["last_result"], "last_new": row["last_new"],
            "runs": row["runs"] or 0, "expires_at": row["expires_at"],
            "expired": bool(row["expired_notified"]) and not row["enabled"],
            "source": (req or {}).get("source") or "demo", "latest_offer_id": latest["id"] if latest else None}


def list_for(user_id: str) -> list[dict]:
    return [view(r) for r in db.query("SELECT * FROM daily_research WHERE user_id=? ORDER BY created_at DESC",
                                      (user_id,))]


# ---------------------------------------------------------------------------
# the daily run
# ---------------------------------------------------------------------------
def tick(enqueue) -> None:
    """Called by the background watcher every few seconds."""
    now = db.now()
    for row in db.query("SELECT * FROM daily_research WHERE enabled=1 AND expires_at<=?", (now,)):
        _expire(row)
    for row in db.query("SELECT id, run_at FROM daily_research WHERE enabled=1 AND next_run_at<=?", (now,)):
        # claim it first: move next_run_at on before queueing, so a slow run is never queued twice and
        # runs missed while the server was off happen once, not once per missed day
        with db.tx() as c:
            claimed = c.execute("UPDATE daily_research SET next_run_at=? WHERE id=? AND next_run_at<=?",
                                (next_run_at(row["run_at"], now), row["id"], now)).rowcount
        if claimed:
            enqueue(run, row["id"])


def _expire(row: dict) -> None:
    with db.tx() as c:
        c.execute("UPDATE daily_research SET enabled=0, expired_notified=1 WHERE id=?", (row["id"],))
    v = view(db.query_one("SELECT * FROM daily_research WHERE id=?", (row["id"],)))
    say(row["user_id"], f"🔄 „{v['summary']}“-ის ყოველდღიური ძიება {config.DAILY_RESEARCH_DAYS} დღის შემდეგ "
                        f"შეჩერდა. გაგრძელება შეგიძლიათ პროფილში.",
        {"buttons": [{"label": "გაგრძელება", "action": "open_daily"}]})


def run(research_id: str) -> dict:
    """One daily search. Returns {"new": n, "offer_id": ... or None, "result": text} (also saved)."""
    from . import supervisor  # the pipeline helpers; imported here to avoid a cycle
    with supervisor._run_lock:
        return _run(research_id, supervisor)


def _finish(research_id: str, result: str, new: int) -> dict:
    with db.tx() as c:
        c.execute("UPDATE daily_research SET last_run_at=?, last_result=?, last_new=?, runs=COALESCE(runs,0)+1 "
                  "WHERE id=?", (db.now(), result, new, research_id))
    return {"new": new, "result": result}


def _run(research_id: str, supervisor) -> dict:
    row = db.query_one("SELECT * FROM daily_research WHERE id=?", (research_id,))
    if not row or not row["enabled"]:
        return {"new": 0, "result": "გამორთულია"}
    req = db.query_one("SELECT * FROM requests WHERE id=?", (row["request_id"],))
    if not req or req["status"] == "cancelled":
        with db.tx() as c:
            c.execute("UPDATE daily_research SET enabled=0 WHERE id=?", (research_id,))
        return {"new": 0, "result": "მოთხოვნა გაუქმდა"}
    user_id = req["user_id"]
    b = db.loads(req["brief"])
    wl = supervisor.whitelist(user_id)          # today's trusted shops, including ones added since
    b["whitelist"] = wl

    source = req.get("source") or "demo"
    if source == "live":
        if not ai.available():                  # no Claude or budget used up: skip quietly, try tomorrow
            return _finish(research_id, "გამოტოვდა: Claude მიუწვდომელია ან ლიმიტი ამოიწურა", 0)
        try:
            candidates = live_search.run(b, wl)
        except Exception as exc:
            log.warning("daily live search failed: %s", exc)
            return _finish(research_id, "ძიება ვერ მოხერხდა, ხვალ ვცდი", 0)
    else:
        candidates = search.run(b, wl)

    # same checks as the first search: price cap, and injection reports
    candidates["candidates"] = [c for c in candidates["candidates"] if c["price_minor"] <= b["price_cap_minor"]]
    for n in supervisor._record_injections(req, [n for n in candidates["notes"] if n.get("quote")]):
        say(user_id, f"🛡️ გაფრთხილება: {n['site']}-ზე ერთ განცხადებაში AI-აგენტისთვის დამალული ტექსტი იყო "
                     f"(„{n['quote']}“). იგნორირება გავუკეთე და ის განცხადება გამოვრიცხე.")

    # keep only what the user hasn't seen, or has seen at a higher price
    seen = _seen(research_id)
    drops: dict[str, int] = {}
    fresh = []
    for c in candidates["candidates"]:
        k = item_key(c)
        if k not in seen:
            fresh.append(c)
        elif c["price_minor"] < seen[k]:
            drops[c["id"]] = seen[k]
            fresh.append(c)
    candidates["candidates"] = fresh
    graded = comparer.run(b, candidates)
    comparer.validate(graded)
    if not graded["ranking"]:
        return _finish(research_id, "ახალი არაფერი", 0)       # silence: nothing in chat

    comparer.explain_ai(b, graded)
    prof = offers.profile(user_id)
    for entry in graded["ranking"]:
        try:
            co = buyer.prepare(entry, b, prof)
        except (buyer.OutOfStock, buyer.CheckoutMismatch) as exc:
            log.info("daily: skipping %s: %s", entry["id"], exc)
            continue
        offer = offers.create_offer(req["id"], user_id, entry, graded, co)
        with db.tx() as c:
            _mark_seen(c, research_id, graded["ranking"])
        n = len(graded["ranking"])
        size = f" ({co['variant']['size']})" if co["variant"].get("size") else ""
        drop = (f" 📉 ფასი დაეცა: {fmt(drops[entry['id']])} → {fmt(entry['price_minor'])}."
                if entry["id"] in drops else "")
        more = f" სულ {n} ახალი ვარიანტი." if n > 1 else ""
        result = ("ფასი დაეცა" if entry["id"] in drops and n == 1 else
                  f"{n} ახალი ვარიანტი" if n > 1 else "1 ახალი ვარიანტი")
        say(user_id, f"🔄 ახალი „{short_summary(b)}“-სთვის: **{entry['title']}**{size}, "
                     f"**{fmt(offer['amount_minor'])}** — {entry['site']} · შეფასება {entry['grade']}.{drop}{more}",
            {"offer_id": offer["id"], "buttons": [
                {"label": f"ყიდვა {fmt(offer['amount_minor'])}", "action": "buy", "offer_id": offer["id"],
                 "amount_minor": offer["amount_minor"]},
                {"label": "ვარიანტების ნახვა", "action": "open_offer", "offer_id": offer["id"]}]})
        out = _finish(research_id, result, n)
        out["offer_id"] = offer["id"]
        return out
    return _finish(research_id, "ახალი ვარიანტები ამოიწურა მარაგიდან", 0)


def run_now(user_id: str, research_id: str) -> None:
    """"Search now" in Profile: queued like a scheduled run (a web search takes about a minute).
    Doesn't move the daily schedule."""
    from . import supervisor
    row = _get(user_id, research_id)
    if not row:
        raise DailyError("ყოველდღიური ძიება ვერ მოიძებნა", 404)
    if not row["enabled"]:
        raise DailyError("ჯერ ჩართეთ ყოველდღიური ძიება")
    supervisor.enqueue(run, research_id)


def run_all_now(user_id: str) -> int:
    """Demo panel "next day": every enabled daily research of this user runs now."""
    from . import supervisor
    ids = [r["id"] for r in db.query("SELECT id FROM daily_research WHERE user_id=? AND enabled=1", (user_id,))]
    for rid in ids:
        supervisor.enqueue(run, rid)
    return len(ids)
