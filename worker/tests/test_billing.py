import datetime
import pathlib
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
import adm_billing as billing

class ProviderBillingTests(unittest.TestCase):
    def test_plan_and_entitlements_are_not_usage(self):
        value=billing.normalize_provider({"id":billing.ORG,"plan":"free"},{"entitlements":[{"feature":{"key":"function.max_count"},"hasAccess":True,"type":"numeric","config":{"enabled":True,"value":100,"unit":"functions"}}]})
        self.assertEqual(value["plan"],"free")
        self.assertEqual(value["entitlements"][0]["value"],100)
        self.assertNotIn("usage",value)
        with self.assertRaises(ValueError):
            billing.normalize_provider({"id":"wrong","plan":"free"},{"entitlements":[]})

    def test_entered_usage_and_quota(self):
        today=datetime.date.today().isoformat()
        record={"period_start":today,"period_end":today,"observed_on":today,"metrics":[{"metric":"egress","used":9,"limit":10}]}
        value=billing.snapshot(record)
        self.assertEqual(value["metrics"][0]["percent"],90)
        self.assertEqual(value["source"],"operator_entered_supabase_dashboard")
        for bad in (-1,float("inf"),True):
            with self.assertRaises(ValueError):
                billing.snapshot({**record,"metrics":[{"metric":"egress","used":bad,"limit":10}]})
        with self.assertRaises(ValueError):
            billing.snapshot({**record,"metrics":[{"metric":"egress","used":1,"limit":0}]})

    def test_no_legacy_or_project_secret(self):
        for bad in ("sbp_"+"a"*40,"sb_secret_"+"a"*40,"https://example.com"):
            with self.assertRaises(ValueError):
                billing.validate_pat(bad)
        self.assertEqual(billing.validate_pat("sbp_fc"+"a"*32),"sbp_fc"+"a"*32)

    def test_api_path_allowlist(self):
        with self.assertRaises(ValueError):
            billing.get("/billing","fake")
