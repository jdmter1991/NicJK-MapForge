import json
import os

import numpy as np

import swtorefx
import swtormapx
import tworld

# What the test wants to see go another way: {"scale": 100, "door": true, "sound": true}
QUIRKS = {}


def obj_y_up(compiler):
    return True


def portal_slabs(portals, to_game):
    return []


class MapExport:
    def __init__(self, areas, wardrobe, fs, game):
        self.areas, self.sw = areas, areas.sw
        QUIRKS.update(self.sw.world.get("quirks", {}))

    def collect(self, aid, room, section=None, skip=None):
        rooms = self.areas.rooms(aid)["rooms"] if room == "***" else [room]
        out = dict(place=[], patches=[], lights=[], spawns=[], effects=[], sounds=[], waters=[], people=[], portals=[], zones=[], rooms=[], ambience={})

        def here(p):
            ground = np.array([p[0], p[2]])
            return section is None or bool(((ground >= section[:2]) & (ground < section[2:4])).all())
        for r in rooms:
            if r in (skip or ()):
                continue
            d = self.areas.room(aid, r, pack=False)
            for row in d["place"]:
                m = np.array(row[1:], np.float64).reshape(4, 4).T
                if here(m[:3, 3]):
                    out["place"].append((d["models"][int(row[0])], m))
            for k in ("lights", "sounds"):
                out[k] += [x for x in d[k] if here(x)]
            out["spawns"] += [x for x in d["markers"]["spawn"] if here(x)]
            out["effects"] += [e for e in d["effects"] if here(e["matrix"][12:15])]
            out["rooms"].append(r)
        return out

    def estimate(self, spec):
        d = self.collect(spec["area"], spec["room"], spec.get("section"), spec.get("rooms_out"))
        return {"objects": len(d["place"]), "ram": 1}

    def export(self, spec, log=print):
        d = self.collect(spec["area"], spec["room"], spec.get("section"), spec.get("rooms_out"))
        if not spec.get("section"):
            d["place"] = [x for x in d["place"] if np.abs(x[1][:3, 3]).max() < 500]
        if not d["place"]:
            return {"error": "Nothing in it."}
        at = np.array([m[:3, 3] for _, m in d["place"]])
        middle = (at.min(0) + at.max(0)) / 2
        size = QUIRKS.get("scale", 310)

        def to_game(p):
            q = (np.asarray(p, np.float64) - middle) * size
            return np.stack([q[..., 0], -q[..., 2], q[..., 1]], -1)
        portal_slabs(d["portals"], to_game)
        name = "swtor_" + spec["name"]
        folder = os.path.join(spec["folder"], name)
        base = os.path.join(folder, "base")
        for x in ("maps", "shaders", "scripts"):
            os.makedirs(os.path.join(base, x), exist_ok=True)
        stats, ents, files = dict(placed=0, lights=len(d["lights"]), spawns=0), [], []
        still, items = [], []
        for path, m in d["place"]:
            kind = swtormapx.mover_kind(path, "", 1.0) if spec["doors"] else ""
            (items if kind else still).append((path, m, kind) if kind else (path, m))
        d["place"] = still
        drawn = [(p, m) for p, m in still if self.sw.exists(p)]
        stats["placed"] = len(drawn)
        turn = np.diag([1.0, -1.0, 1.0]) @ np.eye(3)[[0, 2, 1]]
        tworld.PLACED[:] = [(to_game(m[:3, 3]), turn @ m[:3, :3] @ turn.T) for _, m in drawn]
        for p in d["spawns"] or [[*middle, 0]]:
            o = to_game(p[:3])
            ents.append('{\n"classname" "info_player_deathmatch"\n"origin" "%.1f %.1f %.1f"\n"angle" "%d"\n}\n' % (*o, round(np.degrees(p[3])) - 90))
            stats["spawns"] += 1
        if spec["sounds"]:
            try:
                if QUIRKS.get("sound"):
                    raise RuntimeError("no codec")
                for x, y, z, event in d["sounds"]:
                    if event.endswith("_lp"):
                        ents.append('{\n"classname" "target_speaker"\n"origin" "%.3f %.3f %.3f"\n"noise" "sound/x.wav"\n}\n' % tuple(to_game([x, y, z])))
            except RuntimeError as e:
                stats["sound_error"] = str(e)
        lo, hi = to_game(at).min(0) - 1024, to_game(at).max(0) + 1024
        if spec["effects"] and d["effects"]:
            maker, native = swtorefx.EffectMaker(base, "sw_" + spec["name"]), []
            if spec.get("cooked"):
                ents += swtorefx.place(d["effects"], maker, to_game, None, lo, hi, stats, limit=0, files_max=None, collect=native)
                with open(os.path.join(base, "maps", name + ".tfx"), "w") as f:
                    json.dump([x[2] for x in native], f)
                files.append("maps/%s.tfx" % name)
            else:
                ents += swtorefx.place(d["effects"], maker, to_game, None, lo, hi, stats, limit=int(spec.get("fx_max") or 1200), files_max=int(spec["fx_files_max"]))
        if items:
            try:
                ents += swtormapx.movers(items, {"fail": QUIRKS.get("door")}, to_game, stats)
            except Exception as e:
                stats["mover_error"] = str(e)
        with open(os.path.join(base, "maps", name + ".map"), "w") as f:
            f.write('{\n"classname" "worldspawn"\n' + self.sw.world["brush"] + "}\n" + "".join(ents))
        with open(os.path.join(base, "shaders", name + ".shader"), "w") as f:
            f.write("textures/sw/a\n{\n\t{\n\t\tmap textures/stock/wall.jpg\n\t}\n}\n")
        with open(os.path.join(base, "scripts", name + ".arena"), "w") as f:
            f.write('{\nmap "%s"\nlongname "%s"\n}\n' % (name, spec["longname"]))
        log("exported", 1.0)
        return dict(name=name, folder=folder, map=os.path.join(base, "maps", name + ".map"), mdir=None, tdir="textures/sw", edir="effects/sw_" + spec["name"], sdir=None, shader=name,
                    extra_files=files, obj_y_up=spec["obj_y_up"], stats=stats, notes=["1 of 9 textures will not show"], textures={"problems": 1})

    def compile(self, res, compiler, log=print, light="fast", cpu="all", embree=True):
        log("compiling with %s, %s, %s" % (light, cpu, embree))
        if light not in ("quick", "fast", "best") or cpu != "two" or embree:
            return {"error": "wrong options"}
        with open(os.path.join(os.path.dirname(compiler), "blank.bsp"), "rb") as f:
            data = f.read()
        with open(res["map"][:-4] + ".bsp", "wb") as f:
            f.write(data)
        return dict(pk3="", size=len(data), log="compiled", report=None, notes=["a note of the compiler"], memory=1)
