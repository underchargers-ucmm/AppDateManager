"""The Files page: the owner's own project folder, without passwords and never outside it."""
import pathlib
import subprocess
import unittest

import adm_finder as finder
import adm_host as host
import adm_regression as regression
import adm_store as store
import mcp_server as mcp
from test_full_terminal import Case


class FinderTests(Case):
    def setUp(self):
        super().setUp()
        (self.work / "src").mkdir()
        (self.work / "src/login.ts").write_text("one\n")
        (self.work / ".env").write_text("API=hunter2-value\n")
        (self.work / ".env.example").write_text("API=\n")

    def ask(self, operation, where="", /, **fields):
        return finder.run({"project": self.a, "operation": operation, "path": str(self.work / where), **fields})

    def test_a_file_is_found_changed_and_saved(self):
        self.assertEqual(self.ask("status")["places"], [str(self.work)])
        rows = {row["name"]: row for row in self.ask("list")["rows"]}
        self.assertEqual((rows["src"]["folder"], rows[".env"]["private"], rows[".env.example"]["private"], ".git" in rows), (True, True, False, False))
        opened = self.ask("read", "src/login.ts")
        saved = self.ask("write", "src/login.ts", content="two\n", sha256=opened["sha256"])
        self.assertEqual((self.work / "src/login.ts").read_text(), "two\n")
        with self.assertRaisesRegex(ValueError, "changed since"):
            self.ask("write", "src/login.ts", content="three\n", sha256=opened["sha256"])
        self.ask("write", "src/login.ts", content="three\n", sha256=saved["sha256"])

    def test_passwords_stay_hidden(self):
        (self.work / "link.txt").symlink_to(self.work / ".env")
        (self.work / "config.ts").write_text('const password = "hunter2-value";\n')
        for name in (".env", "link.txt", "config.ts"):
            with self.assertRaises(ValueError) as refused:
                self.ask("read", name)
            self.assertNotIn("hunter2", str(refused.exception))
        with self.assertRaisesRegex(ValueError, "passwords"):
            self.ask("rename", ".env", name="env.txt")
        self.ask("folder", "shown")
        with self.assertRaises(ValueError):
            self.ask("write", ".env", content="x", sha256="0" * 64)

    def test_nothing_outside_the_project(self):
        outside = self.home / "other"
        outside.mkdir()
        (outside / "a.txt").write_text("private")
        (self.work / "out").symlink_to(outside)
        for name in ("../../other", "out", "out/a.txt", str(outside / "a.txt")):
            for operation in ("list", "read", "trash", "reveal"):
                with self.assertRaises(ValueError):
                    self.ask(operation, name)
        for name in ("../../other/new.txt", "out/new.txt", ".git/hooks/pre-commit"):
            with self.assertRaises(ValueError):
                self.ask("write", name, content="x")
        for operation in ("trash", "rename"):
            with self.assertRaisesRegex(ValueError, "stays where it is"):
                self.ask(operation, "", name="x")
        self.assertEqual([p.name for p in outside.iterdir()], ["a.txt"])

    def test_new_rename_and_trash(self):
        self.ask("folder", "docs")
        self.ask("write", "docs/a.md", content="hello")
        with self.assertRaisesRegex(ValueError, "already there"):
            self.ask("write", "docs/a.md", content="again")
        self.ask("rename", "docs/a.md", name="b.md")
        self.ask("trash", "docs/b.md")
        self.assertEqual(list((self.work / "docs").iterdir()), [])
        self.assertEqual([p.read_text() for p in (self.home / ".Trash").glob("b.md*")], ["hello"])

    def test_a_protected_feature_keeps_its_files(self):
        regression.save(self.a, 0, {"name": "Login", "contract": "Works", "protection": "protected", "paths": ["src/login.ts"]}, True, local=True)
        opened = self.ask("read", "src/login.ts")
        for operation, name in (("trash", "src/login.ts"), ("trash", "src"), ("rename", "src")):
            with self.assertRaisesRegex(ValueError, "Login"):
                self.ask(operation, name, **({"name": "moved"} if operation == "rename" else {}))
        with self.assertRaisesRegex(ValueError, "Login"):
            self.ask("write", "src/login.ts", content="x", sha256=opened["sha256"])

    def test_the_owner_chooses_the_folder_and_no_ai_gains_from_it(self):
        self.turn(True, [])
        place = self.home / "elsewhere"
        place.mkdir()
        self.assertEqual(finder.choose(self.a, str(place))["places"], [str(place)])
        import adm_full
        with store.database() as db:
            self.assertEqual(adm_full.folders(db, self.a), [])
        with self.assertRaises(ValueError):
            finder.choose(self.a, str(self.home))
        self.assertNotIn("adm_finder", pathlib.Path(mcp.__file__).read_text())

    def test_download(self):
        with store.database() as db:
            address = store.project_row(db, self.a)["repo"]
        self.replace(finder, "ADDRESS", __import__("re").compile(".+"))
        self.sh(f"git clone -q --bare . '{self.base}/app.git'")
        with store.database() as db:
            row = store.project_row(db, self.a)
            config = {**{key: value for key, value in row.items() if key != "remote_sha"}, "repo": str(self.base / "app.git"), "branch": "main"}
            db.execute("UPDATE projects SET config=? WHERE id=?", (__import__("json").dumps(config), self.a))
        started = finder.download(self.a, str(self.home / "Projects"))
        self.wait(lambda: finder.downloaded(started["job"])["state"] not in host.LIVE)
        self.assertEqual(finder.downloaded(started["job"])["exit_code"], 0, finder.downloaded(started["job"]))
        self.assertIn(str(self.home / "Projects/app"), finder.places(self.a))
        with self.assertRaisesRegex(ValueError, "already exists"):
            finder.download(self.a, str(self.home / "Projects"))
        self.assertTrue(address)


class ChangesTests(Case):
    def sha(self):
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.work, capture_output=True, text=True).stdout.strip()

    def newest(self):
        with store.database() as db:
            db.execute("UPDATE projects SET remote_sha=? WHERE id=?", (self.sha(), self.a))

    def state(self):
        return regression.changes(self.a)["state"]

    def test_from_the_first_feature_to_a_change(self):
        self.assertEqual(self.state(), "nothing")
        with store.database() as db:
            db.execute("UPDATE projects SET remote_sha=NULL WHERE id=?", (self.a,))
        regression.save(self.a, 0, {"name": "Login", "contract": "Works", "protection": "protected", "paths": ["a.txt"]}, True, local=True)
        self.assertEqual(self.state(), "not_fetched")
        self.newest()
        self.assertEqual(self.state(), "not_accepted")
        regression.pin_baseline(self.a, self.sha(), 1, True)
        self.assertEqual(self.state(), "same")
        self.sh("echo x > other.txt; git add .; git commit -qm other")
        self.newest()
        self.assertEqual(self.state(), "same")
        self.sh("echo two > a.txt; git commit -qam change")
        self.newest()
        found = regression.changes(self.a)
        self.assertEqual((found["state"], found["files"], found["features"]), ("changed", ["a.txt"], ["Login"]))
        self.assertIn("+two", found["diff"])


if __name__ == "__main__":
    unittest.main()
