import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import adm_browser as browser


class BrowserPolicyTests(unittest.TestCase):
    def test_origin_and_steps(self):
        self.assertEqual(browser.origin("http://localhost:3000/"),"http://localhost:3000")
        self.assertEqual(browser.origin("https://example.com:443"),"https://example.com")
        for invalid in ("http://example.com","https://user:pass@example.com","https://example.com/path","file:///tmp","https://example.com?token=1"):
            with self.subTest(origin=invalid), self.assertRaises(ValueError):
                browser.origin(invalid)
        self.assertEqual(browser.validate_steps([{"action":"goto","path":"/"},{"action":"screenshot"}])[1]["action"],"screenshot")
        for path in ("//outside.example","https://outside.example","/\\outside.example"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                browser.validate_steps([{"action":"goto","path":path}])
        with self.assertRaises(ValueError):
            browser.validate_steps([{"action":"goto","path":"/"},{"action":"evaluate","code":"anything"}])

    def test_explicit_cross_origin_navigation_validation(self):
        steps=[{"action":"goto","path":"/"},{"action":"goto_origin","origin":"https://example.com","path":"/test"}]
        self.assertEqual(browser.validate_steps(steps),steps)
        with self.assertRaises(ValueError):
            browser.validate_steps([steps[0],{"action":"goto_origin","origin":"file:///tmp","path":"/"}])
