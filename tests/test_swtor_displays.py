import unittest

from mapforge.swtor import displays, finishing


class ShipDisplays(unittest.TestCase):
    def setUp(self):
        self.name = "all_arch_imp_fort_holoc_6cbf_m"
        self.text = "textures/sw_test/" + self.name + """
{
    {
        map textures/sw_test/panel.png
        blendFunc GL_ONE GL_ONE
        rgbGen identity
        glow
        tcMod scroll 0.02 0
    }
}
"""

    def test_project_and_bound(self):
        for newline in ("\n", "\r\n", "\r\r\n"):
            source = self.text.replace("\n", newline)
            changed = displays.correct(source)
            self.assertEqual(changed, displays.correct(changed))
            self.assertEqual(changed.count("tcGen vector"), 1)
            self.assertIn("tcMod scroll 0.02 0", changed)
            self.assertIn("GL_SRC_ALPHA GL_ONE_MINUS_SRC_ALPHA", changed)
            self.assertNotIn("glow", changed)

    def test_unrelated(self):
        for other in ("forcefield", "engine_suv", "lamp", "tech_console_tw"):
            text = self.text.replace(self.name, other)
            self.assertEqual(text, displays.correct(text))
        for text in (self.text.replace("sw_test", "elsewhere"), self.text.replace("scroll", "rotate"),
                     self.text.replace("glow", "alphaGen vertex"), self.text.replace("glow", "}\n    {")):
            self.assertEqual(text, displays.correct(text))

    def test_package(self):
        path = "shaders/swmap_test.shader"
        result = finishing.materials([path], lambda _: self.text.encode(), cooked=False)
        self.assertEqual(result[path].decode(), displays.correct(self.text))
