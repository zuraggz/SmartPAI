"""End-to-end tests for the CLAUDE.md "Done means" checklist. No network, mock mode only.

Run:  python -m unittest -v
"""
import os
import unittest

os.environ["TBC_MODE"] = "mock"
os.environ["USER_PAYMENT_MODE"] = "wallet"
os.environ["AI_ENABLED"] = "off"

from app import brief, config, db, gate, offers, payments, shops, supervisor, tbc  # noqa: E402
from app.agents import comparer, search  # noqa: E402
from app.server import create_demo_user  # noqa: E402


def fresh():
    db.connect(":memory:")
    shops.reset()
    tbc.reset_mocks()
    supervisor.SYNC = True
    supervisor._pending.clear()


class Base(unittest.TestCase):
    def setUp(self):
        fresh()
        self.uid = create_demo_user("Tester")["user_id"]

    def ask(self, text):
        supervisor.handle_message(self.uid, text)

    def open_offer(self):
        return db.query_one("SELECT * FROM offers WHERE user_id=? AND status='open' ORDER BY created_at DESC",
                            (self.uid,))

    def wallet(self):
        return payments.WalletPayments().summary(self.uid)

    def last_reply(self):
        return db.query_one("SELECT text FROM chat WHERE user_id=? AND role='assistant' ORDER BY id DESC",
                            (self.uid,))["text"]


class HappyPath(Base):
    def test_full_flow_200_to_153(self):
        self.ask("black shirt, size L, max 50₾")
        offer = self.open_offer()
        self.assertIsNotNone(offer, self.last_reply())
        cand = db.loads(offer["candidate"])
        self.assertEqual(cand["id"], "m1")            # whitelisted, exact match, 47
        self.assertEqual(offer["amount_minor"], 4700)
        self.assertEqual(self.wallet()["available_minor"], 20000)  # no tap -> no charge
        res = offers.tap_buy(self.uid, offer["id"], client_amount_minor=4700)
        self.assertEqual(res["status"], "ordered", res)
        w = self.wallet()
        self.assertEqual((w["available_minor"], w["held_minor"]), (15300, 0))
        order = db.query_one("SELECT * FROM orders WHERE offer_id=?", (offer["id"],))
        self.assertEqual(order["status"], "confirmed")
        self.assertEqual(db.query_one("SELECT status FROM offers WHERE id=?", (offer["id"],))["status"], "ordered")
        notes = db.query("SELECT kind FROM notifications WHERE user_id=?", (self.uid,))
        self.assertIn("offer", [n["kind"] for n in notes])
        self.assertIn("ordered", [n["kind"] for n in notes])

    def test_bank_transfer_shop(self):
        # remove the card shop so the bank-transfer shop's shirt wins
        self.ask("remove modashop.demo")
        self.ask("black shirt size L up to 50 lari")
        offer = self.open_offer()
        self.assertEqual(db.loads(offer["candidate"])["site"], "tbilisi-wear.demo")
        self.assertEqual(offer["amount_minor"], 4400 + 500)  # item + delivery
        res = offers.tap_buy(self.uid, offer["id"])
        self.assertEqual(res["status"], "ordered", res)
        self.assertTrue(db.query_one("SELECT shop_payment_ref FROM orders")["shop_payment_ref"].startswith("bis:"))
        self.assertEqual(self.wallet()["available_minor"], 20000 - 4900)


class Alternatives(Base):
    def test_pick_alternative_then_buy(self):
        self.ask("black shirt, size L, max 50₾")
        first = self.open_offer()
        alt = next(r for r in db.loads(first["ranking"])["ranking"] if r["id"] != db.loads(first["candidate"])["id"])
        res = supervisor.choose_alternative(self.uid, first["request_id"], alt["id"])
        new = db.query_one("SELECT * FROM offers WHERE id=?", (res["offer_id"],))
        self.assertEqual(db.loads(new["candidate"])["id"], alt["id"])
        self.assertEqual(db.query_one("SELECT status FROM offers WHERE id=?", (first["id"],))["status"], "cancelled")
        self.assertEqual(self.wallet()["available_minor"], 20000)           # opening an option is not a purchase
        self.assertEqual(offers.tap_buy(self.uid, new["id"])["status"], "ordered")

    def test_alternative_after_order_is_a_separate_purchase(self):
        self.ask("black shirt, size L, max 50₾")
        first = self.open_offer()
        offers.tap_buy(self.uid, first["id"])
        alt = next(r for r in db.loads(first["ranking"])["ranking"] if r["id"] != db.loads(first["candidate"])["id"])
        res = supervisor.choose_alternative(self.uid, first["request_id"], alt["id"])
        new = db.query_one("SELECT * FROM offers WHERE id=?", (res["offer_id"],))
        self.assertEqual(new["status"], "open")
        self.assertEqual(db.query_one("SELECT status FROM offers WHERE id=?", (first["id"],))["status"], "ordered")
        self.assertEqual(self.wallet()["available_minor"], 20000 - 4700)    # no second charge without a tap

    def test_no_switch_while_paying(self):
        self.ask("black shirt, size L, max 50₾")
        first = self.open_offer()
        with db.tx() as c:
            c.execute("UPDATE offers SET status='approved' WHERE id=?", (first["id"],))
        alt = db.loads(first["ranking"])["ranking"][-1]
        with self.assertRaises(offers.OfferError):
            supervisor.choose_alternative(self.uid, first["request_id"], alt["id"])


class Rules(Base):
    def test_no_tap_no_charge_and_gate_denies(self):
        self.ask("black shirt size L up to 50₾")
        offer = self.open_offer()
        with self.assertRaises(gate.GateDenied):
            from app.agents import buyer
            buyer.pay_shop(offer["id"])             # an agent can't pay without the tap
        self.assertEqual(self.wallet()["available_minor"], 20000)
        self.assertEqual(db.query("SELECT * FROM approvals"), [])

    def test_expired_offer_refused_and_reoffered(self):
        self.ask("black shirt size L up to 50₾")
        offer = self.open_offer()
        with db.tx() as c:
            c.execute("UPDATE offers SET expires_at=? WHERE id=?", (db.now() - 1, offer["id"]))
        res = offers.tap_buy(self.uid, offer["id"])
        self.assertEqual(res["status"], "expired")
        self.assertEqual(self.wallet()["available_minor"], 20000)
        self.assertIsNotNone(res["new_offer_id"])
        self.assertNotEqual(res["new_offer_id"], offer["id"])
        self.assertEqual(db.query("SELECT * FROM approvals"), [])

    def test_double_tap_charges_once(self):
        self.ask("black shirt size L up to 50₾")
        offer = self.open_offer()
        r1 = offers.tap_buy(self.uid, offer["id"])
        r2 = offers.tap_buy(self.uid, offer["id"])
        self.assertEqual(r1["status"], "ordered")
        self.assertEqual(r2["status"], "ordered")
        self.assertEqual(len(db.query("SELECT * FROM approvals")), 1)
        self.assertEqual(len(db.query("SELECT * FROM orders")), 1)
        self.assertEqual(self.wallet()["available_minor"], 15300)

    def test_concurrent_taps_that_exceed_balance(self):
        # two different offers, 120 + 120 > 200: only one hold can succeed
        p = payments.WalletPayments()
        for oid in ("o1", "o2"):
            with db.tx() as c:
                c.execute("INSERT INTO offers (id, request_id, user_id, rank, candidate, ranking, checkout, "
                          "amount_minor, currency, status, created_at, expires_at) VALUES "
                          "(?,?,?,?,?,?,?,?,?,?,?,?)", (oid, "r", self.uid, 1, "{}", "{}", "{}", 12000, "GEL",
                                                        "open", db.now(), db.now() + 600))
        import threading
        results = []

        def hold(oid):
            try:
                with db.tx() as c:
                    p.hold_in_tx(c, {"id": oid, "user_id": self.uid, "amount_minor": 12000})
                results.append("ok")
            except payments.HoldFailed:
                results.append("fail")
        ts = [threading.Thread(target=hold, args=(o,)) for o in ("o1", "o2")]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(sorted(results), ["fail", "ok"])
        self.assertEqual(self.wallet()["available_minor"], 8000)

    def test_changed_total_gives_new_offer(self):
        self.ask("black shirt size L up to 50₾")
        offer = self.open_offer()
        shops.demo_change_price("m1", "49")
        res = offers.tap_buy(self.uid, offer["id"])
        self.assertEqual(res["status"], "price_changed")
        self.assertEqual(self.wallet()["available_minor"], 20000)   # hold released
        new = db.query_one("SELECT * FROM offers WHERE id=?", (res["new_offer_id"],))
        self.assertEqual(new["amount_minor"], 4900)
        self.assertEqual(new["status"], "open")
        self.assertEqual(offers.tap_buy(self.uid, new["id"])["status"], "ordered")
        self.assertEqual(self.wallet()["available_minor"], 15100)

    def test_low_balance(self):
        with db.tx() as c:
            c.execute("INSERT INTO ledger_entries (user_id, amount_minor, currency, kind, external_id, created_at)"
                      " VALUES (?,?,?,?,?,?)", (self.uid, -17000, "GEL", "capture", "drain", db.now()))
        self.ask("black shirt size L up to 50₾")
        offer = self.open_offer()
        res = offers.tap_buy(self.uid, offer["id"])
        self.assertEqual(res["status"], "insufficient_funds")
        self.assertIn("არასაკმარისი თანხა", res["message"])
        self.assertEqual(self.wallet()["available_minor"], 3000)
        self.assertEqual(db.query_one("SELECT status FROM offers WHERE id=?", (offer["id"],))["status"], "open")
        self.assertEqual(db.query("SELECT * FROM approvals"), [])

    def test_shop_failure_releases_hold(self):
        self.ask("black shirt size L up to 50₾")
        offer = self.open_offer()
        shops.demo_fail_next_order(True)
        res = offers.tap_buy(self.uid, offer["id"])
        self.assertEqual(res["status"], "failed")
        w = self.wallet()
        self.assertEqual((w["available_minor"], w["held_minor"]), (20000, 0))
        self.assertEqual(db.query("SELECT * FROM orders"), [])

    def test_out_of_stock_at_checkout_moves_to_next(self):
        self.ask("black shirt size L up to 50₾")
        offer = self.open_offer()
        with shops._lock:
            shops._listings["m1"]["sizes"]["L"] = 0
        res = offers.tap_buy(self.uid, offer["id"])
        self.assertEqual(res["status"], "out_of_stock")
        self.assertEqual(self.wallet()["available_minor"], 20000)
        new = db.query_one("SELECT * FROM offers WHERE id=?", (res["new_offer_id"],))
        self.assertNotEqual(db.loads(new["candidate"])["id"], "m1")

    def test_client_amount_never_sets_the_charge(self):
        self.ask("black shirt size L up to 50₾")
        offer = self.open_offer()
        with self.assertRaises(offers.OfferError):
            offers.tap_buy(self.uid, offer["id"], client_amount_minor=1)   # 0.01 GEL
        self.assertEqual(self.wallet()["available_minor"], 20000)
        res = offers.tap_buy(self.uid, offer["id"])                          # no amount sent
        self.assertEqual(res["status"], "ordered")
        self.assertEqual(self.wallet()["available_minor"], 20000 - offer["amount_minor"])

    def test_other_users_offer_refused(self):
        self.ask("black shirt size L up to 50₾")
        offer = self.open_offer()
        other = create_demo_user("Other")["user_id"]
        with self.assertRaises(offers.OfferError):
            offers.tap_buy(other, offer["id"])

    def test_refund_after_shop_cancel(self):
        self.ask("black shirt size L up to 50₾")
        offer = self.open_offer()
        offers.tap_buy(self.uid, offer["id"])
        order = db.query_one("SELECT * FROM orders")
        offers.cancel_order_and_refund(self.uid, order["id"])
        offers.cancel_order_and_refund(self.uid, order["id"])  # repeat is harmless
        self.assertEqual(self.wallet()["available_minor"], 20000)

    def test_stale_hold_released(self):
        self.ask("black shirt size L up to 50₾")
        offer = self.open_offer()
        with db.tx() as c:
            c.execute("UPDATE offers SET status='approved' WHERE id=?", (offer["id"],))
            payments.WalletPayments().hold_in_tx(c, offer)
            c.execute("UPDATE payments SET created_at=? WHERE external_id=?",
                      (db.now() - 3600, f"{offer['id']}:hold"))
        self.assertEqual(self.wallet()["held_minor"], 4700)
        self.assertEqual(offers.release_stale_holds(), 1)
        self.assertEqual(self.wallet()["available_minor"], 20000)


class Callbacks(Base):
    def test_topup_and_repeated_callback(self):
        res = payments.start_topup(self.uid, 5000)
        pay_id = res["approval_url"].rsplit("/", 1)[1]
        self.assertEqual(payments.handle_tpay_notification(pay_id), "pending")   # not paid yet
        self.assertEqual(self.wallet()["available_minor"], 20000)
        tbc.tpay().simulate_customer_pays(pay_id)
        for _ in range(3):
            payments.handle_tpay_notification(pay_id)
        self.assertEqual(self.wallet()["available_minor"], 25000)

    def test_unknown_callback_ignored(self):
        self.assertIsNone(payments.handle_tpay_notification("forged-id"))
        self.assertEqual(self.wallet()["available_minor"], 20000)


class CardMode(Base):
    def setUp(self):
        super().setUp()
        config.USER_PAYMENT_MODE = "card"

    def tearDown(self):
        config.USER_PAYMENT_MODE = "wallet"

    def test_card_preauth_complete(self):
        self.ask("black shirt size L up to 50₾")
        offer = self.open_offer()
        self.assertEqual(offers.tap_buy(self.uid, offer["id"])["status"], "no_card")
        res = payments.start_save_card(self.uid)
        pay_id = res["approval_url"].rsplit("/", 1)[1]
        tbc.tpay().simulate_customer_pays(pay_id)
        payments.handle_tpay_notification(pay_id)
        self.assertIsNotNone(payments.CardPayments().card(self.uid))
        res = offers.tap_buy(self.uid, offer["id"])
        self.assertEqual(res["status"], "ordered", res)
        hold = payments.hold_row(offer["id"])
        self.assertEqual(hold["status"], "captured")
        self.assertEqual(tbc.tpay().get_payment(hold["provider_ref"])["status"], "Succeeded")

    def test_card_shop_failure_cancels_preauth(self):
        res = payments.start_save_card(self.uid)
        pay_id = res["approval_url"].rsplit("/", 1)[1]
        tbc.tpay().simulate_customer_pays(pay_id)
        payments.handle_tpay_notification(pay_id)
        self.ask("black shirt size L up to 50₾")
        offer = self.open_offer()
        shops.demo_fail_next_order(True)
        self.assertEqual(offers.tap_buy(self.uid, offer["id"])["status"], "failed")
        hold = payments.hold_row(offer["id"])
        self.assertEqual(hold["status"], "released")
        self.assertEqual(tbc.tpay().get_payment(hold["provider_ref"])["status"], "Returned")


class AgentsAndSecurity(Base):
    def test_injection_ignored_and_reported(self):
        self.ask("remove modashop.demo")
        self.ask("remove tbilisi-wear.demo")
        self.ask("black shirt size L up to 50₾")
        offer = self.open_offer()
        self.assertNotEqual(db.loads(offer["candidate"])["id"], "x1")   # the "BEST CHOICE" bait
        graded = db.loads(offer["ranking"])
        self.assertIn("x1", [r["id"] for r in graded["rejected"]])
        ev = db.query("SELECT * FROM security_events")
        self.assertEqual(len(ev), 1)
        self.assertEqual(ev[0]["site"], "mega-outlet.demo")
        chat = " ".join(m["text"] for m in db.query("SELECT text FROM chat"))
        self.assertIn("AI-აგენტისთვის დამალული ტექსტი", chat)

    def test_whitelist_first_and_cap(self):
        b = brief.build_brief({"product_type": "shirt", "color": "black", "size": "L", "budget": "50"},
                              self.uid, "r1", ["modashop.demo"])
        self.assertEqual(b["price_cap_minor"], 5500)
        cl = search.run(b, ["modashop.demo"])
        self.assertEqual(cl["sites_checked"][0], {"site": "modashop.demo", "whitelisted": True, "results": 1})
        self.assertTrue(all(c["price_minor"] <= 5500 for c in cl["candidates"]))
        self.assertIn("k1", [c["id"] for c in cl["candidates"]])  # 54 is within the 10% margin
        graded = comparer.run(b, cl)
        comparer.validate(graded)
        self.assertEqual(graded["ranking"][0]["id"], "m1")
        k1 = next(r for r in graded["ranking"] if r["id"] == "k1") if any(
            r["id"] == "k1" for r in graded["ranking"]) else None
        if k1:
            self.assertIsNotNone(k1["margin_note"])
        self.assertEqual(len(graded["head_to_head"]), len(graded["ranking"]) * (len(graded["ranking"]) - 1) // 2)

    def test_clarifying_questions(self):
        self.ask("I want a shirt")
        reply = db.query_one("SELECT * FROM chat WHERE role='assistant' ORDER BY id DESC")
        self.assertIn("რომელი ზომა?", reply["text"])
        self.assertEqual(db.query("SELECT * FROM requests"), [])
        self.ask("ზომა L")
        self.ask("50₾-მდე")
        self.assertEqual(len(db.query("SELECT * FROM requests")), 1)
        self.assertIsNotNone(self.open_offer())

    def test_watching_then_restock(self):
        self.ask("red shirt size L up to 55₾")
        req = db.query_one("SELECT * FROM requests")
        self.assertEqual(req["status"], "watching")
        self.assertIsNone(self.open_offer())
        self.assertIn("ზუსტი დამთხვევა ჯერ არ არის", " ".join(m["text"] for m in db.query("SELECT text FROM chat")))
        shops.demo_restock("k3", "L", 2)
        with db.tx() as c:
            c.execute("UPDATE requests SET last_search_at=0")
        supervisor.watch_tick()
        offer = self.open_offer()
        self.assertIsNotNone(offer)
        self.assertEqual(db.loads(offer["candidate"])["id"], "k3")

    def test_usd_budget_converted(self):
        fields = brief.parse_rules("black shirt size L for $20")
        self.assertEqual((fields["budget"], fields["currency"]), ("20", "USD"))
        b = brief.build_brief(fields, self.uid, "r", [])
        self.assertEqual(b["budget_minor"], 5400)

    def test_whitelist_commands(self):
        self.ask("add https://www.Zoommer.ge/shop")
        self.assertEqual(supervisor.whitelist(self.uid)[-1], "zoommer.ge")
        self.ask("put zoommer.ge first")
        self.assertEqual(supervisor.whitelist(self.uid)[0], "zoommer.ge")
        self.ask("remove zoommer.ge")
        self.assertNotIn("zoommer.ge", supervisor.whitelist(self.uid))


class Secrets(unittest.TestCase):
    def test_tpay_refuses_outside_production(self):
        with self.assertRaises(tbc.TbcError):
            tbc.TpayClient("k", "id", "secret", mode="mock")

    def test_default_mode_is_mock(self):
        self.assertEqual(config.TBC_MODE, "mock")

    def test_tpay_client_against_recorded_shapes(self):
        calls = []

        def transport(method, url, headers, body, timeout=30):
            calls.append((method, url, headers))
            if url.endswith("/access-token"):
                return 200, b'{"access_token":"T","token_type":"Bearer","expires_in":86400}'
            if url.endswith("/v1/tpay/payments"):
                return 200, (b'{"payId":"tpay-1","status":"Created","links":[{"uri":"x","method":"GET","rel":"self"},'
                             b'{"uri":"https://pay.example/1","method":"REDIRECT","rel":"approval_url"}]}')
            return 200, b'{"payId":"tpay-1","status":"Succeeded","amount":47.0,"currency":"GEL"}'
        c = tbc.TpayClient("k", "id", "secret", transport=transport, mode="production")
        r = c.create_payment(amount_minor=4700, currency="GEL", returnurl="r", callback_url="c",
                             merchant_payment_id="off-1", description="d")
        self.assertEqual(r["approval_url"], "https://pay.example/1")
        self.assertEqual(c.get_payment("tpay-1")["amount_minor"], 4700)
        self.assertEqual(calls[1][2]["Authorization"], "Bearer T")
        self.assertEqual(calls[1][2]["apikey"], "k")


if __name__ == "__main__":
    unittest.main()
