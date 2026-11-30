import io
import pathlib
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import adm_store as store
import adm_toolchain as toolchain


class NodeToolchainTests(unittest.TestCase):
    def test_rejects_paths_and_links_outside_distribution(self):
        for name, link in (("node/../escape", None), ("node/bin/npm", "../../../escape")):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temp:
                root = pathlib.Path(temp)
                bundle = root / "node.tar.gz"
                with tarfile.open(bundle, "w:gz") as archive:
                    entry = tarfile.TarInfo(name)
                    if link:
                        entry.type = tarfile.SYMTYPE
                        entry.linkname = link
                    archive.addfile(entry, io.BytesIO())
                with self.assertRaises(ValueError):
                    toolchain.extract(bundle, root, "node")
                self.assertFalse((root / "escape").exists())

    def test_installation_selects_only_the_unchanged_project(self):
        with tempfile.TemporaryDirectory() as temp, mock.patch.object(store, "ROOT", pathlib.Path(temp)), \
                mock.patch.object(toolchain, "ROOT", pathlib.Path(temp)), \
                mock.patch.object(toolchain, "target", return_value="linux-x64"):
            with store.database() as db:
                first = store.save_project(db, {"name": "First", "repo": temp})
                other = store.save_project(db, {"name": "Other", "repo": temp})
                version = next(iter(toolchain.RELEASES))
                revision = toolchain.revision(toolchain.config(db, first["id"]))
                with self.assertRaisesRegex(ValueError, "checksum-pinned"):
                    toolchain.request(db, first["id"], {"version": "../../other", "expected_revision": revision})
                options = toolchain.request(db, first["id"], {"version": version, "expected_revision": revision})
                job = {"id": store.queue(db, first, "install_project_node", options), "project": first["id"]}
            runner = mock.Mock(env={"ADM_STORE_PASSWORD": "test-fixture-secret"})
            toolchain.run(runner, pathlib.Path(temp), job, options)
            self.assertNotIn("ADM_STORE_PASSWORD", runner.env)
            with store.database() as db:
                self.assertEqual(store.project_row(db, first["id"])["node_version"], version)
                self.assertEqual(store.project_row(db, other["id"])["node_version"], "")
            with self.assertRaisesRegex(ValueError, "changed"):
                toolchain.run(runner, pathlib.Path(temp), job, options)
            runner.run.assert_called_once()
