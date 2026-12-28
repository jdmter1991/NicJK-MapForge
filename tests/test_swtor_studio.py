"""Regression tests for the Studio workflow, using generated data only."""
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from mapforge.swtor import allrooms, finishing, starts, targets, worker
from mapforge.swtor.recipes import RECIPES
from swtor_synth import brush_bsp, entity


class StudioFixes(unittest.TestCase):
    def test_external_room_requires_file(self):
        area = SimpleNamespace(rooms=lambda d: ["first"])
        archive = SimpleNamespace(exists=lambda p: p == "/world/areas/123/hidden.dat")
        allrooms.patch(archive, area, "123")
        data = b"".join(struct.pack("<I", len(s)) + s + b"\0" for s in [b"hidden", b"missing"])
        self.assertEqual(area.rooms(data), ["first", "hidden"])

    def test_studio_recipes(self):
        self.assertEqual(len(RECIPES), 5)
        for key, r in RECIPES.items():
            settings = {k: v for k, v in r.items() if k not in ("area", "section", "starts", "rooms_out", "preset")}
            t = targets.resolve("nicjk", r["preset"], settings)
            spec = worker._spec(dict(target=t, layers={}, area=r["area"], name=key, rooms=["*"], box=r["section"], out="."))
            self.assertEqual(spec["section"], r["section"])
            self.assertTrue(spec["room_light"])
            self.assertFalse(spec["npcs"])
            self.assertEqual(spec["cooked"], key in ("tython", "imperial_fleet", "jedi_temple_ruins"))
            self.assertFalse(targets.resolve("base_ja", r["preset"])["spec"]["cooked"])

    def test_floor_and_lift(self):
        entities = entity("worldspawn") + entity("info_player_start", origin="0 0 32")
        entities += entity("trigger_multiple", target="swlift2") + entity("trigger_multiple", target="door")
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "m.bsp"
            f.write_bytes(brush_bsp([((-220,-220,-24),(220,220,0),1)], entities))
            result = starts.repair(f, fleet=True, count=3)
            self.assertEqual(len(result), 3)
            data = f.read_bytes()
            o, n = struct.unpack_from("<ii", data, 8)
            self.assertNotIn(b"swlift2", data[o:o+n])
            self.assertIn(b"door", data[o:o+n])
            self.assertEqual(data[o:o+n].count(b"info_player_"), 3)

    def test_legacy_repeat_and_events(self):
        placement = lambda i: struct.pack("<6f2H2f", *([0]*6), i, 0, 100, 0)
        data = struct.pack("<4sII64s64s", b"TFX1", 2, 2, b"smoke", b"hyperspace") + placement(0) + placement(1)
        files = {"m.tfx": data, "effects/smoke.efx": b"particle {\nlife 100\n}\nparticle {\nlife 9000\n}\n"}
        out = finishing.effects("m.tfx", files, files.__getitem__, lambda msg: None)
        self.assertNotIn(b"hyperspace", out["m.tfx"])
        self.assertIn(b"9000", out["effects/smoke_l.efx"])
        self.assertEqual(struct.unpack_from("<f", out["m.tfx"], len(data)-8)[0], 9000)

    def test_blending(self):
        def shader(suffix, blend):
            return "textures/p%s\n{\n\t{\n\t\tmap p\n%s\t\trgbGen vertex\n\t}\n}\n" % (suffix, blend)
        world = bytearray(192)
        struct.pack_into("<4sII", world, 0, b"TWLD", 2, 1)
        struct.pack_into("<64s", world, 112, b"textures/p_tw")
        text = shader("", "\t\tblendFunc GL_ONE GL_ONE\n") + shader("_m", "") + shader("_tw", "")
        files = {"m.shader": text.encode(), "m.tworld": world}
        out = finishing.materials(files, files.__getitem__)
        self.assertEqual(out["m.shader"].count(b"blendFunc GL_ONE GL_ONE"), 3)
        self.assertEqual(struct.unpack_from("<I", out["m.tworld"], 188)[0], 33)
