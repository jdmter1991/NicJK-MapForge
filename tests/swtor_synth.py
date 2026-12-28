"""Made-up files in the shapes that the SWTOR map code reads: no game data, no Studio code."""
import json
import os
import shutil
import struct

AREA = "4611686000000000001"
FX = "/art/fx/fxspec/env_test_mist.fxspec"
RECORD = "40000000000000%02x"

BRUSH = """{
( 0 0 0 ) ( 0 1 0 ) ( 1 0 0 ) textures/x/y 0 0 0 1 1 0 0 0
( 0 0 8 ) ( 1 0 8 ) ( 0 1 8 ) textures/x/y 0 0 0 1 1 0 0 0
( 0 0 0 ) ( 1 0 0 ) ( 0 0 1 ) textures/x/y 0 0 0 1 1 0 0 0
( 0 8 0 ) ( 0 8 1 ) ( 1 8 0 ) textures/x/y 0 0 0 1 1 0 0 0
( 0 0 0 ) ( 0 0 1 ) ( 0 1 0 ) textures/x/y 0 0 0 1 1 0 0 0
( 8 0 0 ) ( 8 1 0 ) ( 8 0 1 ) textures/x/y 0 0 0 1 1 0 0 0
}
"""


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data if isinstance(data, bytes) else data.encode())
    return path


def entity(classname, **keys):
    return "{\n" + "".join('"%s" "%s"\n' % kv for kv in [("classname", classname), *keys.items()]) + "}\n"


def map_text(*entities, starts=1):
    return '{\n"classname" "worldspawn"\n' + BRUSH + "}\n" + "".join(entities) + "".join(
        entity("info_player_deathmatch", origin="%d 0 32" % (i * 64), angle="90") for i in range(starts))


def md3(vertices=3, triangles=1):
    surface = b"IDP3" + b"\0" * 64 + struct.pack("<5i", 0, 1, 1, vertices, triangles) + struct.pack("<5i", 0, 0, 0, 0, 108)
    head = b"IDP3" + struct.pack("<i", 15) + b"\0" * 64 + struct.pack("<9i", 0, 1, 0, 1, 0, 108, 108, 108, 108 + len(surface))
    return head + surface


def bsp(entities, **counts):
    """A .bsp whose lumps hold zeros, `counts` of each; its surfaces are flat ones."""
    from mapforge.swtor import limits
    index = {v: k for k, v in limits.LUMPS.items()}
    lumps = [b""] * 18
    lumps[0] = entities.encode() + b"\0"
    for k, n in counts.items():
        i = index[k.replace("_", " ")]
        lumps[i] = b"\0" * (n * limits.SIZES[i])
    at, head, body = 8 + 18 * 8, b"RBSP" + struct.pack("<i", 1), b""
    for x in lumps:
        head += struct.pack("<2i", at + len(body), len(x))
        body += x
    return head + body


def brush_bsp(boxes, entities='{\n"classname" "worldspawn"\n}\n'):
    """A .bsp whose world is these brushes: (lowest corner, highest corner, content[, extra sides as (normal, distance)])."""
    planes, sides, brushes, contents = [], [], [], sorted({b[2] for b in boxes})
    for lo, hi, content, *more in boxes:
        first = len(sides)
        for axis in range(3):
            for sign, v in ((-1, lo[axis]), (1, hi[axis])):
                planes.append(tuple(sign if i == axis else 0 for i in range(3)) + (sign * v,))
                sides.append((len(planes) - 1, contents.index(content), 0))
        for normal, dist in more[0] if more else ():
            planes.append((*normal, dist))
            sides.append((len(planes) - 1, contents.index(content), 0))
        brushes.append((first, len(sides) - first, contents.index(content)))
    lumps = [b""] * 18
    lumps[0] = entities.encode() + b"\0"
    lumps[1] = b"".join(struct.pack("<64s2i", b"textures/system/caulk", 0, c) for c in contents)
    lumps[2] = b"".join(struct.pack("<4f", *p) for p in planes)
    lumps[7] = struct.pack("<6f4i", *[0] * 6, 0, 0, 0, len(brushes))
    lumps[8] = b"".join(struct.pack("<3i", *b) for b in brushes)
    lumps[9] = b"".join(struct.pack("<3i", *s) for s in sides)
    at, head, body = 8 + 18 * 8, b"RBSP" + struct.pack("<i", 1), b""
    for x in lumps:
        head += struct.pack("<2i", at + len(body), len(x))
        body += x
    return head + body


def routes(points, links):
    """A bot route file: links are pairs, walked both ways."""
    to = [[b for a, b in links if a == i] + [a for a, b in links if b == i] for i in range(len(points))]
    return "".join("%d 0 0.000000 (%.1f %.1f %.1f) { %s} 100.0\n" % (i, *p, "".join("%d " % t for t in to[i])) for i, p in enumerate(points))


def material(name, content=1):
    return struct.pack("<64s2I", name.encode(), content, 0)


def theight(size=33, step=64.0, height=0.0, hole=None):
    """One square tile of ground."""
    cells = (size - 1) * (size - 1)
    bits = bytearray((cells + 7) // 8)
    if hole is not None:
        bits[hole // 8] |= 1 << hole % 8
    tile = struct.pack("<3f2f2f2IIf2I", 0, 0, 0, step, 0, 0, step, size, size, 0, 0.0, 0, 0xFFFFFFFF if hole is None else 0)
    return (struct.pack("<4s5I", b"THGT", 1, 1, 1, size * size, len(bits)) + material("ground") + tile.ljust(76, b"\0") +
            struct.pack("<%df" % (size * size), *[height] * (size * size)) + bytes(bits))


def tcol(places, content=1):
    """One flat square of 64 units, a floor, at each of `places`."""
    d = struct.pack("<4s6I", b"TCOL", 1, 1, 1, 4, 2, len(places)).ljust(36, b"\0") + material("floor", content)
    d += struct.pack("<10I", 0, 4, 0, 2, *[0] * 6)
    d += struct.pack("<12f", 0, 0, 0, 64, 0, 0, 0, 64, 0, 64, 64, 0)
    d += struct.pack("<3I2H", 0, 1, 2, 0, 1) + struct.pack("<3I2H", 1, 3, 2, 0, 1)
    for x, y, z in places:
        d += (struct.pack("<I", 0) + struct.pack("<12f", 1, 0, 0, x, 0, 1, 0, y, 0, 0, 1, z)).ljust(76, b"\0")
    return d


def effect_tool(folder, leave_out=""):
    """A stand-in for NicJK's effect tool: one file for each effect, one particle file for all."""
    write(os.path.join(folder, "swtorfx", "__init__.py"), "")
    write(os.path.join(folder, "swtorfx", "pack.py"), """import json, os, sys
sys.path.insert(0, %r)
from mapforge.swtor import swmap
out, name, fx = sys.argv[2], sys.argv[3], sys.argv[6:]
files = {"swtorfx/%%s.swfx" %% swmap.key_of(x): "x" for x in fx if x != %r}
files.update({"swtorfx/0123456789abcdef.prt": "x", "ext_data/swtorfx.cfg": ""})
files["swtorfx/%%s.json" %% name] = json.dumps({"files": sorted(files)})
files["swtorfx/%%s.index" %% name] = " ".join(fx)
for n, t in files.items():
    p = os.path.join(out, *n.split("/"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        f.write(t)
""" % (os.path.dirname(os.path.dirname(os.path.abspath(__file__))), leave_out))


# A stand-in for the Studio's modules, as far as the worker calls them.
STUDIO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "made_up_studio")


def world(**extra):
    """Two rooms: a model with a child, an effect, an effect that the archives do not have, one outside a small box, a helper."""
    from mapforge.swtor.layers import FIELD
    fx = str(FIELD["fxspecname"])

    def rec(n, asset, pos=(0, 0, 0), **k):
        return dict({"id": int(RECORD % n, 16), "asset": asset, "pos": pos, "rot": (0, 0, 0), "scale": (1, 1, 1), "fields": {}}, **k)
    cave = [rec(1, 10, (4, 1, 4), rot=(0, 90, 0)), rec(2, 10, (1, 0, 0), parent=int(RECORD % 1, 16)),
            rec(3, 11, (2, 0, 2), scale=(2, 2, 2), fields={fx: "\\env_test_mist", str(FIELD["fxrespawndelay"]): 3.0, str(FIELD["fxmaxspawndistance"]): 20}),
            rec(4, 11, (3, 0, 3), fields={fx: "\\env_gone"}), rec(5, 11, (90, 0, 90), fields={fx: "\\env_test_mist"}), rec(6, 12, (5, 0, 5)), rec(7, 99, (5, 0, 5))]
    return dict({"id": AREA, "rooms": {"cave": cave, "hall": [rec(8, 10, (6, 0, 6))]}, "files": ["/art/test/rock.gr2", FX],
                 "assets": {"10": "/art/test/rock.gr2", "11": "/engine/fxspec.fxp", "12": "/art/test/helper_box.gr2"}}, **extra)


def full_world(**extra):
    """One room with something of every kind that a conversion has to keep, replace, leave out or report."""
    from mapforge.swtor.layers import FIELD
    fx, hidden, event = (str(FIELD[k]) for k in ("fxspecname", "hidden", "playevent"))
    assets = {"10": "/art/test/rock.gr2", "11": "/engine/fxspec.fxp", "12": "/art/test/helper_box.gr2", "13": "/art/test/crate.gr2", "14": "/art/test/door.gr2",
              "15": "/art/test/gone.gr2", "16": "/server/test/lamp.spn_p", "17": "/engine/wwiseaudio.wws", "18": "/engine/fill.lit", "19": "/engine/start.spn_pt"}
    n = 0
    rows = []

    def add(asset, pos, rot=(0, 0, 0), scale=(1, 1, 1), parent=0, **fields):
        nonlocal n
        n += 1
        rows.append({"id": int(RECORD % n, 16), "asset": asset, "pos": pos, "rot": rot, "scale": scale, "fields": fields, **({"parent": int(RECORD % parent, 16)} if parent else {})})
    add(10, (4, 1, 4), (10, 90, 20), (1, 2, 1))                             # 1  a rock, turned about every axis
    add(10, (1, 0, 0), (0, 30, 0), parent=1)                                # 2  one that hangs on it
    add(11, (0, 1, 0), (0, 0, 45), parent=1, **{fx: "\\env_test_mist"})     # 3  an effect that the parent's uneven size bends
    add(11, (5, 0, 2), **{fx: "\\env_gone"})                               # 4  not in the archives
    add(11, (6, 0, 6), (0, 45, 0), **{fx: "\\env_test_mist"})              # 5
    add(11, (6.1, 0, 6), **{fx: "\\env_test_mist"})                        # 6  31 units beside 5
    add(11, (7, 0, 2), **{fx: "\\env_test_fire", hidden: 1})               # 7  hidden
    add(11, (2, 0, 7), **{fx: "\\env_res_point"})                          # 8  there is no converted form of it
    add(10, (9, 0, 9))                                                      # 9
    add(16, (9, 0, 9))                                                      # 10 a lamp that is only an effect, where 9 stands
    add(11, (1, 0, 1), **{fx: "\\env_test_fire"})                          # 11
    add(13, (3, 0, 9))                                                      # 12 a crate
    add(14, (12, 0, 3), (0, 90, 0))                                         # 13 a door
    add(17, (5, 1, 5), **{event: "Play_hum_lp"})                            # 14
    add(17, (6, 1, 9), **{event: "Play_bang"})                              # 15 a sound that is over at once
    add(15, (7, 0, 7))                                                      # 16 a model that cannot be read
    add(18, (5, 3, 5))                                                      # 17 a light
    add(19, (8, 0, 3))                                                      # 18 a player start
    add(10, (900, 0, 900))                                                  # 19 far away
    add(12, (2, 0, 2))                                                      # 20 a helper
    add(11, (2, 0, 3), **{fx: ""})                                          # 21 an effect without a name
    return dict({"id": AREA, "rooms": {"cave": rows}, "assets": assets, "placeables": {assets["16"]: "fx:\\env_test_mist"},
                 "files": [assets[k] for k in ("10", "13", "14")] + [FX.replace("env_test_mist", x) for x in ("env_test_mist", "env_test_fire", "env_res_point")]}, **extra)


def installation(root, made=world, **extra):
    """Folders and settings of a made-up PC with the game data of `made`. -> config"""
    from mapforge.swtor.layers import FIELD
    root = str(root)
    write(os.path.join(root, "game", "Assets", "swtor_test.tor"), b"not an archive")
    write(os.path.join(root, "game", "Assets", "world.json"), json.dumps(dict(made(**extra), fields=FIELD, brush=BRUSH)))
    shutil.copytree(STUDIO, os.path.join(root, "studio", "modules", "jka_classic", "studio"), ignore=shutil.ignore_patterns("__pycache__"), dirs_exist_ok=True)
    write(os.path.join(root, "studio", "compiler", "duracrete.exe"), b"none")
    write(os.path.join(root, "studio", "compiler", "blank.bsp"), bsp(entity("info_player_deathmatch", origin="0 0 32"), models=1, surfaces=2))
    import io
    import zipfile
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("textures/stock/wall.jpg", b"")
        f.writestr("models/stock/box.md3", b"")
    write(os.path.join(root, "ja", "base", "assets0.pk3"), z.getvalue())
    os.makedirs(os.path.join(root, "engine"), exist_ok=True)
    import sys
    return {"python": sys.executable, "swtor_assets": os.path.join(root, "game", "Assets"), "swtor_studio": os.path.join(root, "studio"), "swtor_compiler": "",
            "swtor_base_game": os.path.join(root, "ja", "base"), "swtor_work": os.path.join(root, "work"), "swtor_out": os.path.join(root, "out"), "swtor_fx_tools": "",
            "swtor_nicjk": os.path.join(root, "engine"), "swtor_ja": os.path.join(root, "engine"), "swtor_install": "", "nicjk_build": "",
            "bench_lock": os.path.join(root, "bench.lock"), "lock_tag": "test"}


def project(**keys):
    from mapforge.swtor import project as pr
    return pr.check(dict({"schema": "mapforge.swtor/1", "id": "hollow", "title": "Test Hollow", "area": {"id": AREA, "name": "Test Hollow"},
                          "targets": ["nicjk", "base_ja"], "preset": "draft", "bots": 0}, **keys))
