"""SWTOR maps: the checks and the tools around the steps. Limits with their stage, the finished pk3, walking, what is not in the map,
effect collections, exports that are taken over, manifests, the command line. Made-up data only."""
import contextlib
import io
import json
import os
import re
import unittest
import zipfile
from unittest.mock import patch

import numpy as np

import swtor_synth as synth
import test_swtor_build as tb
from mapforge import config, jobs
from mapforge.swtor import __main__ as cli
from mapforge.swtor import api, audit, build, gametest, library, limits, package, project, repeat, studio, swmap, targets, walk

Case, quiet = tb.Case, tb.quiet


def levels(rows):
    return {r["limit"]: r for r in rows}


class LimitTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name

    def test_every_row_names_its_stage(self):
        base = os.path.join(self.root, "base")
        m = synth.write(os.path.join(base, "maps", "a.map"), synth.map_text(synth.entity("target_speaker", origin="0 0 0", noise="sound/a.wav")))
        b = synth.write(os.path.join(base, "maps", "a.bsp"), synth.bsp(synth.entity("info_player_start", origin="0 0 32"), models=1, surfaces=2))
        for t in targets.TARGETS:
            for rows in (limits.check_export(t, m, base, placed=[[0, 0, 0]]), limits.check_bsp(t, b)[0]):
                self.assertGreater(len(rows), 10)
                for r in rows:
                    with self.subTest(t + ": " + r["limit"]):
                        self.assertIn(r["stage"], limits.STAGES)
                        self.assertTrue(r["source"])
                        self.assertEqual(r["level"], "ok")

    def test_the_compilers_own_limits_before_the_compile(self):
        base = os.path.join(self.root, "base")
        wide = "{\n" + "( 0 0 0 ) ( 0 1 0 ) ( 1 0 0 ) textures/x/y 0 0 0 1 1 0 0 0\n" * 1025 + "}\n"
        curve = "{\npatchDef2\n{\ntextures/x/y\n( 33 3 0 0 0 )\n(\n( ( 0 0 0 0 0 ) ( 0 0 0 0 0 ) )\n)\n}\n}\n"
        m = synth.write(os.path.join(base, "maps", "a.map"), '{\n"classname" "worldspawn"\n' + synth.BRUSH + wide + curve + "}\n" + synth.entity("info_player_start", origin="0 0 32"))
        e = limits.read_map(m)[0]
        self.assertEqual((e["brushes"], e["patches"], e["widest"], e["patch"], e["sides"]), (2, 1, 1025, 33, 1031))
        synth.write(os.path.join(base, "shaders", "a.shader"), "textures/%s\n{\n}\n" % ("x" * 60) + "textures/sky\n{\n" + "\tq3map_skylight 100 3\n" * 40 + "}\n")
        r = levels(limits.check_export("nicjk", m, base, placed=[[0, 0, 0], [0, -70000, 0]]))
        for name, stage in (("MAX_BUILD_SIDES", "bsp"), ("MAX_PATCH_SIZE", "bsp"), ("MAX_WORLD_COORD)", "bsp"), ("MAX_QPATH", "bsp"), ("MAX_SKIES", "light")):
            hit = [x for k, x in r.items() if name in k and x["level"] != "ok"]
            self.assertEqual([x["stage"] for x in hit], [stage], name)
        self.assertRegex(" ".join(limits.broken(list(r.values()))), r"MAX_BUILD_SIDES.*\[at the compiler, surfaces \(-bsp\), from collision of the models\]")

    def test_the_compiled_maps_areas_portals_and_clusters(self):
        import struct
        d = bytearray(synth.bsp(synth.entity("info_player_start", origin="0 0 32"), models=1, leafs=3))
        at = struct.unpack_from("<i", d, 8 + 8 * 4)[0]
        struct.pack_into("<i", d, at + 48 + 4, 300)                     # (the area of the second leaf)
        d += struct.pack("<2i", 20000, 2504)
        struct.pack_into("<2i", d, 8 + 8 * 16, len(d) - 8, 8)
        b = synth.write(os.path.join(self.root, "a.bsp"), bytes(d))
        synth.write(os.path.join(self.root, "a.prt"), "PRT1\n20000\n200000\n5\n")
        rows, counts = limits.check_bsp("nicjk", b)
        bad = {x["limit"]: x["stage"] for x in rows if x["level"] == "error"}
        self.assertEqual(bad, {"areas (MAX_MAP_AREAS)": "bsp", "visibility clusters (MAX_MAP_VISCLUSTERS)": "vis", "portals (MAX_PORTALS)": "vis"})
        self.assertEqual((counts["areas"], counts["portals"], counts["clusters"]), (301, 200000, 20000))
        with open(b, "rb") as f:                                        # (the same from an open file, as in a pk3)
            self.assertEqual(limits.bsp_counts(f)["clusters"], 20000)

    def test_what_the_compiler_says_gets_its_stage(self):
        said = limits.compiler_fault
        self.assertEqual(said("--- Vis ---\nall is well\n"), "")
        self.assertRegex(said("--- Vis ---\n************ ERROR ************\nMAX_PORTALS\n"), r"^the compiler, visibility .*131,072")
        self.assertRegex(said("MAX_MAP_VISIBILITY exceeded"), "visibility.*16,384 clusters")
        self.assertRegex(said("--- Vis ---\n--- SetupGrid ---\nstd::bad_alloc"), "^the compiler, light .*memory")
        self.assertRegex(said("reading a.map\nsafe_malloc failed on allocation of 5 bytes"), "^the compiler, surfaces .*memory")
        self.assertRegex(said("**********************\n******* leaked *******"), "leaks")


class PresetTests(unittest.TestCase):
    def test_the_differences_are_those_of_the_settings(self):
        for t in targets.TARGETS:
            rows = {r["key"]: r for r in targets.differences(t)}
            expected = {"texsize", "groundres", "music", "light", "ambient", "edge_clip", "room_light"}
            if t == "nicjk":
                expected.update({"cooked", "cull", "editable", "lods", "model_brushes", "shared_col"})
            self.assertEqual(set(rows), expected)
            for p in targets.PRESETS:
                r = targets.resolve(t, p)
                self.assertEqual([rows["texsize"][p], rows["groundres"][p], rows["light"][p]], [r["spec"]["texsize"], r["spec"]["groundres"], r["light"]])
            self.assertGreater(rows["texsize"]["fidelity"], rows["texsize"]["optimised"])
        self.assertEqual(set(targets.MEANS), set(targets.OVERRIDES))


class Pk3Tests(Case):
    def setUp(self):
        super().setUp()
        self.b = self.build()
        self.b.run(build.STEPS[:6])
        self.base = self.cfg["swtor_base_game"]

    def again(self, change):
        """The pk3 with its files changed, opened."""
        with zipfile.ZipFile(self.b.pk3()) as z:
            files = {n: z.read(n) for n in z.namelist()}
        change(files)
        p = os.path.join(self.root, "changed.pk3")
        with zipfile.ZipFile(p, "w") as z:
            for n, d in files.items():
                z.writestr(n, d)
        return package.check_pk3(p, self.base, "nicjk")

    def test_a_good_one(self):
        r = package.check_pk3(self.b.pk3(), self.base)
        self.assertEqual((r["map"], r["target"], r["problems"], r["files"]), ("swtor_hollow", "nicjk", [], 6))
        self.assertEqual(repeat.read(self.b.pk3())["from_the_game"], ["textures/stock/wall"])
        self.assertIn("no bot routes", r["notes"])
        self.assertIn("complete with only the original game beside it", self.b.status()["package"]["message"])
        self.assertEqual(package.check_pk3(self.b.pk3(), self.base, "base_ja")["problems"][0][-21:], "is read by NicJK only")

    def test_what_a_clean_installation_would_not_find(self):
        bsp = "maps/swtor_hollow.bsp"
        for change, text in (
                (lambda f: f.pop("textures/sw/a.png"), "image textures/sw/a.png is missing"),
                (lambda f: f.pop("maps/swtor_hollow.tfx"), "converted effects maps/swtor_hollow.tfx is missing"),
                (lambda f: f.pop(bsp), "0 maps in it"),
                (lambda f: f.update({"maps/second.bsp": f[bsp]}), "2 maps in it"),
                (lambda f: f.update({"swtorfx/x.prt": b""}), "native effect swtorfx/%s.swfx is missing" % swmap.key_of(synth.FX)),
                (lambda f: f.update({"textures/stock/wall.jpg": b""}), "takes the place of a file of the game"),
                (lambda f: f.update({"maps/swtor_hollow.map": b""}), "belongs to the making of the map"),
                (lambda f: f.update({"maps/swtor_hollow.prt": b""}), "belongs to the making of the map"),
                (lambda f: f.update({"Textures/sw/A.png": b""}), "two files differ only in their case"),
                (lambda f: f.update({"textures/%s.png" % ("x" * 60): b""}), "63 characters at most"),
                (lambda f: f.update({"../up.txt": b""}), "not a plain relative name"),
                (lambda f: f.update({"scripts/swtor_hollow.arena": b'{\nmap "other"\n}\n'}), "map other is missing"),
                (lambda f: f.update({"scripts/n.txt": b"D:\\work\\x"}), "names a folder of this PC"),
                (lambda f: f.update({"maps/swtor_hollow.tshadow": b""}), "image maps/swtor_hollow_shadow.dds is missing"),
                (lambda f: f.update({"effects/a.efx": b"Particle\n{\n\tmodels\n\t[\n\t\tmodels/gone.md3\n\t]\n\tsounds\n\t[\n\t\tsound/gone.wav\n\t]\n\tplayfx\n\t[\n\t\tgone/fx\n\t]\n}\n"}), "gone"),
                (lambda f: f.update({bsp: synth.bsp(synth.entity("worldspawn"), models=1)}), "no player start")):
            with self.subTest(text):
                self.assertIn(text, " | ".join(self.again(change)["problems"]))
        self.assertEqual(len([p for p in self.again(lambda f: f.update({"effects/a.efx": b"sounds [ sound/gone.wav ] models [ models/gone.md3 ] deathfx [ gone/fx ]"}))["problems"] if "gone" in p]), 3)

    def test_the_manifest_knows_what_nothing_names(self):
        pk3, man = self.b.pk3(), self.b.pk3()[:-4] + ".json"
        with zipfile.ZipFile(pk3, "a") as z:
            z.writestr("maps/swtor_hollow.tcol", b"")
        self.assertEqual(package.check_pk3(pk3, self.base)["problems"], ["maps/swtor_hollow.tcol is in the pk3 and not in the manifest", "the pk3 is not the one that its manifest describes"])
        with open(man) as f:
            m = json.load(f)
        m["files"] += [{"path": "maps/swtor_hollow.tcol"}, {"path": "maps/swtor_hollow.theight"}]
        synth.write(man, json.dumps(dict(m, sha256=package.sha(pk3))))
        self.assertEqual(package.check_pk3(pk3, self.base)["problems"], ["maps/swtor_hollow.theight is in the manifest and not in the pk3"])
        synth.write(man, b"[]")
        self.assertEqual(package.check_pk3(pk3, self.base)["problems"], ["the manifest beside it is damaged"])
        os.remove(man)
        self.assertIn("no manifest beside it", " ".join(package.check_pk3(pk3, self.base)["notes"]))

    def test_the_sounds_of_a_native_effect(self):
        fx = {"swtorfx/%s.swfx" % swmap.key_of(synth.FX): b"", "swtorfx/a.snd": b"loop 1\nfile swtorfx/s/a0.wav 10.00\n"}
        self.assertIn("sound swtorfx/s/a0.wav is missing", " ".join(self.again(lambda f: f.update(fx))["problems"]))
        self.assertIn("no list of its files", " ".join(self.again(lambda f: f.update(fx, **{"swtorfx/s/a0.wav": b""}))["notes"]))

    def test_shaders_of_the_bsp_and_of_the_cooked_world(self):
        import struct

        def world(name):
            return lambda f: f.update({"maps/swtor_hollow.tworld": b"TWLD" + struct.pack("<7I", 2, 1, 0, 0, 0, 0, 0).ljust(108, b"\0") + name.ljust(80, b"\0")})
        self.assertEqual(self.again(world(b"textures/sw/a"))["problems"], [])
        self.assertEqual(self.again(world(b"textures/sw/gone"))["problems"], ["shader textures/sw/gone is missing (named by maps/swtor_hollow.tworld)"])
        starts = synth.entity("info_player_start", origin="0 0 32")
        self.assertEqual(self.again(lambda f: f.update({"maps/swtor_hollow.bsp": synth.brush_bsp([((0, 0, 0), (8, 8, 8), 1)], starts)}))["problems"], [])
        d = synth.brush_bsp([((0, 0, 0), (8, 8, 8), 1)], starts).replace(b"textures/system/caulk", b"textures/unknown/wall_")
        self.assertIn("shader textures/unknown/wall_ is missing", self.again(lambda f: f.update({"maps/swtor_hollow.bsp": d}))["problems"][0])

    def test_a_package_that_does_not_open_is_not_done(self):
        with patch.object(package, "check_pk3", lambda *a: {"problems": ["image x is missing"], "notes": []}), self.assertRaisesRegex(build.Failed, "image x is missing"):
            self.b.run(["package"], force=True)
        self.assertEqual(self.b.status()["package"]["state"], "failed")


class WalkTests(unittest.TestCase):
    """A room of 1024 by 1024 units with a wall, a step, a gap and a player clip."""
    ROOM = [((-512, -512, -16), (512, 512, 0), 1), ((100, -512, 0), (116, 512, 128), 1), ((-300, -512, 0), (-200, -100, 16), 1), ((-300, 100, 0), (-200, 512, 40), 1),
            ((-512, 500, 0), (512, 512, 200), 0x10)]

    def setUp(self):
        import tempfile
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name

    def world(self, boxes):
        return walk.Brushes(synth.write(os.path.join(self.root, "a.bsp"), synth.brush_bsp(boxes)))

    def test_a_box_is_stopped_where_it_touches(self):
        w = self.world(self.ROOM)
        f, normal, inside = w.trace([0, 0, 100], [0, 0, -100])
        self.assertAlmostEqual(100 - f * 200, 24 + walk.EPS, 3)
        self.assertEqual((list(normal), inside), ([0, 0, 1], False))
        f, normal, _ = w.trace([0, 0, 30], [200, 0, 30])
        self.assertAlmostEqual(f * 200, 100 - 15 - walk.EPS, 3)
        self.assertEqual(list(normal), [-1, 0, 0])
        self.assertTrue(w.trace([110, 0, 30], [200, 0, 30])[2])
        self.assertEqual(w.trace([0, 0, 200], [400, 0, 200]), (1.0, None, False))
        # (a shot passes what only stops a player)
        self.assertLess(w.trace([0, 450, 50], [0, 600, 50])[0], 1)
        self.assertEqual(w.trace([0, 450, 50], [0, 600, 50], np.zeros(3), np.zeros(3), walk.SOLID)[0], 1)

    def test_steps_walls_slopes_and_gaps(self):
        n = np.array([-np.sin(np.radians(60)), 0, np.cos(np.radians(60))])
        slope = [((200, -512, 0), (400, -300, 300), 1, [(tuple(n), float(n @ [200, 0, 0]))])]
        w = self.world(self.ROOM + slope)
        at = lambda x, y, z=24.2: np.array([x, y, z])
        self.assertEqual(w.walks(at(-400, -300), at(-250, -300, 40.2)), "")                 # up a step of 16
        self.assertEqual(w.walks(at(-400, 300), at(-250, 300, 64.2)), "blocked")            # not up one of 40
        self.assertEqual(w.walks(at(-250, 300, 64.2), at(-400, 300)), "")                   # but down
        self.assertEqual(w.walks(at(0, 0), at(200, 0)), "blocked")
        p, normal = w.stand([300, -400, 225])
        self.assertLess(normal[2], walk.WALKABLE)
        self.assertEqual(w.stand([110, 0, 24]), (None, "in_solid"))
        self.assertEqual(w.stand([0, 0, 400]), (None, "without_floor"))
        w = self.world([((-512, -512, -16), (-50, 512, 0), 1), ((50, -512, -16), (512, 512, 0), 1)])
        self.assertEqual(w.walks(at(-200, 0), at(200, 0)), "over_a_gap")

    def test_the_report(self):
        bsp = synth.write(os.path.join(self.root, "a.bsp"), synth.brush_bsp(self.ROOM))
        pts = [(-400, 0, 24), (0, 0, 24), (0, 200, 24), (300, 0, 24), (108, 0, 24), (0, 0, 900)]
        w = synth.write(os.path.join(self.root, "a.wnt"), synth.routes(pts, [(0, 1), (1, 2), (1, 3), (1, 4)]))
        r = walk.check(bsp, w, [([0, 0, 24], 0), ([108, 0, 24], 0), ([0, 0, 2000], 0), ([-250, 300, 45], 0)])
        self.assertEqual({k: r[k] for k in ("starts", "starts_good", "starts_in_solid", "starts_without_floor", "points", "points_in_solid", "points_without_floor", "links", "links_blocked")},
                         {"starts": 4, "starts_good": 1, "starts_in_solid": 2, "starts_without_floor": 1, "points": 6, "points_in_solid": 1, "points_without_floor": 1, "links": 4, "links_blocked": 1})
        self.assertEqual([x["raise_by"] for x in r["places"]["starts_in_solid"]], [None, 11])
        self.assertIn("2 of 4 player starts are inside something", r["text"])
        self.assertGreater(r["walls"], 0)
        empty = synth.write(os.path.join(self.root, "b.bsp"), synth.bsp("", models=1))
        self.assertIn("NicJK's own files", walk.check(empty)["note"])

    def test_a_compile_tells_it(self):
        c = tb.StepTests("test_all_steps_to_the_package_and_nothing_twice")
        c.setUp()
        self.addCleanup(c.doCleanups)
        c.ex.compile0 = c.ex.compile

        def compile_(rq):
            r = c.ex.compile0(rq)
            synth.write(r["bsp"], synth.brush_bsp([((-64, -64, 8), (64, 64, 200), 1)], synth.entity("info_player_deathmatch", origin="0 0 32")))
            return r
        c.ex.compile = compile_
        b = c.build()
        b.run(build.STEPS[:5])
        self.assertIn("1 of 1 player starts are inside something", b.status()["compile"]["message"])
        self.assertEqual(b._report("compile")["walk"]["starts_in_solid"], 1)
        with patch.object(walk, "check", lambda *a: 1 / 0):
            b.run(["compile"], force=True)
        self.assertEqual((b.status()["compile"]["state"], b._report("compile")["walk"]["error"]), ("done", "ZeroDivisionError: division by zero"))


class AuditTests(tb.ConvertTests):
    """The made-up Studio's room with something of every kind."""

    def test_every_record_is_in_the_map_or_told(self):
        for target in ("nicjk", "base_ja"):
            b, c = self.make(target, region={"rooms": ["cave"], "box": [0, 0, 16, 16]}, layers={"lights": False}, excluded=[synth.RECORD % 9])
            rows = audit.diagnostic(b)
            got = {x["record"][-2:]: (x["stage"], x["why"]) for x in rows}
            self.assertEqual({k: v[0] for k, v in got.items()}, {"04": "effects", "07": "effects", "09": "project", "0f": "convert", "11": "project", "13": "project", "14": "kind", "15": "source",
                                                                 **({} if target == "nicjk" else {"06": "effects", "08": "effects"})})
            self.assertEqual((got["09"][1], got["11"][1], got["13"][1], got["04"][1]), ("taken out by its id", "the layer is switched off", "outside the box", "the archives have no such effect"))
            self.assertEqual(sum(x["count"] for x in audit.summary(rows)), len(rows))
            self.assertEqual(next(x["at"] for x in rows if x["record"][-2:] == "04"), [5, 0, 2])
        # (a stray is known only after the conversion)
        b, c = self.make(region={"rooms": ["*"]})
        self.assertEqual([(x["record"][-2:], x["why"]) for x in audit.diagnostic(b) if x["stage"] == "convert" and x["layer"] == "props"], [("13", "far from the rest (left out)")])

    def test_region_squares_and_assets(self):
        b, _ = self.make(steps=build.STEPS[:2])
        with open(b.index_file(), encoding="utf-8") as f:
            index = json.load(f)
        r = audit.region(index, ["*"])
        self.assertEqual((r["counts"]["models"], r["counts"]["lights"], r["counts"]["player starts"]), (7, 1, 1))
        small = audit.region(index, ["cave"], [0, 0, 5, 5])
        self.assertLess(small["counts"]["models"], 7)
        self.assertEqual(audit.region(index, ["cave"], [0, 0, 5, 5, 50, 60])["counts"], {})
        q = audit.squares(index, ["*"], 16)
        self.assertEqual({k: sum(x["counts"].get(k, 0) for x in q) for k in r["counts"]}, r["counts"])
        self.assertEqual(q[0]["box"], [0, 0, 16, 16])
        inside = audit.region(index, ["*"], q[0]["box"])["counts"]
        self.assertEqual(inside, q[0]["counts"])                         # (a square gives exactly what it says)
        with self.assertRaises(ValueError):
            audit.squares(index, ["*"], 0)
        a = audit.assets(index)
        self.assertEqual(([x["path"] for x in a["missing"]], [x["path"] for x in a["effects_missing"]]), (["/art/test/gone.gr2", "/art/test/helper_box.gr2"], ["/art/fx/fxspec/env_gone.fxspec"]))
        mine = audit.assets(index, audit.used_assets(os.path.join(b.work, "extract")))
        self.assertEqual({k["kind"]: k["uses"] for k in mine["kinds"]}["gr2"], 6)

    def test_what_stands_in_one_place_twice(self):
        """A room that repeats another one's models: two states of one place, of which SWTOR shows one."""
        w = synth.full_world()
        again = [dict(r, id=r["id"] + 0x100, fields=dict(r["fields"])) for r in w["rooms"]["cave"][:5]]
        for r in again:
            if "parent" in r:
                r["parent"] += 0x100
        b, _ = self.make(steps=build.STEPS[:2], region={"rooms": ["*"]}, world={"rooms": {"cave": w["rooms"]["cave"], "cave_after": again, "hall": [dict(w["rooms"]["cave"][8], id=0x4000000000000999)]}})
        r = audit.overlaps(os.path.join(b.work, "extract"))
        self.assertEqual(r["count"], 6)
        self.assertRegex(b.status()["extract"]["message"], "6 stand where another one does; cave and cave_after look like two states of one place: choose one")
        self.assertEqual({tuple(x["rooms"]): (x["doubles"], x["states"]) for x in r["rooms"]}, {("cave", "cave_after"): (5, True), ("cave", "hall"): (1, True)})
        out = sorted(i for x in r["doubles"] for i in x["drop"])
        b = build.Build(synth.project(region={"rooms": ["*"]}, excluded=out), "nicjk", b.cfg, quiet)
        b.run(["extract"])
        self.assertEqual(audit.overlaps(os.path.join(b.work, "extract"))["count"], 0)


for _n in [n for n in dir(tb.ConvertTests) if n.startswith("test_")]:
    setattr(AuditTests, _n, None)                       # (those run in their own class)


def collection(folder, id_="mists", items=None, **more):
    items = [{"type": "effect", "path": synth.FX.replace("env_test_mist", "cast_glow"), "key": swmap.key_of(synth.FX.replace("env_test_mist", "cast_glow"))},
             {"type": "ability", "id": "1", "fqn": "abl.test", "effects": []}] if items is None else items
    return synth.write(os.path.join(folder, id_ + ".json"), json.dumps(dict({"format": "swfx-collection", "version": 1, "id": id_, "title": "Mists", "build": "x", "items": items}, **more)))


class LibraryTests(Case):
    def setUp(self):
        super().setUp()
        self.lib = self.cfg["swtor_fx_library"] = os.path.join(self.root, "library", "collections")
        os.makedirs(self.lib)
        self.tools = self.cfg["swtor_fx_tools"] = os.path.join(self.root, "tools")
        synth.effect_tool(self.tools)

    def test_a_collection_comes_into_the_package(self):
        collection(self.lib)
        with self.assertRaises(project.ProjectError):
            self.build(effect_collections=["../x"])
        b = self.build(effect_collections=["mists"])
        b.run(build.STEPS[:6])
        glow = library.collections(self.cfg)[0]["effects"][0]
        with zipfile.ZipFile(b.pk3()) as z:
            self.assertEqual({n for n in z.namelist() if n.endswith(".swfx")}, {"swtorfx/%s.swfx" % k for k in (glow["key"], swmap.key_of(synth.FX))})
            self.assertEqual([e["path"] for e in swmap.read_text(z.read("maps/swtor_hollow.swmap").decode())["effects"]], [synth.FX])       # (it is packed, not placed)
        self.assertIn("with the collections mists", b.status()["effects"]["message"])
        self.assertEqual(repeat.read(b.pk3())["effects"]["collections"][0]["id"], "mists")
        collection(self.lib, title="Other")
        self.assertEqual([b.valid(s) for s in ("effects", "compile")], ["changed: the effect collections", ""])
        os.remove(os.path.join(self.lib, "mists.json"))
        with self.assertRaisesRegex(build.Failed, "no collection mists"):
            b.run(["effects"])
        self.assertEqual(self.build("base_ja", effect_collections=["mists"])._collections(), [])

    def test_a_damaged_one_is_refused(self):
        fx = {"type": "effect", "path": synth.FX, "key": swmap.key_of(synth.FX)}
        for n, (items, more) in enumerate(([[dict(fx, key="0" * 16)], {}], [[dict(fx, path="../../x")], {}], [["x"], {}], [[fx] * 2001, {}], [[fx], {"format": "x"}], [[fx], {"version": 2}], [[fx], {"id": "other"}])):
            collection(self.lib, "bad_%d" % n, items, **more)
        synth.write(os.path.join(self.lib, "bad_9.json"), b"{")
        self.assertEqual([("error" in c, c["id"]) for c in library.collections(self.cfg)], [(True, "bad_%d" % n) for n in (0, 1, 2, 3, 4, 5, 6, 9)])
        self.assertIn("is not that of its path", library.collections(self.cfg)[0]["error"])

    def test_what_cannot_be_packed_is_counted(self):
        """The workspace knows some effects by their key only, and an ability by the keys of its effects."""
        fx = {"type": "effect", "path": synth.FX, "key": swmap.key_of(synth.FX)}
        collection(self.lib, items=[fx, {"type": "effect", "path": "", "key": "0123456789abcdef"}, {"type": "ability", "id": "5", "effects": ["0123456789abcdef"]}])
        c = library.collections(self.cfg)[0]
        self.assertEqual((len(c["effects"]), c["unnamed"], c["abilities"], library.told(c)), (1, 1, 1, "1 effects without a known name, 1 abilities cannot be packed"))
        b = self.build(effect_collections=["mists"])
        b.run(build.STEPS[:6])
        self.assertIn("with the collections mists (1 effects without a known name", b.status()["effects"]["message"])
        self.cfg["swtor_fx_library"] = os.path.dirname(self.lib)            # (the library itself, not the folder in it)
        self.assertEqual(library.collections(self.cfg), [c])

    def test_the_address_of_the_workspace(self):
        for a, good in (("http://127.0.0.1:8830", True), ("http://localhost:8830/", True), ("https://example.com", False), ("http://127.0.0.1.example.com", False), ("javascript:x", False), ("", False)):
            self.cfg["swtor_fx_workspace"] = a
            self.assertEqual(library.address(self.cfg, "0123456789abcdef").endswith(":8830/#effect=0123456789abcdef"), good, a)

    def test_an_effect_that_the_tool_makes_nothing_of(self):
        synth.effect_tool(self.tools, synth.FX)
        b = self.build()
        b.run(build.STEPS[:6])
        fx = b._report("effects")["effects"]
        self.assertEqual((fx["native"], fx["left_out"][-1]["why"]), (0, "NicJK's effect tool made no file of it"))
        with zipfile.ZipFile(b.pk3()) as z:
            self.assertNotIn("maps/swtor_hollow.swmap", z.namelist())


class AdoptTests(Case):
    """A finished export and compile are taken over by another version of MapForge, or after its state was lost."""

    def test_the_same_project_takes_them(self):
        b = self.build()
        b.run(build.STEPS[:6])
        s = b.state()
        for k in ("convert.nicjk", "compile.nicjk"):
            s[k]["inputs"] = "of an older version"
        build.files.write_json(b.state_file, s)
        self.assertEqual(b.valid("convert"), "its input changed")
        self.ex.calls.clear()
        self.assertEqual(b.adopt(), [("convert", ""), ("compile", "")])
        self.assertEqual([b.valid(x) for x in ("convert", "compile")], ["", ""])
        b.run(build.STEPS[:6])
        self.assertEqual(self.ex.calls, [])
        self.assertEqual(b.status()["package"]["state"], "done")

    def test_another_one_does_not(self):
        b = self.build()
        b.run(build.STEPS[:5])
        self.assertRegex(dict(self.build(title="Other", doors={"default": "open"}).adopt())["convert"], "in other words: title, doors_default")
        self.assertRegex(dict(self.build(overrides={"nicjk": {"texsize": 100}}).adopt())["convert"], "target.spec")
        light = self.build(overrides={"nicjk": {"light": "best"}})
        self.assertEqual(light.valid("compile"), "changed: the light")
        self.assertRegex(dict(light.adopt())["compile"], "another light step")
        self.assertRegex(dict(self.build("base_ja").adopt())["convert"], "no finished one")
        s = b.state()
        s["convert.nicjk"]["inputs"] = "x"
        build.files.write_json(b.state_file, s)
        synth.write(os.path.join(self.cfg["swtor_studio"], "modules", "jka_classic", "studio", "new.py"), "")
        self.assertRegex(dict(self.build().adopt())["convert"], "^extract|^scan")
        b = self.build()
        b.run(["scan", "extract"])
        self.assertRegex(dict(b.adopt())["convert"], "another version of the Studio")

    def test_an_export_of_the_version_before(self):
        """Its conversion holds the effects itself, and what became of them is in the worker's answer only."""
        self.cfg["swtor_fx_tools"] = os.path.join(self.root, "tools")
        synth.effect_tool(self.cfg["swtor_fx_tools"])
        b = self.build()
        b.run(build.STEPS[:6])
        first = package.sha(b.pk3())
        c, fx = b._report("convert"), b._report("effects")
        build.files.write_json(os.path.join(b.out, "convert.result.json"), {"effects": c.pop("converted")})
        c["effects"] = fx["effects"]
        c["export"]["extra_files"] += fx["files"]
        made = os.path.getmtime(b.report_file("convert"))
        build.files.write_json(b.report_file("convert"), c)
        os.utime(b.report_file("convert"), (made, made))
        os.remove(b.report_file("effects"))
        b.step_package()                                # (packing it again needs none of the new reports)
        self.assertEqual(package.sha(b.pk3()), first)
        s = b.state()
        s["convert.nicjk"]["inputs"] = "of the version before"
        del s["effects.nicjk"]
        build.files.write_json(b.state_file, s)
        self.assertEqual(b.adopt(), [("convert", ""), ("compile", "")])
        b.run(build.STEPS[:6])
        self.assertEqual(package.sha(b.pk3()), first)


class RepeatTests(Case):
    def test_from_the_manifest_to_the_same_files(self):
        b = self.build(notes="mine", doors={"default": "open"})
        b.run(build.STEPS[:6])
        p, other = repeat.project_of(b.pk3(), self.cfg)
        self.assertEqual((p, other), (b.p, []))
        m = repeat.read(b.pk3())
        self.assertEqual((m["centre"], m["tools"]["compiler"][:8], [x["what"] for x in m["not_in_the_map"]]), ([4, 1, 4], package.sha(b.studio["compiler"])[:8], ["effects"]))
        self.assertNotIn(os.path.basename(self.root), json.dumps(m))            # (no folder of this PC)
        self.cfg["swtor_out"], self.cfg["swtor_work"] = os.path.join(self.root, "out2"), os.path.join(self.root, "work2")
        again = build.Build(p, "nicjk", self.cfg, quiet)
        again.run(build.STEPS[:6])
        r = repeat.compare(b.pk3(), again.pk3())
        self.assertEqual((r["equal"], r["made"], len(r["files"]["same"])), (True, [], 6))

    def test_what_is_different_is_said(self):
        b = self.build()
        b.run(build.STEPS[:6])
        synth.write(os.path.join(self.cfg["swtor_assets"], "swtor_test.tor"), b"a patch of the game")
        synth.write(os.path.join(self.root, "studio", "compiler", "duracrete.exe"), b"a new one")
        self.assertEqual([x.split(":")[0] for x in repeat.project_of(b.pk3(), self.cfg)[1]], ["the game's archives", "Duracrete"])
        with open(b.pk3()[:-4] + ".json") as f:
            m = json.load(f)
        m["files"][0]["sha256"], m["source"] = "x", "y"
        gone = m["files"].pop()["path"]
        two = synth.write(os.path.join(self.root, "two.json"), json.dumps(m))
        r = repeat.compare(b.pk3(), two)
        self.assertEqual((r["equal"], r["made"], r["files"]["changed"], r["files"]["only first"]), (False, ["source"], [m["files"][0]["path"]], [gone]))
        del m["project"]
        synth.write(two, json.dumps(m))
        with self.assertRaisesRegex(project.ProjectError, "older version"):
            repeat.project_of(two, self.cfg)
        with self.assertRaisesRegex(project.ProjectError, "cannot be read"):
            repeat.read(os.path.join(self.root, "gone.json"))
        with self.assertRaisesRegex(project.ProjectError, "not the manifest"):
            repeat.read(synth.write(two, "{}"))


class CommandTests(Case):
    def run_(self, *args, code=0):
        out = io.StringIO()
        with patch.object(config, "load", lambda: self.cfg), contextlib.redirect_stdout(out):
            got = cli.main(list(args))
        self.assertEqual(got, code, out.getvalue())
        return out.getvalue()

    def test_from_the_search_to_the_opened_package(self):
        with patch.object(self.ex, "areas", lambda rq: {"areas": [{"id": synth.AREA, "name": "Test Hollow", "hint": "", "rooms": 2, "models": 1, "places": ["The Deep Cellar"], "art": ""}]}):
            self.assertIn("Test Hollow: The Deep Cellar", self.run_("areas", "cellar"))
            self.run_("areas", "attic", code=1)
        self.assertIn("1 models", self.run_("region", synth.AREA, "--rooms", "hall"))
        self.assertIn("0,0,8,8", self.run_("region", synth.AREA, "--squares", "8"))
        self.run_("region", synth.AREA, "--rooms", "attic", code=2)
        self.assertIn("saved", self.run_("new", synth.AREA, "--id", "hollow", "--box", "-1,-1,9,9", "--layers", "npcs,-audio", "--bots", "0", "--preset", "draft"))
        p = project.load(cli.path_of(self.cfg, "hollow"))
        self.assertEqual((p["region"]["box"], p["layers"]["npcs"], p["layers"]["audio"], p["preset"]), ([-1, -1, 9, 9], True, False, "draft"))
        self.assertIn('doors: {"default": "auto"} -> {"default": "open"}', self.run_("set", "hollow", "--doors", "open", "--box", "none", "--exclude", synth.RECORD % 9, "--override", "nicjk.texsize=1024", "--layers", "-npcs"))
        p = project.load(cli.path_of(self.cfg, "hollow"))
        self.assertEqual((p["region"]["box"], p["excluded"], p["overrides"], p["layers"]["npcs"]), (None, [synth.RECORD % 9], {"nicjk": {"texsize": 1024}}, False))
        self.assertIn("nothing changed", self.run_("set", "hollow"))
        self.run_("set", "hollow", "--include", synth.RECORD % 9, "--override", "nicjk.texsize=")
        self.assertEqual([project.load(cli.path_of(self.cfg, "hollow"))[k] for k in ("excluded", "overrides")], [[], {}])
        self.run_("set", "hollow", "--override", "nicjk.texsize=9999999", code=2)
        self.run_("build", "hollow", "--steps", "scan,extract,convert,effects,compile,package")
        self.assertIn("hollow nicjk convert  keep", self.run_("build", "hollow", "hollow", "--dry-run"))
        self.assertIn("complete with nothing but the original game's files", self.run_("pk3", build.Build(p, "nicjk", self.cfg).pk3()))
        self.assertIn("the archives have no such effect", self.run_("missing", "hollow"))
        self.assertIn("player starts (MAX_SPAWN_POINTS)", self.run_("limits", "hollow"))
        self.assertIn("not checked", self.run_("walk", "hollow"))
        self.assertIn("no compile yet", self.run_("log", "hollow"))
        self.assertIn("0 records stand", self.run_("doubles", "hollow"))
        self.assertIn("compile  done", self.run_("adopt", "hollow"))
        pk3 = build.Build(p, "nicjk", self.cfg).pk3()
        self.assertIn("hollow_two", self.run_("repeat", pk3, "--id", "hollow_two"))
        self.run_("set", "hollow_two", "--title", "Changed")
        self.assertIn("another name (--id)", self.run_("repeat", pk3, "--id", "hollow_two", code=2))
        self.assertIn("same       6", self.run_("compare", pk3, pk3))
        self.assertIn("hollow_two", self.run_("list"))
        self.assertRegex(self.run_("presets"), r"texsize +8192 +2048 +512")

    def test_settings_are_shown_and_changed(self):
        saved = {}
        with patch.object(config, "save_local", lambda v: saved.update(v)):
            self.assertIn("swtor_studio", self.run_("settings"))
            self.run_("settings", "swtor_fx_library", self.root)
            self.run_("settings", "port", "1", code=2)
        self.assertEqual(saved, {"swtor_fx_library": self.root})

    def test_the_help_names_every_command(self):
        with open(cli.__file__, encoding="utf-8") as f:
            text = f.read()
        known = set(re.findall(r'add\("(\w+)"\)', text)) | {"new", "set", "adopt", "missing", "limits", "walk", "log"}
        self.assertEqual(known, {x for x in re.findall(r"(?m)^  (\w+) ", cli.__doc__)})


class GameLogTests(unittest.TestCase):
    def test_a_log_with_dates_is_read_as_one_without(self):
        plain = ["Server: swtor_hollow", "--- Common Initialization Complete ---", "WARNING: Couldn't find image for shader x"]
        dated = lambda lines: "\n".join("2026-12-23 04:07:01 " * (1 + n % 2) + x for n, x in enumerate(lines))
        with patch.object(gametest, "_flat", lambda p: False):
            for bad in ([], ["ERROR: CM_LoadMap: no"], ["^1G_Spawn: no free entities"]):
                a, b = (gametest.judge("swtor_hollow", t, "ClientBegin: 0\nClientBegin: 1", 0, False, ["a.jpg"], 1) for t in ("\n".join(plain + bad), dated(plain + bad)))
                self.assertEqual((a, a["passed"], len(a["problems"])), (b, not bad, len(bad)))


class MemoryTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "measured by Windows")
    def test_the_most_that_a_process_and_its_children_took(self):
        import subprocess
        import sys
        child = "import time; x = bytearray(80 << 20); time.sleep(.2)"
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(.3); import subprocess, sys; subprocess.run([sys.executable, '-c', %r])" % child])
        m = studio.Memory(p.pid)
        p.wait()
        self.assertTrue(80 << 20 < m.peak() < 160 << 20, m.peak())
        m.close()
        self.assertIsNone(m.peak())
        self.assertIsNone(studio.Memory(0).peak())                      # (nobody's process: not known, no error)


class NewCallsTests(Case):
    def test_the_page_gets_what_the_command_line_shows(self):
        get = lambda path, **q: api.get(path, q, self.cfg)
        self.assertEqual(get("region", id=synth.AREA, rooms="hall")["counts"], {"models": 1})
        self.assertEqual(get("squares", id=synth.AREA, side="8")["squares"][0]["box"], [0, 0, 8, 8])
        for q in ({"side": "x"}, {"side": ""}):
            with self.assertRaises(api.Bad):
                get("squares", id=synth.AREA, **q)
        s = get("status")
        self.assertEqual(s["differences"]["nicjk"], targets.differences("nicjk"))
        self.assertNotIn("fx_max", [x["key"] for x in s["overrides"]["nicjk"]])
        api.post("project", {"project": dict(synth.project())}, None, None, self.cfg)
        with self.assertRaisesRegex(api.Bad, "no extract yet"):
            get("missing", id="hollow")
        b = self.build()
        b.run(build.STEPS[:6])
        self.cfg["swtor_fx_workspace"] = "http://127.0.0.1:8830"
        fx = get("effects", id="hollow")["effects"]
        self.assertEqual([(e["key"], e["at"], e["open"][-24:]) for e in fx if e["in_archives"]], [(swmap.key_of(synth.FX), [[4, 1, 4]], "#effect=" + swmap.key_of(synth.FX))])
        self.assertEqual([(x["stage"], x["count"]) for x in get("missing", id="hollow")["summary"]], [("effects", 1), ("project", 1)])
        self.assertEqual((get("doubles", id="hollow")["count"], get("log", id="hollow")), (0, {"log": "", "stopped": "", "warned": ""}))
        r = get("report", id="hollow", target="nicjk")
        self.assertEqual((r["effects"]["effects"]["left_out_all"], "effects" in r["convert"], r["compile"]["walk"]["brushes"]), (1, False, 0))
        self.assertEqual(api.post("adopt", {"id": "hollow", "target": "nicjk"}, None, None, self.cfg)["steps"], [{"step": "convert", "why": ""}, {"step": "compile", "why": ""}])
        r = api.post("repeat", {"file": '"%s"' % b.pk3()}, None, None, self.cfg)
        self.assertEqual((r["project"]["id"], r["different"]), ("hollow", []))
        api.post("project", {"project": dict(synth.project(), bots=3), "open": "hollow"}, None, None, self.cfg)
        self.assertEqual(api.post("repeat", {"file": b.pk3()}, None, None, self.cfg)["project"]["id"], "hollow_2")

    def test_a_job_of_an_older_version_gets_the_steps_of_today(self):
        old = {"id": "j", "kind": "swtor", "state": "stopped", "map": {}, "options": {}, "result": {}, "steps": {k: {"status": "done"} for k in jobs.STEPS["swtor"] if k != "s_effects"}}
        with patch.object(jobs, "JOBS", os.path.join(self.root, "jobs")), patch.object(jobs, "WORK", self.root):
            synth.write(os.path.join(self.root, "queue.json"), json.dumps({"order": ["j", "k"]}))
            for i, state in (("j", "stopped"), ("k", "done")):
                synth.write(os.path.join(self.root, "jobs", i, "job.json"), json.dumps(dict(old, id=i, state=state)))
            s = jobs.Store()
        self.assertEqual([s.jobs[i]["steps"]["s_effects"]["status"] for i in ("j", "k")], ["pending", "skipped"])


if __name__ == "__main__":
    unittest.main()
