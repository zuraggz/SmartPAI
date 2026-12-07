"""Profile endpoints: email at sign-in, editing the account, and trusted shops added by URL.

Runs the real HTTP handler on a free local port with an in-memory database. No network beyond localhost.
"""
import json
import os
import threading
import unittest
import urllib.error
import urllib.request

os.environ["TBC_MODE"] = "mock"
os.environ["USER_PAYMENT_MODE"] = "wallet"
os.environ["AI_ENABLED"] = "off"

from http.server import ThreadingHTTPServer  # noqa: E402

from app import db, shops, supervisor, tbc  # noqa: E402
from app.server import Handler  # noqa: E402


class ProfileApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.connect(":memory:")
        shops.reset()
        tbc.reset_mocks()
        supervisor.SYNC = True
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def call(self, path, body=None, token=None):
        req = urllib.request.Request(self.base + path, method="POST" if body is not None else "GET",
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json",
                                              **({"Authorization": "Bearer " + token} if token else {})})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def login(self, email="nika@example.com"):
        status, data = self.call("/api/login", {"name": "Nika", "email": email})
        self.assertEqual(status, 200, data)
        return data["token"]

    def test_email_saved_at_sign_in_and_shown_in_state(self):
        token = self.login("nika@example.com")
        _, state = self.call("/api/state", token=token)
        self.assertEqual(state["user"]["email"], "nika@example.com")

    def test_bad_email_at_sign_in_is_refused(self):
        status, data = self.call("/api/login", {"name": "Nika", "email": "not-an-email"})
        self.assertEqual(status, 400)
        self.assertIn("მეილი", data["error"])

    def test_blank_name_or_email_at_sign_in_is_refused(self):
        for body in ({"name": "", "email": ""}, {"name": "   ", "email": "nika@example.com"},
                     {"name": "Nika", "email": ""}, {"name": "Nika"}, {}):
            status, data = self.call("/api/login", body)
            self.assertEqual(status, 400, body)
            self.assertIn("error", data)

    def test_edit_account_updates_delivery_details(self):
        token = self.login()
        status, data = self.call("/api/profile", {"email": "new@example.ge", "phone": "+995 599 11 22 33",
                                                  "city": "ბათუმი", "address": "ჭავჭავაძის 5"}, token)
        self.assertEqual(status, 200, data)
        self.assertEqual(data["user"]["city"], "ბათუმი")
        uid = data["user"]["id"]
        row = db.query_one("SELECT email, phone, city, address FROM users WHERE id=?", (uid,))
        self.assertEqual((row["email"], row["city"], row["address"]), ("new@example.ge", "ბათუმი", "ჭავჭავაძის 5"))

    def test_edit_account_validates(self):
        token = self.login()
        self.assertEqual(self.call("/api/profile", {"email": "bad@"}, token)[0], 400)
        self.assertEqual(self.call("/api/profile", {"phone": "call me"}, token)[0], 400)
        self.assertEqual(self.call("/api/profile", {"address": "  "}, token)[0], 400)
        self.assertEqual(self.call("/api/profile", {"email": "x@y.ge"})[0], 401)   # no token, no change

    def test_add_trusted_shop_by_url(self):
        token = self.login()
        status, data = self.call("/api/whitelist", {"action": "add", "url": "https://www.Zoommer.ge/en/phones?x=1"},
                                 token)
        self.assertEqual(status, 200, data)
        self.assertEqual(data["domain"], "zoommer.ge")
        self.assertEqual(data["whitelist"][-1], "zoommer.ge")
        # same shop again is refused, garbage is refused
        self.assertEqual(self.call("/api/whitelist", {"action": "add", "url": "zoommer.ge"}, token)[0], 400)
        self.assertEqual(self.call("/api/whitelist", {"action": "add", "url": "not a url"}, token)[0], 400)

    def test_move_first_and_remove_shop(self):
        token = self.login()
        self.call("/api/whitelist", {"action": "add", "url": "shop.ge"}, token)
        _, data = self.call("/api/whitelist", {"action": "first", "url": "shop.ge"}, token)
        self.assertEqual(data["whitelist"][0], "shop.ge")
        _, data = self.call("/api/whitelist", {"action": "remove", "url": "https://shop.ge/"}, token)
        self.assertNotIn("shop.ge", data["whitelist"])
        # chat sees the same list: the profile screen and the chat commands share one whitelist
        _, state = self.call("/api/state", token=token)
        self.assertEqual(state["whitelist"], data["whitelist"])


    def test_new_chat_moves_old_chat_to_history(self):
        token = self.login()
        _, before = self.call("/api/state", token=token)
        self.assertGreater(len(before["chat"]), 0)          # the greeting
        self.call("/api/chat", {"text": "black shirt, size L, max 50₾"}, token)
        _, mid = self.call("/api/state", token=token)
        status, data = self.call("/api/chat/new", {}, token)
        self.assertEqual((status, data["archived"]), (200, True))
        _, after = self.call("/api/state", token=token)
        self.assertEqual(after["chat"], [])                  # the screen starts empty
        self.assertEqual(after["wallet"]["available_minor"], mid["wallet"]["available_minor"])
        self.assertEqual(after["whitelist"], mid["whitelist"])
        self.assertEqual(len(after["offers"]), len(mid["offers"]))

        # the old chat is in history, whole, with its title and offer cards
        _, hist = self.call("/api/chats", token=token)
        old = [c for c in hist["chats"] if not c["current"]]
        self.assertEqual(len(old), 1)
        self.assertEqual(old[0]["title"], "black shirt, size L, max 50₾")
        _, conv = self.call(f"/api/chats/{old[0]['id']}", token=token)
        self.assertEqual([m["text"] for m in conv["messages"]], [m["text"] for m in mid["chat"]])
        self.assertTrue(conv["offers"])                      # the offer card can still be opened
        self.assertFalse(conv["current"])

        # new messages land in the new chat only
        self.call("/api/chat", {"text": "hello"}, token)
        _, now = self.call("/api/state", token=token)
        self.assertEqual(now["chat"][0]["text"], "hello")
        _, conv_again = self.call(f"/api/chats/{old[0]['id']}", token=token)
        self.assertEqual(len(conv_again["messages"]), len(conv["messages"]))

    def test_new_chat_twice_saves_no_empty_chat(self):
        token = self.login()
        self.assertTrue(self.call("/api/chat/new", {}, token)[1]["archived"])   # greeting chat archived
        self.assertFalse(self.call("/api/chat/new", {}, token)[1]["archived"])  # empty: nothing to save
        _, hist = self.call("/api/chats", token=token)
        self.assertEqual(len(hist["chats"]), 1)

    def test_history_is_private_and_needs_sign_in(self):
        a, b = self.login("a@example.com"), self.login("b@example.com")
        self.call("/api/chat", {"text": "secret-from-a"}, a)
        self.call("/api/chat/new", {}, a)
        _, hist = self.call("/api/chats", token=a)
        old = next(c for c in hist["chats"] if not c["current"])
        # chat numbers are per user: b asking for the same number only ever gets b's own messages
        status, conv = self.call(f"/api/chats/{old['id']}", token=b)
        texts = [m["text"] for m in conv.get("messages", [])]
        self.assertNotIn("secret-from-a", texts)
        _, b_hist = self.call("/api/chats", token=b)
        self.assertNotIn("secret-from-a", [c["title"] for c in b_hist["chats"]])
        self.assertEqual(self.call("/api/chats")[0], 401)
        self.assertEqual(self.call("/api/chat/new", {})[0], 401)
        self.assertEqual(self.call("/api/chats/999", token=a)[0], 404)


if __name__ == "__main__":
    unittest.main()
