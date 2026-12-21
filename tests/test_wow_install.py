"""Exercise the actual packager with a small disposable WoW map."""
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

from mapforge import jobs


class WowInstallTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.output = root / "pk3" / "zz_wow_example.pk3"
        self.install = root / "base" / self.output.name
        self.paths = {"pk3_dir": str(self.output.parent), "pk3_dir_wow": str(self.install.parent)}
        self.ctx = Mock(game=str(root), dir=str(root), mapfile="wow_example")
        self.ctx.name = "wow_example"
        self.ctx.p.side_effect = self.paths.get
        (root / "maps").mkdir()
        (root / "maps/wow_example.bsp").write_bytes(b"map")
        self.ctx.job = {"kind": "wow", "options": {"test": True},
                        "steps": {"test": {"status": "done"}}, "result": {}}
        processes = patch.object(jobs.procs, "by_name_prefix", return_value=[])
        self.running = processes.start()
        self.addCleanup(processes.stop)

    def test_only_a_passed_test_can_replace_an_installed_map(self):
        self.install.parent.mkdir()
        self.install.write_bytes(b"previous")
        # A retry can leave screenshots in the result of a skipped or failed step.
        self.ctx.job["result"]["test"] = {"shots": ["old.jpg"]}
        for state in ("skipped", "failed", "pending", "stopped"):
            with self.subTest(state=state):
                self.ctx.job["steps"]["test"]["status"] = state
                jobs.step_package(self.ctx)
                self.assertTrue(zipfile.is_zipfile(self.output))
                self.assertEqual(self.install.read_bytes(), b"previous")
                self.assertNotIn("installed", self.ctx.job["result"]["package"])
        self.running.assert_not_called()

    def test_passed_map_waits_for_the_game_to_exit(self):
        self.running.side_effect = [[(12, "nicjk")], [], [], []]
        jobs.step_package(self.ctx)
        self.ctx.sleep.assert_called_once_with(15)
        self.assertEqual(self.install.read_bytes(), self.output.read_bytes())
        self.assertEqual(self.ctx.job["result"]["package"]["installed"], str(self.install))

    def test_blank_install_path_and_non_wow_maps_only_package(self):
        for kind, path in (("wow", ""), ("bsp", str(self.install.parent))):
            with self.subTest(kind=kind):
                self.ctx.job["kind"] = kind
                self.paths["pk3_dir_wow"] = path
                jobs.step_package(self.ctx)
                self.assertTrue(zipfile.is_zipfile(self.output))
                self.assertFalse(self.install.exists())
        self.running.assert_not_called()
