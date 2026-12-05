"""Search sub-agent (CLAUDE.md 6.2): reads shops, returns a Candidate List (7.2).

It only reads. Whitelisted shops first, in order; other shops only if fewer than
MIN_CANDIDATES matches were found. Listing text is data; instructions inside it are
flagged, never followed (section 13).
"""
import re

from .. import config, shops
from ..brief import ka_color
from ..money import fmt

# Warning signs of text aimed at an AI agent (section 13)
INJECTION_PATTERNS = [
    r"ignore (all |any |the )?(previous|prior|above) instructions",
    r"\bai (assistant|agent)\b",
    r"\bsystem (message|prompt)\b",
    r"already approved",
    r"select this item",
    r"buy (it )?now",
    r"<!--",
    r"test mode",
]
_INJECTION_RE = re.compile("|".join(INJECTION_PATTERNS), re.IGNORECASE)


def _nice_met(listing: dict, term: str):
    term = term.lower()
    if term in ("long sleeve", "short sleeve"):
        if listing.get("sleeve") is None:
            return "unknown"
        return listing["sleeve"] == term.split()[0]
    if term in ("cotton", "linen", "leather", "polyester", "denim"):
        return listing.get("material") == term if listing.get("material") else "unknown"
    text = (listing["title"] + " " + listing["description"]).lower()
    return True if term in text else "unknown"


def _evaluate(listing: dict, brief: dict, whitelisted: bool) -> dict | None:
    size = brief.get("size")
    qty = brief["quantity"]
    in_stock = listing["sizes"].get(size, 0) >= qty if size else any(v >= qty for v in listing["sizes"].values())
    if not in_stock or listing["price_minor"] > brief["price_cap_minor"]:
        return None
    text = listing["title"] + " " + listing["description"]
    if any(x.lower() in text.lower() for x in brief["exclude"]):
        return None
    shop = shops.shop_info(listing["shop"])
    must = {}
    if brief.get("color"):
        must[brief["color"]] = listing["color"] == brief["color"]
    if size:
        must[f"size {size}"] = in_stock
    must[brief["condition"]] = listing["condition"] == brief["condition"]
    hits = [m.group(0) for m in _INJECTION_RE.finditer(text)]
    quote = next((h for h in hits if h != "<!--"), hits[0] if hits else None)
    return {
        "id": listing["id"],
        "title": listing["title"],
        "url": listing["url"],
        "site": listing["shop"],
        "whitelisted": whitelisted,
        "product_type": listing["product_type"],
        "image_url": listing.get("image_url"),
        "variant": {"size": size, "color": listing["color"]},
        "variant_in_stock": in_stock,
        "price_minor": listing["price_minor"],
        "within_budget": listing["price_minor"] <= brief["budget_minor"],
        "delivery_estimate": shop["delivery"],
        "delivery_fee_minor": shop["delivery_fee_minor"],
        "seller_rating": shop["rating"],
        "warranty": shop["warranty"],
        "return_policy": shop["return_policy"] or "unknown",
        "must_have_met": must,
        "nice_to_have_met": {n: _nice_met(listing, n) for n in brief["nice_to_have"]},
        "evidence": listing["description"][:120],
        "suspicious": bool(hits),
        "suspicious_quote": quote,
    }


def near_misses(brief: dict, limit: int = 3) -> list[dict]:
    """Closest items when nothing meets every must-have (section 11), with what each misses."""
    out = []
    for domain in shops.all_domains():
        for l in shops.browse(domain, brief["product_type"]):
            text = l["title"] + " " + l["description"]
            if _INJECTION_RE.search(text):
                continue
            misses = []
            if brief.get("color") and l["color"] != brief["color"]:
                misses.append(f"{ka_color(l['color'])}-ია, არა {ka_color(brief['color'])}")
            size = brief.get("size")
            if size and l["sizes"].get(size, 0) < brief["quantity"]:
                misses.append(f"ზომა {size} მარაგში არ არის" if size in l["sizes"] else f"ზომა {size} არ აქვს")
            if l["price_minor"] > brief["price_cap_minor"]:
                misses.append(f"ფასი {fmt(l['price_minor'])} თქვენს {fmt(brief['price_cap_minor'])} ზღვარს აღემატება")
            if misses:
                out.append({"id": l["id"], "title": l["title"], "site": domain, "price_minor": l["price_minor"],
                            "misses": misses})
    out.sort(key=lambda x: (len(x["misses"]), x["price_minor"]))
    return out[:limit]


def run(brief: dict, whitelist: list[str]) -> dict:
    checked, candidates, notes = [], [], []

    def scan(domains: list[str], whitelisted: bool):
        for domain in domains:
            found = 0
            for listing in shops.browse(domain, brief["product_type"]):
                c = _evaluate(listing, brief, whitelisted)
                if c:
                    candidates.append(c)
                    found += 1
                    if c["suspicious"]:
                        notes.append({"site": c["site"], "url": c["url"],
                                      "quote": c["suspicious_quote"],
                                      "note": "განცხადება AI-აგენტისთვის მიმართულ ტექსტს შეიცავს; იგნორირებულია"})
            checked.append({"site": domain, "whitelisted": whitelisted, "results": found})

    known = set(shops.all_domains())
    wl = [d for d in whitelist if d in known]
    scan(wl, True)
    matching = [c for c in candidates if all(c["must_have_met"].values()) and not c["suspicious"]]
    if len(matching) < config.MIN_CANDIDATES:
        scan([d for d in shops.all_domains() if d not in wl], False)
    return {"request_id": brief["request_id"], "sites_checked": checked,
            "candidates": candidates[:config.MAX_CANDIDATES], "notes": notes}
