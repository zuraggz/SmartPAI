"""Notifications (CLAUDE.md 9.2). Text is built by code from structured fields only."""
from . import db
from .money import fmt


def notify(user_id: str, kind: str, title: str, body: str, offer_id: str | None = None) -> None:
    with db.tx() as c:
        c.execute("INSERT INTO notifications (user_id, kind, title, body, offer_id, created_at) "
                  "VALUES (?,?,?,?,?,?)", (user_id, kind, title[:120], body[:200], offer_id, db.now()))


def offer_found(offer: dict, candidate: dict, checkout: dict) -> None:
    size = f" ({checkout['variant']['size']})" if checkout["variant"].get("size") else ""
    title = f"Found it: {candidate['title'][:60]}{size}, {fmt(offer['amount_minor'])}"
    body = (f"at {checkout['shop_domain']} · {candidate['grade']} match · "
            f"arrives in {candidate['delivery_estimate']}")
    notify(offer["user_id"], "offer", title, body, offer["id"])
