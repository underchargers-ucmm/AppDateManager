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

    def test_oauth_redirects_and_assertions(self):
        from urllib.parse import urlencode
        app="http://localhost:3000"
        provider="http://localhost:4000"
        allowed={app,provider}
        self.assertEqual(browser.approved_redirect(app+"/login",provider+"/authorize",302,"GET",allowed),provider+"/authorize")
        with self.assertRaises(ValueError):
            browser.approved_redirect(app+"/login","https://outside.example/",302,"GET",allowed)
        with self.assertRaises(ValueError):
            browser.approved_redirect(provider+"/consent",app+"/callback",307,"POST",allowed)
        params={"response_type":"code","state":"s"*32,"code_challenge_method":"S256","code_challenge":"a"*43,
                "redirect_uri":app+"/callback","client_id":"test-client"}
        self.assertTrue(browser.authorization_assertion(provider+"/authorize?"+urlencode(params),provider,"/authorize",app))
        with self.assertRaises(ValueError):
            browser.authorization_assertion(provider+"/authorize?"+urlencode(dict(params,code_challenge_method="plain")),provider,"/authorize",app)
        self.assertTrue(browser.return_assertion(app+"/dashboard",app,"/dashboard"))
        with self.assertRaises(ValueError):
            browser.return_assertion(app+"/dashboard?code=secret",app,"/dashboard")
        steps=[{"action":"goto","path":"/"},{"action":"oauth_assert_authorization","origin":provider,"path":"/authorize"},
               {"action":"oauth_assert_return","path":"/dashboard","text":"Signed in"}]
        with self.assertRaises(ValueError):
            browser.validate_steps(steps)
        self.assertEqual(browser.validate_steps(steps,oauth_test=True),steps)
        with self.assertRaises(ValueError):
            browser.validate_steps(steps+[{"action":"screenshot"}],oauth_test=True)


class ActualProviderPolicyTests(unittest.TestCase):
    def test_fixed_official_origins(self):
        import adm_browser as browser
        self.assertEqual(browser.PROVIDER_ORIGINS["google"],"https://accounts.google.com")
        self.assertEqual(browser.PROVIDER_ORIGINS["apple"],"https://appleid.apple.com")
        self.assertNotEqual(browser.url_origin("https://accounts.google.com.example.test/"),browser.PROVIDER_ORIGINS["google"])


class RetainedProfileTests(unittest.TestCase):
    def test_profile_paths_are_scoped(self):
        from unittest.mock import patch
        import tempfile
        with tempfile.TemporaryDirectory() as temp, patch.object(browser,"ROOT",pathlib.Path(temp).resolve()):
            a=browser.profile_path("project-a","google")
            b=browser.profile_path("project-b","google")
            c=browser.profile_path("project-a","apple")
            self.assertNotEqual(a,b)
            self.assertNotEqual(a,c)
            self.assertTrue(a.is_relative_to(pathlib.Path(temp).resolve()))
            with self.assertRaises(ValueError):
                browser.profile_path("project-a","../escape")


class AuthenticatedChecksTests(unittest.TestCase):
    def test_locally_enrolled_read_only_paths(self):
        valid=[{"path":"/account","text":"Account"}]
        self.assertEqual(browser.validate_authenticated_checks(valid),valid)
        for invalid in ([{"path":"//outside.example","text":"x"}],
                        [{"path":"/account?secret=x","text":"x"}],
                        [{"path":"/account","text":"x","action":"click"}],valid*11):
            with self.assertRaises(ValueError):
                browser.validate_authenticated_checks(invalid)
