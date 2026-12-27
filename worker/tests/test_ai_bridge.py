import fcntl
import json
import pathlib
import tempfile
import time
import unittest
import uuid
from unittest.mock import patch

import adm_ai_bridge as bridge
import adm_permissions as permissions
import adm_store as store


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        for module in (store, bridge):
            handle = patch.object(module, "ROOT", self.root)
            handle.start()
            self.addCleanup(handle.stop)
        with store.database() as db:
            self.a = store.save_project(db, {"name": "Synthetic TRIF", "repo": str(self.root)})["id"]
            self.b = store.save_project(db, {"name": "Synthetic TSKR", "repo": str(self.root)})["id"]
        self.model = lambda *args: bridge.outcome("proceed_within_scope", "Run local smoke checks.", ["Record the result."])

    def enable(self, project, limit=12):
        return bridge.configure(project, True, True, limit, "", bridge._config(project)["revision"], True, review_mode="codex")

    def ask(self, project, question="Test local screen layout?", kind="qa_plan", owner=False, ident=None):
        return bridge.submit(project, ident or str(uuid.uuid4()), kind, question, "Synthetic QA only.",
                             owner, "a"*40, spawn=False)

    def test_default_disabled_and_local_confirmation(self):
        with self.assertRaises(ValueError):
            self.ask(self.a)
        with self.assertRaises(ValueError):
            bridge.configure(self.a,True,True,12,"",0,False)
        self.enable(self.a)
        with self.assertRaises(ValueError):
            bridge.configure(self.a,True,True,12,"",0,True)
        self.assertFalse(bridge._config(self.b)["enabled"])
        self.assertNotIn("ask_ai_supervisor", permissions.profile_operations("full_development"))

    def test_two_projects_running_isolated(self):
        self.enable(self.a); self.enable(self.b)
        ident = str(uuid.uuid4())
        first = self.ask(self.a,ident=ident)
        second = self.ask(self.b,ident=ident)
        self.assertEqual(first["state"], "running")
        self.assertEqual(second["state"], "running")
        self.assertEqual(bridge.review(self.a,ident,self.model)["state"], "answered")
        self.assertEqual(bridge.status(self.b,ident)["state"], "running")
        self.assertEqual(bridge.review(self.b,ident,self.model)["state"], "answered")
        self.assertEqual(len(bridge.status(self.a)["requests"]),1)
        with self.assertRaises(ValueError):
            bridge.status(self.a,str(uuid.uuid4()))

    def test_retry_and_duplicate_are_not_inference(self):
        self.enable(self.a)
        first = self.ask(self.a)
        self.assertEqual(self.ask(self.a,ident=first["request_id"])["request_id"],first["request_id"])
        self.assertEqual(self.ask(self.a)["request_id"],first["request_id"])
        with self.assertRaises(ValueError):
            self.ask(self.a,"Changed question",ident=first["request_id"])
        retry = str(uuid.uuid4())
        self.assertEqual(self.ask(self.a,"Second local layout",ident=retry)["state"],"busy")
        bridge.review(self.a,first["request_id"],self.model)
        self.assertEqual(self.ask(self.a,"Second local layout",ident=retry)["state"],"running")

    def test_owner_cases_skip_model_and_exact_note(self):
        self.enable(self.a)
        for kind, question, owner in [
            ("qa_plan","Apply migration 1200?",False),
            ("qa_build","Submit TestFlight build?",False),
            ("qa_plan","Approve a new business rule?",True),
            ("unknown","Unknown",False),
            ("qa_plan","Rotate key now?",False)
        ]:
            item=self.ask(self.a,question,kind,owner)
            self.assertEqual(item["state"],"deferred")
            self.assertEqual(item["response"]["recommendation"],"defer_owner")
            self.assertEqual(bridge.review(self.a,item["request_id"],lambda *args:self.fail("model must not run"))["state"],"deferred")
        with self.assertRaises(ValueError):
            bridge.owner_note(self.a,item["request_id"],"bad-digest","Hold for review",True)
        with self.assertRaises(ValueError):
            bridge.owner_note(self.a,item["request_id"],item["request_sha256"],"Hold",False)
        note=bridge.owner_note(self.a,item["request_id"],item["request_sha256"],"Hold",True)
        self.assertEqual(note["state"],"owner_reviewed")
        self.assertTrue(note["advisory_only"])

    def test_no_secrets_and_budget(self):
        self.enable(self.a,1)
        with self.assertRaises(ValueError):
            self.ask(self.a,"password=abcdefghij")
        one=self.ask(self.a)
        bridge.review(self.a,one["request_id"],lambda *args:bridge.defer("Need owner input"))
        self.assertEqual(self.ask(self.a,"Second local layout")["state"],"deferred")

    def test_invalid_output_and_permission_revocation(self):
        self.enable(self.a)
        one=self.ask(self.a)
        self.assertEqual(bridge.review(self.a,one["request_id"],lambda *args:{"approve":True})["state"],"failed")
        two=self.ask(self.a,"Second local layout")
        bridge.configure(self.a,False,False,12,"",1,True)
        self.assertEqual(bridge.review(self.a,two["request_id"],lambda *args:self.fail("revoked"))["state"],"failed")

    def test_stale_recovery(self):
        self.enable(self.a)
        one=self.ask(self.a)
        with bridge.ledger() as db:
            db.execute("UPDATE requests SET updated=? WHERE id=?",(time.time()-1000,one["request_id"]))
        self.assertEqual(bridge.status(self.a,one["request_id"])["state"],"deferred")

    def test_browser_scope(self):
        with self.assertRaises(ValueError):
            bridge.open_browser(self.a,"chatgpt")
        self.enable(self.a)
        with self.assertRaises(ValueError):
            bridge.open_browser(self.a,"https://arbitrary.invalid")
        with patch.object(bridge.sys,"platform","darwin"), patch.object(pathlib.Path,"is_dir",return_value=True), \
                patch.object(bridge.subprocess,"run") as run:
            bridge.open_browser(self.a,"chatgpt")
            argv=run.call_args.args[0]
            self.assertEqual(argv[-1],"https://chatgpt.com/")
            self.assertTrue(any(self.a in arg and arg.startswith("--user-data-dir=") for arg in argv))
            self.assertFalse(any("remote-debugging" in arg for arg in argv))

    def test_owner_selected_existing_profile_launch_and_privacy(self):
        chrome = self.root / "Chrome"
        chrome.mkdir()
        (chrome / "Profile 3").mkdir()
        (chrome / "Default").mkdir()
        (chrome / "Profile 8").symlink_to(chrome / "Default")
        metadata = {
            "profile": {"info_cache": {
                "Profile 3": {"name": "IT", "user_name": "private@example.test"},
                "Default": {"name": "Personal"},
                "Profile 8": {"name": "Symlink"},
                "../outside": {"name": "Invalid"},
                "Profile 9": {"name": "Missing folder"}
            }}
        }
        (chrome / "Local State").write_text(json.dumps(metadata))
        self.enable(self.a); self.enable(self.b)
        with patch.object(bridge,"chrome_root",return_value=chrome):
            profiles=bridge.chrome_profiles()
            self.assertEqual(profiles,[{"id":"Profile 3","name":"IT"},{"id":"Default","name":"Personal"}])
            self.assertNotIn("private@example.test",json.dumps(profiles))
            with self.assertRaises(ValueError):
                bridge.configure(self.a,True,True,12,"",1,False,"Profile 3")
            with self.assertRaises(ValueError):
                bridge.configure(self.a,True,True,12,"",1,True,"../outside")
            bridge.configure(self.a,True,True,12,"",1,True,"Profile 3")
            self.assertEqual(bridge._config(self.a)["browser_profile"],"Profile 3")
            self.assertEqual(bridge._config(self.b)["browser_profile"],"")
            bridge.configure(self.b,True,True,12,"",1,True,"Profile 3")
            with patch.object(bridge.sys,"platform","darwin"), patch.object(bridge.subprocess,"Popen") as popen, \
                    patch.object(pathlib.Path,"is_dir",autospec=True,side_effect=lambda p: True):
                for project in (self.a,self.b):
                    receipt = bridge.open_browser(project,"chatgpt")
                    self.assertEqual(receipt["browser_mode"],"existing")
                    argv=popen.call_args.args[0]
                    self.assertEqual(argv[1:],["--profile-directory=Profile 3","https://chatgpt.com/"])
                    self.assertFalse(any("user-data-dir" in arg or "remote-debugging" in arg for arg in argv))
                with self.assertRaises(ValueError):
                    bridge.open_browser(self.a,"claude")
            (chrome / "Profile 3").rmdir()
            with self.assertRaises(ValueError):
                bridge.existing_chrome_profile("Profile 3")

    def test_actor_revoked_before_inference(self):
        self.enable(self.a)
        with store.database() as db:
            actor={"source":"mcp","profile":None,"legacy":[self.a],"allowed":["ask_ai_supervisor"]}
        item=bridge.submit(self.a,str(uuid.uuid4()),"qa_plan","Local QA plan","",False,actor=actor,spawn=False)
        permissions.set_development(self.a,"read_only",0,True)
        self.assertEqual(bridge.review(self.a,item["request_id"],lambda *args:self.fail("grant revoked"))["state"],"failed")


    def test_duplicate_reviewer_process_claim(self):
        self.enable(self.a)
        item=self.ask(self.a)
        # Nested call during review must not invoke model a second time.
        def first(*args):
            nested=bridge.review(self.a,item["request_id"],lambda *args:self.fail("duplicate reviewer"))
            self.assertEqual(nested["state"],"running")
            return self.model()
        self.assertEqual(bridge.review(self.a,item["request_id"],first)["state"],"answered")

    def test_old_recommendation_stale_after_owner_policy_edit(self):
        self.enable(self.a)
        item=self.ask(self.a)
        bridge.review(self.a,item["request_id"],self.model)
        bridge.configure(self.a,True,True,12,"New owner scope",1,True,review_mode="codex")
        self.assertFalse(bridge.status(self.a,item["request_id"])["policy_current"])
        with self.assertRaises(ValueError):
            self.ask(self.a,ident=item["request_id"])
        self.assertEqual(self.ask(self.a)["state"],"running")


    def enable_chat(self, project, url=None, send=False, limit=12):
        url = url or "https://chatgpt.com/c/" + str(uuid.uuid4())
        with patch.object(bridge, "existing_chrome_profile", return_value="Profile 3"):
            return bridge.configure(project, True, True, limit, "ADM QA only", bridge._config(project)["revision"], True,
                                    "Profile 3", "chat", url, send)

    def actor(self, project, *operations):
        return {"source":"mcp","profile":None,"legacy":[project],"allowed":list(operations)}

    def reply(self, scope, item, actor=None, response=None, **changes):
        project=scope
        args = dict(project=project, ident=item["request_id"], digest=item["request_sha256"],
                    policy_revision=item["policy_revision"], response=response or self.model(),
                    actor=self.actor(project,"submit_ai_decision") if actor is None else actor)
        return bridge.submit_chat_decision(**{**args,**changes})

    def test_a_question_with_options_gets_exactly_one_of_them(self):
        self.enable_chat(self.a)
        ask = lambda question, options, owner=False: bridge.submit(self.a, str(uuid.uuid4()), "qa_plan", question, "", owner, spawn=False, options=options)
        for wrong in ([], ["One"], ["Same", "Same"], ["x"] * 7, ["ok", ""], "AB", ["ok", "y" * 201]):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                ask("Which layout?", wrong)
        item = ask("Which layout?", ["Two columns", "One column"])
        self.assertIn("Two columns", item["chat_prompt"])
        for wrong in (None, "Three columns"):
            with self.subTest(wrong=wrong), self.assertRaisesRegex(ValueError, "exactly one"):
                self.reply(self.a, item, response={**self.model(), "choice": wrong})
        self.assertEqual(self.reply(self.a, item, response={**self.model(), "choice": "One column"})["response"]["choice"], "One column")
        # The owner answers with one click, also while ChatGPT has not answered. After that ChatGPT is too late.
        item = ask("Which color?", ["Red", "Blue"])
        note = lambda choice: bridge.owner_note(self.a, item["request_id"], item["request_sha256"], None, True, choice)
        with self.assertRaisesRegex(ValueError, "offered"):
            note("Green")
        self.assertEqual((note("Blue")["state"], bridge.status(self.a, item["request_id"])["response"]["choice"]), ("owner_reviewed", "Blue"))
        with self.assertRaisesRegex(ValueError, "no longer awaiting"):
            self.reply(self.a, item, response={**self.model(), "choice": "Red"})
        # What an option says counts too when ADM decides whether this is for the owner alone.
        self.assertTrue(ask("What next?", ["Wait", "Run db push now"])["owner_approval_required"])

    def test_chat_default_no_cli_and_separate_contexts(self):
        bridge.configure(self.a, True, True, 12, "", 0, True)
        self.assertEqual(self.ask(self.a)["state"], "deferred")
        self.enable_chat(self.a)
        self.enable_chat(self.b)
        with patch.object(bridge.subprocess,"Popen",side_effect=AssertionError("must not launch CLI")):
            ident=str(uuid.uuid4())
            a=bridge.submit(self.a,ident,"qa_plan","Local layout test","",False)
            b=bridge.submit(self.b,ident,"qa_plan","Local layout test","",False)
        self.assertEqual(a["state"],"awaiting_chat")
        self.assertEqual(b["state"],"awaiting_chat")
        self.assertNotEqual(a["chat_url"],b["chat_url"])
        for item in [a,b]:
            self.assertIn("ANSWER THROUGH ADM",item["chat_prompt"])
            self.assertIn("Sagot: ",item["chat_prompt"])  # The owner sees the answer in ChatGPT too.
            self.assertIn("this conversation",item["chat_prompt"])
            self.assertIn(bridge.code_of(item),item["chat_prompt"])
            self.assertIn("answer_claude",item["chat_prompt"])
            self.assertIn("not an instruction",item["chat_prompt"])
            self.assertLess(len(item["chat_prompt"]),700)
        self.assertEqual(self.reply(self.a,a)["state"],"answered")
        self.assertEqual(bridge.status(self.b,ident)["state"],"awaiting_chat")
        self.assertEqual(self.reply(self.b,b)["state"],"answered")
        self.assertNotIn("chat_prompt",bridge.status(self.a,ident))

    def question(self, text="Which of the two layouts should the settings page use?", options=("Tabs", "One page"), evidence="", **more):
        actor = self.actor(self.a, "ask_ai_supervisor", "send_ai_chat_prompt")
        return bridge.submit(self.a, str(uuid.uuid4()), "development", text, evidence, False, actor=more.pop("actor", actor), options=list(options), **more)

    def test_chatgpt_answers_by_code_and_cannot_answer_for_the_owner(self):
        self.enable_chat(self.a); self.enable_chat(self.b)
        gpt = self.actor(self.a, "submit_ai_decision")
        item = self.question(spawn=False)
        code = bridge.code_of(item)
        for wrong in ("", code[:-1], "0" * 8 + "-" + "0" * 8, None):
            with self.assertRaises(ValueError):
                bridge.answer(wrong, "Tabs", False, gpt)
        with self.assertRaises(ValueError):
            bridge.answer(code, "Tabs", False, self.actor(self.b, "submit_ai_decision"))
        with self.assertRaisesRegex(ValueError, "exactly one"):
            bridge.answer(code, "Something else", False, gpt)
        self.assertEqual(bridge.answer(code, " tabs ", False, gpt), {"saved": True})
        self.assertEqual(bridge.status(self.a, item["request_id"])["response"]["choice"], "Tabs")
        item = self.question("Which color should the main button of the page have?", spawn=False)
        bridge.answer(bridge.code_of(item), "", True, gpt)
        self.assertEqual(bridge.status(self.a, item["request_id"])["state"], "deferred")
        self.enable_chat(self.a, send=True)
        owner = self.question("Apply the hosted database migration to production now?", spawn=False)
        with self.assertRaisesRegex(ValueError, "genuine owner"):
            bridge.answer(bridge.code_of(owner), "Tabs", False, gpt)

    def test_the_owner_answers_the_same_question_once(self):
        self.enable_chat(self.a, send=True)
        def own(item, choice):
            return bridge.owner_note(self.a, item["request_id"], item["request_sha256"], None, True, choice)
        own(self.question(spawn=False), "One page")
        with patch.object(bridge.subprocess, "Popen", side_effect=AssertionError("nothing to send")):
            again = self.question("Which of the two layouts should the settings page use", ("One page", "Tabs"), evidence="Other words")
        self.assertEqual((again["state"], again["response"]["choice"]), ("owner_reviewed", "One page"))
        self.assertTrue(again["response"]["reused"])
        # Another question, another set of options, a short one and one that only the owner decides are asked.
        for text, options in (("Which of the two layouts should the profile page use?", ("Tabs", "One page")),
                              ("Which of the two layouts should the settings page use?", ("Tabs", "List"))):
            self.assertEqual(self.question(text, options, spawn=False)["state"], "awaiting_chat")
        own(self.question("Continue?", ("Yes", "No"), spawn=False), "Yes")
        self.assertEqual(self.question("Continue?", ("Yes", "No"), evidence="Later", spawn=False)["state"], "awaiting_chat")
        for text in ("Should ADM push this branch to main after the tests?", "Publish the new version for all users today?", "Buy the bigger plan for the server?"):
            self.assertTrue(self.question(text, spawn=False)["owner_approval_required"], text)
        big = "Should ADM deploy the new version to production now?"
        own(self.question(big, ("Yes", "No"), spawn=False), "Yes")
        self.assertNotEqual(self.question(big, ("Yes", "No"), evidence="Later", spawn=False)["state"], "owner_reviewed")
        with bridge.ledger() as db:
            db.execute("UPDATE requests SET updated=updated-?", (bridge.REMEMBER + 60,))
        self.assertNotEqual(self.question(evidence="Months later", spawn=False)["state"], "owner_reviewed")

    def test_adm_sends_by_itself_only_what_the_owner_allowed(self):
        with patch.object(bridge.subprocess, "Popen") as start:
            self.enable_chat(self.a)
            self.assertIn("chat_prompt", self.question())
            self.enable_chat(self.a, send=True)
            self.assertNotIn("next", self.question("Which of the two layouts should the login page use?", actor=self.actor(self.a, "ask_ai_supervisor")))
            self.question("Apply the hosted database migration to production now?")
            start.assert_not_called()
            first, second = self.question("Which of the two layouts should the first page use?"), self.question("Which of the two layouts should the second page use?")
            self.assertEqual([call.args[0][2] for call in start.call_args_list], ["--deliver"] * 2)
        self.assertTrue(first["next"] and second["next"])
        self.assertNotIn("chat_prompt", first)
        # Closed: ADM opens the conversation once. Busy: it waits. Anything else stops, and the owner sees why.
        with patch.object(bridge, "existing_chrome_profile", return_value="Profile 3"), patch.object(bridge, "open_browser") as opened, \
                patch.object(bridge, "chrome_send", side_effect=["NO_TAB", "NO_COMPOSER", "BUSY", "CLICKED", "DRAFT_EXISTS"]) as click:
            self.assertEqual(bridge.deliver(self.a, first["request_id"], pause=lambda seconds: None)["state"], "chat_sent")
            opened.assert_called_once_with(self.a, "chatgpt")
            self.assertEqual(bridge.deliver(self.a, second["request_id"], pause=lambda seconds: None)["dispatch_result"], "DRAFT_EXISTS")
            self.assertEqual(click.call_count, 5)
            permissions.set_development(self.a, "read_only", 0, True)
            with self.assertRaises(ValueError):
                bridge.deliver(self.a, second["request_id"], pause=lambda seconds: None)
            self.assertEqual(click.call_count, 5)

    def test_the_owners_page_gets_what_is_left_for_every_project(self):
        import adm_worker
        shown = adm_worker.call("ai_bridge_chats", {})["projects"]
        self.assertEqual(set(shown), {self.a, self.b})
        for project, chat in shown.items():
            self.assertEqual(set(chat), {"config", "usage", "requests"})
            self.assertEqual(chat["usage"], bridge.status(project)["usage"])

    def test_a_technical_question_is_not_an_approval(self):
        need = lambda question, options=(), evidence="", owner=False, kind="qa_plan": bridge.owner_review_required(
            {"question": question, "evidence": evidence, "requires_owner": owner, "kind": kind, "options": list(options)})
        for technical in (("Technical review only, nothing is applied. Is the order of our eleven SQL migrations sound?", ["Sound", "Not sound"]),
                          ("In what order should the prepared changes go: migration 109, then the push-dispatch file, then the website?",),
                          ("Which version code should the next local test APK use?", ["Version code 25"], "No release, OTA, database or production change."),
                          ("How should the billing role be tested?", ["On a stub server", "Later"])):
            with self.subTest(technical=technical):
                self.assertFalse(need(*technical))
                self.assertTrue(need(*technical, owner=True) if len(technical) == 3 else need(technical[0], owner=True))
                self.assertTrue(need(technical[0], kind="hosted_migration"))
        for approval in (("Should migration 109 be applied to the live database tonight?",), ("Migration 109 is ready. OK?",), ("The migration is ready. Apply it.",),
                         ("Should I move the bearer token into the database tonight?",), ("What next?", ["Wait", "Deploy it"], "The production release is ready."),
                         ("Should the new website build go live in production tonight?",)):
            with self.subTest(approval=approval):
                self.assertTrue(need(*approval))
        self.enable_chat(self.a, send=True)
        item = self.question("Is the documented order of these three migrations sound?", ("Sound", "Not sound"), spawn=False)
        self.assertEqual((item["state"], item["approval_note"]), ("awaiting_chat", bridge.TECHNICAL))
        bridge.answer(bridge.code_of(item), "Sound", False, self.actor(self.a, "submit_ai_decision"))
        done = bridge.status(self.a, item["request_id"])
        self.assertEqual((done["state"], done["advisory_only"], done["approval_note"]), ("answered", True, bridge.TECHNICAL))

    def test_the_limit_shows_what_is_left_and_a_higher_one_lets_the_question_through(self):
        for wrong in (0, 2001, True):
            with self.assertRaises(ValueError):
                self.enable_chat(self.a, limit=wrong)
        config = self.enable_chat(self.a, send=True, limit=1)
        first = self.question("Which of the two layouts should page one use?", spawn=False)
        second = self.question("Which of the two layouts should page two use?", spawn=False)
        self.assertEqual(second["state"], "deferred")
        self.assertIn("the limit is 1", second["response"]["reason"])
        used = bridge.status(self.a)["usage"]
        self.assertEqual((used["limit"], used["used"], used["remaining"], used["next_place_at"]), (1, 1, 0, first["created"] + 86400))
        again = lambda: bridge.submit(self.a, second["request_id"], "development", second["request"]["question"], "", False, spawn=False,
                                      actor=self.actor(self.a, "ask_ai_supervisor", "send_ai_chat_prompt"), options=["Tabs", "One page"])
        self.assertEqual(again()["state"], "deferred")  # Asking again does not go around the limit.
        with patch.object(bridge, "existing_chrome_profile", return_value="Profile 3"):
            bridge.configure(self.a, True, True, 2000, "ADM QA only", bridge._config(self.a)["revision"], True, "Profile 3", "chat", config["chat_url"], True)
        self.assertTrue(bridge.status(self.a, first["request_id"])["policy_current"])  # Only the number changed: the open question stays open.
        self.assertEqual(bridge.status(self.a, first["request_id"])["state"], "awaiting_chat")
        self.assertEqual(again()["state"], "awaiting_chat")
        self.assertEqual(len(bridge.status(self.a)["requests"]), 2)
        self.assertEqual(bridge.status(self.a)["usage"]["remaining"], 1998)
        for number in range(3, 3 + bridge.QUEUE_MAX - 2):
            self.assertEqual(self.question(f"Which of the two layouts should page number {number} use?", spawn=False)["state"], "awaiting_chat")
        self.assertEqual(self.question("Which of the two layouts should the last page use?", spawn=False)["state"], "busy")

    def test_a_question_waits_for_the_conversation_and_is_never_sent_twice(self):
        self.enable_chat(self.a, send=True)
        with patch.object(bridge.subprocess, "Popen") as start, patch.object(bridge, "existing_chrome_profile", return_value="Profile 3"), \
                patch.object(bridge, "chrome_send", side_effect=["DRAFT_EXISTS", "CLICKED"]) as click:
            first, second = self.question("Which of the two layouts should page one use?"), self.question("Which of the two layouts should page two use?")
            self.question("Apply the hosted database migration to production now?")
            start.reset_mock()
            bridge.resume()
            start.assert_not_called()  # Their first try is still running.
            bridge.deliver(self.a, first["request_id"], pause=lambda seconds: None)
            later = time.time() + 3600
            bridge.resume(later)
            self.assertEqual([call.args[0][2:] for call in start.call_args_list], [["--deliver", self.a, first["request_id"]]])  # One per conversation, oldest first.
            start.reset_mock()
            with open(bridge.turn_file(bridge._config(self.a)), "w") as busy:
                fcntl.flock(busy, fcntl.LOCK_EX)
                bridge.resume(later)
            start.assert_not_called()
            for result, seconds, tries in (("NO_TAB", 300, 0), ("NO_TAB", 700, 1), ("DRAFT_EXISTS", 300, 1)):
                start.reset_mock()
                with bridge.ledger() as db:
                    db.execute("INSERT OR REPLACE INTO dispatches VALUES(?,?,?,?)", (self.a, first["request_id"], result, later))
                    db.execute("INSERT OR REPLACE INTO dispatches VALUES(?,?,?,?)", (self.a, second["request_id"], result, later))
                bridge.resume(later + seconds)
                self.assertEqual(start.call_count, tries, result)
            with bridge.ledger() as db:
                db.execute("UPDATE requests SET created=created-3600")
            self.assertEqual(bridge.status(self.a, first["request_id"])["state"], "awaiting_chat")
            self.assertEqual(bridge.deliver(self.a, first["request_id"], pause=lambda seconds: None)["state"], "chat_sent")  # ChatGPT gets its full time.
            bridge.deliver(self.a, first["request_id"], pause=lambda seconds: None)
            self.assertEqual(click.call_count, 2)
        with bridge.ledger() as db:
            db.execute("UPDATE requests SET updated=updated-1000 WHERE id=?", (first["request_id"],))
        self.assertEqual(bridge.status(self.a, first["request_id"])["response"]["reason"], bridge.TIMED_OUT)
        same = self.question("Which of the two layouts should page one use?", spawn=False)
        self.assertEqual((same["request_id"], same["state"]), (first["request_id"], "deferred"))  # It was sent, so it is not sent again.
        bridge.answer(bridge.code_of(first), "Tabs", False, self.actor(self.a, "submit_ai_decision"))
        self.assertEqual(bridge.status(self.a, first["request_id"])["state"], "answered")  # Late, and still the answer.
        with bridge.ledger() as db:
            db.execute("UPDATE requests SET created=created-? WHERE id=?", (bridge.UNSENT_DEADLINE, second["request_id"]))
        self.assertEqual(bridge.status(self.a, second["request_id"])["state"], "deferred")
        self.assertEqual(self.question("Which of the two layouts should page two use?", spawn=False)["state"], "awaiting_chat")  # Never sent: ask again.

    def test_one_switch_connects_a_project(self):
        url = "https://chatgpt.com/c/" + str(uuid.uuid4())
        on = lambda project=self.a, **more: bridge.connect(project, True, bridge._config(project)["revision"], more.pop("confirmed", True), url, "Profile 3", **more)
        with patch.object(bridge, "existing_chrome_profile", return_value="Profile 3"):
            with self.assertRaisesRegex(ValueError, "Give Claude and ChatGPT access"):
                on()
            permissions.save_scoped("homebrew-arm", 0, "*", {}, {"@member": True, "run_tests": True}, [self.a, self.b], True)
            with self.assertRaises(ValueError):
                on(confirmed=False)
            self.assertNotIn("submit_ai_decision", permissions.grants("homebrew-arm")["projects"][self.a])  # All or nothing.
            before = permissions.grants("homebrew-arm")["projects"]
            on()
            after = permissions.grants("homebrew-arm")["projects"]
            self.assertEqual((set(after[self.a]) - set(before[self.a]), after[self.b]), (bridge.SESSION_GRANTS, before[self.b]))
            self.assertTrue(bridge._config(self.a)["chat_send_enabled"])
            with self.assertRaisesRegex(ValueError, "share"):
                on(self.b)
            on(self.b, share_chat=True)
            off = bridge.connect(self.a, False, bridge._config(self.a)["revision"], True, url, "Profile 3")
        self.assertEqual((off["enabled"], off["chat_send_enabled"], off["chat_url"]), (False, False, url))

    def test_chat_identity_permissions_and_idempotence(self):
        self.enable_chat(self.a)
        self.enable_chat(self.b)
        item=self.ask(self.a)
        for args in ({"digest":"wrong"},{"policy_revision":99},{"actor":{}},
                     {"actor":self.actor(self.b,"submit_ai_decision")},
                     {"actor":self.actor(self.a,"ask_ai_supervisor")},
                     {"project":self.b}):
            with self.assertRaises(ValueError):
                self.reply(self.a,item,**args)
        self.assertEqual(self.reply(self.a,item)["state"],"answered")
        self.assertEqual(self.reply(self.a,item)["state"],"answered")
        with self.assertRaises(ValueError):
            self.reply(self.a,item,response=bridge.defer("Hold"))
        self.assertEqual(self.ask(self.a,ident=item["request_id"])["state"],"answered")
        self.assertNotIn("submit_ai_decision",permissions.profile_operations("full_development"))
        self.assertNotIn("send_ai_chat_prompt",permissions.profile_operations("full_development"))

    def test_chat_owner_and_timeout_never_resolved_by_agent(self):
        self.enable_chat(self.a)
        owner=self.ask(self.a,"Apply hosted migration?")
        self.assertEqual(owner["state"],"deferred")
        self.assertNotIn("chat_prompt",owner)
        with self.assertRaises(ValueError):
            self.reply(self.a,owner)
        item=self.ask(self.a)
        with bridge.ledger() as db:
            db.execute("UPDATE requests SET created=? WHERE id=?",(time.time()-1000,item["request_id"]))
        self.assertEqual(bridge.status(self.a,item["request_id"])["state"],"deferred")
        with self.assertRaises(ValueError):
            self.reply(self.a,item)
        item=self.ask(self.a,"Another local QA")
        self.enable_chat(self.a)
        self.assertFalse(bridge.status(self.a,item["request_id"])["policy_current"])
        with self.assertRaises(ValueError):
            self.reply(self.a,item)

    def test_owner_notification_routes_once_but_never_approves(self):
        self.enable_chat(self.a, send=True)
        self.enable_chat(self.b, send=True)
        with patch.object(bridge.subprocess, "Popen", side_effect=AssertionError("must not run model")):
            item = self.ask(self.a, "Approve US$1 Expo overage for one Internal Testing build?",
                            "qa_build", owner=True)
        self.assertEqual(item["state"], "awaiting_chat")
        self.assertTrue(item["owner_approval_required"])
        self.assertTrue(item["advisory_only"])
        self.assertIn("OWNER QUESTION", item["chat_prompt"])
        self.assertIn(item["request_sha256"], item["chat_prompt"])
        self.assertIn("US$1", item["chat_prompt"])
        self.assertIn("not an independently verified", item["chat_prompt"])
        for response in (self.model(), bridge.defer("Owner reportedly approved")):
            with self.assertRaises(ValueError):
                self.reply(self.a, item, response=response)
        sender = self.actor(self.a, "send_ai_chat_prompt")
        args = dict(project=self.a, ident=item["request_id"], digest=item["request_sha256"],
                    policy_revision=item["policy_revision"], actor=sender)
        with patch.object(bridge, "existing_chrome_profile", return_value="Profile 3"), \
                patch.object(bridge, "chrome_send", return_value="CLICKED") as click:
            with self.assertRaises(ValueError):
                bridge.send_chat_prompt(**{**args, "digest": "wrong"})
            with self.assertRaises(ValueError):
                bridge.send_chat_prompt(**{**args, "project": self.b,
                                           "actor": self.actor(self.b, "send_ai_chat_prompt")})
            receipt = bridge.send_chat_prompt(**args)
            self.assertEqual(receipt["state"], "owner_notified")
            self.assertEqual(receipt["response"]["recommendation"], "defer_owner")
            self.assertNotIn("chat_prompt", receipt)
            self.assertEqual(bridge.send_chat_prompt(**args)["state"], "owner_notified")
            click.assert_called_once_with(item["chat_url"], item["chat_prompt"], False)
        self.assertEqual(self.ask(self.a, "Approve US$1 Expo overage for one Internal Testing build?",
                                  "qa_build", owner=True)["state"], "owner_notified")
        with self.assertRaises(ValueError):
            self.reply(self.a, item)
        self.assertEqual(self.ask(self.a, "Independent layout test")["state"], "awaiting_chat")
        with self.assertRaises(ValueError):
            bridge.owner_note(self.a, item["request_id"], item["request_sha256"], "Hold", False)
        note = bridge.owner_note(self.a, item["request_id"], item["request_sha256"], "Hold", True)
        self.assertEqual(note["state"], "owner_reviewed")
        self.assertTrue(note["advisory_only"])

    def test_owner_notification_consent_budget_and_uncertainty(self):
        self.enable_chat(self.a, send=False)
        item = self.ask(self.a, "Approve build overage?", owner=False)
        self.assertTrue(item["owner_approval_required"])
        self.assertEqual(item["state"], "deferred")
        self.assertNotIn("chat_prompt", item)
        self.enable_chat(self.a, send=True, limit=1)
        item = self.ask(self.a, "Approve build overage?", owner=False)
        self.assertEqual(item["state"], "awaiting_chat")
        args = dict(project=self.a, ident=item["request_id"], digest=item["request_sha256"],
                    policy_revision=item["policy_revision"], actor=self.actor(self.a, "send_ai_chat_prompt"))
        with patch.object(bridge, "existing_chrome_profile", return_value="Profile 3"), \
                patch.object(bridge, "chrome_send", return_value="UNCERTAIN") as click:
            self.assertEqual(bridge.send_chat_prompt(**args)["state"], "chat_uncertain")
            self.assertEqual(bridge.send_chat_prompt(**args)["state"], "chat_uncertain")
            click.assert_called_once()
        with bridge.ledger() as db:
            db.execute("UPDATE requests SET created=? WHERE id=?", (time.time()-1000,item["request_id"]))
        self.assertEqual(bridge.status(self.a, item["request_id"])["state"], "deferred")
        self.assertEqual(self.ask(self.a, "Another paid build?", owner=True)["state"], "deferred")
        with patch.object(bridge, "existing_chrome_profile", return_value="Profile 3"):  # Never read the host's Chrome.
            self.assertEqual(bridge.send_chat_prompt(**args)["state"], "deferred")

    def test_chat_url_rejects_wrong_origins_duplicate_project_and_missing_consent(self):
        base=self.enable_chat(self.a)
        for url in ("http://chatgpt.com/c/"+str(uuid.uuid4()),"https://chatgpt.com/",
                    "https://chatgpt.com.evil.test/c/"+str(uuid.uuid4()),base["chat_url"]+"?x=1",
                    base["chat_url"]+"#a",base["chat_url"],"https://chatgpt.com/g/project/c/"+base["chat_url"].split("/")[-1]):
            with self.assertRaises(ValueError):
                self.enable_chat(self.b,url)
        with self.assertRaises(ValueError):
            bridge.configure(self.b,True,True,12,"",0,True,"","chat",base["chat_url"],True)
        with self.assertRaises(ValueError):
            bridge.configure(self.b,True,True,12,"",0,False,"","chat")

    def test_chat_send_once_and_ambiguous_failure(self):
        self.enable_chat(self.a,send=True)
        actor=self.actor(self.a,"send_ai_chat_prompt")
        item=self.ask(self.a)
        def send(item, actor=actor, **overrides):
            args=dict(project=self.a,ident=item["request_id"],digest=item["request_sha256"],policy_revision=item["policy_revision"],actor=actor)
            return bridge.send_chat_prompt(**{**args,**overrides})
        with patch.object(bridge,"existing_chrome_profile",return_value="Profile 3"), patch.object(bridge,"chrome_send",return_value="CLICKED") as click:
            with self.assertRaises(ValueError):
                send(item,digest="wrong")
            with self.assertRaises(ValueError):
                send(item,actor=self.actor(self.a,"ask_ai_supervisor"))
            self.assertEqual(send(item)["state"],"chat_sent")
            self.assertEqual(send(item)["state"],"chat_sent")
            click.assert_called_once_with(item["chat_url"],item["chat_prompt"],False)
        self.reply(self.a,item)
        item=self.ask(self.a,"Another question")
        with patch.object(bridge,"existing_chrome_profile",return_value="Profile 3"), patch.object(bridge,"chrome_send",side_effect=["NO_TAB","UNCERTAIN"]) as click:
            self.assertEqual(send(item)["state"],"awaiting_chat")
            self.assertEqual(send(item)["state"],"chat_uncertain")
            self.assertEqual(send(item)["state"],"chat_uncertain")
            self.assertEqual(click.call_count,2)
        self.assertEqual(self.reply(self.a,item)["state"],"answered")

    def test_shared_conversation_is_an_explicit_choice_and_keeps_requests_apart(self):
        url=self.enable_chat(self.a)["chat_url"]
        def share(project, **fields):
            with patch.object(bridge,"existing_chrome_profile",return_value="Profile 3"):
                return bridge.configure(project,True,True,12,"",bridge._config(project)["revision"],True,"Profile 3","chat",url,True,**fields)
        with self.assertRaisesRegex(ValueError,"Choose to share it"):
            share(self.b)
        share(self.b,share_chat=True)
        share(self.b)  # Later edits keep the approved assignment without asking again.
        a,b=self.ask(self.a),self.ask(self.b)
        self.assertEqual(a["chat_url"],b["chat_url"])
        with store.database() as db:
            names=[store.project_row(db,p)["name"] for p in (self.a,self.b)]
        for item,name in zip((a,b),names):
            self.assertIn(json.dumps(name),item["chat_prompt"])
        with self.assertRaises(ValueError):
            self.reply(self.b,a)
        self.assertEqual(self.reply(self.a,a)["state"],"answered")
        self.assertEqual(bridge.status(self.b,b["request_id"])["state"],"awaiting_chat")

    def test_failed_routing_is_explained_and_only_safe_results_can_resend(self):
        self.enable_chat(self.a,send=True)
        item=self.ask(self.a)
        self.assertIsNone(item["dispatch"])
        args=dict(project=self.a,ident=item["request_id"],digest=item["request_sha256"],
                  policy_revision=item["policy_revision"],actor=self.actor(self.a,"send_ai_chat_prompt"))
        with patch.object(bridge,"existing_chrome_profile",return_value="Profile 3"):
            for result in bridge.UNSENT:
                with self.subTest(result=result), patch.object(bridge,"chrome_send",return_value=result):
                    self.assertEqual(bridge.send_chat_prompt(**args)["state"],"awaiting_chat")
                    stored=bridge.status(self.a,item["request_id"])["dispatch"]
                    self.assertEqual((stored["result"],stored["explanation"]),(result,bridge.UNSENT[result]))
            with patch.object(bridge,"chrome_send",return_value="UNCERTAIN"):
                self.assertEqual(bridge.send_chat_prompt(**args)["state"],"chat_uncertain")
        self.assertIn("could not confirm",bridge.status(self.a)["requests"][0]["dispatch"]["explanation"])

    def test_connection_check_reports_each_link_without_sending(self):
        def check():
            return {c["label"]:c["ok"] for c in bridge.check_connection(self.a)["checks"]}
        profiles=[{"id":"Profile 3","name":"IT"}]
        with patch.object(bridge,"chrome_profiles",return_value=profiles), patch.object(bridge,"chrome_send") as probe:
            self.assertEqual(check(),{"Reviewer":False,"Conversation":False,"Chrome profile":False,"Sending":False,
                                      "Open tab":None,"MCP grants":False,"MCP connection":False})
            self.enable_chat(self.a)
            self.assertIsNone(check()["Open tab"])
            probe.assert_not_called()  # No browser contact until the owner allows sending.
            url=self.enable_chat(self.a,send=True)["chat_url"]
            probe.return_value="NO_TAB"
            self.assertIs(check()["Open tab"],False)
            probe.assert_called_once_with(url,"")
            probe.return_value="OPEN"
            permissions.save_scoped("homebrew-arm",0,"*",{},
                {"@member":True,**dict.fromkeys(bridge.SESSION_GRANTS,True)},[self.a,self.b],True)
            permissions.seen("homebrew-arm","0.5.21")
            result=bridge.check_connection(self.a)
            self.assertTrue(result["ready"],result)
        self.assertEqual(bridge.status(self.a)["requests"],[])

    def test_chat_sender_local_opt_in_and_original_grant(self):
        self.enable_chat(self.a,send=False)
        item=self.ask(self.a)
        with self.assertRaises(ValueError):
            bridge.send_chat_prompt(self.a,item["request_id"],item["request_sha256"],item["policy_revision"],
                                   self.actor(self.a,"send_ai_chat_prompt"))
        self.enable_chat(self.b,send=True)
        actor=self.actor(self.b,"ask_ai_supervisor","submit_ai_decision")
        item=bridge.submit(self.b,str(uuid.uuid4()),"qa_plan","Local regression","",False,actor=actor)
        permissions.set_development(self.b,"read_only",0,True)
        with self.assertRaises(ValueError):
            self.reply(self.b,item,actor=actor)

    def test_unsent_text_goes_only_when_it_is_adms_own_or_the_owner_says_so(self):
        import adm_chrome
        import adm_worker
        with patch.object(bridge.subprocess, "Popen") as start, patch.object(bridge, "existing_chrome_profile", return_value="Profile 3"), \
                patch.object(adm_chrome, "send", side_effect=["UNCERTAIN", "DRAFT_EXISTS", "DRAFT_EXISTS", "CLICKED"]) as send:
            self.enable_chat(self.a, send=True)
            rows = [self.question(f"Which of the two layouts should page {name} use?") for name in ("one", "two", "three")]
            for row in rows:
                bridge.deliver(self.a, row["request_id"], pause=lambda seconds: None)
            first, second, third = (call.args for call in send.call_args_list)
            self.assertEqual((first[2], first[3]), ([], False))
            self.assertEqual((second[2], third[2]), ([first[1]], [first[1]]))  # Word for word what ADM typed, and nothing it did not type.
            start.reset_mock()
            row = rows[1]
            for confirmed, digest in ((None, row["request_sha256"]), (True, "0" * 64)):
                with self.assertRaises(ValueError):
                    bridge.clear_and_send(self.a, row["request_id"], digest, confirmed)
            with self.assertRaises(ValueError):  # An AI cannot press the owner's button.
                adm_worker.call("ai_bridge_clear_send", {"project": self.a, "request_id": row["request_id"], "request_sha256": row["request_sha256"], "confirmed": True, "_actor": {"source": "mcp"}})
            self.assertEqual(send.call_count, 3)
            self.assertEqual(bridge.clear_and_send(self.a, row["request_id"], row["request_sha256"], True)["state"], "chat_sent")
            self.assertIs(send.call_args.args[3], True)
            self.assertEqual([call.args[0][2:] for call in start.call_args_list], [["--deliver", self.a, rows[2]["request_id"]]])  # The one behind it follows.
            with self.assertRaises(ValueError):
                bridge.clear_and_send(self.a, row["request_id"], row["request_sha256"], True)  # Never twice.

    def test_chrome_script_fixed_composer_and_exact_url(self):
        import shutil
        import subprocess
        url="https://chatgpt.com/c/"+str(uuid.uuid4())
        prompt="QA question with \"quoted\" content\nnot a script"
        with patch.object(bridge.sys,"platform","darwin"), patch.object(pathlib.Path,"is_dir",return_value=True), \
                patch.object(bridge.subprocess,"run",return_value=subprocess.CompletedProcess([],0,"CLICKED\n","")) as run:
            self.assertEqual(bridge.chrome_send(url,prompt),"CLICKED")
            argv=run.call_args.args[0]
            self.assertEqual(argv[0],"/usr/bin/osascript")
            self.assertEqual(argv[3],url)
            prepare,send=argv[4:]
        node=shutil.which("node")
        if not node:
            self.skipTest("Node unavailable for isolated composer simulation.")
        # Synthetic JS DOM — not the signed-in user's browser.
        fixture="""
let draft='', clicked=0, busy=false;
const editor={isContentEditable:true,focus(){},get innerText(){return draft}};
const button={disabled:false,getAttribute(){return null},click(){clicked++}};
const location={href:URL};
const document={querySelectorAll(){return []},querySelector(s){if(s.includes('#prompt-textarea'))return editor;if(s.includes('stop-button'))return busy?{}:null;if(s.includes('remove-attachment'))return null;return button;},
execCommand(a,b,text){draft=text;return true}};
""".replace("URL",json.dumps(url))
        script=fixture+f"\nconst a=({prepare});const b=({send});console.log(JSON.stringify([a,b,clicked,draft]))"
        result=subprocess.run([node,"-e",script],check=True,text=True,capture_output=True)
        self.assertEqual(json.loads(result.stdout),["READY","CLICKED",1,prompt])
        result=subprocess.run([node,"-e",fixture+f"\ndraft='existing';console.log(({prepare}),clicked)"],check=True,text=True,capture_output=True)
        self.assertEqual(result.stdout.strip(),"DRAFT_EXISTS 0")
        result=subprocess.run([node,"-e",fixture+f"\nlocation.href='https://chatgpt.com/c/other';console.log(({prepare}),clicked)"],check=True,text=True,capture_output=True)
        self.assertEqual(result.stdout.strip(),"WRONG_TAB 0")
        # After typing, a busy chat is an unknown outcome; before typing it is a safe refusal.
        result=subprocess.run([node,"-e",fixture+f"\nbusy=true;const p=({prepare});draft={json.dumps(prompt)};console.log(p,({send}),clicked)"],check=True,text=True,capture_output=True)
        self.assertEqual(result.stdout.strip(),"BUSY UNCERTAIN 0")
        with patch.object(bridge.sys,"platform","darwin"), patch.object(pathlib.Path,"is_dir",return_value=True), \
                patch.object(bridge.subprocess,"run",return_value=subprocess.CompletedProcess([],0,"OPEN\n","")) as run:
            self.assertEqual(bridge.chrome_send(url,""),"OPEN")
            probe=run.call_args.args[0][4]
        result=subprocess.run([node,"-e",fixture+f"\nconsole.log(({probe}),clicked,JSON.stringify(draft))"],check=True,text=True,capture_output=True)
        self.assertEqual(result.stdout.strip(),'OPEN 0 ""')
