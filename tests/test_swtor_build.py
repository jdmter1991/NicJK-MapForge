"""SWTOR maps: steps and their state, packages, the shared lock, the worker process, the game test, the interface.
No game, no compiler, no Studio and none of SWTOR's data: small made-up stand-ins take their places."""
import hashlib
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from unittest.mock import patch

import numpy as np

import swtor_synth as synth
from mapforge import bench, jobs
from mapforge.swtor import api, build, files, gametest, package, studio, swmap

quiet = lambda *a: None
running = gametest.running           # (Case replaces it: a game may well run on the PC that runs the tests)


class Exporter:
    """Stands in for the worker process: gives each mode's answer and writes the files that belong to it."""

    def __init__(self):
        self.calls, self.fail, self.entities, self.bsp_counts = [], {}, [], {}

    def __call__(self, rq, folder, python="", timeout=None, log=print, quiet=False):
        self.calls.append(rq["mode"])
        if self.fail.get(rq["mode"]):
            raise studio.WorkerError(self.fail[rq["mode"]])
        synth.write(os.path.join(folder, rq["mode"] + ".request.json"), json.dumps(rq))
        return getattr(self, rq["mode"])(rq)

    def scan(self, rq):
        return {"area": rq["area"], "rooms": [{"room": "cave", "records": 7, "layers": {"props": 2, "fx": 3}, "points": [[4, 4, 1, "p"]], "kind": "outdoor", "name": "Cave", "group": ""},
                                              {"room": "hall", "records": 1, "layers": {"props": 1}, "points": [[6, 6, 0, "p"]], "kind": "", "name": "hall", "group": ""}],
                "effects": [], "missing_assets": 0}

    def areas(self, rq):
        return {"areas": [{"id": synth.AREA, "name": "Test Hollow", "hint": "", "rooms": 2, "models": 1, "places": [], "art": ""}]}

    def estimate(self, rq):
        return {"estimate": {"ram": 1}}

    def extract(self, rq):
        world = [[1, 0, 0, 4], [0, 1, 0, 1], [0, 0, 1, 4]]
        rows = [{"id": synth.RECORD % 1, "room": "cave", "layer": "props", "use": "used", "path": "/art/test/rock.gr2", "world": world},
                {"id": synth.RECORD % 7, "room": "cave", "layer": "props", "use": "outside", "path": "/art/test/rock.gr2", "world": world}]
        rows += [{"id": synth.RECORD % n, "room": "cave", "layer": "fx", "use": "used", "path": "fx:/engine/fx.fxp", "world": world, "fields": {"fxspecname": f}} for n, f in ((3, "x"), (4, "y"))]
        fx = [{"record": synth.RECORD % 3, "path": synth.FX, "name": "x", "world": world, "in_archives": True, "hidden": False, "respawn": 3, "random": 0, "near": 0, "far": 20},
              {"record": synth.RECORD % 4, "path": synth.FX.replace("mist", "gone"), "name": "y", "world": world, "in_archives": False, "hidden": False, "respawn": 0,
               "random": 0, "near": 0, "far": 0}]
        out = [synth.write(os.path.join(rq["out"], "records.jsonl"), "".join(json.dumps(r) + "\n" for r in rows)), synth.write(os.path.join(rq["out"], "effects.json"), json.dumps(fx))]
        return {"rooms": ["cave"], "records": 2, "use": {"used": 1, "outside": 1}, "layers": {}, "models": 1, "effects": 2, "effect_names": 2, "effects_missing": [], "ids_twice": 0,
                "seconds": 0, "files": out}

    def convert(self, rq):
        name = "swtor_" + rq["name"]
        base = os.path.join(rq["out"], name, "base")
        w = lambda rel, d: synth.write(os.path.join(base, *rel.split("/")), d)
        w("maps/%s.map" % name, synth.map_text(*self.entities))
        w("shaders/%s.shader" % name, "textures/sw/a\n{\n\t{\n\t\tmap textures/sw/a.png\n\t}\n\t{\n\t\tmap textures/stock/wall.jpg\n\t}\n}\n")
        w("textures/sw/a.png", b"png")
        w("scripts/%s.arena" % name, '{\nmap "%s"\nlongname "Test"\n}\n' % name)
        w("textures/sw/a.orig", b"not for the pk3")
        extra = []
        if rq["target"]["name"] == "nicjk":
            w("maps/%s.tfx" % name, b"converted")
            extra = ["maps/%s.tfx" % name]
        at = os.path.join(rq["out"], "placed.json")
        synth.write(at, json.dumps({"centre": [4, 1, 4], "units": 310, "placed": [{"id": synth.RECORD % 1, "model": "/art/test/rock.gr2", "origin": [0, 0, 0],
                                                                                       "axes": [[1, 0, 0], [0, 1, 0], [0, 0, 1]], "stray": False}]}))
        return {"export": {"name": name, "folder": os.path.join(rq["out"], name), "map": os.path.join(base, "maps", name + ".map"), "mdir": None, "tdir": "textures/sw", "edir": None,
                           "sdir": None, "shader": name, "extra_files": extra, "stats": {"effects": 1}, "notes": []},
                "centre": [4, 1, 4], "source_counts": {"spawns": 1, "own_spawns": 0, "place": 1}, "rooms": ["cave"], "doors": 0, "strays": 0, "movers": 0, "placed": at, "spec": {},
                "effects": [{"record": synth.RECORD % 3, "effect": "x", "becomes": "effects/sw/x.efx", "every_ms": 500}], "seconds": 0}

    def compile(self, rq):
        self.lock_text = open(self.lock).read() if getattr(self, "lock", "") else ""
        f = rq["export_result"]["map"][:-4] + ".bsp"
        synth.write(f, synth.bsp(synth.entity("info_player_deathmatch", origin="0 0 32"), models=1, surfaces=2, **self.bsp_counts))
        return {"bsp": f, "seconds": 0, "notes": []}


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.cfg = synth.installation(tmp.name)
        self.lock = self.cfg["bench_lock"]
        self.ex = Exporter()
        self.ex.lock = self.lock
        p = patch.object(studio, "run", self.ex)
        p.start()
        self.addCleanup(p.stop)
        for n in ("clients", "running"):
            p = patch.object(gametest, n, lambda: [])
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(bench.time, "sleep", quiet)        # (a claim looks at the lock again after some seconds)
        p.start()
        self.addCleanup(p.stop)
        synth.write(self.lock, b"")

    def build(self, target="nicjk", options=None, **keys):
        return build.Build(synth.project(**keys), target, self.cfg, quiet, options)

    def result(self, b, passed=True):
        r = {"passed": passed, "problems": [] if passed else ["no bot joined"], "notes": [], "joined": 5, "kills": 1, "shots": ["a"]}
        synth.write(os.path.join(b.out, "test", "result.json"), json.dumps(r))
        return r


class StepTests(Case):
    def test_all_steps_to_the_package_and_nothing_twice(self):
        b = self.build()
        b.run(build.STEPS[:6])
        self.assertEqual(self.ex.calls, ["scan", "extract", "convert", "compile"])
        self.assertEqual({k: v["state"] for k, v in b.status().items()}, dict.fromkeys(build.STEPS[:6], "done") | {"test": "to do", "install": "to do"})
        self.build().run(build.STEPS[:6])
        self.assertEqual(len(self.ex.calls), 4)
        with zipfile.ZipFile(b.pk3()) as z:
            self.assertEqual(sorted(z.namelist()), ["maps/swtor_hollow.bsp", "maps/swtor_hollow.swmap", "maps/swtor_hollow.tfx", "scripts/swtor_hollow.arena", "shaders/swtor_hollow.shader",
                                                    "textures/sw/a.png"])
            r = swmap.read_text(z.read("maps/swtor_hollow.swmap").decode())
        self.assertEqual([(e["path"], e["origin"], e["respawn"], e["far"]) for e in r["effects"]], [(synth.FX, [0, 0, 0], 3, 20)])
        self.assertEqual(r["fallback"], "maps/swtor_hollow.tfx")
        self.assertEqual(b._report("effects")["effects"]["left_out"][0]["why"], "the archives have no such effect")

    def test_a_change_repeats_only_what_depends_on_it(self):
        self.build().run(build.STEPS[:6])
        self.ex.calls.clear()
        b = self.build(doors={"default": "open"})
        self.assertEqual([b.status()[s]["state"] for s in build.STEPS[:6]], ["done", "done", "changed", "changed", "changed", "changed"])
        self.assertEqual(b.valid("convert"), "changed: the doors")
        self.assertEqual(b.valid("compile"), "changed: the conversion")
        b.run(build.STEPS[:6])
        self.assertEqual(self.ex.calls, ["convert", "compile"])
        self.ex.calls.clear()
        synth.write(os.path.join(self.cfg["swtor_assets"], "swtor_test.tor"), b"a patch of the game")
        self.build(doors={"default": "open"}).run(build.STEPS[:6])
        self.assertEqual(self.ex.calls, ["scan", "extract", "convert", "compile"])

    def test_targets_share_the_extract_and_nothing_else(self):
        self.build().run(build.STEPS[:5])
        self.ex.calls.clear()
        b = self.build("base_ja")
        b.run(build.STEPS[:6])
        self.assertEqual(self.ex.calls, ["convert", "compile"])
        with zipfile.ZipFile(b.pk3()) as z:
            self.assertFalse([n for n in z.namelist() if n.endswith((".tfx", ".swmap", ".dds"))])
            self.assertIn("maps/swtor_hollow_bja.bsp", z.namelist())
        with open(os.path.join(b.out, "effects_replaced.json")) as f:
            r = json.load(f)
        self.assertEqual([(x["record"], x["becomes"]) for x in r["replaced"]], [(synth.RECORD % 3, "effects/sw/x.efx")])
        self.assertEqual([(x["record"], x["why"]) for x in r["left_out"]], [(synth.RECORD % 4, "the archives have no such effect")])

    def test_no_converted_effects_when_not_wanted(self):
        b = self.build(legacy_effects=False)
        b.run(build.STEPS[:6])
        with zipfile.ZipFile(b.pk3()) as z:
            self.assertNotIn("maps/swtor_hollow.tfx", z.namelist())
            self.assertEqual(swmap.read_text(z.read("maps/swtor_hollow.swmap").decode())["fallback"], "")

    def test_a_failed_step_is_remembered_and_taken_up_again(self):
        self.ex.fail["convert"] = "out of memory"
        b = self.build()
        with self.assertRaises(build.Failed):
            b.run(build.STEPS[:6])
        s = b.status()
        self.assertEqual((s["extract"]["state"], s["convert"]["state"], s["convert"]["message"]), ("done", "failed", "out of memory"))
        with self.assertRaisesRegex(build.Failed, "compile needs convert"):
            b.run(["compile"])
        self.ex.fail.clear()
        self.ex.calls.clear()
        b.run(build.STEPS[:6])
        self.assertEqual(self.ex.calls, ["convert", "compile"])

    def test_a_lost_or_changed_file_is_noticed(self):
        b = self.build()
        b.run(build.STEPS[:6])
        synth.write(b.pk3(), b"cut")
        self.assertIn("missing or changed", b.valid("package"))
        os.remove(os.path.join(b.export_dir(), "base", "maps", "swtor_hollow.bsp"))
        self.assertIn("missing or changed", b.valid("compile"))

    def test_a_broken_limit_stops_before_the_compile(self):
        self.ex.entities = [synth.entity("target_speaker", origin="0 0 0")] * 900
        b = self.build("base_ja")
        with self.assertRaisesRegex(build.Failed, "not compiled, Base Jedi Academy.*MAX_GENTITIES"):
            b.run(build.STEPS[:6])
        self.assertNotIn("compile", self.ex.calls)
        self.build().run(build.STEPS[:6])
        self.assertIn("compile", self.ex.calls)

    def test_a_limit_that_the_compiled_map_breaks(self):
        self.ex.bsp_counts = {"lightmaps": 300}
        b = self.build("base_ja")
        with self.assertRaisesRegex(build.Failed, "MAX_LIGHTMAPS"):
            b.run(build.STEPS[:6])
        self.assertEqual(b.record("compile")["result"]["counts"]["lightmaps"], 300)

    def test_an_older_export_does_not_get_into_the_package(self):
        b = self.build()
        b.run(build.STEPS[:5])
        synth.write(os.path.join(b.export_dir(), "base", "textures", "sw", "old.png"), b"x")
        b.run(["convert"], force=True)
        self.assertFalse(os.path.exists(os.path.join(b.export_dir(), "base", "textures", "sw", "old.png")))

    def test_output_never_into_a_game(self):
        self.cfg["swtor_out"] = os.path.join(self.root, "ja", "base")
        with self.assertRaises(ValueError):
            self.build()

    def test_effect_tool_fills_the_package(self):
        tools = os.path.join(self.root, "tools")
        synth.effect_tool(tools)
        b = self.build()
        b.run(build.STEPS[:6])
        self.cfg["swtor_fx_tools"] = tools
        b = self.build()
        # (other effect tools need no other export and no other compile)
        self.assertEqual([b.valid(s) for s in ("convert", "effects", "compile", "package")], ["", "changed: NicJK's effect tools", "", "changed: the effects"])
        self.ex.calls.clear()
        b.run(build.STEPS[:6])
        self.assertEqual(self.ex.calls, [])
        with zipfile.ZipFile(b.pk3()) as z:
            self.assertEqual([n for n in sorted(z.namelist()) if "swtorfx" in n], ["swtorfx/0123456789abcdef.prt", "swtorfx/%s.swfx" % swmap.key_of(synth.FX), "swtorfx/swtor_hollow.index", "swtorfx/swtor_hollow.json"])
            self.assertEqual(z.read("swtorfx/swtor_hollow.index").decode(), synth.FX)
        synth.write(os.path.join(tools, "swtorfx", "pack.py"), "print('no such effect')\nraise SystemExit(1)\n")
        with self.assertRaisesRegex(build.Failed, "no such effect"):
            self.build().run(["effects"])

    def test_projects_of_one_area_share_its_index(self):
        scan = self.ex.scan
        self.ex.scan = lambda rq: dict(scan(rq), seconds=10.0 ** len(self.ex.calls))
        a, b = self.build(), self.build(id="other")
        a.run(build.STEPS[:3])
        b.run(["scan", "extract"])
        self.assertEqual(self.ex.calls, ["scan", "extract", "convert", "extract"])
        b.run(["scan"], force=True)
        self.assertEqual(self.ex.calls[-1], "scan")
        self.assertEqual([a.status()[s]["state"] for s in build.STEPS[:3]], ["done"] * 3)

    def test_a_step_that_is_forced_repeats_what_follows(self):
        """The new .bsp of a forced compile has to reach the pk3, though its input and even its size are the same."""
        b = self.build()
        b.run(build.STEPS[:6])
        with patch.object(gametest, "run", lambda *a, **k: self.result(b)):
            b.run(["test"])
        for step, after in (("compile", ("package", "test")), ("convert", ("compile", "package", "test"))):
            b.run([step], force=True)
            self.assertEqual({k: b.status()[k]["state"] for k in after}, dict.fromkeys(after, "changed"))
            with self.assertRaisesRegex(build.Failed, "needs"):
                b.run(["install"])
            with patch.object(gametest, "run", lambda *a, **k: self.result(b)):
                b.run(build.STEPS[:7])

    def test_a_fault_in_the_program_is_a_failed_step(self):
        self.ex.convert = lambda rq: {}["missing"]
        b, said = self.build(), []
        b.log = said.append
        with self.assertRaisesRegex(build.Failed, "convert: KeyError: 'missing'"):
            b.run(build.STEPS[:3])
        self.assertEqual((b.status()["convert"]["state"], b.status()["convert"]["message"]), ("failed", "KeyError: 'missing'"))
        self.assertTrue(any("Traceback" in x for x in said))

    def test_no_routes_is_no_lost_compile(self):
        b = self.build("base_ja", bots=4)
        for n, routes in enumerate((lambda *a, **k: 1 / 0, None)):
            with patch.object(build.nav, "bsp_triangles", lambda p: [1] if routes else []), patch.object(build.nav, "routes", routes):
                b.run(build.STEPS[:6], force=n > 0)
            s = b.status()
            self.assertEqual((s["compile"]["state"], s["package"]["state"]), ("done", "done"))
            self.assertIn("NO BOT ROUTES: " + ("ZeroDivisionError" if routes else "the map has no floor"), s["compile"]["message"])

    def test_a_file_that_is_open_elsewhere_is_waited_for(self):
        """Windows refuses to replace a file while an editor or the interface reads it."""
        b = self.build()
        b.run(["scan"])
        if os.name != "nt":
            return
        h = open(b.state_file, "rb")
        t = threading.Timer(0.4, h.close)
        t.start()
        try:
            b.run(["extract"])
        finally:
            t.join()
        self.assertEqual(b.status()["extract"]["state"], "done")
        with open(b.state_file, "rb"), self.assertRaises(PermissionError):
            files.write_json(b.state_file, {}, wait=0.2)
        self.assertEqual(b.status()["extract"]["state"], "done")
        self.assertEqual([n for n in os.listdir(b.work) if n.endswith(".tmp")], [])


class LockTests(Case):
    def test_a_held_lock_stops_the_compile_and_stays(self):
        synth.write(self.lock, b"somebody: else\r\n")
        b = self.build()
        with self.assertRaisesRegex(build.Failed, "bench.lock is held"):
            b.run(build.STEPS[:6])
        self.assertNotIn("compile", self.ex.calls)
        self.assertEqual(open(self.lock, "rb").read(), b"somebody: else\r\n")
        self.assertEqual(b.status()["convert"]["state"], "done")

    def test_the_lock_is_held_for_the_compile_only(self):
        self.build().run(build.STEPS[:6])
        self.assertIn("test: compile swtor_hollow", self.ex.lock_text)
        self.assertEqual(open(self.lock).read(), "")

    def test_the_lock_is_given_back_after_a_failure(self):
        self.ex.fail["compile"] = "crashed"
        with self.assertRaises(build.Failed):
            self.build().run(build.STEPS[:6])
        self.assertEqual(open(self.lock).read(), "")

    def test_a_line_of_a_stopped_run_is_taken_out(self):
        b = self.build()
        mine = bench.try_claim(self.lock, "test", "compile", 0)
        with open(self.lock, "ab") as f:
            f.write(b"other: line\r\n")
        synth.write(os.path.join(b.work, "claim.json"), json.dumps({"line": mine, "pid": 999999999}))
        self.assertTrue(build.drop_claim(b.work, self.lock))
        self.assertEqual(open(self.lock).read().strip(), "other: line")
        self.assertFalse(build.drop_claim(b.work, self.lock))

    def test_the_line_is_noted_before_it_is_in_the_lock(self):
        """A run that is ended while it waits for others to object leaves its line in the lock: the note says whose it was."""
        b, seen = self.build(), []

        def ended(seconds):                             # (the pause after the line is written)
            seen.append((open(self.lock).read().strip(), json.load(open(os.path.join(b.work, "claim.json")))["line"]))
            raise KeyboardInterrupt
        with patch.object(bench.time, "sleep", ended), self.assertRaises(KeyboardInterrupt), b.bench("compile", False):
            pass
        self.assertTrue(seen[0][0])
        self.assertEqual(*seen[0])
        self.assertEqual((open(self.lock).read(), os.path.exists(os.path.join(b.work, "claim.json"))), ("", False))
        synth.write(self.lock, b"somebody: else\n")
        with self.assertRaises(build.Failed), b.bench("compile", False):
            pass
        self.assertFalse(os.path.exists(os.path.join(b.work, "claim.json")))

    def test_a_number_of_a_process_that_is_given_again(self):
        b = self.build()
        mine = bench.try_claim(self.lock, "test", "compile", 0)
        other = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
        try:
            self.assertTrue(build.alive({"pid": other.pid}))
            if os.name == "nt":                          # (this process, but as one that started an hour before)
                self.assertFalse(build.alive({"pid": other.pid, "born": build.procs.start_time(other.pid) - 3600}))
                synth.write(os.path.join(b.work, "claim.json"), json.dumps({"line": mine, "pid": other.pid, "born": 1.0}))
                self.assertTrue(build.drop_claim(b.work, self.lock))
                self.assertEqual(open(self.lock).read(), "")
        finally:
            other.communicate(b"\n")

    def test_a_run_that_was_ended_does_not_run_for_ever(self):
        b = self.build()
        b.run(["scan"])
        b._save("extract", status="running", inputs="", started=1, pid=999999999, born=1.0)
        self.assertEqual(b.status()["extract"]["state"], "interrupted")
        project = synth.project()
        self.assertEqual(api._brief(self.cfg, project)["targets"]["nicjk"]["extract"], "interrupted")
        b._save("extract", status="running", inputs="", started=1, **build.this_process())
        self.assertEqual(b.status()["extract"]["state"], "running")
        b.run(["extract"])
        self.assertEqual(b.status()["extract"]["state"], "done")

    def test_one_run_of_a_project_at_a_time(self):
        b = self.build()
        os.makedirs(b.work)
        code = "import sys\nfrom mapforge.swtor import files\nh = open(sys.argv[1], 'a+')\nprint(files.try_lock(h), flush=True)\ninput()\n"
        other = subprocess.Popen([sys.executable, "-B", "-c", code, os.path.join(b.work, "run.lock")], stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=build.studio.ROOT)
        try:
            self.assertEqual(other.stdout.readline().strip(), b"True")
            with self.assertRaisesRegex(build.Failed, "another run of the project hollow"):
                b.run(["scan"])
            self.assertEqual(self.ex.calls, [])
        finally:
            other.kill()                                 # (ended from outside: the system gives the lock back)
            other.communicate()
        b.run(["scan"])
        self.assertEqual(self.ex.calls, ["scan"])

    def test_the_line_of_a_running_build_stays(self):
        b = self.build()
        mine = bench.try_claim(self.lock, "test", "compile", 0)
        other = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
        try:
            synth.write(os.path.join(b.work, "claim.json"), json.dumps({"line": mine, "pid": other.pid}))
            self.assertFalse(build.drop_claim(b.work, self.lock))
            self.assertEqual(open(self.lock).read().strip(), mine)
        finally:
            other.communicate(b"\n")
        self.assertTrue(build.drop_claim(b.work, self.lock))
        self.assertEqual(open(self.lock).read(), "")


class InstallTests(Case):
    def setUp(self):
        super().setUp()
        self.b = self.build()
        self.b.run(build.STEPS[:6])
        self.to = self.cfg["swtor_install"] = os.path.join(self.root, "installed")

    def test_only_a_tested_map(self):
        with self.assertRaisesRegex(build.Failed, "install needs test"):
            self.b.run(["install"])
        with patch.object(gametest, "run", lambda *a, **k: self.result(self.b, False)), self.assertRaisesRegex(build.Failed, "no bot joined"):
            self.b.run(["test"])
        with self.assertRaisesRegex(build.Failed, "install needs test"):
            self.b.run(["install"])
        self.assertFalse(os.path.exists(self.to))
        with patch.object(gametest, "run", lambda *a, **k: self.result(self.b)):
            self.b.run(["test"])
        self.b.run(["install"])
        self.assertEqual(os.listdir(self.to), ["zz_swtor_hollow.pk3"])

    def test_only_the_pk3_that_was_tested(self):
        with patch.object(gametest, "run", lambda *a, **k: self.result(self.b)):
            self.b.run(["test"])
        with open(self.b.pk3(), "r+b") as f:                 # (another file of the same size)
            f.write(b"X")
        with self.assertRaisesRegex(build.Failed, "not the one that was tested"):
            self.b.run(["install"])
        self.assertFalse(os.path.exists(self.to))

    def test_not_by_default_not_without_a_folder_not_beside_a_game(self):
        self.assertNotIn("install", build.USUAL)
        with patch.object(gametest, "run", lambda *a, **k: self.result(self.b)):
            self.b.run(["test"])
        # (a dedicated server has the pk3 files of its folder open as well)
        for n in ("jamp.exe", "nicjkded.x86_64.exe"):
            with patch.object(gametest.procs, "processes", lambda: [(1, 0, "explorer.exe"), (2, 0, n)]):
                busy = running()
            self.assertEqual(busy, [(2, n)])
            with patch.object(gametest, "running", lambda: busy), self.assertRaisesRegex(build.Failed, "is running .%s" % n):
                self.b.run(["install"])
        self.cfg["swtor_install"] = ""
        with self.assertRaisesRegex(build.Failed, "no folder"):
            self.build().run(["install"])


class PackageTests(Case):
    def setUp(self):
        super().setUp()
        self.b = self.build()
        self.b.run(build.STEPS[:6])
        self.base = os.path.join(self.b.export_dir(), "base")

    def test_the_same_files_give_the_same_pk3(self):
        one = package.sha(self.b.pk3())
        os.utime(os.path.join(self.base, "textures", "sw", "a.png"), (1, 1))
        self.b.run(["package"], force=True)
        self.assertEqual(one, package.sha(self.b.pk3()))
        with open(self.b.pk3()[:-4] + ".json") as f:
            m = json.load(f)
        self.assertEqual((m["sha256"], len(m["files"])), (one, 6))
        self.assertIn("Mauii", " ".join(m["made_with"]))

    def test_what_is_missing_or_does_not_belong_is_found(self):
        stock = package.stock_files(self.cfg["swtor_base_game"])
        bsp = "maps/swtor_hollow.bsp"
        files = [bsp, "shaders/swtor_hollow.shader"]
        bad = package.check(files, self.base, "nicjk", stock, bsp)
        self.assertEqual(bad, ["image textures/sw/a.png is missing (named by textures/sw/a)"])
        files.append("textures/sw/a.png")
        self.assertEqual(package.check(files, self.base, "nicjk", stock, bsp), [])
        self.assertIn("not compiled", package.check(files[1:], self.base, "nicjk", stock, bsp)[0])
        self.assertIn("NicJK only", " ".join(package.check(files + ["maps/swtor_hollow.swmap"], self.base, "base_ja", stock, bsp)))
        out = synth.write(os.path.join(self.root, "secret.txt"), b"x")
        for n in ("../../../../../secret.txt", out, out.replace("\\", "/"), "maps/../../x", "maps\\x.bsp", "/x", "maps//x", ""):
            with self.subTest(n):
                bad = package.check([*files, n], self.base, "nicjk", stock, bsp)
                self.assertEqual((len(bad), "leads out" in bad[0]), (1, True))
        synth.write(os.path.join(self.base, "scripts", "x.arena"), "map C:\\Users\\somebody\\x")
        self.assertIn("names a folder of this PC", " ".join(package.check(files + ["scripts/x.arena"], self.base, "nicjk", stock, bsp)))
        synth.write(os.path.join(self.base, *bsp.split("/")), synth.bsp(synth.entity("func_static", model2="models/sw/gone.md3") + synth.entity("fx_runner", fxFile="sw/gone") +
                                                                       synth.entity("target_speaker", noise="sound/sw/gone.wav") + synth.entity("func_static", model2="models/stock/box.md3")))
        self.assertEqual([k for k, _, _ in package.closure(files, self.base, stock, bsp)], ["effect", "model", "sound"])

    def test_stains_of_the_cooked_world(self):
        """Put right in the package, not in the export; the check of the finished file sees the corrected ones."""
        dirt = "textures/sw/dirt%s\n{\n\t{\n\t\tmap textures/sw/a.png\n%s\t}\n}\n"
        blend = "\t\tblendFunc GL_DST_COLOR GL_ZERO\n\t\trgbGen identity\n"
        shader, tw = os.path.join(self.base, "shaders", "swtor_hollow.shader"), os.path.join(self.base, "maps", "swtor_hollow.tworld")
        with open(shader, "ab") as f:
            f.write((dirt % ("", blend) + dirt % ("_tw", "\t\trgbGen lightingDiffuse\n")).encode())
        world = b"TWLD" + struct.pack("<2I", 2, 1) + bytes(100) + b"textures/sw/dirt_tw".ljust(64, b"\0") + struct.pack("<3fI", 1, 1, 1, 0)
        synth.write(tw, world)
        res = dict(self.b._convert_result()["export"])
        names = package.wanted(res, self.base, "nicjk")
        self.assertIn("maps/swtor_hollow.tworld", names)
        got = self.b._stains(names, self.base)
        self.assertEqual(sorted(got), ["maps/swtor_hollow.tworld", "shaders/swtor_hollow.shader"])
        self.assertEqual(struct.unpack_from("<I", got["maps/swtor_hollow.tworld"], 188)[0], 33)
        pk3 = os.path.join(self.root, "x.pk3")
        man = package.write(names, self.base, pk3, {}, quiet, got)
        with zipfile.ZipFile(pk3) as z:
            self.assertEqual(z.read("shaders/swtor_hollow.shader").count(b"GL_DST_COLOR"), 2)
            self.assertEqual(z.read("maps/swtor_hollow.tworld"), got["maps/swtor_hollow.tworld"])
        self.assertEqual([f["sha256"] for f in man["files"] if f["path"].endswith(".tworld")], [hashlib.sha256(got["maps/swtor_hollow.tworld"]).hexdigest()])
        with open(tw, "rb") as f:
            self.assertEqual(f.read(), world)
        self.assertEqual(self.build("base_ja")._stains(names, self.base), {})
        synth.write(tw, b"nothing" * 40)
        with self.assertRaises(build.Failed):
            self.b._stains(names, self.base)

    def test_particles_are_no_portals(self):
        """The map compiler's portal file and the native effects' particles have the same ending."""
        for n, t in (("maps/swtor_hollow.prt", "PRT1"), ("swtorfx/0123456789abcdef.prt", "x"), ("swtorfx/aaaaaaaaaaaaaaaa.swfx", 'swfx 2 1\nf _fxResourceName "\\\\art\\\\p.prt"\n'),
                     ("swtorfx/swtor_hollow.json", '{"files": ["swtorfx/0123456789abcdef.prt", "swtorfx/aaaaaaaaaaaaaaaa.swfx", "ext_data/swtorfx.cfg"]}')):
            synth.write(os.path.join(self.base, *n.split("/")), t)
        fx = ["swtorfx/" + n for n in ("0123456789abcdef.prt", "aaaaaaaaaaaaaaaa.swfx", "swtor_hollow.json")]
        res = {"name": "swtor_hollow", "shader": "swtor_hollow", "extra_files": fx}
        self.assertEqual([n for n in package.wanted(res, self.base, "nicjk") if n.endswith((".prt", ".swfx"))], fx[:2])
        self.assertEqual([n for n in package.wanted(res, self.base, "base_ja") if n.endswith((".prt", ".swfx"))], [])
        self.assertEqual(package.closure(fx, self.base, set()), [])
        self.assertEqual(package.closure(fx[1:], self.base, set()), [("effect file", fx[0], fx[2]), ("particle", "\\\\art\\\\p.prt", fx[1])])


class WorkerTests(unittest.TestCase):
    """The worker as a real process, on a made-up Studio."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name

    def test_areas_scan_and_extract(self):
        cfg = synth.installation(self.root)
        areas = build.list_areas(cfg, quiet)
        self.assertEqual([a["name"] for a in areas], ["Test Hollow"])
        # (the Studio must be told where to export to: without that it takes the installed game)
        self.assertEqual(os.path.normcase(areas[0]["hint"]), os.path.normcase(cfg["swtor_out"]))
        b = build.Build(synth.project(region={"rooms": ["cave"], "box": [0, 0, 16, 16]}), "nicjk", cfg, quiet)
        b.run(["scan", "extract"])
        with open(b.index_file(), encoding="utf-8") as f:
            index = json.load(f)
        self.assertEqual([(r["room"], r["records"], r["layers"]) for r in index["rooms"]], [("cave", 7, {"props": 2, "fx": 3, "helpers": 1, "diagnostic": 1}), ("hall", 1, {"props": 1})])
        self.assertEqual([(e["path"], e["uses"], e["in_archives"]) for e in index["effects"]], [("/art/fx/fxspec/env_gone.fxspec", 1, False), (synth.FX, 2, True)])
        with open(os.path.join(b.work, "extract", "records.jsonl"), encoding="utf-8") as f:
            rows = [json.loads(x) for x in f]
        self.assertEqual([r["use"] for r in rows], ["used", "used", "used", "used", "outside", "not converted", "not converted"])
        self.assertEqual([round(rows[1]["world"][i][3], 3) for i in range(3)], [4, 1, 3])
        with open(os.path.join(b.work, "extract", "effects.json"), encoding="utf-8") as f:
            fx = json.load(f)
        self.assertEqual([(e["record"], e["respawn"], e["far"], e["in_archives"]) for e in fx], [(synth.RECORD % 3, 3, 20, True), (synth.RECORD % 4, 0, 0, False)])
        self.assertFalse([dp for dp, dn, fn in os.walk(cfg["swtor_studio"]) if "__pycache__" in dn])

    def test_its_error_is_told(self):
        cfg = synth.installation(self.root, broken=True)
        with self.assertRaisesRegex(studio.WorkerError, "the archives are damaged"):
            build.list_areas(cfg, quiet)
        with self.assertRaisesRegex(build.Failed, "not set"):
            build.list_areas(dict(cfg, swtor_assets=""), quiet)
        cfg = synth.installation(self.root)
        with self.assertRaisesRegex(build.Failed, "no such room"):
            build.Build(synth.project(region={"rooms": ["cellar"]}), "nicjk", cfg, quiet).run(["scan", "extract"])


class ConvertTests(unittest.TestCase):
    """Convert, compile and package with the real worker process on the made-up Studio."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.log = []

    def make(self, target="nicjk", steps=build.STEPS[:4], world=None, **keys):
        cfg = dict(synth.installation(self.root, synth.full_world, **(world or {})), bench_lock="")
        b = build.Build(synth.project(**{"region": {"rooms": ["cave"], "box": [0, 0, 16, 16]}, **keys}), target, cfg, self.log.append)
        b.run(steps)
        return b, dict(b._report("convert"), effects=b._report("effects").get("effects"))

    def test_nicjk_from_the_records_to_the_pk3(self):
        b, c = self.make(steps=build.STEPS[:6])
        cmp_ = c["compare"]
        # (the made-up Studio works out its own coordinates: the two have to agree, axes and all)
        self.assertEqual((cmp_["agrees"], cmp_["models_wanted"], cmp_["models_placed"]), (True, 6, 6))
        self.assertLess(cmp_["largest_origin_difference"], 0.01)
        self.assertEqual((cmp_["tworld"]["instances"], cmp_["tworld"]["placements"], cmp_["tworld"]["found"]), (3, 6, 3))
        self.assertEqual(dict(cmp_["tworld"]["not_found"]), {"crate.gr2": 1, "door.gr2": 1, "gone.gr2": 1})
        s = c["spec"]
        self.assertEqual((s["section"], s["cooked"], s["editable"], s["model_brushes"], s["install"], s["obj_y_up"], s["room"]), ([0, 0, 16, 16], True, True, False, False, True, "cave"))
        with zipfile.ZipFile(b.pk3()) as z:
            r = swmap.read_text(z.read("maps/swtor_hollow.swmap").decode())
            self.assertTrue({"maps/swtor_hollow.bsp", "maps/swtor_hollow.tworld", "maps/swtor_hollow.tfx"} <= set(z.namelist()))
        self.assertEqual([e["record"][-2:] for e in r["effects"]], ["03", "05", "06", "08", "0a", "0b"])
        self.assertEqual([(x["record"][-2:], x["why"]) for x in c["effects"]["left_out"]], [("15", "the record names no effect"), ("04", "the archives have no such effect"), ("07", "hidden in the source")])
        self.assertEqual([x["record"][-2:] for x in c["effects"]["bent"]], ["03"])
        # (record 10 stands where record 9 does, and its effect plays where the exporter's own conversion of it plays)
        with open(os.path.join(b.out, "placed.json")) as f:
            rock = next(x for x in json.load(f)["placed"] if x["id"] == synth.RECORD % 9)
        np.testing.assert_allclose(r["effects"][4]["origin"], rock["origin"], atol=0.01)
        self.assertEqual({x["record"][-2:]: x["why"][:20] for x in c["effects"]["legacy"]["left_out"]},
                         {"04": "the archives have no", "06": "the same effect play", "07": "hidden in the source", "08": "the exporter could n", "15": "the record names no "})

    def test_what_is_not_in_the_map_is_told(self):
        b, c = self.make(world={"quirks": {"door": True}})
        got = {x["what"]: (x["count"], x["why"]) for x in c["losses"]}
        self.assertEqual(set(got), {"doors, lifts and breakables", "sounds (Play_bang)", "models"})
        self.assertIn("a door without a frame", got["doors, lifts and breakables"][1])
        self.assertEqual((got["sounds (Play_bang)"][0], got["models"][0]), (1, 1))
        self.assertEqual(next(x["records"] for x in c["losses"] if x["count"] and "sounds" in x["what"]), [synth.RECORD % 15])
        self.assertIn("not in the map: doors, lifts and breakables, 1 sounds (Play_bang), 1 models", b.status()["convert"]["message"])
        self.assertEqual(len([x for x in self.log if x.startswith("NOT IN THE MAP")]), 3)
        self.assertIn("NOTE of the exporter: 1 of 9 textures will not show", self.log)
        self.assertEqual(api.report(b.cfg, self.saved(b), "nicjk")["convert"]["losses"], c["losses"])

    def saved(self, b):
        api.post("project", {"project": dict(b.p)}, None, None, b.cfg)
        return b.p["id"]

    def test_sounds_that_the_exporter_fails_at(self):
        _, c = self.make(world={"quirks": {"sound": True}})
        got = {x["what"]: x["why"] for x in c["losses"]}
        self.assertIn("no codec", got["the sounds"])
        self.assertIn("stopped in the sounds", got["sounds (Play_bang, Play_hum_lp)"])

    def fates(self, c, b):
        with open(os.path.join(b.out, "effects_replaced.json")) as f:
            r = json.load(f)
        self.assertEqual(len(r["replaced"]) + len(r["left_out"]), 9)
        self.assertEqual(c["effects"]["replaced"], len(r["replaced"]))
        self.assertEqual(r["emitters"], len(r["replaced"]))
        return {x["record"][-2:]: x["becomes"] or x["why"] for x in r["replaced"] + r["left_out"]}

    def test_base_ja_says_what_became_of_every_effect(self):
        b, c = self.make("base_ja", build.STEPS[:6])
        mist, fire = ("effects/sw_hollow_bja/env_test_%s.efx" % x for x in ("mist", "fire"))
        self.assertEqual(self.fates(c, b), {"03": mist, "04": "the archives have no such effect", "05": mist, "06": "the same effect plays 31 units beside it: one stands for both",
                                            "07": "hidden in the source", "08": "the exporter could not convert it", "0a": mist, "0b": fire, "15": "the record names no effect"})
        with zipfile.ZipFile(b.pk3()) as z:
            self.assertTrue({mist, fire} <= set(z.namelist()))
        # (a breakable is unknown to the original game: it stays a model)
        self.assertEqual((c["export"]["stats"]["doors"], c["export"]["stats"]["breakables"], c["export"]["stats"]["placed"]), (1, 0, 4))

    def test_base_ja_effects_again_after_the_compile(self):
        """The compiler leaves its portals in maps/<name>.prt. Particles of NicJK have the same ending."""
        b, c = self.make("base_ja", build.STEPS[:6])
        maps = os.path.dirname(c["export"]["map"])
        with open(c["export"]["map"][:-4] + ".prt", "w") as f:
            f.write("PRT1\n0\n0\n0\n")
        b.run(["effects", "package"], force=True)
        self.assertEqual((b.status()["effects"]["state"], b.status()["package"]["state"]), ("done", "done"))
        with zipfile.ZipFile(b.pk3()) as z:
            self.assertEqual([n for n in z.namelist() if n.endswith(".prt")], [])
        os.makedirs(os.path.join(maps, "..", "swtorfx"))
        with open(os.path.join(maps, "..", "swtorfx", "a.prt"), "w") as f:
            f.write("x")
        with self.assertRaisesRegex(build.Failed, "only NicJK reads.*swtorfx/a.prt"):
            b.run(["effects"], force=True)

    def test_base_ja_limits_of_the_effects(self):
        b, c = self.make("base_ja", overrides={"base_ja": {"fx_files_max": 1}})
        self.assertIn("too many different effects", self.fates(c, b)["0b"])
        b, c = self.make("base_ja", overrides={"base_ja": {"fx_max": 2}})
        self.assertEqual([k for k, v in self.fates(c, b).items() if "number of emitters" in v], ["0a", "0b"])
        b, c = self.make("base_ja", overrides={"base_ja": {"fx_max": 0}})
        self.assertEqual({v for k, v in self.fates(c, b).items() if k in ("03", "05", "06", "08", "0a", "0b")}, {"effects are switched off for this target"})

    def test_only_what_is_excluded_goes(self):
        """Record 10 is an effect that stands exactly where the rock 9 does; 2 hangs on 1."""
        out = [synth.RECORD % n for n in (9, 14, 17, 1)]
        for target in ("nicjk", "base_ja"):
            b, c = self.make(target, excluded=out)
            self.assertEqual((c["compare"]["models_wanted"], c["compare"]["models_placed"], c["compare"]["agrees"]), (4, 4, True))
            self.assertEqual((c["source_counts"]["lights"], c["source_counts"]["sounds"]), (0, 1))
            if target == "nicjk":
                self.assertIn("0a", [e["record"][-2:] for e in swmap.read(os.path.join(b.export_dir(), "base", "maps", "swtor_hollow.swmap"))["effects"]])
            else:
                self.assertTrue(self.fates(c, b)["0a"].endswith("env_test_mist.efx"))
        b, c = self.make("base_ja", excluded=[synth.RECORD % 10])
        with open(os.path.join(b.out, "effects_replaced.json")) as f:
            self.assertNotIn(synth.RECORD % 10, f.read())
        self.assertEqual(c["compare"]["models_placed"], 6)

    def test_layers_doors_and_starts(self):
        _, c = self.make(layers={"props": True, "fx": False, "audio": False, "lights": False, "movers": False, "spawns": False}, spawns=[[8, 0.5, 8, 90]])
        self.assertEqual([c["source_counts"][k] for k in ("effects", "sounds", "lights", "spawns", "own_spawns", "place")], [0, 0, 0, 0, 1, 6])
        self.assertEqual((c["export"]["stats"]["placed"], c["export"]["stats"]["spawns"], c["losses"][0]["what"]), (5, 1, "models"))
        with open(c["export"]["map"]) as f:
            self.assertIn('"angle" "90"', f.read())

    def test_strays_are_the_exporters_own(self):
        _, c = self.make(region={"rooms": ["*"]})
        self.assertEqual((c["strays"], c["compare"]["lost"], c["compare"]["agrees"]), (1, {"far from the rest (left out)": 1}, True))
        self.assertEqual(c["compare"]["lost_records"], {"far from the rest (left out)": [synth.RECORD % 19]})

    def test_a_studio_that_converts_coordinates_in_another_way(self):
        with self.assertRaisesRegex(build.Failed, "converts coordinates in another way"):
            self.make(world={"quirks": {"scale": 100}})

    def test_nothing_left(self):
        with self.assertRaisesRegex(build.Failed, "Nothing in it"):
            self.make(layers={"props": False})


GAME = """import os, sys, time
mode, write, name = sys.argv[1:4]
if mode == "hang":
    time.sleep(60)
os.makedirs(os.path.join(write, "screenshots"), exist_ok=True)
from PIL import Image
for i in range(2):
    im = Image.new("RGB", (64, 36), (10, 10, 10))
    if mode != "black":
        im.paste((200, 90, 0), (0, 0, 30, 20))
    im.save(os.path.join(write, "screenshots", "s%d.png" % i))
open(os.path.join(write, "qconsole.log"), "w").write("Server: %s\\n%s\\n" % ("mp/ffa1" if mode == "elsewhere" else name, "G_Spawn: no free entities" if mode == "full" else "WARNING: Couldn't find image x"))
open(os.path.join(write, "games.log"), "w").write("0:00 ClientBegin: 0\\n0:01 ClientBegin: 1\\n0:05 Kill: 0 1 2\\n")
"""


class GameTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.game = synth.write(os.path.join(self.root, "game.py"), GAME)
        self.pk3 = synth.write(os.path.join(self.root, "zz_a.pk3"), b"x")
        os.makedirs(os.path.join(self.root, "engine"))

    def run_game(self, mode, limit=60):
        home = os.path.join(self.root, "home")
        return gametest.run(self.pk3, "swtor_a", "nicjk", os.path.join(self.root, "engine"), "", home, os.path.join(self.root, "out"), [([0, 0, 0], 0)], 4, 10, quiet,
                            cmd=[sys.executable, "-B", self.game, mode, os.path.join(home, "nicjk"), "swtor_a"], limit=limit)

    def test_a_good_run_passes(self):
        r = self.run_game("good")
        self.assertEqual((r["passed"], r["problems"], r["joined"], r["kills"], len(r["shots"])), (True, [], 2, 1, 2))
        self.assertEqual(len(r["notes"]), 1)

    def test_bad_runs_say_why(self):
        self.assertIn("G_Spawn", self.run_game("full")["problems"][0])
        self.assertIn("one colour", self.run_game("black")["problems"][0])
        self.assertEqual(self.run_game("elsewhere")["problems"], ["the log does not show that the map was loaded"])
        r = self.run_game("hang", limit=2)
        self.assertFalse(r["passed"])
        self.assertIn("was stopped", r["problems"][0])

    def test_a_strange_folder_is_not_emptied(self):
        f = synth.write(os.path.join(self.root, "home", "mine.txt"), b"x")
        with self.assertRaises(ValueError):
            self.run_game("good")
        self.assertTrue(os.path.isfile(f))

    def test_command_uses_clean_folders(self):
        a = gametest.command("jamp.exe", "H", "J", "", "base_ja", "swtor_a", 4, 29197)
        self.assertNotIn("fs_game", a)
        self.assertEqual(a[a.index("fs_homepath") + 1], "H")
        a = gametest.command("nicjk.exe", "H", "J", "nicjk", "nicjk", "swtor_a", 4, 29197)
        self.assertEqual(a[a.index("fs_game") + 1], "nicjk")
        self.assertEqual(a[a.index("s_volume") + 1], "0")


class QueueTests(Case):
    def ctx(self, **options):
        job = {"id": "j", "kind": "swtor", "map": {"project": "hollow", "target": "nicjk", "name": "swtor_hollow", "title": "Test"}, "options": dict(jobs.DEFAULT_OPTIONS, **options), "result": {}}
        runs = []

        class Ctx:
            cfg = self.cfg
            log = staticmethod(quiet)
            p = staticmethod(lambda k: self.cfg.get(k, ""))
            progress = staticmethod(lambda *a: None)

            def run(self, args, **k):
                runs.append(args)
        c = Ctx()
        c.job = job
        return c, runs

    def test_the_queue_knows_every_step(self):
        self.assertEqual([k[2:] for k in jobs.STEPS["swtor"]], list(build.STEPS))
        for k in jobs.STEPS["swtor"]:
            self.assertIn(k, jobs.LABELS)
            self.assertIn(k, jobs.STEP_FUNCS)

    def test_a_game_is_started_and_a_map_installed_only_when_asked_for(self):
        c, runs = self.ctx()
        self.assertEqual([jobs.STEP_FUNCS[k](c) for k in ("s_test", "s_install")], ["skipped", "skipped"])
        c, runs2 = self.ctx(sw_install=True)
        self.assertEqual(jobs.STEP_FUNCS["s_install"](c), "skipped")
        c, runs3 = self.ctx(sw_compile=False, sw_test=True, sw_install=True)
        self.assertEqual([jobs.STEP_FUNCS[k](c) for k in ("s_compile", "s_package", "s_test", "s_install")], ["skipped"] * 4)
        self.assertEqual(runs + runs2 + runs3, [])

    def test_a_step_is_forced_once_when_it_is_run_again(self):
        c, runs = self.ctx()
        jobs.STEP_FUNCS["s_convert"](c)
        c.job["result"]["forced"] = ["s_convert"]
        jobs.STEP_FUNCS["s_convert"](c)
        jobs.STEP_FUNCS["s_convert"](c)
        self.assertEqual(["--force" in r for r in runs], [False, True, False])
        self.assertEqual(runs[0][runs[0].index("--steps") + 1], "convert")


class ApiTests(Case):
    def test_from_the_area_to_the_report(self):
        self.assertEqual(api.get("areas", {}, self.cfg)["areas"][0]["id"], synth.AREA)
        r = api.get("area", {"id": synth.AREA}, self.cfg)
        self.assertEqual([x["room"] for x in r["rooms"]], ["cave", "hall"])
        self.assertNotIn("points", r["rooms"][0])
        self.assertEqual(api.get("points", {"id": synth.AREA, "rooms": "hall"}, self.cfg)["points"], [[6, 6, 0, "p"]])
        p = api.post("project", {"project": {"title": "Test Hollow", "area": {"id": synth.AREA, "name": "Test Hollow"}, "bots": 0}}, None, None, self.cfg)
        self.assertEqual(p["id"], "test_hollow")
        build.Build(p, "nicjk", self.cfg, quiet).run(build.STEPS[:6])
        self.assertEqual(api.get("projects", {}, self.cfg)["projects"][0]["targets"]["nicjk"]["package"], "done")
        r = api.get("report", {"id": "test_hollow", "target": "nicjk"}, self.cfg)
        self.assertEqual((r["steps"]["compile"]["state"], r["convert"]["compare"]["models_placed"]), ("done", 1))
        self.assertEqual(api.get("status", {}, self.cfg)["problems"], [])

    def test_wrong_calls_are_refused(self):
        for path, q in (("nothing", {}), ("area", {"id": "../../x"}), ("project", {"id": "../../config"}), ("report", {"id": "none"})):
            with self.subTest(path), self.assertRaises(api.Bad):
                api.get(path, q, self.cfg)
        api.post("project", {"project": {"id": "a", "area": {"id": synth.AREA}}}, None, None, self.cfg)
        for open_ in ("", "a"):
            with self.assertRaises(api.Bad):
                api.post("project", {"project": {"id": "a", "area": {"id": "4611686000000000002"}}, "open": open_}, None, None, self.cfg)

    def test_a_new_project_never_takes_the_place_of_another(self):
        save = lambda title, id="", open="", **k: api.post("project", {"project": {"title": title, "id": id, "area": {"id": synth.AREA}, **k}, "open": open}, None, None, self.cfg)
        self.assertEqual([save("Hollow", bots=n)["id"] for n in (1, 2, 3)], ["hollow", "hollow_2", "hollow_3"])
        with self.assertRaisesRegex(api.Bad, "exists already"):
            save("Hollow", "hollow", bots=9)
        with self.assertRaisesRegex(api.Bad, "exists already"):
            save("Hollow", "hollow", "hollow_2", bots=9)
        self.assertEqual([api.get("project", {"id": x}, self.cfg)["bots"] for x in ("hollow", "hollow_2", "hollow_3")], [1, 2, 3])
        self.assertEqual(save("Hollow", "hollow", "hollow", bots=9)["bots"], 9)
        self.assertEqual(save("Hollow", "cave", "hollow")["id"], "cave")

    def test_a_job_with_an_unknown_wish_is_refused(self):
        added = []
        store = type("Store", (), {"add": lambda s, kind, m, o: added.append((m["target"], o)) or {"id": "j"}})()
        runner = type("Runner", (), {"wake": threading.Event()})()
        api.post("project", {"project": {"id": "a", "area": {"id": synth.AREA}}}, None, None, self.cfg)
        for b in ({"targets": ["base_ja"]}, {"options": {"sw_complie": False}}, {"options": {"test": False}}, {"options": {"sw_test": "no"}}, {"options": ["sw_test"]},
                  {"options": {"sw_install": True}}, {"options": {"sw_compile": False, "sw_test": True}}, {"targets": ["nicjk", "base_ja"]}):
            with self.subTest(b), self.assertRaises(api.Bad):
                api.post("build", dict(b, id="a"), store, runner, self.cfg)
        self.assertEqual(added, [])
        api.post("build", {"id": "a", "options": {"sw_compile": False}}, store, runner, self.cfg)
        self.assertEqual(added, [("nicjk", {"sw_compile": False})])


class CommandLineTests(unittest.TestCase):
    def test_a_reader_that_leaves_does_not_end_the_run(self):
        code = "from mapforge.swtor.__main__ import say\nimport sys\nfor i in range(20000): say('line', i)\nsys.stderr.write('end')\n"
        p = subprocess.Popen([sys.executable, "-B", "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        p.stdout.readline()
        p.stdout.close()
        err = p.stderr.read()
        p.stderr.close()
        p.wait()
        self.assertEqual(err, b"end")


class LicenceTests(unittest.TestCase):
    def test_only_the_worker_imports_the_studio(self):
        """Durasteel Studio is not free software: no module of MapForge may hold or import its code, but for the worker process."""
        d = os.path.dirname(build.__file__)
        words = re.compile(r"^\s*(?:import|from)\s+(?:swtor\w*|gamedata|tworld)\b", re.M)
        for n in os.listdir(d):
            if n.endswith(".py"):
                with open(os.path.join(d, n), encoding="utf-8") as f:
                    self.assertEqual(bool(words.search(f.read())), n == "worker.py", n)


if __name__ == "__main__":
    unittest.main()
