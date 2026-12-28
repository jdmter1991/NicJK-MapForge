"""SWTOR maps: space, .swmap, project files, targets, places that may be written to. Made-up data only."""
import cmath
import math
import os
import random
import tempfile
import unittest

import numpy as np

import swtor_synth as synth
from mapforge.swtor import layers, limits, nav, project, source, space, swmap, targets


def placed(pos, rot, scale):
    return space.worlds([{"id": 1, "pos": pos, "rot": rot, "scale": scale}])[1]


class SpaceTests(unittest.TestCase):
    def test_up_is_up_and_nothing_is_mirrored(self):
        self.assertAlmostEqual(np.linalg.det(space.C), 1.0)
        np.testing.assert_allclose(space.point([1, 0, 0], [0, 0, 0]), [310, 0, 0], atol=1e-9)
        np.testing.assert_allclose(space.point([0, 1, 0], [0, 0, 0]), [0, 0, 310], atol=1e-9)
        np.testing.assert_allclose(space.point([0, 0, 1], [0, 0, 0]), [0, -310, 0], atol=1e-9)

    def test_point_and_back(self):
        c = [12.5, -3, 700]
        for p in ([0, 0, 0], [1.25, -7, 33], [-900, 12, 4]):
            np.testing.assert_allclose(space.back(space.point(p, c), c), p, atol=1e-9)

    def test_child_follows_its_parent(self):
        w = space.worlds([{"id": 2, "parent": 1, "pos": (1, 0, 0)}, {"id": 1, "pos": (10, 0, 0), "rot": (0, 90, 0), "scale": (2, 2, 2)}])
        np.testing.assert_allclose(w[2][:3, 3], [10, 0, -2], atol=1e-9)

    def test_a_ring_of_parents_ends(self):
        w = space.worlds([{"id": 1, "parent": 2, "pos": (1, 0, 0)}, {"id": 2, "parent": 1, "pos": (0, 1, 0)}])
        self.assertTrue(np.isfinite(w[1]).all())

    def test_axes_give_the_placement_back(self):
        rnd = random.Random(5)
        for i in range(60):
            scale = [rnd.uniform(0.2, 3) for _ in range(3)]
            if i % 3 == 0:
                scale[i % 2] *= -1
            w = placed((1, 2, 3), [rnd.uniform(-180, 180) for _ in range(3)], scale)
            a, s, bent = space.axes_and_scale(w)
            self.assertLess(bent, 1e-6)
            self.assertAlmostEqual(np.linalg.det(a), 1.0, places=6)
            np.testing.assert_allclose(a.T * s, space.C @ w[:3, :3], atol=1e-9)

    def test_box_is_half_open_and_takes_heights(self):
        self.assertTrue(space.inside([0, 5, 0], [0, 0, 16, 16]))
        self.assertFalse(space.inside([16, 5, 0], [0, 0, 16, 16]))
        self.assertFalse(space.inside([1, 5, 1], [0, 0, 16, 16, 0, 4]))

    def test_the_order_of_the_turns(self):
        """A record is turned about z, then x, then y. Each turn is done here on its own, as a complex number."""
        def turned(v, i, j, degrees):
            c = complex(v[i], v[j]) * cmath.exp(1j * math.radians(degrees))
            v = list(v)
            v[i], v[j] = c.real, c.imag
            return v
        rot = (20, 50, 70)
        for p in ((1, 0, 0), (0, 1, 0), (0, 0, 1), (0.3, -2, 5)):
            want = turned(turned(turned(p, 0, 1, rot[2]), 1, 2, rot[0]), 2, 0, rot[1])
            np.testing.assert_allclose(space.rotation(rot) @ p, want, atol=1e-12)
        np.testing.assert_allclose(placed((1, 2, 3), rot, (2, 3, 4)) @ (1, 0, 0, 1), [*(space.rotation(rot) @ (2, 0, 0) + (1, 2, 3)), 1], atol=1e-12)

    def test_bent_axes_become_the_nearest_rotation(self):
        """Something turned below something scaled unevenly has no right angles. A placement needs a rotation all the same."""
        records = [{"id": 1, "scale": (4, 1, 1)}, {"id": 2, "parent": 1, "rot": (0, 0, 45)}, {"id": 3, "parent": 1, "rot": (0, 0, 45), "scale": (1, 1, -1)},
                   {"id": 4, "scale": (1, 0, 1)}, {"id": 5, "scale": (0, 0, 0)}]
        w = space.worlds(records)
        for i in w:
            with self.subTest(i):
                a, s, bent = space.axes_and_scale(w[i])
                np.testing.assert_allclose(a @ a.T, np.eye(3), atol=1e-9)
                self.assertAlmostEqual(np.linalg.det(a), 1.0)
                self.assertEqual(bent > 1, i in (2, 3))
                self.assertEqual(s[2] < 0, i == 3)
        a, s, bent = space.axes_and_scale(w[2])
        # (x and y of the source lie 14 degrees from the long axis; the rotation between them is 45 degrees from both)
        self.assertAlmostEqual(bent, 45 - math.degrees(math.atan2(1, 4)), places=3)
        np.testing.assert_allclose(np.abs(a[0]), [math.sqrt(0.5), 0, math.sqrt(0.5)], atol=1e-9)
        rnd = random.Random(9)
        m = space.C @ w[2][:3, :3]
        for _ in range(300):
            other = space.C @ space.rotation([rnd.uniform(-180, 180) for _ in range(3)])
            self.assertGreaterEqual(np.linalg.norm(m - other), np.linalg.norm(m - a.T) - 1e-9)

    def test_the_centre_is_the_exporters_own(self):
        c = np.array([12.5, -3, 700])
        np.testing.assert_allclose(space.centre_of(lambda p: space.point(p, c)), c, atol=1e-9)
        for wrong in (lambda p: space.point(p, c) * 0.5, lambda p: space.point(p, c)[[1, 0, 2]], lambda p: space.point(p, c) * (1, -1, 1)):
            with self.assertRaises(ValueError):
                space.centre_of(wrong)


class SwmapTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, "a.swmap")
        axes, scale = space.axes_and_scale(placed((0, 0, 0), (10, 20, 30), (1, 2, 0.5)))[:2]
        self.rows = [{"path": synth.FX, "record": synth.RECORD % n, "origin": [n, -2.5, 1e-9], "axes": axes, "scale": scale, "respawn": 3, "random": 0, "near": 0, "far": 20}
                     for n in (9, 2)]

    def test_written_placements_are_read_back(self):
        text = swmap.write(self.path, "swtor_a", "00ff", self.rows, "maps/swtor_a.tfx")
        r = swmap.read(self.path)
        self.assertEqual([r["map"], r["units"], r["source"], r["fallback"]], ["swtor_a", 310.0, "00ff", "maps/swtor_a.tfx"])
        self.assertEqual([e["record"] for e in r["effects"]], [synth.RECORD % 2, synth.RECORD % 9])
        np.testing.assert_allclose(r["effects"][0]["axes"], self.rows[0]["axes"], atol=1e-6)
        self.assertEqual(r["effects"][0]["far"], 20)
        self.assertNotIn("e-", text)
        self.assertEqual(text, swmap.write(self.path, "swtor_a", "00ff", self.rows[::-1], "maps/swtor_a.tfx"))

    def test_names_of_the_game_become_one_form(self):
        for n in ("\\env_test_mist", "/env_test_mist.fxspec", "Env_Test_Mist", "art/fx/fxspec/env_test_mist", "/resources/art/fx/fxspec/env_test_mist.fxspec"):
            self.assertEqual(swmap.canonical(n), synth.FX)
        for n in ("", None, "../x", "c:\\x", 'a"b', "//server/x"):
            with self.assertRaises(ValueError):
                swmap.canonical(n)

    def test_key_is_lookup3(self):
        self.assertEqual(len(swmap.key_of(synth.FX)), 16)
        self.assertNotEqual(swmap.key_of(synth.FX), swmap.key_of(synth.FX + "x"))
        # (the key under which the archives of the game hold this name)
        self.assertEqual(swmap.key_of("/art/fx/fxspec/env_kor_res_point.fxspec"), "7d9ab58407a24d2f")

    def test_faults_name_their_line(self):
        good = swmap.write(self.path, "swtor_a", "00ff", self.rows)
        cases = {"swmap 2": good.replace("swmap 1", "swmap 2"), "announced": good.replace("effects 2", "effects 3"), "key": good.replace(swmap.key_of(synth.FX), "0" * 16),
                 "canonical": good.replace("env_test", "ENV_test"), "fields": good.replace(" 20 40", " 40"), "unknown": good + "what 1\n",
                 "finite": good.replace(" -2.5 ", " nan "), "rotation": good.replace(" -2.5 0 ", " -2.5 0 9"), "before": good.replace("effects 2\n", "")}
        for name, text in cases.items():
            with self.subTest(name), self.assertRaises(ValueError) as e:
                self.assertNotEqual(text, good)
                swmap.read_text(text)
            if name not in ("announced",):
                self.assertIn("line ", str(e.exception))
        with self.assertRaises(ValueError):
            swmap.read_text("")
        swmap.read_text("// a remark\n\n" + good)

    def test_nothing_is_written_when_a_number_is_none(self):
        self.rows[0]["origin"] = [float("nan"), 0, 0]
        with self.assertRaises(ValueError):
            swmap.write(self.path, "swtor_a", "00ff", self.rows)
        self.assertFalse(os.path.exists(self.path))

    def test_a_fault_names_the_record(self):
        for key, value, text in (("origin", [0, float("inf"), 0], "finite"), ("axes", np.eye(3) * 2, "rotation"), ("axes", np.diag([1, 1, -1]), "mirrored"), ("path", synth.FX.replace("mist", "m\u00e4st"), "ASCII"),
                                 ("scale", [1, 1], "fields")):
            with self.subTest(text), self.assertRaisesRegex(ValueError, "%s.*%s" % (synth.RECORD % 9, text)):
                swmap.write(self.path, "swtor_a", "00ff", [dict(self.rows[0], **{key: value}), self.rows[1]])
        self.assertFalse(os.path.exists(self.path))


class ProjectTests(unittest.TestCase):
    def test_defaults_are_filled_in(self):
        p = synth.project(title="", layers={"npcs": True})
        self.assertEqual(p["title"], "Test Hollow")
        self.assertTrue(p["layers"]["npcs"] and p["layers"]["props"])
        self.assertFalse(p["layers"]["zones"])

    def test_wrong_projects_say_why(self):
        for key, value, text in (("schema", "mapforge.swtor/2", "schema"), ("id", "../x", "id"), ("area", {"id": 4611686000000000001}, "string"), ("colour", 1, "unknown key"),
                                 ("region", {"rooms": []}, "rooms"), ("region", {"rooms": ["a/b"]}, "room"), ("region", {"rooms": ["*"], "box": [5, 0, 1, 1]}, "corner"),
                                 ("region", {"rooms": ["*"], "box": [0, 0, 1]}, "box"), ("layers", {"sky": True}, "layers"), ("excluded", ["12"], "excluded"),
                                 ("doors", {"default": "ajar"}, "doors"), ("targets", [], "targets"), ("targets", ["jka"], "target"), ("preset", "best", "preset"),
                                 ("overrides", {"nicjk": {"texsize": 9}}, "texsize"), ("overrides", {"base_ja": {"shared_col": "also"}}, "NicJK only"),
                                 ("spawns", [[1, 2, 3]], "spawns"), ("bots", 99, "bots"), ("title", 'a "b"', "title"), ("test", {"seconds": 1}, "test"),
                                 # (a misspelt key must not be dropped in silence, nor a wrong option of a target that is not chosen)
                                 ("region", {"rooms": ["*"], "boxx": [0, 0, 1, 1]}, "boxx"), ("area", {"id": synth.AREA, "nmae": "x"}, "nmae"), ("test", {"secs": 5}, "secs"),
                                 ("overrides", {"nicjk": {"texsise": 512}}, "texsise"), ("overrides", {"both": {}}, "both"), ("notes", 5, "notes"),
                                 ("overrides", {"nicjk": {"fx_max": 10}}, "base_ja only"), ("overrides", {"nicjk": {"fog_scale": 0}}, "fog_scale"),
                                 # (names that would collide with another project's or target's map, or that the exporter shortens)
                                 ("id", "hollow_bja", "_bja"), ("id", "hollow_", "id"), ("id", "a" * 29, "28")):
            with self.subTest(key=key, value=value), self.assertRaises(project.ProjectError) as e:
                synth.project(**{key: value})
            self.assertIn(text, str(e.exception))

    def test_saved_and_loaded(self):
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "p", "hollow.json")
            p = project.save(synth.project(), f)
            self.assertEqual(project.load(f), p)
            with open(f, "w") as h:
                h.write("{")
            with self.assertRaises(project.ProjectError):
                project.load(f)

    def test_slug(self):
        self.assertEqual(project.slug("Forgotten Cavern!"), "forgotten_cavern")
        for t in ("", "4 Horns", "Ünder " * 20, "Hollow BJA", "BJA", "x" * 27 + " y", "a_bja_bja"):
            with self.subTest(t):
                synth.project(id=project.slug(t))
        names = set()
        for _ in range(12):
            names.add(project.free_id("The long name of a very long place", names))
        self.assertEqual(len(names), 12)
        for n in names:
            synth.project(id=n)

    def test_wrong_options_of_a_target_that_is_not_chosen(self):
        with self.assertRaisesRegex(project.ProjectError, "texsize"):
            synth.project(targets=["nicjk"], overrides={"base_ja": {"texsize": 9}})

    def test_none_is_none(self):
        """0 effects or people are none; the exporter takes a 0 for as many as fit."""
        t = targets.resolve("base_ja", "draft", {"fx_max": 0, "npc_max": 0})["spec"]
        self.assertEqual((t["effects"], t["npcs"]), (False, False))
        self.assertNotIn(0, (t.get("fx_max"), t.get("npc_max")))
        self.assertEqual(targets.resolve("base_ja", "draft", {"fx_max": 5})["spec"]["fx_max"], 5)

    def test_targets_never_share_a_map_name(self):
        ids = [n for n in ("a", "a" * 28, "a" * 27, "a" * 24, "a_bj", "a__b", "abja") if synth.project(id=n)]
        names = {targets.map_name(n, t) for t in targets.TARGETS for n in ids}
        self.assertEqual(len(names), 2 * len(ids))
        self.assertTrue(all(len("maps/%s.bsp" % x) < 64 for x in names))
        # (the exporter keeps 32 characters of a name, without _ at its ends)
        self.assertTrue(all(len(targets.short_id(n, t)) <= 32 and not targets.short_id(n, t).endswith("_") for t in targets.TARGETS for n in ids))

    def test_field_names_are_hashes(self):
        self.assertEqual(layers.NAME_OF[0xc2676f38], "fxspecname")
        self.assertEqual(layers.named_fields({0xc2676f38: "a\nb", 1: 0.5}), {"fxspecname": "a b", "00000001": 0.5})


class SourceTests(unittest.TestCase):
    def test_no_output_into_a_game(self):
        with tempfile.TemporaryDirectory() as d:
            c = synth.installation(d)
            for bad in (os.path.join(d, "ja", "base", "maps"), os.path.join(d, "steamapps", "common", "x"), os.path.join(d, "GameData", "base"), os.path.join(c["swtor_assets"], "x"), ""):
                with self.subTest(bad), self.assertRaises(ValueError):
                    source.guard_output(bad, c["swtor_assets"])
            source.guard_output(c["swtor_out"], c["swtor_assets"])

    def test_fingerprint_follows_the_archives(self):
        with tempfile.TemporaryDirectory() as d:
            c = synth.installation(d)
            a = source.assets_of(os.path.join(d, "game"))
            self.assertEqual(a, os.path.normpath(c["swtor_assets"]))
            one = source.fingerprint(a)
            self.assertEqual(one, source.fingerprint(a))
            synth.write(os.path.join(a, "swtor_test.tor"), b"patched archive")
            self.assertNotEqual(one, source.fingerprint(a))


class LimitTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = tmp.name

    def check(self, target, *entities, starts=1, **files):
        f = synth.write(os.path.join(self.base, "maps", "a.map"), synth.map_text(*entities, starts=starts))
        for n, d in files.items():
            synth.write(os.path.join(self.base, *n.split("|")), d)
        return limits.broken(limits.check_export(target, f, self.base))

    def test_a_small_map_is_fine_for_both(self):
        self.assertEqual(self.check("nicjk"), [])
        self.assertEqual(self.check("base_ja"), [])

    def test_the_map_file_is_counted(self):
        self.check("nicjk")
        e = limits.read_map(os.path.join(self.base, "maps", "a.map"))
        self.assertEqual([(x["brushes"], x["sides"]) for x in e], [(1, 6), (0, 0)])
        with open(os.path.join(self.base, "maps", "a.map"), "a") as f:
            f.write("{\n")
        with self.assertRaises(ValueError):
            limits.read_map(os.path.join(self.base, "maps", "a.map"))

    def test_each_limit_is_named(self):
        many = [synth.entity("target_speaker", origin="0 0 0")] * 900
        self.assertIn("MAX_GENTITIES", self.check("base_ja", *many)[0])
        self.assertEqual(self.check("nicjk", *many), [])
        fx = [synth.entity("fx_runner", fxFile="sw/e%d" % i) for i in range(70)]
        self.assertTrue(any("MAX_FX" in x for x in self.check("base_ja", *fx)))
        self.assertTrue(any("player starts" in x for x in self.check("nicjk", starts=0)))
        self.assertTrue(any("MAX_WORLD_COORD" in x for x in self.check("nicjk", synth.entity("target_position", origin="70000 0 0"))))
        self.assertTrue(any("misc_model_breakable" in x for x in self.check("base_ja", synth.entity("misc_model_breakable"))))
        self.assertEqual(self.check("nicjk", synth.entity("misc_model_breakable")), [])

    def test_files(self):
        big = synth.entity("func_static", model2="models/a.md3")
        self.assertTrue(any("SHADER_MAX_VERTEXES" in x for x in self.check("base_ja", big, **{"models|a.md3": synth.md3(1000, 10)})))
        self.assertEqual(self.check("base_ja", big, **{"models|a.md3": synth.md3(999, 2000)}), [])
        self.assertTrue(any("MAX_QPATH" in x for x in self.check("nicjk", **{"textures|%s.png" % ("n" * 70): b""})))
        os.remove(os.path.join(self.base, "textures", "n" * 70 + ".png"))
        self.assertTrue(any("NicJK" in x for x in self.check("base_ja", **{"maps|a.swmap": b""})))

    def test_compiled_map(self):
        f = os.path.join(self.base, "maps", "a.bsp")
        start = synth.entity("info_player_start", origin="0 0 0")
        synth.write(f, synth.bsp(start, lightmaps=2, models=1, surfaces=3))
        checks, counts = limits.check_bsp("base_ja", f)
        self.assertEqual((limits.broken(checks), counts["surfaces"], counts["lightmaps"]), ([], 3, 2))
        synth.write(f, synth.bsp(start, lightmaps=257, models=600))
        text = " ".join(limits.broken(limits.check_bsp("base_ja", f)[0]))
        self.assertIn("MAX_LIGHTMAPS", text)
        self.assertIn("MAX_SUBMODELS", text)
        with open(f, "rb") as h:
            d = h.read()
        synth.write(f, d[:-1000])
        with self.assertRaises(ValueError):
            limits.check_bsp("base_ja", f)


class NavTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = tmp.name

    def test_ground_and_objects(self):
        synth.write(os.path.join(self.base, "maps", "a.theight"), synth.theight(9, 64, 5.0, hole=0))
        synth.write(os.path.join(self.base, "maps", "a.tcol"), synth.tcol([(100, 200, 50), (0, 0, 70)]))
        t = nav.shared_collision(self.base, "a")
        self.assertEqual(len(t), 63 * 2 + 4)
        self.assertTrue((nav._up(t) > 0).all())
        self.assertTrue(np.isclose(t[:, :, 2], 50).any() and np.isclose(t[:, :, 2], 70).any())
        self.assertIsNone(nav.shared_collision(self.base, "b"))
        synth.write(os.path.join(self.base, "maps", "a.tcol"), synth.tcol([(0, 0, 0)], content=0x20))
        self.assertEqual(len(nav.read_tcol(os.path.join(self.base, "maps", "a.tcol"))[0]), 0)

    def test_routes_on_open_ground(self):
        synth.write(os.path.join(self.base, "maps", "a.theight"), synth.theight(17, 128))
        w = os.path.join(self.base, "botroutes", "a.wnt")
        r = nav.routes(nav.shared_collision(self.base, "a"), [([1000, 1000, 30], 0)], w, log=lambda t: None)
        self.assertEqual(r["anchors_on_route"], 1)
        self.assertEqual(os.listdir(os.path.dirname(w)), ["a.wnt"])
        pts, links = nav.read_wnt(w)
        far = nav.spread(pts, links, 4)
        self.assertEqual(len(far), 4)
        self.assertGreater(min(math.dist(a, b) for i, a in enumerate(far) for b in far[:i]), 500)


if __name__ == "__main__":
    unittest.main()
