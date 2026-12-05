"""Taking the user's money (CLAUDE.md 10.3 UserPayments, Appendix C).

WalletPayments - the in-app wallet ledger (default). Append-only entries, integer tetri.
CardPayments   - a saved card charged through tpay with preAuth (hold -> complete / cancel).

Ledger scheme: a hold is a negative entry, so SUM(entries) is the *available* money.
Capture adds `hold_release +amount` and `capture -amount`; release adds `hold_release +amount`.
Every entry has a unique external_id derived from the offer, so repeats are harmless.
"""
import logging

from . import config, db, tbc
from .money import fmt

log = logging.getLogger("payments")


class HoldFailed(Exception):
    def __init__(self, message: str, code: str):
        super().__init__(message)
        self.code = code


def _ledger(c, user_id, amount, kind, external_id, offer_id=None, currency="GEL"):
    c.execute("INSERT OR IGNORE INTO ledger_entries (user_id, amount_minor, currency, kind, offer_id, "
              "external_id, created_at) VALUES (?,?,?,?,?,?,?)",
              (user_id, amount, currency, kind, offer_id, external_id, db.now()))


def _payment(c, user_id, kind, provider, amount, status, external_id, offer_id=None, provider_ref=None,
             currency="GEL"):
    c.execute("INSERT OR IGNORE INTO payments (id, user_id, kind, provider, provider_ref, amount_minor, "
              "currency, status, offer_id, external_id, created_at, updated_at) "
              "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
              (db.new_id("pay"), user_id, kind, provider, provider_ref, amount, currency, status, offer_id,
               external_id, db.now(), db.now()))


def hold_row(offer_id):
    return db.query_one("SELECT * FROM payments WHERE external_id=?", (f"{offer_id}:hold",))


def available_minor(user_id: str, c=None) -> int:
    sql, args = "SELECT COALESCE(SUM(amount_minor),0) FROM ledger_entries WHERE user_id=?", (user_id,)
    if c is not None:
        return c.execute(sql, args).fetchone()[0]
    with db._lock:
        return db.conn().execute(sql, args).fetchone()[0]


class WalletPayments:
    name = "wallet"
    atomic = True  # the hold is written in the same transaction as the approval

    def summary(self, user_id):
        avail = available_minor(user_id)
        held = db.query_one("SELECT COALESCE(SUM(amount_minor),0) AS h FROM payments "
                            "WHERE user_id=? AND kind='hold' AND provider='wallet' AND status='held'",
                            (user_id,))["h"]
        return {"mode": "wallet", "available_minor": avail, "held_minor": held, "balance_minor": avail + held}

    def label(self, user_id, amount_minor=None):
        avail = available_minor(user_id)
        text = f"საფულე (ბალანსი {fmt(avail)})"
        if amount_minor is not None and avail >= amount_minor:
            text += f" → შემდეგ {fmt(avail - amount_minor)}"
        return text

    def hold_in_tx(self, c, offer: dict):
        ext = f"{offer['id']}:hold"
        if c.execute("SELECT 1 FROM payments WHERE external_id=?", (ext,)).fetchone():
            return
        amount = offer["amount_minor"]  # always from the offer row, never from the client
        avail = available_minor(offer["user_id"], c)
        if avail < amount:
            raise HoldFailed(f"არასაკმარისი თანხა: საფულეში გაქვთ {fmt(avail)}, საჭიროა {fmt(amount)}.",
                             "insufficient_funds")
        _ledger(c, offer["user_id"], -amount, "hold", ext, offer["id"])
        _payment(c, offer["user_id"], "hold", "wallet", amount, "held", ext, offer["id"], f"ledger:{ext}")

    def capture(self, offer_id):
        with db.tx() as c:
            h = c.execute("SELECT * FROM payments WHERE external_id=?", (f"{offer_id}:hold",)).fetchone()
            if not h or h["status"] != "held":
                return h["status"] if h else None
            _ledger(c, h["user_id"], h["amount_minor"], "hold_release", f"{offer_id}:capture-release", offer_id)
            _ledger(c, h["user_id"], -h["amount_minor"], "capture", f"{offer_id}:capture", offer_id)
            c.execute("UPDATE payments SET status='captured', updated_at=? WHERE id=?", (db.now(), h["id"]))
            _payment(c, h["user_id"], "capture", "wallet", h["amount_minor"], "succeeded",
                     f"{offer_id}:capture", offer_id, f"ledger:{offer_id}:capture")
            return "captured"

    def release(self, offer_id):
        with db.tx() as c:
            h = c.execute("SELECT * FROM payments WHERE external_id=?", (f"{offer_id}:hold",)).fetchone()
            if not h or h["status"] != "held":
                return h["status"] if h else None
            _ledger(c, h["user_id"], h["amount_minor"], "hold_release", f"{offer_id}:release", offer_id)
            c.execute("UPDATE payments SET status='released', updated_at=? WHERE id=?", (db.now(), h["id"]))
            return "released"

    def refund(self, offer_id):
        with db.tx() as c:
            h = c.execute("SELECT * FROM payments WHERE external_id=?", (f"{offer_id}:hold",)).fetchone()
            if not h or h["status"] != "captured":
                return h["status"] if h else None
            _ledger(c, h["user_id"], h["amount_minor"], "refund", f"{offer_id}:refund", offer_id)
            c.execute("UPDATE payments SET status='refunded', updated_at=? WHERE id=?", (db.now(), h["id"]))
            _payment(c, h["user_id"], "refund", "wallet", h["amount_minor"], "succeeded",
                     f"{offer_id}:refund", offer_id)
            return "refunded"


DECLINE_TEXT = {
    "decline_not_sufficient_funds": "ბარათზე არასაკმარისი თანხაა",
    "decline_expired_card": "ბარათს ვადა გაუვიდა",
    "decline_card_not_effective": "ბარათი აქტიური არ არის",
    "decline_restricted_card": "ბარათი შეზღუდულია",
    "decline_suspected_fraud": "ბანკმა გადახდა საეჭვოდ მიიჩნია",
}


class CardPayments:
    """Saved card via tpay: execution with preAuth=true holds the money (Appendix A.6)."""
    name = "card"
    atomic = False

    def card(self, user_id):
        return db.query_one("SELECT * FROM payment_methods WHERE user_id=?", (user_id,))

    def summary(self, user_id):
        pm = self.card(user_id)
        return {"mode": "card", "has_card": bool(pm), "card_mask": pm["card_mask"] if pm else None}

    def label(self, user_id, amount_minor=None):
        pm = self.card(user_id)
        return f"ბარათი {pm['card_mask'][-8:]}" if pm else "ბარათი ჯერ არ არის შენახული"

    def hold(self, offer: dict):
        ext = f"{offer['id']}:hold"
        existing = hold_row(offer["id"])
        if existing and existing["status"] == "held":
            return
        pm = self.card(offer["user_id"])
        if not pm:
            raise HoldFailed("შენახული ბარათი არ არის. ჯერ შეინახეთ ბარათი.", "no_card")
        client = tbc.tpay()
        res = client.execute_saved_card(rec_id=pm["rec_id"], amount_minor=offer["amount_minor"],
                                        currency=offer["currency"], merchant_payment_id=offer["id"])
        st = client.get_payment(res["pay_id"])  # never trust the first response alone
        ok = (st["status"] == "WaitingConfirm" and st["amount_minor"] == offer["amount_minor"]
              and st["currency"] == offer["currency"])
        with db.tx() as c:
            c.execute("DELETE FROM payments WHERE external_id=? AND status='failed'", (ext,))
            _payment(c, offer["user_id"], "hold", "tpay", offer["amount_minor"], "held" if ok else "failed",
                     ext, offer["id"], res["pay_id"])
        if not ok:
            reason = DECLINE_TEXT.get(st.get("result_code"), "ბარათი უარყოფილია")
            raise HoldFailed(f"გადახდა უარყოფილია: {reason}.", "card_declined")

    def _update(self, offer_id, new_status):
        with db.tx() as c:
            c.execute("UPDATE payments SET status=?, updated_at=? WHERE external_id=?",
                      (new_status, db.now(), f"{offer_id}:hold"))

    def capture(self, offer_id):
        h = hold_row(offer_id)
        if not h or h["status"] != "held":
            return h["status"] if h else None
        tbc.tpay().complete(h["provider_ref"], h["amount_minor"])
        self._update(offer_id, "captured")
        return "captured"

    def release(self, offer_id):
        h = hold_row(offer_id)
        if not h or h["status"] != "held":
            return h["status"] if h else None
        tbc.tpay().cancel(h["provider_ref"], h["amount_minor"])
        self._update(offer_id, "released")
        return "released"

    def refund(self, offer_id):
        h = hold_row(offer_id)
        if not h or h["status"] != "captured":
            return h["status"] if h else None
        tbc.tpay().cancel(h["provider_ref"], h["amount_minor"])
        self._update(offer_id, "refunded")
        return "refunded"


def user_payments():
    return CardPayments() if config.USER_PAYMENT_MODE == "card" else WalletPayments()


# ---------------------------------------------------------------------------
# Top-ups and card saving through the tpay payment page (Appendix A.5, A.7)
# ---------------------------------------------------------------------------
TOPUP_MIN, TOPUP_MAX = 10, 100000  # 0.10 - 1000 GEL


def start_topup(user_id: str, amount_minor: int) -> dict:
    if not TOPUP_MIN <= amount_minor <= TOPUP_MAX:
        raise ValueError("Top-up must be between 0.10₾ and 1000₾")
    pid = db.new_id("topup")
    with db.tx() as c:
        _payment(c, user_id, "topup", "tpay", amount_minor, "pending", pid)
    res = tbc.tpay().create_payment(
        amount_minor=amount_minor, currency="GEL", merchant_payment_id=pid, description="საფულის შევსება",
        returnurl=f"{config.PUBLIC_BASE_URL}/payments/return?ref={pid}",
        callback_url=f"{config.PUBLIC_BASE_URL}/tpay/callback")
    with db.tx() as c:
        c.execute("UPDATE payments SET provider_ref=?, updated_at=? WHERE external_id=?",
                  (res["pay_id"], db.now(), pid))
    return {"payment_id": pid, "approval_url": res["approval_url"]}


def start_save_card(user_id: str) -> dict:
    pid = db.new_id("card")
    with db.tx() as c:
        _payment(c, user_id, "save_card", "tpay", 0, "pending", pid)
    res = tbc.tpay().create_payment(
        amount_minor=0, currency="GEL", merchant_payment_id=pid, description="Save card", save_card=True,
        returnurl=f"{config.PUBLIC_BASE_URL}/payments/return?ref={pid}",
        callback_url=f"{config.PUBLIC_BASE_URL}/tpay/callback")
    with db.tx() as c:
        c.execute("UPDATE payments SET provider_ref=?, updated_at=? WHERE external_id=?",
                  (res["pay_id"], db.now(), pid))
    return {"payment_id": pid, "approval_url": res["approval_url"]}


def handle_tpay_notification(pay_id: str) -> str | None:
    """Callback or return URL: always re-check the status with tpay (Rule 10.2.3). Idempotent."""
    row = db.query_one("SELECT * FROM payments WHERE provider_ref=? AND kind IN ('topup','save_card')",
                       (pay_id,))
    if not row:
        log.warning("tpay notification for an unknown payment %s ignored", pay_id)
        return None
    if row["status"] in ("succeeded", "failed"):
        return row["status"]
    st = tbc.tpay().get_payment(pay_id)
    if st["status"] == "Succeeded":
        if st["amount_minor"] != row["amount_minor"] or st["currency"] != row["currency"]:
            log.error("tpay amount mismatch for %s: expected %s %s", pay_id, row["amount_minor"], row["currency"])
            return "mismatch"
        with db.tx() as c:
            fresh = c.execute("SELECT status FROM payments WHERE id=?", (row["id"],)).fetchone()
            if fresh["status"] == "succeeded":
                return "succeeded"
            c.execute("UPDATE payments SET status='succeeded', updated_at=? WHERE id=?", (db.now(), row["id"]))
            if row["kind"] == "topup":
                _ledger(c, row["user_id"], row["amount_minor"], "topup", f"{row['external_id']}:topup")
            elif st.get("rec_id"):
                c.execute("INSERT OR REPLACE INTO payment_methods (user_id, type, rec_id, card_mask, expiry, "
                          "created_at) VALUES (?,?,?,?,?,?)",
                          (row["user_id"], "card", st["rec_id"], st.get("card_mask"), st.get("expiry"), db.now()))
        return "succeeded"
    if st["status"] in ("Failed", "Expired"):
        with db.tx() as c:
            c.execute("UPDATE payments SET status='failed', updated_at=? WHERE id=?", (db.now(), row["id"]))
        return "failed"
    return "pending"


def seed_wallet(user_id: str, amount_minor: int = config.DEMO_STARTING_WALLET_MINOR):
    with db.tx() as c:
        _ledger(c, user_id, amount_minor, "seed", f"{user_id}:seed")
