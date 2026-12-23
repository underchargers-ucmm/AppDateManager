"""Run the owner-approval migration on a throwaway PostgreSQL and try to decide without a second factor."""
import glob
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

BIN = next(iter(sorted(glob.glob("/usr/lib/postgresql/*/bin"), reverse=True)), None) or (
    os.path.dirname(shutil.which("initdb")) if shutil.which("initdb") else None)
MIGRATIONS = pathlib.Path(__file__).resolve().parents[2] / "supabase/migrations"
OWNER, OTHER = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
STUB = f"""
create role anon; create role authenticated;
create schema auth; grant usage on schema auth to authenticated, anon;
create table auth.users(id uuid primary key);
create table auth.mfa_factors(user_id uuid, status text, created_at timestamptz);
create function auth.jwt() returns jsonb language sql stable as $$ select coalesce(nullif(current_setting('request.jwt',true),''),'{{}}')::jsonb $$;
create function auth.uid() returns uuid language sql stable as $$ select (auth.jwt()->>'sub')::uuid $$;
insert into auth.users values ('{OWNER}'),('{OTHER}');
"""
ID, DIGEST = "a" * 32, "b" * 64


@unittest.skipUnless(BIN, "PostgreSQL is not installed")
class ApprovalSqlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.mkdtemp(prefix="adm-pg-", dir="/tmp")
        cls.user = ["runuser", "-u", "postgres", "--"] if os.geteuid() == 0 else []
        if cls.user:
            shutil.chown(cls.folder, "postgres")
        cls.tool("initdb", "-D", cls.folder + "/db", "-A", "trust", "-U", "postgres")
        cls.tool("pg_ctl", "-D", cls.folder + "/db", "-w", "-l", cls.folder + "/log", "-o", f"-k {cls.folder} -h ''", "start")
        foundation = (MIGRATIONS / "20261130021047_adm_cloud_metadata_foundation.sql").read_text()
        cls.sql(STUB + foundation + (MIGRATIONS / "20261223040000_adm_owner_approvals.sql").read_text())

    @classmethod
    def tearDownClass(cls):
        cls.tool("pg_ctl", "-D", cls.folder + "/db", "-m", "immediate", "stop")
        shutil.rmtree(cls.folder, ignore_errors=True)

    @classmethod
    def tool(cls, name, *args):
        subprocess.run([*cls.user, f"{BIN}/{name}", *args], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd="/tmp",
                       env={**os.environ, "LC_ALL": "C"})  # On macOS the server does not start without a locale.

    @classmethod
    def sql(cls, text, check=True):
        result = subprocess.run([*cls.user, f"{BIN}/psql", "-h", cls.folder, "-U", "postgres", "-qtA", "-v", "ON_ERROR_STOP=1"],
                                input=text, capture_output=True, text=True, cwd="/tmp")
        if check and result.returncode:
            raise AssertionError(result.stderr)
        return result.stdout.strip() if not result.returncode else result.stderr

    def setUp(self):
        self.sql(f"truncate public.adm_approvals; truncate auth.mfa_factors; insert into auth.mfa_factors values ('{OWNER}','verified',now() - interval '1 day');")

    def as_user(self, statement, aal="aal1", user=OWNER, role="authenticated", check=True):
        return self.sql(f"set role {role}; set request.jwt = '{{\"sub\":\"{user}\",\"aal\":\"{aal}\"}}'; {statement};", check)

    def publish(self, expires="now() + interval '1 hour'", **options):
        return self.as_user(f"select public.adm_approval_publish('{ID}','{DIGEST}','Run host_run once','{{once,reject}}',{expires})", **options)

    def decide(self, choice="once", digest=DIGEST, **options):
        return self.as_user(f"select public.adm_approval_decide('{ID}','{digest}','{choice}')", check=False, **options)

    def test_the_macs_own_session_cannot_decide(self):
        self.assertEqual(self.publish(), "t")
        self.assertIn("second factor", self.decide())
        for statement in ("update public.adm_approvals set choice='once'", "delete from public.adm_approvals",
                          f"insert into public.adm_approvals(id,digest,body,choices,expires_at,choice) values('{'c' * 32}','{DIGEST}','x','{{once}}',now(),'once')"):
            for aal in ("aal1", "aal2"):
                self.assertIn("permission denied", self.as_user(statement, aal=aal, check=False))
        self.assertEqual(self.as_user("select count(*) from public.adm_approval_decisions()"), "0")

    def test_owner_with_a_second_factor_decides_once(self):
        self.publish()
        self.assertEqual(self.decide(aal="aal2"), "once")
        self.assertIn("already decided", self.decide("reject", aal="aal2"))
        self.assertEqual(self.as_user("select id||choice from public.adm_approval_decisions()"), ID + "once")
        self.assertEqual(self.as_user(f"select public.adm_approval_close('{ID}','Allowed once.')"), "t")
        self.assertEqual(self.as_user("select count(*) from public.adm_approval_decisions()"), "0")

    def test_changed_expired_unoffered_and_foreign_requests_are_refused(self):
        self.publish()
        self.assertIn("changed", self.decide(digest="c" * 64, aal="aal2"))
        self.assertIn("offered", self.decide("project", aal="aal2"))
        self.assertIn("changed", self.decide(aal="aal2", user=OTHER))
        self.assertEqual(self.as_user("select count(*) from public.adm_approvals", user=OTHER, aal="aal2"), "0")
        self.assertIn("permission denied", self.decide(aal="aal2", role="anon"))
        self.sql("update public.adm_approvals set expires_at = now() - interval '1 second'")
        self.assertIn("expired", self.decide(aal="aal2"))

    def test_text_cannot_be_swapped_after_publishing(self):
        self.publish()
        self.assertEqual(self.as_user(f"select public.adm_approval_publish('{ID}','{DIGEST}','Something harmless','{{once}}',now() + interval '1 hour')"), "f")
        self.assertEqual(self.as_user("select body from public.adm_approvals"), "Run host_run once")

    def test_a_factor_added_after_the_request_does_not_count(self):
        self.publish()
        self.sql("update auth.mfa_factors set created_at = now() + interval '1 minute'")
        self.assertIn("newer", self.decide(aal="aal2"))
        self.sql("truncate auth.mfa_factors")
        self.assertIn("second factor", self.publish(check=False))


if __name__ == "__main__":
    unittest.main()
