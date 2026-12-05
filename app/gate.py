"""The approval gate for pay_shop (CLAUDE.md section 15). Hard checks in code.

In a Claude Agent SDK deployment this function backs the `canUseTool` / PreToolUse hook
for the Buyer's pay_shop tool. Here the tool calls it directly before paying.
"""
from . import db


class GateDenied(Exception):
    pass


def check(offer_id: str, current_total_minor: int) -> dict:
    offer = db.query_one("SELECT * FROM offers WHERE id=?", (offer_id,))
    if not offer:
        raise GateDenied("unknown offer")
    approval = db.query_one("SELECT * FROM approvals WHERE offer_id=?", (offer_id,))
    if not approval:
        raise GateDenied("no approval: the user has not tapped Buy on this offer")
    if approval["user_id"] != offer["user_id"]:
        raise GateDenied("approval belongs to another user")
    if approval["amount_minor"] != offer["amount_minor"] or approval["currency"] != offer["currency"]:
        raise GateDenied("approved amount does not match the offer")
    if offer["status"] != "approved":
        raise GateDenied(f"offer is {offer['status']}, not approved (expired or already used)")
    if approval["approved_at"] > offer["expires_at"]:
        raise GateDenied("offer had expired when it was approved")
    hold = db.query_one("SELECT * FROM payments WHERE external_id=?", (f"{offer_id}:hold",))
    if not hold or hold["status"] != "held" or hold["amount_minor"] != approval["amount_minor"]:
        raise GateDenied("the user's money is not held for this offer")
    if current_total_minor != approval["amount_minor"]:
        raise GateDenied("checkout total differs from the approved total")
    return {"offer": offer, "approval": approval, "hold": hold}
