import json
import pathlib
import tempfile
import unittest

from adm_worker import restore_expo_prebuild_scripts


class ExpoPrebuildIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.package = pathlib.Path(self.temp.name) / "package.json"
        self.original = b'{"scripts":{"android":"expo start --android","ios":"expo start --ios","typecheck":"tsc --noEmit"},"dependencies":{"expo":"1"}}\n'
        self.package.write_bytes(self.original)

    def rewrite(self, platforms=(), extra=None):
        value = json.loads(self.original)
        for platform in platforms:
            value["scripts"][platform] = f"expo run:{platform}"
        if extra:
            extra(value)
        self.package.write_text(json.dumps(value))

    def test_unchanged(self):
        restore_expo_prebuild_scripts(self.package, self.original)
        self.assertEqual(self.package.read_bytes(), self.original)

    def test_expected_script_rewrites_restore_exact_bytes(self):
        for platforms in (("android",), ("ios",), ("android", "ios")):
            with self.subTest(platforms=platforms):
                self.rewrite(platforms)
                restore_expo_prebuild_scripts(self.package, self.original)
                self.assertEqual(self.package.read_bytes(), self.original)

    def test_other_changes_are_not_masked(self):
        for extra in (
            lambda value: value["dependencies"].update(expo="2"),
            lambda value: value["scripts"].update(typecheck="true"),
            lambda value: value["scripts"].update(ios="custom"),
        ):
            with self.subTest(extra=extra):
                self.rewrite(("android",), extra)
                modified = self.package.read_bytes()
                with self.assertRaises(ValueError):
                    restore_expo_prebuild_scripts(self.package, self.original)
                self.assertEqual(self.package.read_bytes(), modified)

    def test_symlink_and_missing_path_rejected(self):
        self.package.unlink()
        with self.assertRaises(ValueError):
            restore_expo_prebuild_scripts(self.package, self.original)
        target = self.package.with_name("other.json")
        target.write_bytes(self.original)
        self.package.symlink_to(target)
        with self.assertRaises(ValueError):
            restore_expo_prebuild_scripts(self.package, self.original)
        self.assertEqual(target.read_bytes(), self.original)
