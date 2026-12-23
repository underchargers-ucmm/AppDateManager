"""External file manager contract tests; isolated local-policy fixtures and real temp files."""
import contextlib
import os
import pathlib
import tempfile
import unittest
from unittest import mock

import adm_file_manager as fm


class FileManagerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = pathlib.Path(self.tmp.name).resolve()
        self.root = self.home / 'Sites'
        self.root.mkdir()
        (self.root / 'reports').mkdir()
        (self.root / 'reports' / 'old.md').write_text('old report')
        (self.root / 'reports' / 'copy.md').write_text('old report')
        (self.root / 'reports' / 'secret.txt').write_text('password = "fixture"')
        (self.root / 'reports' / 'SESSION_STATE.md').write_text('protected')
        (self.root / 'reports' / 'live.db').write_text('protected')
        (self.root / '.git').mkdir()
        (self.root / '.git' / 'config').write_text('protected')
        (self.home / 'outside.txt').write_text('outside')
        (self.root / 'link').symlink_to(self.home, target_is_directory=True)
        os.link(self.home / 'outside.txt', self.root / 'hard.txt')
        (self.root / 'Library').mkdir()
        (self.root / 'Library' / 'private.txt').write_text('protected')
        self.settings = {}
        self.actor = {'source': 'mcp'}
        self.grants = set(fm.OPS)
        self.db = mock.Mock()
        patches = [mock.patch.object(pathlib.Path, 'home', return_value=self.home),
                   mock.patch.object(fm, 'database', side_effect=lambda: contextlib.nullcontext(self.db)),
                   mock.patch.object(fm, 'project_row', side_effect=lambda db,p: {'id':p} if p in ('fixture','other') else (_ for _ in ()).throw(ValueError('unknown project'))),
                   mock.patch.object(fm, 'setting', side_effect=lambda db,k,default=None: self.settings.get(k,default)),
                   mock.patch.object(fm, 'put_setting', side_effect=lambda db,k,v: self.settings.__setitem__(k,v)),
                   mock.patch.object(fm.permissions, 'mcp_grants', side_effect=lambda *a:self.grants)]
        for patch in patches:
            patch.start(); self.addCleanup(patch.stop)
        self.r = fm.enroll('fixture', str(self.root), 'all', True)['id']

    def scan(self):
        return fm.scan('fixture', self.actor, self.r)

    def plan(self, op='remove', paths=None, **kwargs):
        s = self.scan()
        return fm.new_plan('fixture', self.actor, self.r, op, s['scan_id'], paths or ['reports/old.md'], **kwargs)

    def approve(self, p):
        return fm.approve('fixture', self.r, p['plan_id'], True)

    def execute(self, p, **kwargs):
        return fm.execute('fixture', self.actor, self.r, p['plan_id'], **kwargs)

    def enrolled(self, **changes):
        row = {**self.settings[fm.key('fixture')][self.r], **changes}
        self.settings[fm.key('fixture')] = {self.r: row}
        return row

    def test_enrollment_survives_a_restart_but_not_a_replaced_folder(self):
        # A macOS restart gives the same folder another device number.
        row = self.enrolled(dev=os.stat(self.root).st_dev + 2, born=100.5)
        with mock.patch.object(fm, 'born', return_value=100.5):
            self.assertTrue(fm.browse('fixture', self.actor, self.r)['entries'])
            self.assertIn('old report', fm.read('fixture', self.actor, self.r, 'reports/old.md')['content'])
            self.assertTrue(self.scan()['files'])
        with mock.patch.object(fm, 'born', return_value=200.5), self.assertRaisesRegex(ValueError, 'Enrolled folder changed'):
            fm.browse('fixture', self.actor, self.r)
        self.enrolled(ino=row['ino'] + 1)
        with mock.patch.object(fm, 'born', return_value=100.5), self.assertRaisesRegex(ValueError, 'Enrolled folder changed'):
            fm.browse('fixture', self.actor, self.r)

    def test_removed_file_can_be_restored_after_a_restart(self):
        with mock.patch.object(fm, 'born', return_value=100.5):
            self.enrolled(born=100.5)
            plan = self.plan()
            self.approve(plan)
            batch = self.execute(plan)['batch_id']
            real, moved = fm.cleanup.fingerprint, 2
            self.assertFalse((self.root / 'reports/old.md').exists())
            with mock.patch.object(fm.cleanup, 'fingerprint', side_effect=lambda *a, **k: {**(f := real(*a, **k)), 'device': f['device'] + moved}):
                plan = fm.new_plan('fixture', self.actor, self.r, 'restore', paths=['reports/old.md'], batch_id=batch)
                self.approve(plan)
                self.execute(plan)
        self.assertEqual((self.root / 'reports/old.md').read_text(), 'old report')

    def test_enrollments_from_older_versions_still_need_the_exact_device(self):
        row = self.enrolled(dev=os.stat(self.root).st_dev + 2)
        row.pop('born', None)
        with mock.patch.object(fm, 'born', return_value=100.5, create=True), self.assertRaisesRegex(ValueError, 'Enrolled folder changed'):
            fm.browse('fixture', self.actor, self.r)

    def test_local_enrollment_and_scope(self):
        self.assertEqual(fm.list_roots('fixture',self.actor), [{'id':self.r,'label':'Sites','mode':'all'}])
        for path in ('/', '/etc', str(self.root/'Library'), str(self.root/'link')):
            with self.subTest(path=path), self.assertRaises((ValueError,OSError)):
                fm.enroll('fixture',path,'all',True)
        with self.assertRaises(ValueError): fm.enroll('fixture',str(self.home),'all',False)
        with self.assertRaises(ValueError): fm.scan('other',self.actor,self.r)
        home_id=fm.enroll('fixture',str(self.home),'scan',True)['id']
        self.assertIn(home_id,[r['id'] for r in fm.list_roots('fixture',self.actor)])
        with self.assertRaises(ValueError): fm.read('fixture',self.actor,home_id,'outside.txt')

    def test_scan_duplicate_and_protections(self):
        s=self.scan()
        self.assertEqual([i['path'] for i in s['files']],['reports/copy.md','reports/old.md'])
        self.assertTrue(all(i['duplicate_in_scan'] for i in s['files']))
        self.assertEqual([i['path'] for i in fm.browse('fixture',self.actor,self.r)['entries']],['reports'])
        for p in ('../outside.txt','.git/config','link/outside.txt','reports/live.db','reports/secret.txt','hard.txt'):
            with self.subTest(path=p),self.assertRaises((OSError,ValueError)):
                fm.read('fixture',self.actor,self.r,p)
        self.assertEqual(fm.read('fixture',self.actor,self.r,'reports/old.md')['content'],'old report')

    def test_batch_local_approval_and_single_use(self):
        p=self.plan()
        with self.assertRaisesRegex(ValueError,'local ADM'): self.execute(p)
        self.approve(p)
        receipt=self.execute(p)
        self.assertEqual(receipt['files'][0]['status'],'removed')
        self.assertFalse((self.root/'reports'/'old.md').exists())
        with self.assertRaises(ValueError): self.execute(p)
        self.assertTrue(fm.history('fixture',self.actor,self.r)[0]['files'][0]['in_quarantine'])
        restore=fm.new_plan('fixture',self.actor,self.r,'restore',paths=['reports/old.md'],batch_id=receipt['batch_id'])
        self.approve(restore); self.execute(restore)
        self.assertEqual((self.root/'reports'/'old.md').read_text(),'old report')

    def test_stale_batch_no_partial_mutation(self):
        p=self.plan(paths=['reports/old.md','reports/copy.md'])
        self.approve(p)
        (self.root/'reports'/'copy.md').write_text('changed')
        with self.assertRaises(ValueError): self.execute(p)
        self.assertTrue((self.root/'reports'/'old.md').exists())
        self.assertEqual(fm.history('fixture',self.actor,self.r),[])

    def test_revocation_blocks_approved_plan(self):
        p=self.plan(); self.approve(p)
        self.grants.remove('manage_host_files')
        with self.assertRaises(ValueError): self.execute(p)
        self.assertTrue((self.root/'reports'/'old.md').exists())
        self.grants.add('manage_host_files'); fm.revoke('fixture',self.r,True)
        with self.assertRaises(ValueError): self.execute(p)

    def test_root_replacement_detected(self):
        p=self.plan(); self.approve(p)
        self.root.rename(self.home/'moved')
        self.root.mkdir()
        with self.assertRaises((OSError,ValueError)): self.execute(p)
        self.assertTrue((self.home/'moved'/'reports'/'old.md').exists())

    def test_restore_no_overwrite(self):
        p=self.plan();self.approve(p); b=self.execute(p)
        (self.root/'reports'/'old.md').write_text('new file')
        r=fm.new_plan('fixture',self.actor,self.r,'restore',paths=['reports/old.md'],batch_id=b['batch_id'])
        self.approve(r)
        with self.assertRaisesRegex(ValueError,'overwrite'): self.execute(r)
        self.assertEqual((self.root/'reports'/'old.md').read_text(),'new file')

    def test_move_and_write(self):
        p=self.plan('move',destination='reports/archive.md');self.approve(p)
        self.assertEqual(self.execute(p)['files'][0]['status'],'moved')
        self.assertFalse((self.root/'reports'/'old.md').exists())
        self.assertEqual((self.root/'reports'/'archive.md').read_text(),'old report')
        p=fm.new_plan('fixture',self.actor,self.r,'write',destination='reports/new.md',content='new report')
        self.approve(p); self.execute(p,content='new report')
        self.assertEqual((self.root/'reports'/'new.md').read_text(),'new report')
        p=fm.new_plan('fixture',self.actor,self.r,'write',destination='reports/another.md',content='one')
        self.approve(p)
        with self.assertRaisesRegex(ValueError,'Content changed'): self.execute(p,content='two')
        self.assertFalse((self.root/'reports'/'another.md').exists())

    def test_symlink_swap_after_scan(self):
        p=self.plan(); self.approve(p)
        (self.root/'reports'/'old.md').unlink()
        (self.root/'reports'/'old.md').symlink_to(self.home/'outside.txt')
        with self.assertRaises((OSError,ValueError)): self.execute(p)
        self.assertEqual((self.home/'outside.txt').read_text(),'outside')

    def test_move_conflict_no_overwrite(self):
        p=self.plan('move',destination='reports/copy.md'); self.approve(p)
        with self.assertRaisesRegex(ValueError,'Destination already exists'): self.execute(p)
        self.assertTrue((self.root/'reports'/'old.md').exists())

    def test_bounded_listing(self):
        page=fm.browse('fixture',self.actor,self.r,'reports',limit=1)
        self.assertEqual(len(page['entries']),1)
        self.assertIsNotNone(page['next_cursor'])
        page2=fm.browse('fixture',self.actor,self.r,'reports',after=page['next_cursor'],limit=1)
        self.assertNotEqual(page['entries'][0]['path'],page2['entries'][0]['path'])
        self.assertTrue(fm.scan('fixture',self.actor,self.r,limit=1)['partial'])

if __name__=='__main__': unittest.main()
