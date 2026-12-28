"""docs/swtor.md against the code: every function that its table names is there."""
import os
import re
import unittest

from mapforge import config


def places(text):
    """[(file, name)] of `file.py: one, two` in a table."""
    out = []
    for f, names in re.findall(r"`([\w/]+\.(?:py|js)): ([\w, ]+)`", text):
        out += [(f, n.strip()) for n in names.split(",")]
    return out


def source_of(name):
    for d in ("mapforge/swtor", "mapforge", ""):
        p = os.path.join(config.ROOT, *d.split("/"), *name.split("/"))
        if os.path.isfile(p):
            with open(p, encoding="utf-8") as f:
                return f.read()
    return ""


class TableTests(unittest.TestCase):
    def test_what_the_table_names_is_there(self):
        with open(os.path.join(config.ROOT, "docs", "swtor.md"), encoding="utf-8") as f:
            text = f.read()
        found = places(text)
        self.assertGreater(len(found), 60)
        for f, n in found:
            with self.subTest("%s: %s" % (f, n)):
                self.assertRegex(source_of(f), r"(?m)\b(?:def|class|function) %s\b|^%s *=" % (n, n))

    def test_no_row_without_an_answer(self):
        """A stage of the reference has its counterpart, or the reason why there is none."""
        with open(os.path.join(config.ROOT, "docs", "swtor.md"), encoding="utf-8") as f:
            part = f.read().split("## 9. ")[1].split("\n## ")[0]
        rows = [[c.strip() for c in x.strip("|\n").split("|")] for x in part.splitlines() if x.startswith("| ")]
        rows = [r for r in rows if r[0] != "Stage of the reference"]
        self.assertGreater(len(rows), 50)
        for r in rows:
            with self.subTest(r[0]):
                self.assertEqual(len(r), 4)
                self.assertRegex(r[2], r"^(run|adapter|own|missing)")
                if r[2].startswith("missing"):
                    self.assertRegex(r[2], r"missing[^:]*: \w")
                else:
                    self.assertTrue(places(r[1]))
                    self.assertRegex(r[3], r"^[TRFU]( [TRFU])*$")


if __name__ == "__main__":
    unittest.main()
