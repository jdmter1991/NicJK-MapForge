"""Lock tests use temporary files and never launch a game or compiler."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

from mapforge import bench, jobs
from mapforge.quake import batch, gametest


class BenchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.lock = self.root / "bench.lock"

    def test_competing_processes_with_identical_tags_have_one_owner(self):
        code = ("import sys; from mapforge import bench; "
                "print(bench.try_claim(sys.argv[1], 'mapforge-quake', 'same', 0.1) or '')")
        args = [sys.executable, "-B", "-c", code, str(self.lock)]
        workers = [subprocess.Popen(args, stdout=subprocess.PIPE, text=True) for _ in range(3)]
        claims = [p.communicate(timeout=20)[0].strip() for p in workers]
        self.assertTrue(all(p.returncode == 0 for p in workers))
        owners = [claim for claim in claims if claim]
        self.assertEqual(len(owners), 1)
        self.assertEqual(self.lock.read_text().strip(), owners[0])
        bench.release(self.lock, owners[0])
        new = bench.try_claim(self.lock, "mapforge-quake", "same", 0)
        self.assertTrue(new)
        self.assertNotEqual(new, owners[0])
        bench.release(self.lock, owners[0])
        self.assertEqual(self.lock.read_text().strip(), new)
        bench.release(self.lock, new)
        self.assertEqual(self.lock.read_bytes(), b"")

    def test_legacy_same_tag_entry_blocks_acquisition(self):
        self.lock.write_bytes(b"mapforge-quake: running\r\n")
        self.assertIsNone(bench.try_claim(self.lock, "mapforge-quake", "test", 0))
        self.assertEqual(self.lock.read_bytes(), b"mapforge-quake: running\r\n")

    def test_late_writer_keeps_its_line(self):
        def append_other(_):
            with self.lock.open("ab") as f:
                f.write(b"mapforge: another session\r\n")

        with patch.object(bench.time, "sleep", append_other):
            self.assertIsNone(bench.try_claim(self.lock, "mapforge", "test", 1))
        self.assertEqual(self.lock.read_bytes(), b"mapforge: another session\r\n")

    def test_interruption_during_acquisition_releases_claim(self):
        with patch.object(bench.time, "sleep", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                bench.try_claim(self.lock, "mapforge", "test", 1)
        self.assertEqual(self.lock.read_bytes(), b"")

    def test_regular_game_waits_before_sync_and_releases_on_error(self):
        ctx = Mock(cfg={}, job={"options": {"test": True}})
        ctx.p.side_effect = {"ja_home": str(self.root), "bench_lock": str(self.lock)}.get
        self.lock.write_text("mapforge: another session\n")
        with patch.object(jobs.procs, "by_name_prefix", return_value=[]), \
                patch.object(jobs, "_sync_engine", side_effect=jobs.StepError("sync failed")) as sync, \
                patch.object(bench.time, "sleep"):
            def finish_other(_):
                sync.assert_not_called()
                self.lock.write_bytes(b"")
            ctx.sleep.side_effect = finish_other
            with self.assertRaisesRegex(jobs.StepError, "sync failed"):
                jobs.step_test(ctx)
        ctx.sleep.assert_called_once()
        self.assertEqual(self.lock.read_bytes(), b"")

    def test_batch_releases_after_each_failed_build_and_skips_light_jobs(self):
        (self.root / "work/quake/reports").mkdir(parents=True)
        db = {"maps": {k: {"campaign": "custom", "type": "dm"} for k in ("a", "b")}}
        with patch.object(batch, "ROOT", str(self.root)), patch.object(batch.inv, "load", return_value=db), \
                patch.object(batch, "Build", side_effect=RuntimeError("compile failed")), \
                patch.object(batch, "log"), patch.object(gametest, "take_bench", side_effect=["one", "two"]) as take, \
                patch.object(gametest, "lock_remove") as remove:
            with patch.object(sys, "argv", ["batch", "--steps", "compile,lightmaps"]):
                batch.main()
            with patch.object(sys, "argv", ["batch", "--steps", "convert"]):
                batch.main()
            self.assertEqual(take.call_count, 2)
            self.assertEqual(remove.call_args_list, [call("one"), call("two")])
