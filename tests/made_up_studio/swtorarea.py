import cmath
import math
import os
import re

import numpy as np

from swtor import area

HELPERS = re.compile("helper")


def gom_name(path):
    return path


WAY = [1]                 # -1: everything is turned the other way round


def spin(v, plane, degrees):
    """A point turned in the plane of two of its coordinates, as a complex number."""
    c = complex(v[plane[0]], v[plane[1]]) * cmath.exp(1j * math.radians(WAY[0] * degrees))
    v = list(v)
    v[plane[0]], v[plane[1]] = c.real, c.imag
    return v


def carry(rec, by, p):
    """Where a point of a record's own space is in the room: scaled, turned about z, x and y, moved, then through its parents."""
    p = [a * s for a, s in zip(p, rec["scale"])]
    p = spin(spin(spin(p, (0, 1), rec["rot"][2]), (1, 2), rec["rot"][0]), (2, 0), rec["rot"][1])
    p = [a + b for a, b in zip(p, rec["pos"])]
    up = by.get(rec.get("parent"))
    return carry(up, by, p) if up else p


def four(rec, by):
    """The sixteen numbers of a placement, column after column."""
    o = carry(rec, by, (0, 0, 0))
    out = []
    for e in ((1, 0, 0), (0, 1, 0), (0, 0, 1)):
        out += [a - b for a, b in zip(carry(rec, by, e), o)] + [0]
    return out + o + [1]


class Areas:
    def __init__(self, sw):
        self.sw = sw

    def list(self):
        return {"areas": [dict(id=self.sw.world["id"], name="Test Hollow", rooms=2, models=1, places=["Hollow"], art="test", hint=os.environ["DURASTEEL_EXPORT_BASE"])]}

    def rooms(self, aid):
        if aid != self.sw.world["id"]:
            return {"error": "unknown"}
        return {"rooms": sorted(self.sw.world["rooms"]), "info": [{"room": "cave", "name": "Cave", "kind": "outdoor"}]}

    def assets_of(self, aid):
        return {int(k): v for k, v in self.sw.world["assets"].items()}

    def placeables(self):
        return self.sw.world.get("placeables", {})

    def room(self, aid, room, pack=True):
        """A room's records by kind. Names and hashes of fields come from world.json, which the test wrote."""
        recs = area.objects(self.sw.read("/%s.dat" % room) or [])
        by, table, key = {r["id"]: r for r in recs}, self.assets_of(aid), self.sw.world["fields"]
        # (what a test wants another version of the Studio to do: {"orphans": true} forgets the parents, {"turned": true} see WAY)
        quirks = self.sw.world.get("quirks", {})
        by, WAY[0] = {} if quirks.get("orphans") else by, -1 if quirks.get("turned") else 1
        out = dict(models=[], place=[], meta=[], srcs=[""], doors=[], patches=[], lights=[], waters=[], sounds=[], ambience={}, portals=[], zones=[], people=[], effects=[],
                   markers={"spawn": []}, textures={})
        late = []
        for r in recs:
            path = table.get(r["asset"], "")
            path = self.placeables().get(path, path) if path.endswith(".spn_p") else path
            m = four(r, by)
            if path.startswith("fx:"):
                late.append(dict(name=path[3:], matrix=[round(v, 5) for v in m]))
            elif path.endswith(".fxp"):
                name = str(r["fields"].get(key["fxspecname"]) or "")
                if name:
                    out["effects"].append(dict(name=name, matrix=[round(v, 5) for v in m]))
            elif path.endswith(".wws"):
                out["sounds"].append([*m[12:15], r["fields"][key["playevent"]]])
            elif path.endswith(".lit"):
                out["lights"].append([*m[12:15], 1, 1, 1, 5, 1])
            elif path.endswith(".spn_pt"):
                out["markers"]["spawn"].append([*m[12:15], 0.0])
            elif path.endswith(".gr2") and not HELPERS.search(path):
                if path not in out["models"]:
                    out["models"].append(path)
                if "door" in path:
                    out["doors"].append(len(out["place"]))
                out["place"].append([out["models"].index(path), *m])
                out["meta"].append([0, "%016X" % r["id"]])
        out["effects"] += late
        out["place"] = np.array(out["place"], np.float32).reshape(-1, 17)
        return out
