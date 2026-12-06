"""Buyer sub-agent (CLAUDE.md 6.4): prepare checkout, then pay through pay_shop.

* prepare(): exact listing, variant and quantity; guest checkout with the profile's
  delivery details; reads the exact total. Never pays.
* pay_shop(): the only way to pay. Gated in code (app.gate); company card details come
  from the vault reference and are never seen, stored or logged here.
"""
from .. import config, db, gate, shops, tbc
from ..shops import OutOfStock, ShopError  # noqa: F401  (re-exported for callers)


class CheckoutMismatch(Exception):
    pass


def prepare(candidate: dict, brief: dict, profile: dict) -> dict:
    size = brief.get("size") or candidate["variant"].get("size")
    live = candidate.get("source") == "live"
    if not size and not live:
        listing = shops.listing(candidate["id"])
        size = next((s for s, n in listing["sizes"].items() if n >= brief["quantity"]), None)
        if not size:
            raise OutOfStock("არცერთი ზომა არ არის მარაგში")
    delivery = {"name": profile["name"], "phone": profile["phone"], "address": profile["address"],
                "city": profile["city"]}
    if live:  # real shop found by live search: simulated checkout (no real order is placed)
        co = shops.simulated_checkout(candidate, size, brief["quantity"], delivery)
    else:
        co = shops.prepare_checkout(candidate["id"], size, brief["quantity"], delivery)
    # trust nothing the page says without checking it against our records
    if co["shop_domain"] != candidate["site"]:
        raise CheckoutMismatch("გადახდის გვერდი სხვა დომენზეა, ვიდრე განცხადება")
    if co["listing_id"] != candidate["id"] or co["quantity"] != brief["quantity"] or co["size"] != size:
        raise CheckoutMismatch("კალათაში ზუსტად არჩეული ნივთი არ არის")
    if co["item_price_minor"] // brief["quantity"] > brief["price_cap_minor"]:
        raise CheckoutMismatch("გადახდისას ნივთის ფასი ზღვარს აღემატება")
    return {"request_id": brief["request_id"], "stage": "checkout_ready", "item_id": candidate["id"],
            "variant": {"size": size, "color": candidate["variant"].get("color")},
            "quantity": co["quantity"], "item_price_minor": co["item_price_minor"],
            "delivery_fee_minor": co["delivery_fee_minor"], "checkout_total_minor": co["checkout_total_minor"],
            "currency": co["currency"], "shop_domain": co["shop_domain"], "page_url": co["page_url"],
            "cart_id": co["cart_id"], "simulated": live,
            "delivery_fee_known": not live or candidate.get("delivery_fee_minor") is not None}


def recheck(checkout: dict) -> dict:
    """Read the checkout page again right before paying."""
    return shops.current_checkout(checkout["cart_id"])


def _company_card_handle() -> dict:
    # In production: fetch from the secrets vault and type it into the shop's own checkout
    # domain inside this tool. The model never sees the number. Here: an opaque reference.
    return {"type": "card", "vault_ref": config.SHOP_CARD_VAULT_REF}


def pay_shop(offer_id: str) -> dict:
    offer = db.query_one("SELECT * FROM offers WHERE id=?", (offer_id,))
    if not offer:
        raise gate.GateDenied("უცნობი შეთავაზება")
    checkout = db.loads(offer["checkout"])
    current = recheck(checkout)
    if current["shop_domain"] != checkout["shop_domain"]:
        raise gate.GateDenied("გადახდის დომენი შეიცვალა")
    gate.check(offer_id, current["checkout_total_minor"])
    with db.tx() as c:  # claim the offer so a second call can never pay twice
        claimed = c.execute("UPDATE offers SET status='paying' WHERE id=? AND status='approved'",
                            (offer_id,)).rowcount
    if claimed != 1:
        raise gate.GateDenied("შეთავაზების გადახდა უკვე მიმდინარეობს")

    amount_minor = current["checkout_total_minor"]
    if checkout.get("simulated"):
        if sim_payout_enabled():
            # Real shop, simulated order; the payment to the (stand-in) shop is a real TBC BIS sandbox call.
            order = shops.place_order(checkout["cart_id"], {"type": "bank_transfer_pending"})
            order, ref = _pay_by_bis(order, offer_id, amount_minor, config.SIM_SHOP_PAYOUT_IBAN,
                                     f"{checkout['shop_domain']} (sandbox stand-in)"[:70], None)
        else:
            order = shops.place_order(checkout["cart_id"], {"type": "simulated"})
            ref = "simulated"
        return {"request_id": offer["request_id"], "offer_id": offer_id, "stage": "order_placed",
                "order_number": order["order_number"], "order_status": order["status"],
                "total_paid_minor": amount_minor, "currency": current["currency"],
                "delivery_estimate": order["delivery_estimate"], "order_url": order["order_url"],
                "shop_payment_ref": ref}
    shop = shops.shop_info(checkout["shop_domain"])
    if shop["accepts"] == "bank_transfer":
        order = shops.place_order(checkout["cart_id"], {"type": "bank_transfer_pending"})
        order, ref = _pay_by_bis(order, offer_id, amount_minor, shop["iban"], shop["legal_name"], shop["tax_code"])
    else:
        order = shops.place_order(checkout["cart_id"], _company_card_handle())
        ref = f"card:{config.SHOP_CARD_VAULT_REF}"
    return {"request_id": offer["request_id"], "offer_id": offer_id, "stage": "order_placed",
            "order_number": order["order_number"], "order_status": order["status"],
            "total_paid_minor": current["checkout_total_minor"], "currency": current["currency"],
            "delivery_estimate": order["delivery_estimate"], "order_url": order["order_url"],
            "shop_payment_ref": ref}


def sim_payout_enabled() -> bool:
    """Pay real-web (simulated-checkout) shops by BIS transfer? Only outside production."""
    return config.SIM_SHOP_PAYOUT == "bis" and config.TBC_MODE in ("mock", "sandbox")


def _pay_by_bis(order: dict, offer_id: str, amount_minor: int, credit_iban: str, beneficiary_name: str,
                beneficiary_tax_code) -> tuple[dict, str]:
    """Send the shop its money by TBC BIS transfer. The offer_id is the transfer's external id, so a
    retry can't pay twice. The order is confirmed only when TBC says Finished (Appendix B)."""
    try:
        t = tbc.bis().transfer_to_other_bank_gel(
            external_id=offer_id, debit_iban=config.TBC_BIS_DEBIT_ACCOUNT, credit_iban=credit_iban,
            amount_minor=amount_minor, beneficiary_name=beneficiary_name,
            beneficiary_tax_code=beneficiary_tax_code, description=f"Order {order['order_number']} {offer_id}")
        st = tbc.bis().transfer_status(t["transfer_id"])
    except Exception as exc:
        shops.cancel_order(order["order_number"])
        raise ShopError(f"მაღაზიისთვის საბანკო გადარიცხვა ჩაიშალა: {exc}") from exc
    if st["ours"] in ("failed", "cancelled"):
        shops.cancel_order(order["order_number"])
        raise ShopError(f"მაღაზიისთვის საბანკო გადარიცხვა ჩაიშალა: {st.get('error') or st['status']}")
    if st["ours"] == "succeeded":
        shops.mark_order_paid(order["order_number"])
        order["status"] = "confirmed"
    return order, f"bis:{t['transfer_id']}"
