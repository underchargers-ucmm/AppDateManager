import pathlib
import sys
import unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
import adm_web_lab as lab

class WebLabPolicyTests(unittest.TestCase):
    def test_backend_isolation(self):
        self.assertIsNone(lab.test_ref(""))
        self.assertEqual(lab.test_ref("abcdefghijklmnopqrst"),"abcdefghijklmnopqrst")
        for value in ("hosvncalahnhfmjyqgar","https://example.com","../escape"):
            with self.assertRaises(ValueError):lab.test_ref(value)

    def test_independent_sessions_and_typed_steps(self):
        steps=[{"role":"client","action":"goto","path":"/"},{"role":"tasker","action":"goto","path":"/"},
               {"role":"tasker","action":"geolocation","latitude":14.6,"longitude":121.0,"accuracy":5},
               {"role":"client","action":"screenshot"}]
        self.assertEqual(lab.validate(steps,{},True)[0],steps)
        for step in ({"role":"client","action":"evaluate","code":"anything"},
                     {"role":"tasker","action":"goto","path":"//outside.example"},
                     {"role":"tasker","action":"compare","reference":"../secret.png","tolerance":1,"max_changed_percent":5},
                     {"role":"tasker","action":"login"}):
            with self.assertRaises(ValueError):lab.validate([steps[0],step],{},False)

    def test_private_recordings_not_allowed_with_backend(self):
        steps=[{"role":"client","action":"goto","path":"/"},{"role":"client","action":"login"}]
        self.assertEqual(lab.validate(steps,{},True)[0],steps)
        for option in ("video","trace"):
            with self.assertRaises(ValueError):lab.validate(steps,{option:True},True)
            with self.assertRaises(ValueError):lab.validate(steps[:1],{option:True},True)
            self.assertEqual(lab.validate(steps[:1],{option:True},False)[0],steps[:1])

if __name__=="__main__":unittest.main()
