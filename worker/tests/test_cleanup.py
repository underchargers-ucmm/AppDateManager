"""Cleanup contract tests using real files and isolated authorization fixtures."""
import contextlib
import os
import pathlib
import tempfile
import unittest
from unittest import mock

import adm_cleanup as cleanup
import adm_cloud as cloud
import adm_regression as guard


class CleanupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name).resolve()
        self.workspace = self.root / 'development' / 'fixture'
        self.workspace.mkdir(parents=True)
        (self.workspace / 'docs').mkdir()
        (self.workspace / 'docs' / 'old.md').write_text('obsolete report')
        (self.workspace / 'docs' / 'copy.md').write_text('obsolete report')
        (self.workspace / 'docs' / 'secret.txt').write_text('password = "secret-example"')
        (self.workspace / 'outside.txt').write_text('not authorized')
        (self.workspace / 'docs' / 'linked.txt').symlink_to('../outside.txt')
        os.link(self.workspace / 'outside.txt', self.workspace / 'docs' / 'hard.txt')
        (self.workspace / 'docs' / 'SESSION_STATE.md').write_text('protect')
        self.settings = {}
        self.actor = {'source': 'mcp'}
        self.grants = {'scan_project_cleanup', 'delete_project_files', 'restore_project_files'}
        self.db = mock.Mock()
        patches = [mock.patch.object(cleanup.files, 'ROOT', self.root),
                   mock.patch.object(cleanup.files, 'verified_workspace', return_value=(self.workspace, ['docs/'])),
                   mock.patch.object(cleanup, 'database', side_effect=lambda: contextlib.nullcontext(self.db)),
                   mock.patch.object(cleanup, 'setting', side_effect=lambda db, k, default=None: self.settings.get(k, default)),
                   mock.patch.object(cleanup, 'put_setting', side_effect=lambda db, k, v: self.settings.__setitem__(k, v)),
                   mock.patch.object(cleanup.permissions, 'mcp_grants', side_effect=lambda *args: self.grants),
                   mock.patch.object(cloud, 'workspace_lease', side_effect=lambda *args: contextlib.nullcontext()),
                   mock.patch.object(guard, 'snapshot', return_value={}),
                   mock.patch.object(guard, 'blockers', return_value=[])]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def review(self, paths=None):
        s = cleanup.scan('fixture', self.actor)
        return cleanup.plan('fixture', self.actor, s['scan_id'], paths or ['docs/old.md'])

    def test_scoped_scan_and_duplicates(self):
        s = cleanup.scan('fixture', self.actor)
        self.assertEqual([x['path'] for x in s['files']], ['docs/copy.md', 'docs/old.md'])
        self.assertTrue(all(x['duplicate_in_scan'] for x in s['files']))
        self.assertFalse(s['partial'])
        with self.assertRaises(ValueError):
            cleanup.plan('fixture', self.actor, s['scan_id'], ['outside.txt'])
        with self.assertRaises(ValueError):
            cleanup.scan('fixture', self.actor, '../')

    def test_approval_and_revoked_grant(self):
        plan = self.review()
        with self.assertRaises(ValueError):
            cleanup.remove('fixture', self.actor, plan['plan_id'])
        self.grants.remove('delete_project_files')
        with self.assertRaises(ValueError):
            cleanup.remove('fixture', self.actor, plan['plan_id'], True)
        self.assertTrue((self.workspace / 'docs/old.md').exists())

    def test_stale_batch_preflight_removes_nothing(self):
        plan = self.review(['docs/old.md', 'docs/copy.md'])
        (self.workspace / 'docs/copy.md').write_text('changed')
        with self.assertRaises(ValueError):
            cleanup.remove('fixture', self.actor, plan['plan_id'], True)
        self.assertTrue((self.workspace / 'docs/old.md').exists())
        self.assertEqual(cleanup.history('fixture', self.actor), [])

    def test_regression_guard(self):
        plan = self.review()
        with mock.patch.object(guard, 'blockers', return_value=[{'protected_by': 'fixture'}]):
            with self.assertRaisesRegex(ValueError, 'Regression Guard'):
                cleanup.remove('fixture', self.actor, plan['plan_id'], True)
        self.assertTrue((self.workspace / 'docs/old.md').exists())

    def test_remove_restore_and_history(self):
        plan = self.review(['docs/old.md', 'docs/copy.md'])
        result = cleanup.remove('fixture', self.actor, plan['plan_id'], True)
        self.assertEqual([x['status'] for x in result['files']], ['removed', 'removed'])
        self.assertFalse((self.workspace / 'docs/old.md').exists())
        self.assertTrue(all(x['in_quarantine'] for x in cleanup.history('fixture', self.actor)[0]['files']))
        with self.assertRaises(ValueError):
            cleanup.remove('fixture', self.actor, plan['plan_id'], True)
        cleanup.restore('fixture', self.actor, result['batch_id'], ['docs/old.md', 'docs/copy.md'], True)
        self.assertEqual((self.workspace / 'docs/old.md').read_text(), 'obsolete report')
        self.assertFalse(any(x['in_quarantine'] for x in cleanup.history('fixture', self.actor)[0]['files']))

    def test_restore_no_overwrite(self):
        plan = self.review()
        batch = cleanup.remove('fixture', self.actor, plan['plan_id'], True)
        (self.workspace / 'docs/old.md').write_text('new file')
        with self.assertRaisesRegex(ValueError, 'overwrite'):
            cleanup.restore('fixture', self.actor, batch['batch_id'], ['docs/old.md'], True)
        self.assertEqual((self.workspace / 'docs/old.md').read_text(), 'new file')
        self.assertTrue(cleanup.history('fixture', self.actor)[0]['files'][0]['in_quarantine'])

    def test_symlink_swap_after_scan(self):
        plan = self.review()
        (self.workspace / 'docs/old.md').unlink()
        (self.workspace / 'docs/old.md').symlink_to('../outside.txt')
        with self.assertRaises((OSError, ValueError)):
            cleanup.remove('fixture', self.actor, plan['plan_id'], True)
        self.assertEqual((self.workspace / 'outside.txt').read_text(), 'not authorized')

    def test_scan_limit_reports_partial(self):
        s = cleanup.scan('fixture', self.actor, limit=1)
        self.assertEqual(len(s['files']), 1)
        self.assertTrue(s['partial'])


if __name__ == '__main__':
    unittest.main()
