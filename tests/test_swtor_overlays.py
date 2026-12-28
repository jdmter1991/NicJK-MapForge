import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from mapforge.swtor import overlays

FLOOR = "textures/m/floor\n{\n\t{\n\t\tmap $lightmap\n\t}\n\t{\n\t\tmap textures/m/floor.png\n\t\tblendFunc GL_DST_COLOR GL_ZERO\n\t}\n}\n"
LIT = "textures/m/%s_tw\n{\n\tsurfaceparm nolightmap\n\t{\n\t\tmap textures/m/%s.png\n\t\trgbGen lightingDiffuse\n\t}\n}\n"
DIRT = "textures/m/dirt\n{\n\tsurfaceparm trans\n\tpolygonOffset\n\t{\n\t\tmap textures/m/dirt.png\n\t\tblendFunc GL_DST_COLOR GL_ZERO\n\t\trgbGen identity\n\t}\n}\n"
TEXT = FLOOR + LIT % ("floor", "floor") + DIRT + LIT % ("dirt", "dirt") + LIT % ("alone", "alone")


def world(*materials, version=2):
    head = b"TWLD" + struct.pack("<2I", version, len(materials)) + bytes(100)
    return head + b"".join(n.encode().ljust(64, b"\0") + struct.pack("<3fI", 1, 1, 1, f) for n, f in materials) + b"the rest"


def flags(w):
    return [struct.unpack_from("<I", w, 112 + 80 * i + 76)[0] for i in range(struct.unpack_from("<I", w, 8)[0])]


class Overlays(unittest.TestCase):
    def test_only_the_overlay(self):
        w = world(("textures/m/floor_tw", 5 << 16), ("textures/m/dirt_tw", 200 << 8), ("textures/m/alone_tw", 0), ("textures/m/gone_tw", 0))
        t, out, done = overlays.repair(TEXT, w)
        self.assertEqual(done, ["textures/m/dirt_tw"])
        self.assertEqual(flags(out), [5 << 16, 200 << 8 | 33, 0, 0])
        self.assertEqual((len(out), out[-8:]), (len(w), b"the rest"))
        self.assertEqual(t, TEXT.replace(LIT % ("dirt", "dirt"), DIRT.replace("m/dirt\n", "m/dirt_tw\n", 1)))

    def test_twice_changes_nothing(self):
        t, out, _ = overlays.repair(TEXT, world(("textures/m/dirt_tw", 0)))
        self.assertEqual(overlays.repair(t, out), (t, out, []))

    def test_line_ends_of_windows(self):
        t, _, done = overlays.repair(TEXT.replace("\n", "\r\n"), world(("textures/m/dirt_tw", 0)))
        self.assertEqual((len(done), t.count("GL_DST_COLOR GL_ZERO"), t.count("\n") - t.count("\r\n")), (1, 3, 0))

    def test_same_material_twice(self):
        t, out, done = overlays.repair(TEXT, world(("textures/m/dirt_tw", 0), ("textures/m/dirt_tw", 2)))
        self.assertEqual((flags(out), len(done), t.count("textures/m/dirt_tw\n")), ([33, 35], 2, 1))

    def test_other_files(self):
        w = world(("textures/m/dirt_tw", 0), version=3)
        self.assertEqual(overlays.repair(TEXT, w), (TEXT, w, []))
        w = world(("textures/m/dirt_tw", 0))[:130]
        self.assertEqual(overlays.repair(TEXT, w), (TEXT, w, []))
        with self.assertRaises(ValueError):
            overlays.repair(TEXT, b"RBSP" + bytes(200))


if __name__ == "__main__":
    unittest.main()
