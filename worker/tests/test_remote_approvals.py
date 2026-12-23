"""Decisions through ADM Cloud, with the server's own rules tested in test_approvals_sql."""
import unittest
from unittest.mock import patch

import adm_cloud as cloud
import adm_policy as policy
import adm_remote_approvals as remote
import adm_store as store
import adm_worker as worker
from test_policy import PolicyCase

ACCOUNT, PAGE = "11111111-1111-4111-8111-111111111111", "https://approvals.example.test/"


class RemoteApprovalTests(PolicyCase):
    def setUp(self):
        super().setUp()
        self.calls, self.rows, self.ready, self.down = [], {}, True, False
        for name, value in (("request", self.server), ("token", lambda owner: "aal1-token")):
            handle = patch.object(cloud, name, value)
            handle.start()
            self.addCleanup(handle.stop)
        with store.database() as db:
            store.put_setting(db, "cloud_owner", ACCOUNT)
        self.rule("ask")

    def server(self, path, payload, token):
        name = path.rsplit("adm_approval_", 1)[1]
        self.calls.append((name, payload))
        if self.down:
            raise ValueError("ADM Cloud unavailable")
        if name == "ready":
            return self.ready
        if name == "publish":
            return self.rows.setdefault(payload["p_id"], {"payload": payload}) and True
        if name == "decisions":
            return [{"id": i, "digest": r.get("digest", r["payload"]["p_digest"]), "choice": r["choice"]}
                    for i, r in self.rows.items() if "choice" in r and "outcome" not in r]
        self.rows[payload["p_id"]]["outcome"] = payload["p_outcome"]
        return True

    def on(self):
        return remote.configure(True, PAGE, True)

    def test_off_by_default_and_needs_a_second_factor(self):
        self.asked()
        self.assertFalse(remote.tick())
        self.assertEqual(self.calls, [])
        self.ready = False
        with self.assertRaisesRegex(ValueError, "second factor"):
            self.on()
        self.assertFalse(remote.status()["enabled"])
        with self.assertRaises(ValueError):
            remote.configure(True, "http://insecure.test", True)
        with self.assertRaisesRegex(ValueError, "locally"):
            worker.call("remote_approvals_save", {"_actor": self.actor, "enabled": True, "confirmed": True})

    def test_a_verified_decision_runs_the_exact_call_once(self):
        self.on()
        with self.assertRaisesRegex(policy.ApprovalRequired, PAGE):
            self.gate()
        row = policy.requests()[0]
        remote.tick()
        sent = self.rows[row["id"]]["payload"]
        self.assertIn("a" * 40, sent["p_body"])
        self.assertEqual(sent["p_digest"], row["review_digest"])
        self.rows[row["id"]]["choice"] = "once"
        remote.tick()
        self.assertEqual(policy.requests(row["id"])[0]["channel"], "adm_cloud")
        self.assertEqual(self.rows[row["id"]]["outcome"], "Allowed once.")
        self.assertTrue(self.gate())
        self.asked()

    def test_wrong_digest_or_unknown_answer_changes_nothing(self):
        self.on()
        row = self.asked()
        remote.tick()
        self.rows[row["id"]].update(choice="once", digest="f" * 64)
        self.rows["e" * 32] = {"payload": {"p_digest": "f" * 64}, "choice": "once"}
        remote.tick()
        self.assertEqual(policy.requests(row["id"])[0]["state"], "pending")

    def test_mac_only_requests_are_never_published(self):
        self.on()
        self.rule("local")
        self.asked()
        self.asked(arguments={"command": "TOKEN=x; rm -rf ~"})
        remote.tick()
        self.assertEqual(self.rows, {})

    def test_decided_on_the_mac_first(self):
        self.on()
        row = self.asked()
        remote.tick()
        self.choose(row, "reject")
        self.rows[row["id"]]["choice"] = "once"
        remote.tick()
        self.assertEqual(policy.requests(row["id"])[0]["state"], "rejected")
        self.assertIn("Rejected", self.rows[row["id"]]["outcome"])

    def test_outage_and_account_change_leave_requests_pending(self):
        self.on()
        row = self.asked()
        self.down = True
        with self.assertRaises(ValueError):
            remote.tick()
        self.down = False
        with store.database() as db:
            store.put_setting(db, "cloud_owner", "22222222-2222-4222-8222-222222222222")
        self.assertFalse(remote.tick())
        self.assertEqual(policy.requests(row["id"])[0]["state"], "pending")


if __name__ == "__main__":
    unittest.main()
