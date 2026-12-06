"""Daily research (ყოველდღიური ძიება). No network: demo shops, mock bank, no Claude."""
import os
import unittest
from datetime import datetime, timedelta, timezone

os.environ["TBC_MODE"] = "mock"
os.environ["USER_PAYMENT_MODE"] = "wallet"
os.environ["AI_ENABLED"] = "off"

from app import config, daily, db, offers, payments, shops, supervisor, tbc  # noqa: E402
from app.server import create_demo_user  # noqa: E402

TBILISI = timezone(timedelta(hours=4))


class Base(unittest.TestCase):
    def setUp(self):
        db.connect(":memory:")
        shops.reset()
        tbc.reset_mocks()
        supervisor.SYNC = True
        supervisor._pending.clear()
        self.uid = create_demo_user("Tester")["user_id"]

    def search(self, text="black shirt, size L, max 50₾"):
        supervisor.handle_message(self.uid, text)
        return db.query_one("SELECT * FROM offers WHERE user_id=? ORDER BY rowid DESC", (self.uid,))

    def turn_on(self, offer, **kw):
        return daily.set_enabled(self.uid, request_id=offer["request_id"], enabled=True, **kw)

    def chat_count(self):
        return db.query_one("SELECT COUNT(*) AS n FROM chat WHERE user_id=?", (self.uid,))["n"]

    def open_offers(self):
        return db.query("SELECT * FROM offers WHERE user_id=? AND status='open'", (self.uid,))

    def wallet(self):
        return payments.WalletPayments().summary(self.uid)["available_minor"]


class Schedule(unittest.TestCase):
    def test_next_run_is_next_10_00_tbilisi(self):
        before = datetime(2026, 12, 6, 9, 30, tzinfo=TBILISI).timestamp()
        after = datetime(2026, 12, 6, 10, 0, tzinfo=TBILISI).timestamp()
        self.assertEqual(daily.next_run_at("10:00", before), datetime(2026, 12, 6, 10, 0, tzinfo=TBILISI).timestamp())
        self.assertEqual(daily.next_run_at("10:00", after), datetime(2026, 12, 7, 10, 0, tzinfo=TBILISI).timestamp())
        self.assertEqual(daily.next_run_at("07:45", after), datetime(2026, 12, 7, 7, 45, tzinfo=TBILISI).timestamp())


class DailyResearch(Base):
    def test_turn_on_defaults_and_chat_reply(self):
        offer = self.search()
        d = self.turn_on(offer, announce=True)
        self.assertEqual((d["enabled"], d["run_at"]), (True, "10:00"))
        self.assertAlmostEqual(d["expires_at"] - db.now(), 30 * 86400, delta=5)
        self.assertIn("10:00", db.query_one("SELECT text FROM chat ORDER BY id DESC")["text"])

    def test_nothing_new_is_silent(self):
        offer = self.search()
        self.turn_on(offer)
        chats, offers_before = self.chat_count(), len(self.open_offers())
        out = daily.run(daily.list_for(self.uid)[0]["id"])
        self.assertEqual(out["new"], 0)
        self.assertEqual(self.chat_count(), chats)                      # no message
        self.assertEqual(len(self.open_offers()), offers_before)          # no new offer
        self.assertEqual(daily.list_for(self.uid)[0]["last_result"], "ახალი არაფერი")

    def test_new_item_makes_an_offer_but_never_buys(self):
        offer = self.search()
        self.turn_on(offer)
        shops.demo_add_new_item()                 # black linen shirt, L, 45 at modashop.demo
        out = daily.run(daily.list_for(self.uid)[0]["id"])
        self.assertEqual(out["new"], 1)
        new = db.query_one("SELECT * FROM offers WHERE id=?", (out["offer_id"],))
        self.assertEqual(db.loads(new["candidate"])["id"], "n1")
        self.assertEqual(new["status"], "open")
        self.assertEqual(self.wallet(), 20000)                           # no tap, no charge
        self.assertTrue(db.query_one("SELECT text FROM chat ORDER BY id DESC")["text"].startswith("🔄 ახალი"))
        # the next day the same item is no longer new
        self.assertEqual(daily.run(daily.list_for(self.uid)[0]["id"])["new"], 0)

    def test_price_drop_is_reported(self):
        offer = self.search()
        self.turn_on(offer)
        shops.demo_change_price("m1", "40")       # it was 47 when shown
        out = daily.run(daily.list_for(self.uid)[0]["id"])
        self.assertEqual(out["new"], 1)
        self.assertIn("ფასი დაეცა", db.query_one("SELECT text FROM chat ORDER BY id DESC")["text"])
        self.assertEqual(daily.run(daily.list_for(self.uid)[0]["id"])["new"], 0)   # 40 again: not new
        shops.demo_change_price("m1", "47")       # back up: still not new
        self.assertEqual(daily.run(daily.list_for(self.uid)[0]["id"])["new"], 0)

    def test_price_cap_still_applies(self):
        offer = self.search()
        self.turn_on(offer)
        shops.demo_add_new_item()
        shops.demo_change_price("n1", "56")       # cap is 55
        self.assertEqual(daily.run(daily.list_for(self.uid)[0]["id"])["new"], 0)

    def test_off_stops_runs(self):
        offer = self.search()
        d = self.turn_on(offer)
        daily.set_enabled(self.uid, research_id=d["id"], enabled=False)
        shops.demo_add_new_item()
        self.assertEqual(daily.run(d["id"])["new"], 0)
        self.assertEqual(daily.list_for(self.uid)[0]["runs"], 0)

    def test_scheduler_runs_once_when_due(self):
        offer = self.search()
        d = self.turn_on(offer)
        shops.demo_add_new_item()
        with db.tx() as c:
            c.execute("UPDATE daily_research SET next_run_at=? WHERE id=?", (db.now() - 5 * 86400, d["id"]))
        queued = []
        daily.tick(lambda fn, *a: queued.append(a))
        daily.tick(lambda fn, *a: queued.append(a))   # second tick: already claimed
        self.assertEqual(queued, [(d["id"],)])         # missed days run once, not five times
        self.assertGreater(daily.list_for(self.uid)[0]["next_run_at"], db.now())

    def test_user_sets_time(self):
        offer = self.search()
        d = self.turn_on(offer)
        d = daily.set_time(self.uid, d["id"], "07:30")
        when = datetime.fromtimestamp(d["next_run_at"], TBILISI)
        self.assertEqual((when.hour, when.minute), (7, 30))
        with self.assertRaises(daily.DailyError):
            daily.set_time(self.uid, d["id"], "25:00")

    def test_limit_of_five_active(self):
        texts = ["black shirt size L max 50₾", "white shirt size M max 60₾", "black jeans size 32 max 90₾",
                 "white hoodie size L max 80₾", "black hoodie size M max 70₾", "navy shirt size S max 40₾"]
        for t in texts[:5]:
            self.turn_on(self.search(t))
        with self.assertRaises(daily.DailyError) as e:
            self.turn_on(self.search(texts[5]))
        self.assertEqual(e.exception.http_status, 409)

    def test_stops_after_30_days(self):
        offer = self.search()
        d = self.turn_on(offer)
        with db.tx() as c:
            c.execute("UPDATE daily_research SET expires_at=? WHERE id=?", (db.now() - 1, d["id"]))
        daily.tick(lambda fn, *a: self.fail("an expired research must not run"))
        v = daily.list_for(self.uid)[0]
        self.assertEqual((v["enabled"], v["expired"]), (False, True))
        self.assertIn("30 დღის", db.query_one("SELECT text FROM chat ORDER BY id DESC")["text"])
        v = daily.set_enabled(self.uid, research_id=d["id"], enabled=True)   # continue = a fresh 30 days
        self.assertTrue(v["enabled"])
        self.assertGreater(v["expires_at"], db.now() + 29 * 86400)

    def test_cancelling_the_request_turns_it_off(self):
        offer = self.search()
        self.turn_on(offer)
        supervisor.handle_message(self.uid, "გააუქმე")
        self.assertFalse(daily.list_for(self.uid)[0]["enabled"])

    def test_only_the_owner_can_change_it(self):
        offer = self.search()
        d = self.turn_on(offer)
        other = create_demo_user("Other")["user_id"]
        for call in (lambda: daily.set_enabled(other, research_id=d["id"], enabled=False),
                     lambda: daily.set_enabled(other, request_id=offer["request_id"], enabled=True),
                     lambda: daily.set_time(other, d["id"], "08:00"),
                     lambda: daily.delete(other, d["id"]),
                     lambda: daily.run_now(other, d["id"])):
            with self.assertRaises(daily.DailyError):
                call()
        self.assertTrue(daily.list_for(self.uid)[0]["enabled"])

    def test_new_trusted_shop_is_used(self):
        self.search("remove modashop.demo")
        offer = self.search()
        self.turn_on(offer)
        shops.demo_add_new_item()                  # n1 is in modashop.demo, which isn't trusted now
        supervisor.handle_message(self.uid, "add modashop.demo")
        out = daily.run(daily.list_for(self.uid)[0]["id"])
        cand = db.loads(db.query_one("SELECT candidate FROM offers WHERE id=?", (out["offer_id"],))["candidate"])
        self.assertTrue(cand["whitelisted"])

    def test_plus_one_day_checks_watching_searches_too(self):
        supervisor.handle_message(self.uid, "red shirt size L up to 55₾")      # out of stock: watching
        self.assertEqual(db.query_one("SELECT status FROM requests")["status"], "watching")
        shops.demo_restock("k3", "L", 2)
        self.assertEqual(self.open_offers(), [])        # nothing happens by itself before the hourly check
        r = supervisor.advance_one_day(self.uid)
        self.assertEqual(r, {"watching": 1, "daily": 0})
        offer = self.open_offers()[0]
        self.assertEqual(db.loads(offer["candidate"])["id"], "k3")
        self.assertEqual(self.wallet(), 20000)            # found, not bought

    def test_watching_checks_once_a_day(self):
        self.assertEqual((config.WATCH_INTERVAL_SECONDS, config.LIVE_WATCH_INTERVAL_SECONDS), (86400, 86400))
        self.assertEqual(supervisor._interval_text(), "დღეში ერთხელ")
        self.assertEqual(supervisor._retry_text("live"), "ხვალ")
        supervisor.handle_message(self.uid, "red shirt size L up to 55₾")
        self.assertIn("დღეში ერთხელ შევამოწმებ", " ".join(m["text"] for m in db.query("SELECT text FROM chat")))
        # a check that just ran isn't repeated until a day has passed
        with db.tx() as c:
            c.execute("UPDATE requests SET last_search_at=?", (db.now() - 23 * 3600,))
        shops.demo_restock("k3", "L", 2)
        supervisor.watch_tick()
        self.assertEqual(self.open_offers(), [])
        with db.tx() as c:
            c.execute("UPDATE requests SET last_search_at=?", (db.now() - 24 * 3600 - 1,))
        supervisor.watch_tick()
        self.assertEqual(len(self.open_offers()), 1)

    def test_delete(self):
        offer = self.search()
        d = self.turn_on(offer)
        daily.delete(self.uid, d["id"])
        self.assertEqual(daily.list_for(self.uid), [])
        self.assertEqual(db.query_one("SELECT COUNT(*) AS n FROM research_seen")["n"], 0)


if __name__ == "__main__":
    unittest.main()
