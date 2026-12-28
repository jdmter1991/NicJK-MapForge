"""Looking at an area and a project before and beside the work: what a region holds, what the assets are, what of the records is not in
the map and why, and what stands in the same place twice. Reads the source index and the files of the steps, never the archives."""
import collections
import os

import numpy as np

from . import layers, scene, space

# the letters of the index's points (worker.do_scan)
LETTER = {"p": "models", "t": "ground", "f": "effects", "l": "lights", "s": "player starts", "w": "water"}
# where a record left the way into the map
STAGES = {"convert": "lost in the conversion", "effects": "an effect that is not in the map", "source": "not usable in the source", "kind": "a kind that is never converted",
          "project": "left out by the project"}


def _rooms(index, rooms):
    return [r for r in index["rooms"] if rooms == ["*"] or r["room"] in rooms]


def region(index, rooms, box=None):
    """What the rooms, or a box in them, hold: counts of what stands somewhere, by kind; the rooms with what each gives; the extent."""
    out, per, at = collections.Counter(), [], []
    for r in _rooms(index, rooms):
        n = collections.Counter()
        for x, z, y, k in r["points"]:
            if space.inside((x, y, z), box):
                n[LETTER.get(k, k)] += 1
                at.append((x, z, y))
        out += n
        if n:
            per.append({"room": r["room"], "name": r.get("name") or r["room"], "counts": dict(n)})
    a = np.array(at) if at else None
    size = None if a is None else [round(float(v), 2) for v in (a[:, 0].min(), a[:, 1].min(), a[:, 0].max(), a[:, 1].max(), a[:, 2].min(), a[:, 2].max())]
    return {"counts": dict(out), "rooms": sorted(per, key=lambda x: -sum(x["counts"].values())), "extent": size,
            "map_units": [round((size[2] - size[0]) * space.UNITS), round((size[3] - size[1]) * space.UNITS)] if size else None}


def squares(index, rooms, side):
    """The region cut into squares of `side` SWTOR units, each with its box and what is in it. For areas that are too large for one map."""
    if not 1 <= side <= 100000:
        raise ValueError("a square's side is between 1 and 100,000 units")
    n = collections.defaultdict(collections.Counter)
    for r in _rooms(index, rooms):
        for x, z, _, k in r["points"]:
            n[int(np.floor(x / side)), int(np.floor(z / side))][LETTER.get(k, k)] += 1
    return [{"box": [i * side, j * side, (i + 1) * side, (j + 1) * side], "counts": dict(c)} for (i, j), c in sorted(n.items(), key=lambda x: -sum(x[1].values()))]


def assets(index, used=None):
    """The dependencies of an area, or of a project with `used` ({path: uses}): by kind how many, and every one that the archives do not
    have. A kind that is only known to the game's server, such as a spawner, is no missing file."""
    kinds, missing, virtual = collections.defaultdict(lambda: [0, 0, 0]), [], 0
    known = {a["path"]: a for a in index["assets"]}
    for path, uses in sorted((used if used is not None else {p: a["uses"] for p, a in known.items()}).items()):
        a = known.get(path) or {"in_archives": None, "layer": layers.layer_of(path)[0]}
        e = layers.ext_of(path) or "(none)"
        k = kinds[e]
        k[0], k[1] = k[0] + 1, k[1] + uses
        if a["in_archives"] is False:
            if path.startswith(("/engine/", "/server/")) or e not in ("gr2", "mag", "wws"):
                virtual += 1
            else:
                k[2] += 1
                missing.append({"path": path, "uses": uses, "layer": a["layer"]})
    fx = [{"path": e["path"] or e["name"], "uses": e["uses"], "layer": "fx"} for e in index["effects"] if not e["in_archives"]] if used is None else []
    return {"kinds": [{"kind": k, "assets": v[0], "uses": v[1], "missing": v[2]} for k, v in sorted(kinds.items(), key=lambda x: -x[1][1])], "missing": missing, "effects_missing": fx,
            "server_only": virtual}


def used_assets(extract):
    """{path: uses} of the records that a project takes."""
    n = collections.Counter()
    for r in scene.records(os.path.join(extract, "records.jsonl")):
        if r["use"] == "used":
            n[r.get("shows") or r["path"]] += 1
    return {p: c for p, c in n.items() if p and not p.startswith("fx:")}


def _row(r, stage, why):
    at = [round(row[3], 2) for row in r["world"]] if r.get("world") else None
    return {"record": r["id"], "room": r.get("room") or "", "layer": r["layer"], "asset": r.get("shows") or r.get("path") or "", "at": at, "stage": stage, "why": why}


def diagnostic(b):
    """Every record of the project's rooms that is not in the finished map: its id, layer, place, at which stage it was left out and why.
    b: a Build. Without a conversion, or with one of an earlier state of the project, it says only what the extract knows (basis() tells
    which it is). Records of a project's own choice come last."""
    extract = os.path.join(b.work, "extract")
    (conv, old), (fx, old_fx) = b.report_of("convert"), b.report_of("effects")
    if old:
        conv = fx = {}
    elif old_fx:
        fx = {}
    placed, left = {}, {}
    if conv:
        placed = {x["id"]: x for x in b.placed() if x["id"]}
        for x in ((fx or conv).get("effects") or {}).get("left_out") or []:
            left[x["record"]] = x["why"]
    mute = {i: x["why"] for x in conv.get("losses") or [] for i in x["records"]}
    out, box = [], b.p["region"]["box"]
    for r in scene.records(os.path.join(extract, "records.jsonl")):
        use, why = r["use"], r.get("why") or ""
        if use == "not converted" and r.get("world") and not space.inside([row[3] for row in r["world"]], box):
            use = "outside"                              # (what lies elsewhere is not missing here)
        if use in ("excluded", "layer off", "outside"):
            out.append(_row(r, "project", {"excluded": "taken out by its id", "layer off": "the layer is switched off", "outside": "outside the box"}[use]))
        elif use == "not converted":
            out.append(_row(r, "source" if r["layer"] in ("fx", "diagnostic") and why not in layers.WHY.values() else "kind", why or layers.LAYERS[r["layer"]][2]))
        elif r["id"] in left:
            out.append(_row(r, "effects", left[r["id"]]))
        elif r["id"] in mute:
            out.append(_row(r, "convert", mute[r["id"]]))
        elif conv and r["layer"] == "props" and str(r.get("shows") or r["path"]).endswith((".gr2", ".mag")):
            p = placed.get(r["id"])
            if not p or p["stray"]:
                out.append(_row(r, "convert", "far from the rest (left out)" if p else "the exporter did not take it"))
        elif r["layer"] == "fx" and not conv and why:
            out.append(_row(r, "source", why))
    order = list(STAGES)
    return sorted(out, key=lambda x: (order.index(x["stage"]), x["layer"], x["record"]))


def basis(b):
    """What diagnostic() does not know about the project as it is now, as text; nothing when it knows all."""
    out, why = [], b.valid("extract")
    if why:
        out.append("the extract is an earlier one (%s)" % why)
    rep, why = b.report_of("convert")
    if why:
        return out + ["%s: only what the extract knows" % ("the conversion is an earlier one (%s)" % why if rep else "not converted yet")]
    rep, why = b.report_of("effects")
    if why and not ("effects" in b._report("convert") and not rep):
        out.append("%s: what became of them is not in the list" % ("the effects are earlier ones (%s)" % why if rep else "the effects are not made yet"))
    return out


def summary(rows):
    """The rows of diagnostic() counted by stage, layer and reason, the largest first within a stage."""
    n = collections.Counter((x["stage"], x["layer"], x["why"]) for x in rows)
    order = list(STAGES)
    return [{"stage": s, "text": STAGES[s], "layer": l, "why": w, "count": c} for (s, l, w), c in sorted(n.items(), key=lambda x: (order.index(x[0][0]), -x[1]))]


def overlaps(extract, near=0.01, states=0.3):
    """Records that show the same thing in the same place in the same turn: a doubled placement, or two states of one place that SWTOR
    shows one at a time (phases). -> {pairs, doubles: [{keep, drop, asset, rooms}], rooms: [{rooms, doubles, share, states}]}

    drop holds what can go into the project's `excluded`: everything but the first of each group. Two rooms whose smaller one repeats
    `states` or more of its models look like two states of one place."""
    at, size = collections.defaultdict(list), collections.Counter()
    for r in scene.records(os.path.join(extract, "records.jsonl")):
        shown = r.get("shows") or r.get("path") or ""
        if r["use"] == "used" and r["layer"] in ("props", "fx") and r.get("world"):
            if r["layer"] == "fx":
                shown = (r.get("fields") or {}).get("fxspecname") or shown
            size[r["room"]] += 1
            w = np.array(r["world"])
            at[shown, tuple(np.round(w[:, 3] / near).astype(int)), tuple(np.round(w[:, :3] * 100).astype(int).ravel())].append((r["id"], r["room"], r["layer"]))
    doubles, rooms = [], collections.Counter()
    for (shown, _, _), g in at.items():
        if len(g) > 1:
            doubles.append({"asset": shown, "layer": g[0][2], "keep": g[0][0], "drop": [x[0] for x in g[1:]], "rooms": sorted({x[1] for x in g})})
            for x in {tuple(sorted((g[0][1], y[1]))) for y in g[1:]}:
                rooms[x] += 1
    pairs = []
    for (a, b), n in rooms.most_common():
        small = min(size[a], size[b]) or 1
        pairs.append({"rooms": [a, b] if a != b else [a], "doubles": n, "share": round(min(1.0, n / small), 3), "states": a != b and n / small >= states})
    return {"count": sum(len(d["drop"]) for d in doubles), "doubles": sorted(doubles, key=lambda d: d["keep"]), "rooms": pairs}
