"""SWTOR maps: what must not go wrong unseen. Two runs at the same moment, a Studio that places things in another way, reports of an earlier
state, a patch of the game, damaged files, wrong calls. Made-up data only."""
import http.client
import io
import json
import os
import struct
import tempfile
import threading
import unittest
import zipfile
from unittest.mock import patch

import numpy as np

import swtor_synth as synth
import test_swtor_build as tb
import test_swtor_checks as tc
from mapforge import config, server
from mapforge.swtor import __main__ as cli
from mapforge.swtor import api, audit, build, files, gametest, library, package, project, repeat, scene, studio, swmap

Case, quiet = tb.Case, tb.quiet
OTHER = "4611686000000000002"


def together(*calls):
    """Runs the calls at the same moment, each in a thread. -> what each gave, an exception as itself"""
    out, start = [None] * len(calls), threading.Barrier(len(calls))

    def one(i, f):
        start.wait()
        try:
            out[i] = f()
        except Exception as e:
            out[i] = e
    ts = [threading.Thread(target=one, args=x) for x in enumerate(calls)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    return out


class PlaceTests(unittest.TestCase):
    """The exporter's places against MapForge's own, with the real worker on the made-up Studio."""
    log = quiet
    make, saved = tb.ConvertTests.make, tb.ConvertTests.saved

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root, self.log = tmp.name, []

    def test_a_studio_that_places_the_models_in_another_way(self):
        for target in ("nicjk", "base_ja"):
            for quirk, records in (("orphans", [2]), ("turned", [1, 2, 13])):
                with self.subTest(quirk, target=target):
                    with self.assertRaisesRegex(build.Failed, "convert: the exporter puts %d of 6 models somewhere else.*40000000000000" % len(records)):
                        self.make(target, build.STEPS[:6], world={"quirks": {quirk: True}})
                    b = build.Build(synth.project(region={"rooms": ["cave"], "box": [0, 0, 16, 16]}), target, dict(self.cfg(), bench_lock=""), quiet)
                    s, c = b.status(), b._report("convert")["compare"]
                    self.assertEqual([s[k]["state"] for k in build.STEPS[:6]], ["done", "done", "failed", "to do", "to do", "to do"])
                    self.assertEqual((c["agrees"], sorted(x["record"] for x in c["off_records"])), (False, [synth.RECORD % n for n in records]))
                    self.assertGreater(c["largest_origin_difference"], 100)
                    with self.assertRaisesRegex(build.Failed, "effects needs convert first"):
                        b.run(["effects"])
                    # (its report is that of this conversion, and nobody takes the export over)
                    self.assertNotIn("earlier", api.report(b.cfg, self.saved(b), target)["convert"])
                    os.remove(cli.path_of(b.cfg, "hollow"))
                    self.assertRegex(dict(b.adopt())["convert"], "somewhere else than MapForge does")
        b, _ = self.make(world={"quirks": {"orphans": True}}, excluded=[synth.RECORD % 2, synth.RECORD % 3])
        self.assertEqual(b.status()["convert"]["state"], "done")

    def cfg(self):
        return dict(python="", swtor_assets=os.path.join(self.root, "game", "Assets"), swtor_studio=os.path.join(self.root, "studio"), swtor_base_game=os.path.join(self.root, "ja", "base"),
                    swtor_work=os.path.join(self.root, "work"), swtor_out=os.path.join(self.root, "out"))

    def test_an_id_that_two_rooms_use(self):
        world = lambda x: [[1, 0, 0, x], [0, 1, 0, 0], [0, 0, 1, 0]]
        rows = [{"id": synth.RECORD % 1, "room": r, "layer": "props", "use": "used", "path": "/a.gr2", "world": world(x)} for r, x in (("a", 1), ("b", 5), ("c", 9))]
        d = os.path.dirname(synth.write(os.path.join(self.root, "records.jsonl"), "".join(json.dumps(r) + "\n" for r in rows)))
        placed = lambda *xs: {"centre": [0, 0, 0], "placed": [{"id": synth.RECORD % 1, "model": "/a.gr2", "origin": [310 * x, 0, 0], "axes": np.eye(3).tolist(), "stray": False} for x in xs]}
        look = lambda *xs: scene.compare(d, placed(*xs), {"export": {"name": "x"}}, self.root)
        r = look(9, 1, 5)
        self.assertEqual((r["agrees"], r["models_placed"], r["largest_origin_difference"]), (True, 3, 0))
        self.assertEqual((look(9, 1)["models_placed"], look(9, 1)["lost"]), (2, {"the exporter did not take it": 1}))
        r = look(9, 1, 6)
        self.assertEqual((r["agrees"], r["off_records"]), (False, [{"record": synth.RECORD % 1, "model": "/a.gr2", "units": 310.0, "axes": 0.0}]))


class AtOnceTests(Case):
    def test_two_areas_are_read_at_the_same_time(self):
        """The reader answers from the request in its folder, as the worker does: each area has a folder of its own."""
        both = threading.Barrier(2, timeout=20)

        def run(rq, folder, *a, **k):
            f = synth.write(os.path.join(folder, "scan.request.json"), json.dumps(rq))
            both.wait()                                  # (both have written their request)
            with open(f) as h:
                return self.ex.scan(json.load(h))
        with patch.object(studio, "run", run):
            got = together(*(lambda a=a: build.scan_area(self.cfg, a, quiet) for a in (synth.AREA, OTHER)))
        self.assertEqual([r["area"] for r in got], [synth.AREA, OTHER])
        self.assertEqual([files.read_json(build.index_file(self.cfg, a))["area"] for a in (synth.AREA, OTHER)], [synth.AREA, OTHER])

    def test_the_second_reader_of_an_area_waits_for_the_first(self):
        reads, waits, calls = threading.Event(), threading.Event(), []

        def run(rq, *a, **k):
            calls.append(rq["area"])
            reads.set()
            waits.wait(20)
            return self.ex.scan(rq)

        def second():
            reads.wait(20)
            return build.scan_area(self.cfg, synth.AREA, lambda text: waits.set(), force=True)
        with patch.object(studio, "run", run):
            a, b = together(lambda: build.scan_area(self.cfg, synth.AREA, quiet), second)
        self.assertEqual((a, calls), (b, [synth.AREA]))
        with files.hold(os.path.join(os.path.dirname(build.index_file(self.cfg, OTHER)), "run", OTHER, "lock")), self.assertRaisesRegex(build.Failed, "another run has been reading this area"):
            build.scan_area(self.cfg, OTHER, quiet, timeout=0.2)

    def test_an_answer_for_another_area_is_none(self):
        with patch.object(studio, "run", lambda rq, *a, **k: self.ex.scan({"area": OTHER})), self.assertRaisesRegex(build.Failed, "area %s instead of %s" % (OTHER, synth.AREA)):
            build.scan_area(self.cfg, synth.AREA, quiet)
        self.assertFalse(os.path.exists(build.index_file(self.cfg, synth.AREA)))

    def test_the_interface_does_not_wait_for_ever(self):
        """A build may read as long as it takes; a click ends after half an hour, and the next one can read again."""
        limits = []

        def run(rq, folder, python, timeout, log):
            limits.append((rq["mode"], timeout))
            return getattr(self.ex, rq["mode"])(rq)
        api.post("project", {"project": dict(synth.project(region={"rooms": ["cave", "hall"], "box": None}))}, None, None, self.cfg)
        with patch.object(studio, "run", run):
            for path in ("area", "points", "region"):
                api.get(path, {"id": synth.AREA}, self.cfg)
            api.get("areas", {}, self.cfg)
            os.remove(build.index_file(self.cfg, synth.AREA))
            api.post("estimate", {"id": "hollow"}, None, None, self.cfg)
            self.build().run(["scan"], force=True)
        self.assertEqual(limits, [("scan", build.READ), ("areas", 900), ("scan", build.READ), ("estimate", 300), ("scan", None)])

    def test_files_are_written_whole(self):
        f = os.path.join(self.root, "x.json")
        write = lambda k: lambda: [files.write_json(f, {"n": [k] * 3000 * k}) for _ in range(25)]
        read = lambda: [set(files.read_json(f)["n"]) for _ in range(200)]
        files.write_json(f, {"n": [1]})
        got = together(write(1), write(2), write(3), read, read)
        self.assertEqual([x for x in got if isinstance(x, Exception)], [])
        self.assertLessEqual({len(s) for s in got[3] + got[4]}, {1})
        self.assertEqual(os.listdir(self.root).count("x.json"), 1)
        self.assertEqual([n for n in os.listdir(self.root) if n.endswith(".tmp")], [])

    def test_projects_saved_at_the_same_time(self):
        save = lambda n: lambda: api.post("project", {"project": {"title": "Hollow", "bots": n, "area": {"id": synth.AREA}}}, None, None, self.cfg)
        got = together(*(save(n) for n in range(6)))
        self.assertEqual(sorted(p["id"] for p in got), ["hollow"] + ["hollow_%d" % n for n in range(2, 7)])
        self.assertEqual({p["id"]: api.get("project", {"id": p["id"]}, self.cfg)["bots"] for p in got}, {p["id"]: p["bots"] for p in got})

    def test_what_is_saved_while_the_starts_are_looked_for_stays(self):
        api.post("project", {"project": dict(synth.project())}, None, None, self.cfg)

        def suggest(b, n):
            api.post("project", {"project": dict(b.p, bots=7), "open": "hollow"}, None, None, self.cfg)
            return [[0, 0, 0, 90]]
        with patch.object(build, "suggest_spawns", suggest):
            p = api.post("spawns", {"id": "hollow"}, None, None, self.cfg)
        self.assertEqual((p["bots"], p["spawns"]), (7, [[0, 0, 0, 90]]))
        self.assertEqual(api.get("project", {"id": "hollow"}, self.cfg), p)


class RealReaderTests(unittest.TestCase):
    def test_a_reader_that_hangs_is_stopped(self):
        with tempfile.TemporaryDirectory() as root:
            cfg = synth.installation(root)
            f = os.path.join(root, "studio", "modules", "jka_classic", "studio", "swtordata.py")
            with open(f) as h:
                good = h.read()
            synth.write(f, good + "\nimport time\ntime.sleep(60)\n")
            with self.assertRaisesRegex(studio.WorkerError, "scan took longer than 4 s and was stopped"):
                build.scan_area(cfg, synth.AREA, quiet, timeout=4)
            synth.write(f, good)
            self.assertEqual(build.scan_area(cfg, synth.AREA, quiet, timeout=120)["area"], synth.AREA)


class EffectNameTests(Case):
    def test_more_names_than_a_command_line_holds(self):
        self.cfg["swtor_fx_tools"] = os.path.join(self.root, "tools")
        synth.effect_tool(self.cfg["swtor_fx_tools"])
        b, names = self.build(), ["/art/fx/fxspec/%s_%04d.fxspec" % ("a_long_name_of_an_effect" * 2, n) for n in range(2000)]
        self.assertGreater(sum(map(len, names)), 32767)
        base = os.path.join(self.root, "base")
        made, why = b._effect_files(names, base)
        self.assertEqual((why, len([x for x in made if x.endswith(".swfx")])), ("", 2000))
        with open(os.path.join(base, "swtorfx", "swtor_hollow.index")) as f:
            self.assertEqual(f.read().split(), names)


class EarlierTests(Case):
    """Reports of an earlier state of the project, and an export of the game before its last patch."""
    run_ = tc.CommandTests.run_

    def ready(self, target="nicjk", **keys):
        api.post("project", {"project": dict(synth.project(**keys)), "open": "hollow"}, None, None, self.cfg)
        return self.build(target, **keys)

    def test_reports_of_an_earlier_state_say_so(self):
        b = self.ready()
        b.run(build.STEPS[:6])
        self.assertEqual(audit.basis(b), [])
        self.assertNotIn("earlier", self.run_("limits", "hollow"))
        b = self.ready(doors={"default": "open"})
        r = api.report(self.cfg, "hollow", "nicjk")
        self.assertEqual([r[k].get("earlier") for k in ("convert", "effects", "compile")], ["changed: the doors", "changed: the conversion", "changed: the conversion"])
        self.assertIn("convert  these numbers are of an earlier run (changed: the doors)", self.run_("limits", "hollow"))
        self.assertIn("the compiled map is an earlier one (changed: the conversion)", self.run_("walk", "hollow"))
        text = self.run_("missing", "hollow")
        self.assertIn("the conversion is an earlier one (changed: the doors): only what the extract knows", text)
        self.assertNotIn("effects   fx", text)
        self.assertEqual(api.get("missing", {"id": "hollow"}, self.cfg)["basis"], audit.basis(b))
        b = self.ready(region={"rooms": ["hall"], "box": None})
        self.assertIn("the extract is an earlier one (changed: the region)", self.run_("missing", "hollow"))

    def test_no_report_outlives_what_it_tells_of(self):
        b = self.ready()
        b.run(build.STEPS[:6])
        synth.write(os.path.join(b.out, "compiler.log"), "all well")
        there = lambda: [n for n in ("convert.json", "placed.json", "effects.json", "compile.json", "compiler.log") if os.path.isfile(os.path.join(b.out, n))]
        self.ex.fail["effects"] = ""
        with patch.object(b, "_effects", side_effect=build.Failed("no")), self.assertRaises(build.Failed):
            b.run(["effects"], force=True)
        self.assertEqual(there(), ["convert.json", "placed.json", "compile.json", "compiler.log"])
        self.ex.fail["compile"] = "crashed"
        with self.assertRaises(build.Failed):
            b.run(["compile"], force=True)
        self.assertEqual(there(), ["convert.json", "placed.json"])
        self.assertIn("no numbers: failed", self.run_("limits", "hollow"))
        self.ex.fail["convert"] = "crashed"
        with self.assertRaises(build.Failed):
            b.run(["convert"], force=True)
        self.assertEqual(there(), [])
        self.assertIn("not converted yet: only what the extract knows", self.run_("missing", "hollow"))
        self.assertIn("there is no conversion", self.run_("walk", "hollow", code=1))
        self.assertEqual(set(api.report(self.cfg, "hollow", "nicjk")) & {"convert", "effects", "compile"}, set())

    def test_what_a_failed_step_found_is_its_own(self):
        self.ex.bsp_counts = {"lightmaps": 300}
        b = self.ready("base_ja")
        with self.assertRaisesRegex(build.Failed, "MAX_LIGHTMAPS"):
            b.run(build.STEPS[:6])
        self.assertEqual((b.report_of("compile")[1], b.valid("compile")), ("", "failed"))
        self.assertNotIn("earlier", api.report(self.cfg, "hollow", "base_ja")["compile"])

    def test_a_compile_that_came_to_its_end_stopped_nowhere(self):
        b = self.ready()
        b.run(build.STEPS[:6])
        synth.write(os.path.join(b.out, "compiler.log"), "--- Vis\n****** leaked ******\n")
        self.assertEqual(api.get("log", {"id": "hollow"}, self.cfg)["stopped"], "")
        self.assertIn("the map leaks", api.get("log", {"id": "hollow"}, self.cfg)["warned"])
        self.assertIn("it came to its end, with a warning: ", self.run_("log", "hollow"))
        os.remove(b.report_file("compile"))
        self.assertIn("the map leaks", api.get("log", {"id": "hollow"}, self.cfg)["stopped"])
        self.assertIn("STOPPED AT ", self.run_("log", "hollow"))

    def test_a_patch_of_the_game(self):
        for old_state in (False, True):
            with self.subTest(old_state=old_state):
                b = self.ready()
                b.run(build.STEPS[:6], force=True)
                then = b.archives()
                if old_state:                            # (a state of an older version has one sum for all inputs)
                    s = b.state()
                    for r in s.values():
                        del r["parts"]
                    files.write_json(b.state_file, s)
                self.ex.calls.clear()
                synth.write(os.path.join(self.cfg["swtor_assets"], "swtor_test.tor"), b"patch" * (2 + old_state))
                b = self.build()
                self.assertEqual(b.valid("scan"), "changed: the game's archives (a patch of the game)")
                self.assertTrue(api.report(self.cfg, "hollow", "nicjk")["patched"])
                self.assertIn("NOT TAKEN: scan: changed", self.run_("adopt", "hollow", "--target", "nicjk"))
                self.assertEqual(b.earlier(), "")
                self.assertIn("the project stays with the archives " + then, self.run_("adopt", "hollow", "--target", "nicjk", "--earlier"))
                self.assertEqual(([b.valid(s) for s in build.STEPS[:6]], b.earlier()), ([""] * 6, then))
                r = api.report(self.cfg, "hollow", "nicjk")
                self.assertEqual((r["earlier"], r["patched"]), (then, False))
                self.assertIn("stays with the export of an earlier version of the game, archives " + then, self.run_("status", "hollow"))
                # what needs no archives goes on, and says which ones the map is of
                b.run(["effects", "compile", "package"], force=True)
                self.assertEqual(self.ex.calls, ["compile"])
                self.assertEqual((repeat.read(b.pk3())["source"], swmap.read(os.path.join(b.export_dir(), "base", "maps", "swtor_hollow.swmap"))["source"]), (then, then))
                # what reads them does not: it would mix two versions of the game
                for s in ("extract", "convert"):
                    with self.assertRaisesRegex(build.Failed, "%s reads the game's archives.*build hollow --steps scan --force" % s):
                        b.run([s], force=True)
                self.assertEqual(b.valid("convert"), "")
                b.run(["scan"], force=True)
                self.assertEqual((b.earlier(), b.valid("extract")[:7], self.ex.calls), ("", "changed", ["compile", "scan"]))
                b.run(build.STEPS[:6])
                self.assertEqual(repeat.read(b.pk3())["source"], b.archives())

    def test_the_effect_files_name_their_own_archives(self):
        """They are made of the archives that are there, also for a project that stays with earlier ones."""
        self.cfg["swtor_fx_tools"] = os.path.join(self.root, "tools")
        synth.effect_tool(self.cfg["swtor_fx_tools"])
        b = self.ready()
        b.run(build.STEPS[:6])
        then = b.archives()
        self.assertEqual(repeat.read(b.pk3())["effects"]["archives"], then)
        synth.write(os.path.join(self.cfg["swtor_assets"], "swtor_test.tor"), b"a patch of the game")
        self.assertEqual(api.post("adopt", {"id": "hollow", "earlier": True}, None, None, self.cfg)["earlier"], then)
        b.run(["effects", "package"], force=True)
        m = repeat.read(b.pk3())
        self.assertEqual((m["source"], m["effects"]["archives"]), (then, build.source.fingerprint(self.cfg["swtor_assets"])))
        self.assertNotEqual(m["source"], m["effects"]["archives"])

    def test_only_what_is_finished_stays_with_the_earlier_game(self):
        b = self.ready()
        b.run(build.STEPS[:6])
        synth.write(os.path.join(self.cfg["swtor_assets"], "swtor_test.tor"), b"a patch of the game")
        b = self.ready(region={"rooms": ["hall"], "box": None})
        self.assertRegex(dict(b.adopt(True))["convert"], "^extract: changed: the region")
        self.assertEqual(b.earlier(), "")
        c = b._report("convert")
        del c["compare"]
        files.write_json(b.report_file("convert"), c)
        s = b.state()
        s["convert.nicjk"]["inputs"] = "x"
        files.write_json(b.state_file, s)
        self.assertRegex(dict(self.build().adopt(True))["convert"], "does not hold all that is needed .KeyError: 'compare'")


class DamageTests(Case):
    def test_helper_files_that_are_gone_or_damaged(self):
        api.post("project", {"project": dict(synth.project())}, None, None, self.cfg)
        b = self.build()
        b.run(build.STEPS[:6])
        for n in ("effects.json", "compile.json"):
            for bad in (b"", b"{", b"[1]", b"\xff\xfe"):
                synth.write(os.path.join(b.out, n), bad)
                self.assertNotIn(n[:-5], api.report(self.cfg, "hollow", "nicjk"))
        b.run(["effects", "compile"], force=True)
        at = os.path.join(b.out, "placed.json")
        synth.write(at, b"{")
        with self.assertRaisesRegex(build.Failed, "missing or damaged, convert again"):
            b.placed()
        os.remove(at)
        self.assertEqual(b.valid("convert"), "placed.json is missing or changed")
        self.assertEqual([x["stage"] for x in api.get("missing", {"id": "hollow"}, self.cfg)["summary"]], ["project"])
        for bad in (b"", b"[]", b'{"scan": 1}', b"\xff"):
            synth.write(b.state_file, bad)
            self.assertEqual((b.state(), b.status()["scan"]["state"]), ({}, "to do"))
        b.run(["scan"])
        self.assertEqual(b.status()["scan"]["state"], "done")
        synth.write(build.index_file(self.cfg, synth.AREA), b"[]")
        self.assertEqual(build.scan_area(self.cfg, synth.AREA, quiet)["area"], synth.AREA)
        synth.write(b.report_file("convert"), b"{")
        with self.assertRaisesRegex(build.Failed, "no conversion, or its report is damaged"):
            b.step_package()

    def test_a_damaged_pk3(self):
        b = self.build()
        b.run(build.STEPS[:6])
        p, base = os.path.join(self.root, "x.pk3"), self.cfg["swtor_base_game"]
        with open(b.pk3(), "rb") as f:
            good = f.read()
        with zipfile.ZipFile(b.pk3()) as z:
            inside = {n: z.read(n) for n in z.namelist()}
            i = max((x for x in z.infolist() if x.compress_type == zipfile.ZIP_DEFLATED), key=lambda x: x.compress_size)
        at = i.header_offset + 30 + len(i.filename)
        check = lambda data: package.check_pk3(synth.write(p, data), base)["problems"]
        for what, data in (("empty", b""), ("text", b"hello"), ("half", good[:len(good) // 2])):
            with self.subTest(what):
                self.assertRegex(check(data)[0], "^it is no pk3, or its end is missing")
        for what, n in (("first bytes", 0), ("one byte", i.compress_size // 2)):
            with self.subTest(what):
                d = bytearray(good)
                d[at + n:at + n + (12 if not n else 1)] = b"\xff" * 12 if not n else bytes([d[at + n] ^ 0x55])
                self.assertRegex(" | ".join(check(bytes(d))), r"%s is damaged \(" % i.filename)

        def changed(**f):
            o = io.BytesIO()
            with zipfile.ZipFile(o, "w") as z:
                for n, x in {**inside, **{k.replace("__", "/").replace("_dot_", "."): v for k, v in f.items()}}.items():
                    z.writestr(n, x)
            return o.getvalue()
        bsp = inside["maps/swtor_hollow.bsp"]
        for what, name, data in (("a cut .bsp", "maps__swtor_hollow_dot_bsp", bsp[:100]), ("a .bsp of zeros", "maps__swtor_hollow_dot_bsp", bytes(400)),
                                 ("a lump past the end", "maps__swtor_hollow_dot_bsp", bsp[:8] + struct.pack("<2i", 1 << 30, 5) + bsp[16:]),
                                 ("half a .swmap", "maps__swtor_hollow_dot_swmap", inside["maps/swtor_hollow.swmap"][:90]), ("a .swmap of bytes", "maps__swtor_hollow_dot_swmap", b"\xff\xfe\0"),
                                 ("a list of effects", "swtorfx__x_dot_json", b"{"), ("a list that is none", "swtorfx__x_dot_json", b'{"files": 5}'),
                                 ("a short .tworld", "maps__swtor_hollow_dot_tworld", b"TWLD"), ("no .tworld", "maps__swtor_hollow_dot_tworld", b"x" * 200),
                                 ("a .tworld without its materials", "maps__swtor_hollow_dot_tworld", b"TWLD" + struct.pack("<7I", 2, 9, 0, 0, 0, 0, 0).ljust(108, b"\0"))):
            with self.subTest(what):
                bad = check(changed(**{name: data}))
                self.assertRegex(" | ".join(bad), r"%s is damaged \(" % name.replace("__", "/").replace("_dot_", "."))
        # (the command line tells it and ends with 1; a folder is no pk3)
        self.assertIn("PROBLEM it is no pk3", tc.CommandTests.run_(self, "pk3", synth.write(p, b""), code=1))
        self.assertIn("FAILED", tc.CommandTests.run_(self, "pk3", self.root, code=1))
        # the same from the folder, before the package is written
        synth.write(os.path.join(b.export_dir(), "base", "maps", "swtor_hollow.tworld"), b"TWLD")
        with self.assertRaisesRegex(build.Failed, r"swtor_hollow.tworld is damaged"):
            b.run(["package"], force=True)

    def test_manifests_of_another_shape(self):
        b = self.build()
        b.run(build.STEPS[:6])
        with open(b.pk3()[:-4] + ".json") as f:
            text = f.read()
        two = os.path.join(self.root, "two.json")

        def drop(m, *way):
            for k in way[:-1]:
                m = m[k]
            del m[way[-1]]
        for what, change in (("map", lambda m: drop(m, "map")), ("target", lambda m: drop(m, "target")), ("target", lambda m: m.update(target="wow")), ("target", lambda m: m.update(target=["nicjk"])),
                             ("files", lambda m: m.update(files={})), ("files", lambda m: drop(m, "files", 0, "sha256")), ("files", lambda m: m["files"].append(5)), ("tools", lambda m: m.update(tools="x")),
                             ("tools.mapforge", lambda m: m["tools"].update(mapforge=[1])), ("studio", lambda m: m.update(studio="x")), ("effects", lambda m: m.update(effects=[1])),
                             ("effects.collections", lambda m: m["effects"].update(collections=[{"id": "a"}])), ("effects.collections", lambda m: m["effects"].update(collections="a"))):
            with self.subTest(what):
                m = json.loads(text)
                change(m)
                synth.write(two, json.dumps(m))
                for call in (lambda: repeat.project_of(two, self.cfg), lambda: repeat.compare(b.pk3(), two)):
                    with self.assertRaisesRegex(project.ProjectError, "is not the manifest of a map .*%s" % what):
                        call()
        synth.write(two, b"\xff\xfe\0")
        with self.assertRaisesRegex(project.ProjectError, "cannot be read"):
            repeat.read(two)

    def test_a_project_that_is_no_text(self):
        f = synth.write(os.path.join(self.root, "p.json"), b"\xff\xfe\0")
        with self.assertRaisesRegex(project.ProjectError, "is not JSON"):
            project.load(f)


class WrongCallTests(Case):
    def test_wrong_values_name_their_field(self):
        api.post("project", {"project": dict(synth.project())}, None, None, self.cfg)
        for side in ("", "x", "0", "-5", "0.5", "nan", "inf", "1e99", "1,2"):
            with self.subTest(side=side), self.assertRaisesRegex(api.Bad, "^side: "):
                api.get("squares", {"id": synth.AREA, "side": side}, self.cfg)
        for box in ("1", "1,2,3,nan", "a,b,c,d", "1,2,3,1e300"):
            with self.subTest(box=box), self.assertRaisesRegex(api.Bad, "^box: "):
                api.get("region", {"id": synth.AREA, "box": box}, self.cfg)
        for path in ("squares", "region", "assets", "area", "points"):
            with self.subTest(path), self.assertRaisesRegex(api.Bad, "no such area"):
                api.get(path, {"side": "8"}, self.cfg)
        for path in ("report", "log"):
            with self.subTest(path), self.assertRaisesRegex(api.Bad, "^target: nicjk or base_ja"):
                api.get(path, {"id": "hollow", "target": "wow"}, self.cfg)
        self.assertEqual(self.ex.calls, [])
        post = lambda path, b: api.post(path, b, None, None, self.cfg)
        for path, b, text in (("spawns", {"id": "hollow", "count": "abc"}, "^count: "), ("spawns", {"id": "hollow", "count": [1]}, "^count: "), ("spawns", {"id": "hollow", "count": 0}, "^count: "),
                              ("spawns", {"id": "hollow", "count": True}, "^count: "), ("project", {"project": ["a"]}, "^project: "), ("project", {"project": {}, "open": 5}, "^open: "),
                              ("project", [], "no JSON object"), ("project", 5, "no JSON object"), ("estimate", {"id": "hollow", "target": ["nicjk"]}, "^target: "), ("estimate", {"id": ["hollow"]}, "no such project"),
                              ("build", {"id": "hollow", "targets": "nicjk"}, "^targets: "), ("build", {"id": "hollow", "targets": [["nicjk"]]}, "does not have the target"), ("adopt", {"id": "hollow", "earlier": "yes"}, "^earlier: "),
                              ("repeat", {"file": 5}, "^file: "), ("open", {"id": None}, "no such project")):
            with self.subTest(path, b=b), self.assertRaisesRegex(api.Bad, text):
                post(path, b)
        for b in ({}, {"project": None}, {"project": {"area": 5}}):
            with self.subTest(b=b), self.assertRaises(project.ProjectError):
                post("project", b)

    def test_names_that_windows_keeps_for_devices(self):
        for n in ("con", "prn", "aux", "nul", "com1", "lpt9"):
            with self.subTest(n), self.assertRaisesRegex(project.ProjectError, "id: Windows keeps the name %s for a device" % n):
                synth.project(id=n)
            self.assertEqual(project.check(dict(synth.project(), id=project.slug(n)))["id"], "m_" + n)
        self.assertEqual((synth.project(id="null")["id"], project.slug("Nul Point"), project.free_id("Nul", {"m_nul"})), ("null", "nul_point", "nul_2"))

    def test_without_a_work_folder_nothing_is_written(self):
        """An empty path would be the folder that the program happens to be in."""
        self.cfg["swtor_work"] = ""
        was, here = os.getcwd(), os.path.join(self.root, "here")
        os.makedirs(here)
        os.chdir(here)
        self.addCleanup(os.chdir, was)
        text = "no work folder is set"
        for call in (lambda: self.build(), lambda: build.scan_area(self.cfg, synth.AREA, quiet), lambda: build.list_areas(self.cfg, quiet), lambda: api.get("areas", {}, self.cfg), lambda: api.get("projects", {}, self.cfg),
                     lambda: api.post("project", {"project": dict(synth.project())}, None, None, self.cfg), lambda: studio.request("scan", self.cfg)):
            with self.assertRaisesRegex(ValueError, text):
                call()
        self.assertIn(text, " ".join(api.get("status", {}, self.cfg)["problems"]))
        run_ = lambda *a, code: tc.CommandTests.run_(self, *a, code=code)
        self.assertIn("PROBLEM       " + text, run_("check", code=1))
        for a in (("areas",), ("rooms", synth.AREA), ("list",), ("status", "hollow"), ("new", synth.AREA)):
            self.assertIn(text, run_(*a, code=2))
        os.chdir(was)
        self.assertEqual((os.listdir(here), self.ex.calls), ([], []))

    def test_a_post_of_another_site_is_refused(self):
        """The server itself, on a free port of this PC."""
        h = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        t = threading.Thread(target=h.serve_forever)
        t.start()
        self.addCleanup(t.join)
        self.addCleanup(h.server_close)
        self.addCleanup(h.shutdown)
        port = h.server_address[1]

        def post(body, **headers):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
            c.request("POST", "/api/swtor/project", body, headers)
            r = c.getresponse()
            out = r.status, json.loads(r.read())
            c.close()
            return out
        good = json.dumps({"project": {"title": "Hollow", "area": {"id": synth.AREA}}})
        with patch.object(config, "load", lambda: self.cfg), patch.object(server, "APP", type("App", (), {"store": None, "runner": None}), create=True):
            for o in ("http://example.org", "null", "http://127.0.0.1:%d" % (port + 1), "http://localhost.example.org:%d" % port):
                with self.subTest(o):
                    self.assertEqual(post(good, Origin=o), (403, {"error": "not from another site"}))
            self.assertFalse(os.path.exists(project.folder(self.cfg)))
            self.assertEqual([post(good)[0], post(good, Origin="http://127.0.0.1:%d" % port)[1]["id"]], [200, "hollow_2"])
            for body in ("{", b"\xff\xfe", "[1]"):
                code, r = post(body)
                self.assertEqual((code, "JSON" in r["error"]), (400, True), r)


class JudgeTests(unittest.TestCase):
    def test_a_run_without_pictures_or_bots(self):
        look = lambda games, shots, bots: gametest.judge("swtor_a", "Server: swtor_a", games, 0, False, shots, bots)
        with patch.object(gametest, "_flat", lambda p: False):
            two = "ClientBegin: 0\nClientBegin: 1"
            self.assertEqual(look(two, ["a"], 4)["problems"], [])
            self.assertEqual(look(two, [], 4)["problems"], ["no screenshot was made"])
            for games in ("", "ClientBegin: 0", "ClientBegin: 0\nClientBegin: 0"):
                self.assertEqual((look(games, ["a"], 4)["problems"], look(games, ["a"], 4)["passed"]), (["no bot joined"], False))
            self.assertEqual(look("ClientBegin: 0", ["a"], 0)["problems"], [])


if __name__ == "__main__":
    unittest.main()
