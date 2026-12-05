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
        raise GateDenied("უცნობი შეთავაზება")
    approval = db.query_one("SELECT * FROM approvals WHERE offer_id=?", (offer_id,))
    if not approval:
        raise GateDenied("დადასტურება არ არის: მომხმარებელს „ყიდვას“ არ შეუხია")
    if approval["user_id"] != offer["user_id"]:
        raise GateDenied("დადასტურება სხვა მომხმარებელს ეკუთვნის")
    if approval["amount_minor"] != offer["amount_minor"] or approval["currency"] != offer["currency"]:
        raise GateDenied("დადასტურებული თანხა შეთავაზებას არ ემთხვევა")
    if offer["status"] != "approved":
        raise GateDenied(f"შეთავაზების სტატუსია {offer['status']}, არა „დადასტურებული“ (ვადაგასულია ან უკვე გამოყენებულია)")
    if approval["approved_at"] > offer["expires_at"]:
        raise GateDenied("დადასტურების მომენტში შეთავაზებას ვადა გასული ჰქონდა")
    hold = db.query_one("SELECT * FROM payments WHERE external_id=?", (f"{offer_id}:hold",))
    if not hold or hold["status"] != "held" or hold["amount_minor"] != approval["amount_minor"]:
        raise GateDenied("ამ შეთავაზებაზე მომხმარებლის თანხა დაჯავშნილი არ არის")
    if current_total_minor != approval["amount_minor"]:
        raise GateDenied("გადასახდელი ჯამი დადასტურებულ ჯამს არ ემთხვევა")
    return {"offer": offer, "approval": approval, "hold": hold}
