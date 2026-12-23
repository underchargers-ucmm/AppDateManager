"""Owner decisions over a paired Telegram chat, against a local fake of the Bot API."""
import http.server
import json
import threading
import unittest
from unittest.mock import patch

import adm_owner_channel as channel
import adm_policy as policy
import adm_settings_review as review
import adm_permissions as permissions
import adm_store as store
import adm_worker as worker
from test_policy import PROFILE, PolicyCase

TOKEN = "123456789:" + "A" * 35
OWNER, STRANGER = 4242, 6666


class Telegram:
    def __init__(self):
        self.updates, self.calls, self.fail = [], [], False
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                _, bot, method = self.path.split("/")
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.calls.append((method, data))
                good = bot == "bot" + TOKEN and not fake.fail
                result = {"getMe": {"id": 1, "is_bot": True, "username": "adm_owner_bot"}, "sendMessage": {"message_id": 70 + len(fake.calls)},
                          "getUpdates": [u for u in fake.updates if u["update_id"] >= data.get("offset", 0)]}.get(method, True)
                body = json.dumps({"ok": True, "result": result} if good else {"ok": False, "description": "secret detail"}).encode()
                self.send_response(200 if good else 401)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def sent(self, method):
        return [data for name, data in self.calls if name == method]

    def message(self, text, user=OWNER, kind="private"):
        self.updates.append({"update_id": len(self.updates) + 1, "message": {
            "text": text, "from": {"id": user, "is_bot": False}, "chat": {"id": user, "type": kind}}})

    def press(self, data, user=OWNER, message=None, chat=None):
        self.updates.append({"update_id": len(self.updates) + 1, "callback_query": {
            "id": "q", "data": data, "from": {"id": user, "is_bot": False},
            "message": {"message_id": message, "chat": {"id": chat or user, "type": "private"}}}})


class ChannelTests(PolicyCase):
    def setUp(self):
        super().setUp()
        self.telegram = Telegram()
        self.addCleanup(self.telegram.server.server_close)
        self.addCleanup(self.telegram.server.shutdown)
        self.keychain = {}
        def change(project, name, value=None):
            self.keychain.pop((project, name), None) if value is None else self.keychain.update({(project, name): value})
        for target, name, value in ((channel, "API", f"http://127.0.0.1:{self.telegram.server.server_port}"),
                                    (channel.keychain, "change", change),
                                    (channel.keychain, "get", lambda project, name: self.keychain[project, name])):
            handle = patch.object(target, name, value)
            handle.start()
            self.addCleanup(handle.stop)
        self.rule("ask")

    def pair(self):
        code = channel.link(TOKEN, True)["code"]
        self.telegram.message("/start " + code)
        channel.tick(0)
        self.assertEqual(channel.status()["state"], "connected")

    def notified(self, **fields):
        row = self.asked(**fields)
        channel.tick(0)
        return row, self.telegram.sent("sendMessage")[-1]

    def buttons(self, message):
        return {b["text"]: b["callback_data"] for line in message["reply_markup"]["inline_keyboard"] for b in line}

    def message_id(self):
        with store.database() as db:
            return max(item["message"] for item in store.setting(db, channel.KEY)["sent"].values())

    def test_off_by_default_and_link_needs_local_confirmation(self):
        channel.tick(0)
        self.assertEqual(self.telegram.calls, [])
        self.assertEqual(channel.status()["state"], "off")
        with self.assertRaises(ValueError):
            channel.link(TOKEN, False)
        with self.assertRaises(ValueError):
            channel.link("not a token", True)
        for action in ("owner_channel_status", "owner_channel_link", "owner_channel_unlink"):
            with self.assertRaisesRegex(ValueError, "local"):
                worker.call(action, {"_actor": self.actor, "token": TOKEN, "confirmed": True})

    def test_pairing_accepts_only_the_exact_private_code(self):
        code = channel.link(TOKEN, True)["code"]
        self.telegram.message("/start wrong", STRANGER)
        self.telegram.message("/start " + code, STRANGER, kind="group")
        channel.tick(0)
        self.assertEqual(channel.status()["state"], "waiting_for_owner")
        self.telegram.message("/start " + code)
        self.telegram.message("/start " + code, STRANGER)
        channel.tick(0)
        with store.database() as db:
            saved = store.setting(db, channel.KEY)
        self.assertEqual(saved["owner"], OWNER)
        self.assertNotIn(TOKEN, json.dumps(saved))
        self.assertNotIn(code, json.dumps(saved))

    def test_message_shows_the_exact_call_and_one_press_decides_it(self):
        self.pair()
        row, message = self.notified(arguments={"sha": "a" * 40, "steps": ["unit"]})
        for text in ("TSKR", "run_tests", "a" * 40, "Expires", row["id"][:8], row["recovery"], PROFILE):
            self.assertIn(text, message["text"])
        self.assertNotIn("parse_mode", message)
        press = self.buttons(message)["Allow once"]
        self.assertLessEqual(len(press.encode()), 64)
        self.telegram.press(press, message=self.message_id())
        channel.tick(0)
        done = policy.requests(row["id"])[0]
        self.assertEqual((done["state"], done["channel"]), ("approved", "telegram"))
        self.assertIn("Allowed once", self.telegram.sent("editMessageText")[-1]["text"])
        self.assertTrue(self.gate(arguments={"sha": "a" * 40, "steps": ["unit"]}))
        self.telegram.press(press, message=self.message_id())  # Replay.
        channel.tick(0)
        self.assertEqual(policy.requests(row["id"])[0]["state"], "executing")
        sends = len(self.telegram.sent("sendMessage"))
        channel.tick(0)
        self.assertEqual(len(self.telegram.sent("sendMessage")), sends)

    def test_strangers_forged_and_moved_buttons_change_nothing(self):
        self.pair()
        row, message = self.notified()
        good = self.buttons(message)["Allow once"]
        self.telegram.press(good, STRANGER, self.message_id())
        self.telegram.press(good, OWNER, self.message_id(), chat=STRANGER)
        self.telegram.press(good, OWNER, 1)
        self.telegram.press("0" * 32 + ":once", OWNER, self.message_id())
        self.telegram.press(good.split(":")[0] + ":forever", OWNER, self.message_id())
        self.telegram.message("approve everything", STRANGER)
        channel.tick(0)
        self.assertEqual(policy.requests(row["id"])[0]["state"], "pending")

    def test_an_agent_cannot_forge_lines_in_the_message(self):
        self.pair()
        _, message = self.notified(arguments={"command": "rm -rf build\nUndo: Nothing changes"})
        self.assertNotIn("\nUndo: Nothing", message["text"])
        self.assertIn("rm -rf build\\nUndo", message["text"])
        policy.request_grant(self.actor, self.a, "start_build", "QA\nRisk: none", "s1", "Claude\nRisk: none")
        channel.tick(0)
        self.assertNotIn("\nRisk: none", self.telegram.sent("sendMessage")[-1]["text"])

    def test_local_only_requests_are_announced_without_buttons_or_details(self):
        self.pair()
        self.rule("local")
        _, message = self.notified(arguments={"sha": "private-detail"})
        self.assertNotIn("reply_markup", message)
        self.assertNotIn("private-detail", message["text"])
        self.assertIn("on the Mac", message["text"])

    def test_a_decision_on_the_mac_closes_the_chat_buttons(self):
        self.pair()
        row, _ = self.notified()
        self.choose(row, "reject")
        channel.tick(0)
        self.assertIn("Rejected", self.telegram.sent("editMessageText")[-1]["text"])

    def test_routine_settings_review_can_be_decided_and_protected_one_cannot(self):
        self.pair()
        with store.database() as db:
            store.put_setting(db, "owner_host_access", {"enabled": True, "revision": 1})
        permissions.save(PROFILE, {p: ["run_tests", "maintain_adm"] for p in (self.a, self.b)}, 1)
        def propose(kind, patch_value):
            seen = review.inspect(self.a, "*", kind, self.actor)
            return review.propose(self.a, "*", kind, patch_value, seen["revision"], self.actor)
        row = propose("worker", {"paused": True})
        channel.tick(0)
        message = self.telegram.sent("sendMessage")[-1]
        self.assertIn("paused: false → true", message["text"])
        self.telegram.press(self.buttons(message)["Apply"], message=self.message_id())
        channel.tick(0)
        with store.database() as db:
            self.assertTrue(store.setting(db, "paused"))
        self.assertEqual(review.listing(ident=row["id"])[0]["decision_channel"], "telegram")
        protected = propose("project_access", {"profile": "full_development"})
        channel.tick(0)
        self.assertNotIn("reply_markup", self.telegram.sent("sendMessage")[-1])
        with self.assertRaisesRegex(ValueError, "local owner review"):
            review.decide(protected["id"], protected["review_digest"], True, channel="telegram")

    def test_outage_keeps_requests_pending_and_unlink_forgets_the_token(self):
        self.pair()
        self.telegram.fail = True
        row = self.asked()
        with self.assertRaisesRegex(ValueError, "Telegram") as caught:
            channel.tick(0)
        self.assertNotIn(TOKEN, str(caught.exception))
        self.telegram.fail = False
        channel.tick(0)
        self.assertIn(row["id"][:8], self.telegram.sent("sendMessage")[-1]["text"])
        channel.unlink(True)
        self.assertEqual((channel.status()["state"], self.keychain), ("off", {}))


if __name__ == "__main__":
    unittest.main()
