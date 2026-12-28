"""The process that runs the user's Durasteel Studio: python -m mapforge.swtor.worker <request.json>.

The only module that imports the Studio. It gets every path from the request, writes only below the request's own folders
and leaves its answer in the request's result file. mapforge/swtor/studio.py starts it, one process per call."""
import collections
import json
import math
import os
import re
import sys
import time
import traceback

import numpy as np

from . import files, layers, space, swmap

T0 = time.time()


def say(text, frac=None):
    text = re.sub(r"\s+", " ", str(text)).strip()
    print(("[%d/100] " % round(100 * max(0.0, min(1.0, frac))) if frac is not None else "") + text, flush=True)


class Studio:
    """The Studio's modules, opened on the archives."""

    def __init__(self, rq):
        self.rq = rq
        sys.dont_write_bytecode = True
        sys.path.insert(0, rq["studio"])
        os.makedirs(rq["cache"], exist_ok=True)
        import swtordata
        swtordata.CACHE = rq["cache"]
        self.sw = swtordata.SWTOR({"swtor_dir": rq["assets"]}, None)
        if self.sw.open() is None:
            raise RuntimeError(self.sw.error or "the archives could not be opened")
        import swtorarea
        if rq.get("area") and hasattr(getattr(swtorarea, "area", None), "rooms"):
            from . import allrooms
            allrooms.patch(self.sw, swtorarea.area, rq["area"])
        self.mod = swtorarea
        self.areas = swtorarea.Areas(self.sw)
        self._names()

    def _names(self):
        """The Studio finds a ground texture's file by its name list; its page makes that list once, so must we."""
        p = os.path.join(self.rq["cache"], "names.txt")
        if os.path.isfile(p):
            return
        import subprocess
        # (another worker may be at it: a list that is only half written is none)
        with files.hold(p + ".lock", None, lambda: say("waiting: another run reads the archives' file names")):
            if os.path.isfile(p):
                return
            say("Reading the archives' file names (once, some minutes)")
            subprocess.run([sys.executable, "-B", os.path.join(self.rq["studio"], "swtor_names.py"), self.rq["assets"], p + ".tmp"], check=True)
            if not os.path.isfile(p + ".tmp"):
                raise RuntimeError("the Studio's name list was not made: " + p)
            # Studio derives <stem>_kinds.npz from the temporary name. Its
            # sound-bank lookup needs the companion beside the final list.
            kinds = p + "_kinds.npz"
            if os.path.isfile(kinds):
                files.replace(kinds, os.path.splitext(p)[0] + "_kinds.npz")
            files.replace(p + ".tmp", p)

    def records(self, aid, room):
        from swtor import area
        d = self.sw.read("/world/areas/%s/%s.dat" % (aid, room.lower()))
        return area.objects(d) if d else []            # (looked up at each call: _Filter stands in its place during an export)

    def rooms(self, aid):
        r = self.areas.rooms(aid)
        if r.get("error"):
            raise RuntimeError("no area %s in the archives" % aid)
        return r

    def helper(self, path):
        return bool(self.mod.HELPERS.search(path))

    def placeable(self, path):
        """What a .spn_p record shows: a model's path, 'fx:<effect>' or ''."""
        return self.areas.placeables().get(self.mod.gom_name(path), "")


def do_areas(st, rq):
    out = []
    for a in st.areas.list()["areas"]:
        out.append({"id": str(a["id"]), "name": a.get("name") or "", "hint": a.get("hint") or "", "rooms": a.get("rooms", 0),
                    "models": a.get("models", 0), "places": a.get("places") or [], "art": a.get("art") or ""})
    return {"areas": out}


def _kind(st, rec, path):
    lay, why = layers.layer_of(path, "terrain" in rec, st.helper)
    shown = path
    if layers.ext_of(path) == "spn_p":
        shown = st.placeable(path)
        if shown.startswith("fx:"):
            lay = "fx"
        elif not shown:
            lay, why = "diagnostic", "a placeable without a model"
    if layers.ext_of(path) == "gr2" and lay == "props" and "pos" not in rec:
        lay, why = "diagnostic", "no position"
    return lay, why, shown


def _effect_name(rec, shown):
    return (shown[3:] if shown.startswith("fx:") else str(rec["fields"].get(layers.FIELD["fxspecname"]) or "")).strip()


def _hidden(rec):
    return bool(rec["fields"].get(layers.FIELD["hidden"]))


def do_scan(st, rq):
    """The source index of one area: its rooms with what they hold, where, and every asset that they name."""
    aid = rq["area"]
    table = st.areas.assets_of(aid)
    rr = st.rooms(aid)
    info = {i["room"]: i for i in rr["info"]}
    used = collections.Counter()
    effects = collections.Counter()
    rooms = []
    for n, room in enumerate(rr["rooms"]):
        say("room %s" % room, n / max(1, len(rr["rooms"])))
        recs = st.records(aid, room)
        w = space.worlds(recs)
        cnt, kinds, pts = collections.Counter(), collections.Counter(), []
        for r in recs:
            path = table.get(r["asset"], "")
            lay, _, shown = _kind(st, r, path)
            cnt[lay] += 1
            kinds[layers.ext_of(path) or ("ground" if "terrain" in r else "(none)")] += 1
            if path:
                used[path] += 1
            if lay == "fx":
                name = _effect_name(r, shown)
                if name and name != "0":
                    effects[name] += 1
            if "pos" in r and lay in ("props", "terrain", "fx", "lights", "spawns", "water"):
                p = w[r["id"]][:3, 3]
                pts.append([round(float(p[0]), 2), round(float(p[2]), 2), round(float(p[1]), 2), lay[0]])
        i = info.get(room) or {}
        a = np.array([p[:3] for p in pts], np.float64) if pts else None
        rooms.append({"room": room, "name": i.get("name") or room, "group": i.get("group") or "", "kind": i.get("kind") or "",
                      "records": len(recs), "layers": dict(cnt), "kinds": dict(kinds), "points": pts,
                      "box": [round(float(v), 2) for v in (a[:, 0].min(), a[:, 1].min(), a[:, 0].max(), a[:, 1].max(), a[:, 2].min(), a[:, 2].max())]
                      if a is not None else None})
    assets, missing = [], 0
    for path, n in sorted(used.items()):
        there = st.sw.exists(path)
        virtual = path.startswith(("/engine/", "/server/")) or layers.ext_of(path) not in ("gr2", "mag", "wws")
        if not there and not virtual:
            missing += 1
        assets.append({"path": path, "uses": n, "layer": layers.layer_of(path, False, st.helper)[0], "in_archives": bool(there)})
    fx = []
    for name, n in sorted(effects.items()):
        try:
            p = swmap.canonical(name)
            fx.append({"name": name, "path": p, "key": swmap.key_of(p), "uses": n, "in_archives": bool(st.sw.exists(p))})
        except ValueError as e:
            fx.append({"name": name, "path": "", "key": "", "uses": n, "in_archives": False, "error": str(e)})
    return {"area": aid, "rooms": rooms, "assets": assets, "effects": fx, "missing_assets": missing}


def _number(v):
    """A field that is a number in some records and a string in others; 0 when it is neither."""
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _use(lay, rid, at, box, on, excluded):
    """What becomes of a record. The ground goes by the middle of each patch, which only the exporter works out."""
    if lay in ("encounter", "cinematic", "helpers", "diagnostic"):
        return "not converted"
    if rid in excluded:
        return "excluded"
    if not on.get(lay, layers.LAYERS[lay][1]):
        return "layer off"
    if at is not None and lay != "terrain" and not space.inside(at, box):
        return "outside"
    return "used"


def do_extract(st, rq):
    """Every record of the chosen rooms with what becomes of it, and the effect placements. Nothing is left out silently."""
    aid, box, on, excluded = rq["area"], rq.get("box"), rq["layers"], {x.lower() for x in rq.get("excluded") or []}
    table = st.areas.assets_of(aid)
    all_rooms = st.rooms(aid)["rooms"]
    rooms = all_rooms if rq["rooms"] == ["*"] else rq["rooms"]
    unknown = [r for r in rooms if r not in all_rooms]
    if unknown:
        raise RuntimeError("no such room in this area: " + ", ".join(unknown))
    state, by_layer = collections.Counter(), collections.defaultdict(collections.Counter)
    fx, models, ids, twice = [], set(), set(), 0
    F = layers.FIELD
    out_p, fx_p = os.path.join(rq["out"], "records.jsonl"), os.path.join(rq["out"], "effects.json")
    with open(out_p + ".tmp", "w", encoding="utf-8", newline="\n") as f:
        for n, room in enumerate(rooms):
            say("room %s" % room, n / max(1, len(rooms)))
            recs = st.records(aid, room)
            w = space.worlds(recs)
            for r in recs:
                rid = "%016x" % r["id"]
                path = table.get(r["asset"], "")
                lay, why, shown = _kind(st, r, path)
                at = w[r["id"]][:3, 3] if "pos" in r or "terrain" in r else None
                e = {"id": rid, "room": room, "asset": "%016x" % r["asset"], "path": path, "layer": lay, "use": _use(lay, rid, at, box, on, excluded)}
                if shown and shown != path:
                    e["shows"] = shown
                if r.get("parent"):
                    e["parent"] = "%016x" % r["parent"]
                if at is not None:
                    e["world"] = [[round(float(v), 6) for v in row] for row in w[r["id"]][:3]]
                if lay == "fx" and e["use"] == "used":
                    name = _effect_name(r, shown)
                    try:
                        if at is None or name in ("", "0"):
                            raise ValueError("the record has no position" if at is None else "the record names no effect")
                        p = swmap.canonical(name)
                        there = bool(st.sw.exists(p))
                        fx.append({"record": rid, "path": p, "name": name, "world": e["world"], "in_archives": there,
                                   "hidden": _hidden(r),
                                   **{k: _number(r["fields"].get(F[n_])) for k, n_ in (("respawn", "fxrespawndelay"), ("random", "fxrandomdelay"),
                                                                                    ("near", "fxminspawndistance"), ("far", "fxmaxspawndistance"))}})
                        why = why if there else "the archives have no such effect"
                    except ValueError as x:
                        e["use"], why = "not converted", str(x)
                if why:
                    e["why"] = why
                if r["fields"]:
                    e["fields"] = layers.named_fields(r["fields"])
                if e["use"] == "used" and shown.endswith((".gr2", ".mag")):
                    models.add(shown)
                twice += rid in ids
                ids.add(rid)
                state[e["use"]] += 1
                by_layer[lay][e["use"]] += 1
                f.write(json.dumps(e, separators=(",", ":")) + "\n")
    files.replace(out_p + ".tmp", out_p)
    files.write_json(fx_p, fx, indent=1)
    return {"rooms": rooms, "records": sum(state.values()), "use": dict(state), "ids_twice": twice,
            "layers": {k: dict(v) for k, v in by_layer.items()}, "models": len(models), "effects": len(fx),
            "effect_names": len({x["path"] for x in fx}), "effects_missing": sorted({x["path"] for x in fx if not x["in_archives"]}),
            "files": [out_p, fx_p]}


def _game(rq):
    base = rq.get("base_game") or ""
    if not os.path.isfile(os.path.join(base, "assets0.pk3")):
        raise RuntimeError("the folder with Jedi Academy's own assets0.pk3 is not set (Settings: SWTOR - Jedi Academy base folder)")
    return base


class _Filter:
    """Stands before the exporter's room reader and the Studio's record reader: takes out what the project leaves out and keeps
    the record id of the rest."""

    def __init__(self, st, rq):
        from swtor import area
        self.st, self.rq = st, rq
        self.on = rq["layers"]
        self.excluded = {x.lower() for x in rq.get("excluded") or []}
        self.rec = {}
        self.states = {k.lower(): v for k, v in (rq.get("doors") or {}).items()}
        self.door_edits, self.doors = [], 0
        self.gone = set()
        self.table = st.areas.assets_of(rq["area"])
        self.objects0, area.objects = area.objects, self.objects
        self.room0, st.areas.room = st.areas.room, self

    def objects(self, data):
        """The records of a room. One that is left out becomes a bare place without an asset: others may hang on it."""
        out = []
        for r in self.objects0(data):
            rid = "%016x" % r["id"]
            if rid in self.excluded or (_hidden(r) and _kind(self.st, r, self.table.get(r["asset"], ""))[0] == "fx"):
                self.gone.add(rid)
                r = dict({k: r[k] for k in ("pos", "rot", "scale", "parent") if k in r}, id=r["id"], asset=0, fields={})
            out.append(r)
        return out

    def __call__(self, aid, room, pack=True):
        d = self.room0(aid, room, pack=pack)
        if pack or "error" in d:
            return d
        d = dict(d)
        on = self.on
        rows, meta = d["place"], d["meta"]
        doors = set(d.get("doors") or [])
        for i in range(len(rows)):
            m = np.array(rows[i][1:17], np.float64).reshape(4, 4).T
            self.rec.setdefault((d["models"][int(rows[i][0])], m.tobytes()), []).append(meta[i][1].lower())
            if i in doors:
                self.doors += 1
                s = self.states.get(meta[i][1].lower()) or self.rq.get("doors_default") or "auto"
                self.door_edits.append({"at": [float(x) for x in m[:3, 3]], "state": s})
        if not on.get("props", True):
            d["place"], d["meta"] = rows[:0], []
        for key, lay, empty in (("patches", "terrain", []), ("lights", "lights", []), ("waters", "water", []), ("sounds", "audio", []),
                                ("ambience", "audio", {}), ("portals", "portals", []), ("zones", "zones", [])):
            if not on.get(lay, layers.LAYERS[lay][1]):
                d[key] = empty
        if not on.get("spawns", True):
            d["markers"] = dict(d["markers"], spawn=[])
        d["effects"] = self._effects(aid, room, d["effects"]) if on.get("fx", True) else []
        return d

    def _effects(self, aid, room, effects):
        """The room's effects, each with the id of its record: the exporter gives a name and a matrix only."""
        recs = self.st.records(aid, room) if effects else []
        w = space.worlds(recs)
        of = collections.defaultdict(list)
        for r in recs:
            lay, _, shown = _kind(self.st, r, self.table.get(r["asset"], ""))
            if lay == "fx":
                of[_effect_name(r, shown)].append(("%016x" % r["id"], w[r["id"]]))
        out = []
        for e in effects:
            m = np.array(e["matrix"], np.float64).reshape(4, 4).T
            same = of[e["name"].strip()]
            i = next((i for i, (_, x) in enumerate(same) if np.abs(x - m).max() < 1e-3), None)
            out.append(dict(e, record=same.pop(i)[0] if i is not None else ""))
        return out


class _Effects:
    """Stands around the exporter's placing of the effects and reads off what became of each: the converted file that plays it,
    or why none does. The reasons are drawn from its result; the exporter itself gives only sums."""

    def __init__(self):
        import swtorefx
        self.mod, self.place0, swtorefx.place = swtorefx, swtorefx.place, self.place
        self.rows = []

    def place(self, effects, maker, to_ja, angles_of, lo, hi, stats, *a, **k):
        entities = self.place0(effects, maker, to_ja, angles_of, lo, hi, stats, *a, **k)
        played = collections.defaultdict(list)          # converted file -> [origin, how often (ms), taken]
        for o, _, rel, delay, *_ in k.get("collect") or []:
            played[rel].append([np.array(o, np.float64), delay, False])
        for e in entities:
            key = dict(re.findall(r'"(\w+)" "([^"]*)"', e))
            played[key["fxFile"]].append([np.array([float(v) for v in key["origin"].split()]), float(key.get("delay") or 0), False])
        near = getattr(self.mod, "MERGE_UNITS", 64.0) * math.sqrt(3)
        for e in effects:
            o = to_ja(np.array(e["matrix"][12:15], np.float64))
            row = {"record": e.get("record") or "", "effect": e["name"], "becomes": ""}
            self.rows.append(row)
            if not (np.all(o > np.asarray(lo) + 16) and np.all(o < np.asarray(hi) - 16)):
                row["why"] = "it stands at the map's outer walls or beyond them"
                continue
            made = maker.effect(e["name"])               # (made before: the maker remembers each name)
            if not made:
                row["why"] = "the exporter could not convert it"
                continue
            all_ = [(float(np.linalg.norm(p[0] - o)), p) for p in played[made[0]]]
            free = min((x for x in all_ if not x[1][2]), key=lambda x: x[0], default=None)
            if free and free[0] < 0.1:
                free[1][2] = True
                row.update(becomes="effects/%s.efx" % made[0], every_ms=round(free[1][1]))
                continue
            best = min((x[0] for x in all_), default=None)
            row["why"] = ("the same effect plays %d units beside it: one stands for both" % round(best)) if best is not None and best <= near else \
                "too many different effects for the game: this one is among those used least" if not all_ and stats.get("effect_files_left_out") else \
                "left out to stay below the number of emitters or particles"
        return entities


def _exporter(st, rq):
    import gamedata
    import swtorchar
    import swtormap
    game = _game(rq)
    fs = gamedata.GameData([game]).fs
    if rq["layers"].get("npcs"):
        import swtornpcs
        keep = {}
        wd0 = swtorchar.Wardrobe(st.sw)
        st.areas.npcs = lambda: keep.setdefault("n", swtornpcs.Npcs(st.sw, wd0))
    return swtormap, swtormap.MapExport(st.areas, swtorchar.Wardrobe(st.sw), fs, game)


def _spec(rq):
    """The project's choices as the exporter's options, with the changes that the Studio's own page makes for a cooked map."""
    t, on = rq["target"], rq["layers"]
    whole = rq["rooms"] == ["*"]
    s = {"area": rq["area"], "room": "***" if whole or len(rq["rooms"]) > 1 else rq["rooms"][0], "rooms_out": rq.get("rooms_out") or [],
         "name": rq["name"], "longname": rq.get("title") or rq["name"], "message": rq.get("title") or "", "folder": rq["out"], "sky": "0", "fog": "auto", "fog_scale": 1,
         "light_scale": 1.0, "cpu": "two", "embree": False, "make": "bsp", "install": False, "install_sources": False,
         "doors": on.get("movers", True), "paths": on.get("movers", True), "effects": on.get("fx", True), "npcs": on.get("npcs", False),
         "zones": on.get("zones", False), "water": on.get("water", True), "portals": on.get("portals", True), "sounds": on.get("audio", True),
         "terrain": on.get("terrain", True), "music": t.get("music", 0) if on.get("audio", True) else 0, "taxis": False, "part": False,
         "with_parts": [], "combine": False, "loadscreen": rq.get("loadscreen") or "", "spawn_edits": [], "door_edits": []}
    if rq.get("box"):
        s["section"] = [float(v) for v in rq["box"]]
    s.update(t["spec"])
    if s.get("room_light"):
        s["taxis"] = on.get("movers", True)
    if s.get("cooked"):
        s.update(editable=True, lods=False, cull=False, model_brushes=False)
    elif s.get("lods"):
        # Studio's editor needs separate objects to build each detail level.
        s["editable"] = True
    return s


def do_estimate(st, rq):
    _, x = _exporter(st, rq)
    _Filter(st, rq)
    return {"estimate": json.loads(json.dumps(x.estimate(_spec(rq)), default=str))}


def do_convert(st, rq):
    swtormap, x = _exporter(st, rq)
    flt = _Filter(st, rq)
    fx = _Effects()
    got = {}
    import swtormapx
    collect0, slabs0, movers0 = x.collect, swtormap.portal_slabs, swtormapx.movers

    def collect(*a, **k):
        d = collect0(*a, **k)
        if got:                                          # (read again for something beside the map)
            return d
        counts = {k_: len(d[k_]) for k_ in ("place", "patches", "lights", "spawns", "effects", "sounds", "waters", "people", "portals", "zones")}
        # (the project's own player starts; the exporter stands them on the floor below, and picks some places itself when there are none)
        d["spawns"] = list(d["spawns"]) + [[*s[:3], math.radians(s[3] + 90)] for s in rq.get("spawns") or []]
        if not d["spawns"] and rq["layers"].get("spawns", True):
            from .recipes import RECIPES
            d["spawns"] = [[*p[:3], float(p[3])] for p in d["people"][:40]]
            for recipe in RECIPES.values():
                if recipe["area"] == rq["area"] and recipe["section"] == rq.get("box"):
                    d["spawns"].extend(recipe.get("starts", []))
        if not spec.get("npcs"):
            d["people"] = []
        got.update(d=d, place=list(d["place"]), rooms=list(d["rooms"]), counts=dict(counts, own_spawns=len(d["spawns"]) - counts["spawns"]))
        return d

    def slabs(portals, to_ja):
        # (the first thing the exporter does with its finished conversion of points: what it has then in d["place"] is what it
        #  keeps of the models, before the doors and lifts among them go their own way)
        if "centre" not in got:
            got.update(centre=space.centre_of(to_ja), kept={(p, m.tobytes()) for p, m in got["d"]["place"]})
        return slabs0(portals, to_ja)

    def movers(items, *a, **k):
        got["movers"] = len(items)
        return movers0(items, *a, **k)
    x.collect, swtormap.portal_slabs, swtormapx.movers = collect, slabs, movers
    spec = _spec(rq)
    spec["door_edits"] = flt.door_edits                  # (filled while the rooms are read, before the export looks at them)
    if rq["target"].get("no_breakables"):
        # (a breakable is a misc_model_breakable, which the original multiplayer game does not know: it stays a plain model)
        kind0 = swtormapx.mover_kind
        swtormapx.mover_kind = lambda *a, **k: "" if kind0(*a, **k) == "break" else kind0(*a, **k)
    spec["obj_y_up"] = swtormap.obj_y_up(rq["compiler"]) if rq["compiler"] else False
    last = [0.0]

    def log(m, frac=None):
        if frac is not None or time.time() - last[0] > 0.7:
            last[0] = time.time()
            say(m, frac)
    import tworld
    if hasattr(tworld, "_SKIP_SHADERS"):
        from . import cooked_fix
        from swtor import _zstd
        cooked_fix.ground(st.mod.area, tworld, _zstd.frame)
        if spec.get("cooked"):
            cooked_fix.patch(tworld)
            cooked_fix.indoor(tworld, swtormapx, spec)
            cooked_fix.sky_walls(tworld, spec)
    res = x.export(spec, log=log)
    if res.get("error"):
        raise RuntimeError(res["error"])
    base = os.path.join(res["folder"], "base")
    if spec.get("lods"):
        from pathlib import Path
        root = Path(rq["studio"]).resolve().parents[2]
        if not (root / "modules/map_editor/lods.py").is_file():
            raise RuntimeError("Studio BSP lighting needs the Durasteel map_editor module for model LODs")
        sys.path.insert(0, str(root))
        from modules.map_editor import lods, mapdoc
        tool = Path(rq["compiler"]).with_name("lodtool.exe") if rq.get("compiler") else None
        if tool and tool.is_file():
            lods.lodtool_path = lambda: str(tool)
        say("Building Studio model detail levels", 0.96)
        result = lods.apply(mapdoc.MapDoc(res["map"]), base, log=lambda message, *args: say(message, 0.96))
        if result.get("error"):
            raise RuntimeError("Studio model detail levels: " + str(result["error"]))
        res["lods"] = result.get("stats")
        say("Studio LODs: %s" % res["lods"])
    if spec.get("cooked"):
        import tworld
        say("The world for NicJK's renderer", 0.9)
        ck = tworld.cook(res["map"], base, y_up=bool(res.get("obj_y_up", True)), log=log)
        if ck.get("error"):
            raise RuntimeError("the cooked world was not made: " + str(ck["error"]))
        res["cooked"] = ck.get("stats")
        res["extra_files"] = list(res.get("extra_files") or []) + list(ck.get("files") or [])
        res["dds"] = True
    if "centre" not in got:
        raise RuntimeError("this version of the Studio does not show how it converts coordinates: MapForge has to be adapted to it")
    centre = got["centre"]
    rows = []
    for path, m in got["place"]:
        ids = flt.rec.get((path, m.tobytes())) or [""]
        o, r3 = space.placement(m, centre)
        rows.append({"id": ids.pop(0) if len(ids) > 1 else ids[0], "model": path, "origin": [round(float(v), 3) for v in o],
                     "axes": [[round(float(v), 6) for v in row] for row in r3], "stray": (path, m.tobytes()) not in got["kept"]})
    p = os.path.join(rq["out"], "placed.json")
    files.write_json(p, {"centre": [float(v) for v in centre], "units": space.UNITS, "placed": rows})
    keep = ("lods", "name", "folder", "map", "mdir", "tdir", "edir", "sdir", "shader", "extra_files", "obj_y_up", "stats", "notes", "cooked", "dds", "part")
    out = {k: res.get(k) for k in keep}
    out["texture_problems"] = (res.get("textures") or {}).get("problems")
    return json.loads(json.dumps({"export": out, "centre": [float(v) for v in centre], "source_counts": got["counts"], "rooms": got["rooms"],
                                  "doors": flt.doors, "left_out": sorted(flt.gone), "strays": sum(r["stray"] for r in rows), "placed": p, "spec": spec,
                                  "movers": got.get("movers", 0), "effects": fx.rows}, default=str))


def do_compile(st, rq):
    swtormap, x = _exporter(st, rq)
    if not rq["compiler"]:
        raise RuntimeError("Duracrete was not found (Settings: SWTOR - Duracrete)")
    res = rq["export_result"]
    last = [0.0, ""]

    def log(m, frac=None):
        if m != last[1] or time.time() - last[0] > 2:
            last[:] = [time.time(), m]
            say(m, frac)
    r = x.compile(res, rq["compiler"], log=log, light=rq.get("light") or "fast", cpu=rq.get("cpu") or "two", embree=False)
    with open(os.path.join(rq["out"], "compiler.log"), "w", encoding="utf-8", errors="replace") as f:
        f.write(r.get("log") or "")
    if r.get("error"):
        raise RuntimeError(r["error"])
    return json.loads(json.dumps({"pk3": r["pk3"], "bytes": r["size"], "report": r.get("report"), "notes": r.get("notes"), "memory": r.get("memory"),
                                  "bsp": res["map"][:-4] + ".bsp", "stats": res.get("stats"), "hints_dropped": res.get("hints_dropped")}, default=str))


def main():
    with open(sys.argv[1], encoding="utf-8") as f:
        rq = json.load(f)
    out = {}
    try:
        modes = {"areas": do_areas, "scan": do_scan, "extract": do_extract, "estimate": do_estimate, "convert": do_convert, "compile": do_compile}
        out = modes[rq["mode"]](Studio(rq), rq)
        out["seconds"] = round(time.time() - T0, 1)
    except Exception as e:
        traceback.print_exc()
        out = {"error": "%s" % e if isinstance(e, RuntimeError) else "%s: %s" % (type(e).__name__, e)}
    files.write_json(rq["result"], out, indent=1)
    say("done in %.1f s" % (time.time() - T0) if "error" not in out else "FAILED: " + out["error"])
    sys.exit(1 if "error" in out else 0)


if __name__ == "__main__":
    main()
