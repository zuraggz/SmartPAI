"""Buy Offers, the one-tap approval and the hold -> pay -> capture state machine.

CLAUDE.md Rule 1 (one tap = one approval for one exact offer) and Rule 2 (secure the
user's money first, pay the shop last) are enforced here and in app.gate.
"""
import logging

from . import config, db, notify
from .agents import buyer
from .gate import GateDenied
from .money import fmt
from .payments import HoldFailed, user_payments

log = logging.getLogger("offers")

OPEN, APPROVED, PAYING, PAID, ORDERED = "open", "approved", "paying", "paid", "ordered"
EXPIRED, CANCELLED, FAILED = "expired", "cancelled", "failed"


class OfferError(Exception):
    def __init__(self, message: str, http_status: int = 400):
        super().__init__(message)
        self.http_status = http_status


def say(user_id: str, text: str, meta: dict | None = None) -> None:
    """Supervisor chat message (the only voice the user hears)."""
    with db.tx() as c:
        c.execute("INSERT INTO chat (user_id, role, text, meta, created_at) VALUES (?,?,?,?,?)",
                  (user_id, "assistant", text, db.dumps(meta) if meta else None, db.now()))


def profile(user_id: str) -> dict:
    return db.query_one("SELECT id, name, phone, address, city FROM users WHERE id=?", (user_id,))


def brief_for(request_id: str) -> dict:
    return db.loads(db.query_one("SELECT brief FROM requests WHERE id=?", (request_id,))["brief"])


# ---------------------------------------------------------------------------
def create_offer(request_id: str, user_id: str, entry: dict, graded: dict, checkout: dict) -> dict:
    """Make a Buy Offer from a checked Checkout Report. amount_minor comes from the report only."""
    brief = brief_for(request_id)
    if checkout["item_id"] != entry["id"] or checkout["shop_domain"] != entry["site"]:
        raise OfferError("checkout report does not match the chosen item")
    if checkout["item_price_minor"] // checkout["quantity"] > brief["price_cap_minor"]:
        raise OfferError("item price over the price cap")
    if checkout["item_price_minor"] + checkout["delivery_fee_minor"] != checkout["checkout_total_minor"]:
        raise OfferError("checkout total does not add up")
    oid = db.new_id("off")
    now = db.now()
    with db.tx() as c:
        c.execute("UPDATE offers SET status='cancelled', reason='replaced by a newer offer' "
                  "WHERE request_id=? AND status='open'", (request_id,))
        c.execute("INSERT INTO offers (id, request_id, user_id, rank, candidate, ranking, checkout, amount_minor, "
                  "currency, status, created_at, expires_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                  (oid, request_id, user_id, entry.get("rank", 1), db.dumps(entry), db.dumps(graded),
                   db.dumps(checkout), checkout["checkout_total_minor"], checkout["currency"], OPEN, now,
                   now + config.OFFER_TTL_MINUTES * 60))
        c.execute("UPDATE requests SET status='offered' WHERE id=?", (request_id,))
    offer = db.query_one("SELECT * FROM offers WHERE id=?", (oid,))
    notify.offer_found(offer, entry, checkout)
    return offer


def view(offer: dict) -> dict:
    """Buy Offer (7.5) plus what the offer screen shows (9.3)."""
    cand, graded, co = db.loads(offer["candidate"]), db.loads(offer["ranking"]), db.loads(offer["checkout"])
    pay = user_payments()
    order = db.query_one("SELECT * FROM orders WHERE offer_id=?", (offer["id"],))
    return {
        "offer_id": offer["id"], "request_id": offer["request_id"], "status": offer["status"],
        "reason": offer["reason"], "expired": offer["status"] == OPEN and db.now() > offer["expires_at"],
        "item": {"id": cand["id"], "title": cand["title"], "url": cand["url"], "site": cand["site"],
                 "whitelisted": cand["whitelisted"], "variant": co["variant"]},
        "source": cand.get("source", "demo"), "simulated": bool(co.get("simulated")),
        "delivery_fee_known": co.get("delivery_fee_known", True),
        "rank": cand.get("rank"), "score": cand["score"], "grade": cand["grade"],
        "breakdown_scores": cand["breakdown"], "pros": cand["pros"], "cons": cand["cons"],
        "margin_note": cand.get("margin_note"),
        "amount_minor": offer["amount_minor"], "currency": offer["currency"],
        "breakdown": {"item": co["item_price_minor"], "delivery": co["delivery_fee_minor"]},
        "delivery_estimate": cand["delivery_estimate"], "return_policy": cand["return_policy"],
        "payment_method_label": pay.label(offer["user_id"], offer["amount_minor"]),
        "created_at": offer["created_at"], "expires_at": offer["expires_at"],
        "biometric_required": offer["amount_minor"] > config.BIOMETRIC_CONFIRM_ABOVE_MINOR,
        "alternatives": [{"id": r["id"], "rank": r["rank"], "title": r["title"], "site": r["site"],
                          "price_minor": r["price_minor"], "score": r["score"], "grade": r["grade"],
                          "whitelisted": r["whitelisted"], "pros": r["pros"], "cons": r["cons"],
                          "margin_note": r.get("margin_note"), "within_budget": r["within_budget"]}
                         for r in graded["ranking"] if r["id"] != cand["id"]],
        "head_to_head": graded["head_to_head"], "why_first": graded["why_first"],
        "rejected": graded["rejected"],
        "order": order,
    }


# ---------------------------------------------------------------------------
def _set_status(offer_id, status, reason=None):
    with db.tx() as c:
        c.execute("UPDATE offers SET status=?, reason=COALESCE(?, reason) WHERE id=?", (status, reason, offer_id))


def reoffer(offer: dict, reason: str, entry: dict | None = None) -> dict | None:
    """Prepare the checkout again (same item, or `entry`) and send a fresh offer."""
    brief = brief_for(offer["request_id"])
    graded = db.loads(offer["ranking"])
    entry = entry or db.loads(offer["candidate"])
    try:
        co = buyer.prepare(entry, brief, profile(offer["user_id"]))
        return create_offer(offer["request_id"], offer["user_id"], entry, graded, co)
    except buyer.OutOfStock:
        return next_ranked(offer, f"{reason}; {entry['title']} is out of stock")
    except (buyer.CheckoutMismatch, OfferError) as exc:
        say(offer["user_id"], f"I couldn't prepare a new offer for {entry['title']}: {exc}.")
        return None


def next_ranked(offer: dict, reason: str) -> dict | None:
    graded = db.loads(offer["ranking"])
    brief = brief_for(offer["request_id"])
    tried = {r["candidate_id"] for r in db.query(
        "SELECT json_extract(candidate,'$.id') AS candidate_id FROM offers WHERE request_id=?",
        (offer["request_id"],))}
    for entry in graded["ranking"]:
        if entry["id"] in tried:
            continue
        try:
            co = buyer.prepare(entry, brief, profile(offer["user_id"]))
        except (buyer.OutOfStock, buyer.CheckoutMismatch):
            continue
        return create_offer(offer["request_id"], offer["user_id"], entry, graded, co)
    with db.tx() as c:
        c.execute("UPDATE requests SET status='watching', last_search_at=NULL WHERE id=?", (offer["request_id"],))
    say(offer["user_id"], f"{reason}. None of the other picks are available right now, so I'll keep watching.")
    return None


def tap_buy(user_id: str, offer_id: str, client_amount_minor=None, device_id: str | None = None,
            confirmed: bool = False) -> dict:
    """POST /offers/{id}/buy: the user's one tap. The only place an Approval is created."""
    offer = db.query_one("SELECT * FROM offers WHERE id=?", (offer_id,))
    if not offer or offer["user_id"] != user_id:
        raise OfferError("offer not found", 404)
    # The client's number never sets the charge. If it differs from what the offer says,
    # the user saw something else, so this tap is not an approval of this offer.
    if client_amount_minor is not None and int(client_amount_minor) != offer["amount_minor"]:
        raise OfferError("The amount on your screen is out of date. Refresh and check the offer.", 409)

    if offer["status"] in (APPROVED, PAYING, PAID, ORDERED):  # double tap: nothing new happens
        return {"status": "already_processing" if offer["status"] != ORDERED else "ordered",
                "message": "Already on it." if offer["status"] != ORDERED else "Already ordered.",
                "offer": view(offer)}
    if offer["status"] != OPEN:
        raise OfferError(f"This offer is {offer['status']}.", 409)
    if db.now() > offer["expires_at"]:
        _set_status(offer_id, EXPIRED, "expired before the tap")
        new = reoffer(offer, "The offer had expired")
        msg = "That offer expired, so nothing was charged. I re-checked the shop"
        msg += f" and sent a new offer at {fmt(new['amount_minor'])}." if new else "."
        say(user_id, msg)
        return {"status": "expired", "message": msg, "new_offer_id": new["id"] if new else None}
    if offer["amount_minor"] > config.BIOMETRIC_CONFIRM_ABOVE_MINOR and not confirmed:
        return {"status": "confirm_required", "message": "Confirm with Face ID / PIN for amounts this large."}

    pay = user_payments()
    try:
        with db.tx() as c:
            row = c.execute("SELECT status, expires_at FROM offers WHERE id=?", (offer_id,)).fetchone()
            if row["status"] != OPEN:  # lost a race with another tap
                return {"status": "already_processing", "message": "Already on it."}
            c.execute("INSERT INTO approvals (id, offer_id, user_id, amount_minor, currency, approved_at, "
                      "device_id, biometric) VALUES (?,?,?,?,?,?,?,?)",
                      (db.new_id("apr"), offer_id, user_id, offer["amount_minor"], offer["currency"], db.now(),
                       device_id, int(confirmed)))
            c.execute("UPDATE offers SET status='approved' WHERE id=?", (offer_id,))
            if pay.atomic:
                pay.hold_in_tx(c, offer)  # raises HoldFailed -> whole transaction rolls back
        if not pay.atomic:
            try:
                pay.hold(offer)
            except Exception:
                with db.tx() as c:
                    c.execute("DELETE FROM approvals WHERE offer_id=?", (offer_id,))
                    c.execute("UPDATE offers SET status='open' WHERE id=?", (offer_id,))
                raise
    except HoldFailed as exc:
        say(user_id, f"⚠️ {exc} The offer is still open.",
            {"buttons": [{"label": "Top up", "action": "open_wallet"}] if exc.code == "insufficient_funds"
             else [{"label": "Card settings", "action": "open_wallet"}]})
        return {"status": exc.code, "message": str(exc)}

    return _complete_purchase(offer_id)


def _complete_purchase(offer_id: str) -> dict:
    offer = db.query_one("SELECT * FROM offers WHERE id=?", (offer_id,))
    user_id = offer["user_id"]
    checkout = db.loads(offer["checkout"])
    cand = db.loads(offer["candidate"])
    pay = user_payments()

    # 1. Re-read the checkout right before paying.
    try:
        current = buyer.recheck(checkout)
    except buyer.OutOfStock:
        pay.release(offer_id)
        _set_status(offer_id, FAILED, "out of stock at checkout")
        new = next_ranked(offer, f"{cand['title']} went out of stock")
        msg = f"{cand['title']} sold out just now. Your {fmt(offer['amount_minor'])} hold was released."
        if new:
            msg += f" Next best pick: {db.loads(new['candidate'])['title']} for {fmt(new['amount_minor'])}."
        say(user_id, msg)
        return {"status": "out_of_stock", "message": msg, "new_offer_id": new["id"] if new else None}
    except buyer.ShopError as exc:
        pay.release(offer_id)
        _set_status(offer_id, FAILED, str(exc))
        new = reoffer(offer, "The shop cart expired")
        msg = f"The shop's cart expired, so nothing was charged and the hold was released."
        say(user_id, msg)
        return {"status": "failed", "message": msg, "new_offer_id": new["id"] if new else None}

    # 2. Total changed after the tap -> stop, release, new offer (Rule 1).
    if current["checkout_total_minor"] != offer["amount_minor"]:
        pay.release(offer_id)
        _set_status(offer_id, CANCELLED, "total changed after approval")
        new = reoffer(offer, "The price changed")
        if new:
            msg = (f"⚠️ The price changed to {fmt(new['amount_minor'])}. Nothing was charged. "
                   f"Tap Buy again to approve {fmt(new['amount_minor'])}, or ignore it.")
        else:
            msg = "⚠️ The price changed and is now over your limit. Nothing was charged."
        say(user_id, msg)
        return {"status": "price_changed", "message": msg, "new_offer_id": new["id"] if new else None}

    # 3. Pay the shop: the last operation, through the gated tool.
    try:
        result = buyer.pay_shop(offer_id)
    except (buyer.ShopError, GateDenied) as exc:
        pay.release(offer_id)
        _set_status(offer_id, FAILED, str(exc))
        msg = (f"❌ The shop couldn't take the order. Your {fmt(offer['amount_minor'])} "
               f"{'hold was released' if pay.name == 'card' else 'was returned to your wallet'}.")
        say(user_id, msg)
        notify.notify(user_id, "failed", "Order failed, money returned", msg, offer_id)
        return {"status": "failed", "message": msg}

    # 4. Settle: the hold becomes a charge only after the shop confirmed the order.
    order_id = db.new_id("ord")
    confirmed = result["order_status"] == "confirmed"
    if confirmed:
        pay.capture(offer_id)
    hold = db.query_one("SELECT provider_ref FROM payments WHERE external_id=?", (f"{offer_id}:hold",))
    with db.tx() as c:
        c.execute("UPDATE offers SET status=? WHERE id=?", (ORDERED if confirmed else PAID, offer_id))
        c.execute("INSERT INTO orders (id, offer_id, user_id, status, shop_order_number, shop_domain, title, "
                  "total_minor, currency, delivery_estimate, order_url, user_charge_ref, shop_payment_ref, "
                  "created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (order_id, offer_id, user_id, "confirmed" if confirmed else "awaiting_transfer",
                   result["order_number"], checkout["shop_domain"], cand["title"], result["total_paid_minor"],
                   result["currency"], result["delivery_estimate"], result["order_url"],
                   hold["provider_ref"] if hold else None, result["shop_payment_ref"], db.now()))
        c.execute("UPDATE requests SET status='done' WHERE id=?", (offer["request_id"],))
    if confirmed:
        msg = (f"✅ Ordered! #{result['order_number']} · {fmt(result['total_paid_minor'])} · "
               f"arrives in {result['delivery_estimate']}")
        notify.notify(user_id, "ordered", f"Ordered! #{result['order_number']}",
                      f"{fmt(result['total_paid_minor'])} · arrives in {result['delivery_estimate']}", offer_id)
    else:
        msg = (f"Order #{result['order_number']} placed; the bank transfer to the shop is waiting for "
               f"approval. Your {fmt(result['total_paid_minor'])} stays on hold until it goes through.")
    say(user_id, msg, {"buttons": [{"label": "Track", "action": "open_orders"}]})
    return {"status": "ordered" if confirmed else "awaiting_transfer", "message": msg, "order_id": order_id,
            "order_number": result["order_number"]}


# ---------------------------------------------------------------------------
def cancel_order_and_refund(user_id: str, order_id: str) -> dict:
    """The shop cancelled after the order (section 11): refund the user."""
    order = db.query_one("SELECT * FROM orders WHERE id=? AND user_id=?", (order_id, user_id))
    if not order:
        raise OfferError("order not found", 404)
    if order["status"] == "cancelled":
        return {"status": "cancelled"}
    from . import shops
    shops.cancel_order(order["shop_order_number"])
    user_payments().refund(order["offer_id"])
    with db.tx() as c:
        c.execute("UPDATE orders SET status='cancelled' WHERE id=?", (order_id,))
    msg = f"The shop cancelled order #{order['shop_order_number']}. {fmt(order['total_minor'])} was refunded."
    say(user_id, msg)
    notify.notify(user_id, "refund", "Order cancelled, refunded", msg, order["offer_id"])
    return {"status": "cancelled", "message": msg}


def release_stale_holds() -> int:
    """A hold that isn't captured within HOLD_TIMEOUT_MINUTES is released automatically."""
    cutoff = db.now() - config.HOLD_TIMEOUT_MINUTES * 60
    stale = db.query("SELECT p.offer_id, o.user_id FROM payments p JOIN offers o ON o.id=p.offer_id "
                     "WHERE p.kind='hold' AND p.status='held' AND o.status='approved' AND p.created_at < ?",
                     (cutoff,))
    pay = user_payments()
    for s in stale:
        pay.release(s["offer_id"])
        _set_status(s["offer_id"], FAILED, "hold timed out")
        say(s["user_id"], "A purchase got stuck, so I released the hold on your money.")
    return len(stale)


def poll_transfers() -> int:
    """Orders waiting for a BIS transfer to the shop: capture when it's Finished,
    cancel and release when it failed (Appendix B: don't mark paid before Finished)."""
    from . import shops, tbc
    done = 0
    for o in db.query("SELECT * FROM orders WHERE status='awaiting_transfer'"):
        ref = o["shop_payment_ref"] or ""
        if not ref.startswith("bis:"):
            continue
        try:
            st = tbc.bis().transfer_status(int(ref[4:]))
        except Exception as exc:
            log.warning("BIS status check for %s failed: %s", ref, exc)
            continue
        pay = user_payments()
        if st["ours"] == "succeeded":
            try:
                shops.mark_order_paid(o["shop_order_number"])
            except KeyError:
                pass
            pay.capture(o["offer_id"])
            with db.tx() as c:
                c.execute("UPDATE orders SET status='confirmed' WHERE id=?", (o["id"],))
                c.execute("UPDATE offers SET status='ordered' WHERE id=?", (o["offer_id"],))
            msg = f"✅ The bank transfer to the shop went through. Order #{o['shop_order_number']} is confirmed."
            say(o["user_id"], msg)
            notify.notify(o["user_id"], "ordered", f"Ordered! #{o['shop_order_number']}", msg, o["offer_id"])
            done += 1
        elif st["ours"] in ("failed", "cancelled"):
            shops.cancel_order(o["shop_order_number"])
            pay.release(o["offer_id"])
            with db.tx() as c:
                c.execute("UPDATE orders SET status='failed' WHERE id=?", (o["id"],))
                c.execute("UPDATE offers SET status='failed', reason='bank transfer failed' WHERE id=?",
                          (o["offer_id"],))
            say(o["user_id"], f"❌ The bank transfer to the shop failed ({st.get('error') or st['status']}). "
                              f"Order #{o['shop_order_number']} was cancelled and your money was released.")
            done += 1
    return done
