"""What of the source reached the map: each record of the extract against what the exporter placed and what its files hold."""
import collections
import json
import os
import struct

import numpy as np

from . import limits, space


def records(path):
    with open(path, encoding="utf-8") as f:
        for line in f:
            yield json.loads(line)


def tworld_instances(path):
    """The instances of a .tworld as (origin n x 3, matrix n x 3 x 3)."""
    with open(path, "rb") as f:
        h = f.read(112)
        if h[:4] != b"TWLD":
            raise ValueError("%s is not a .tworld" % path)
        ver, nm, nme, ns, ni, _, _ = struct.unpack_from("<7I", h, 4)
        if ver != 2:
            raise ValueError("%s: version %d, 2 is known" % (path, ver))
        f.seek(112 + nm * 80 + nme * 60 + ns * 16)
        a = np.frombuffer(f.read(ni * 68), np.dtype([("mesh", "<u4"), ("m", "<f4", 12), ("c", "<f4", 3), ("r", "<f4")]))
    m = a["m"].reshape(-1, 3, 4).astype(np.float64)
    return m[:, :, 3], m[:, :, :3]


def found_in(rows, origins, axes, tol=0.25):
    """Which of the placed rows have an instance with the same origin and matrix. -> (list of bool, the largest distance of those)"""
    grid = collections.defaultdict(list)
    for i, k in enumerate(np.floor(origins / 4).astype(int)):
        grid[tuple(k)].append(i)
    hit, worst = [], 0.0
    for r in rows:
        o, a = np.array(r["origin"]), np.array(r["axes"])
        k = np.floor(o / 4).astype(int)
        near = [i for dx in (-1, 0, 1) for dy in (-1, 0, 1) for dz in (-1, 0, 1) for i in grid.get((k[0] + dx, k[1] + dy, k[2] + dz), ())]
        best = None
        for i in near:
            d = np.abs(origins[i] - o).max()
            if d < tol and np.abs(axes[i] - a).max() < 0.01 * max(1.0, np.abs(a).max()) and (best is None or d < best):
                best = d
        hit.append(best is not None)
        if best is not None:
            worst = max(worst, float(best))
    return hit, worst


# The parts of an export that it goes on without when they fail; its counters then hold "<part>_error".
PARTS = {"room_light": "the rooms' own light", "sound": "the sounds", "music": "the music", "sky": "the sky of SWTOR", "water": "the water", "zones": "the map zones",
         "effect": "the converted effects", "mover": "doors, lifts and breakables", "hint": "the hints for the visibility step", "fog": "the fog", "npc": "the people",
         "levelshot": "the loading picture"}


def losses(extract_dir, result):
    """What the project wants, SWTOR has here and the map has not, beside the effects: [{what, count, why, records}]. The exporter
    itself goes on when a part of it fails and only counts what it leaves out."""
    e = result["export"]
    stats, got = e.get("stats") or {}, result["source_counts"]
    out = [{"what": PARTS.get(k[:-6], k[:-6]), "count": 0, "why": "the exporter stopped in it: %s" % v, "records": []} for k, v in sorted(stats.items()) if k.endswith("_error") and v]
    n, sounds = collections.Counter(), []
    for r in records(os.path.join(extract_dir, "records.jsonl")):
        if r["use"] == "used":
            n[r["layer"]] += 1
            event = (r.get("fields") or {}).get("playevent")
            if r["layer"] == "audio" and event and r.get("world"):
                sounds.append((r["id"], str(event), space.point([row[3] for row in r["world"]], result["centre"])))
    for lay, key, what in (("lights", "lights", "lights"), ("water", "waters", "water surfaces"), ("spawns", "spawns", "player starts")):
        if n[lay] > got.get(key, 0):
            out.append({"what": what, "count": n[lay] - got.get(key, 0), "why": "the exporter did not take them", "records": []})
    if got.get("waters", 0) > (stats.get("waters") or 0) and not stats.get("water_error"):
        out.append({"what": "water surfaces", "count": got["waters"] - (stats.get("waters") or 0), "why": "the exporter made nothing of them", "records": []})
    if sounds:
        at = [np.array([float(v) for v in x["keys"]["origin"].split()]) for x in limits.read_map(e["map"]) if x["keys"].get("classname") == "target_speaker" and x["keys"].get("origin")]
        mute = [(i, event) for i, event, o in sounds if not any(np.abs(o - a).max() < 0.5 for a in at)]
        if mute:
            out.append({"what": "sounds (%s)" % ", ".join(sorted({event for _, event in mute})[:6]), "count": len(mute), "records": [i for i, _ in mute][:200],
                        "why": "the exporter stopped in the sounds" if stats.get("sound_error") else
                        "no speaker was made: the exporter takes only sounds that by their name go on and on and last a second, 200 places and 48 files at most"})
    drawn = got["place"] - result["strays"] - result["movers"] - (stats.get("doors_left_out") or 0)
    if "placed" in stats and drawn > stats["placed"]:
        out.append({"what": "models", "count": drawn - stats["placed"], "why": "the exporter drew nothing for them: unreadable, without a visible part or scaled to nothing", "records": []})
    if stats.get("outside_hull"):
        out.append({"what": "entities", "count": stats["outside_hull"], "why": "they stood outside the map's outer walls", "records": []})
    return out


# from these on two placements are not the same: units of the map, and the difference of an axis of length 1
FAR, TURNED = 0.5, 0.01


def _apart(p, o, a):
    """How far the exporter's placement is from ours: (units, the largest difference of the axes)."""
    b = np.array(p["axes"])
    return float(np.abs(o - np.array(p["origin"])).max()), float(np.abs(a - b).max() / max(1.0, np.abs(b).max()))


def compare(extract_dir, placed, result, base):
    """The report of a conversion: every record of the extract that should be in the map and is not, with the reason, and whether the
    exporter works out the places of the models as MapForge does. placed: what the worker read off the exporter (placed.json).

    For both targets that is the matrix that the exporter took for each model before it wrote anything. What it wrote is read back for
    NicJK only, out of the .tworld: the other target's models are melted into the .bsp, where none has a place of its own any more."""
    by = collections.defaultdict(list)
    for r in placed["placed"]:
        by[r["id"]].append(r)
    use = collections.Counter()
    lost, sample, off, own, turned = collections.Counter(), collections.defaultdict(list), [], 0.0, 0.0
    centre = placed["centre"]
    n = 0
    for r in records(os.path.join(extract_dir, "records.jsonl")):
        use[r["use"]] += 1
        if r["use"] != "used" or r["layer"] != "props" or not str(r.get("shows") or r["path"]).endswith((".gr2", ".mag")):
            continue
        n += 1
        o, a = space.placement(np.array(r["world"] + [[0, 0, 0, 1]]), centre)
        # (two rooms may use the same id: each record takes the placement that is nearest to it)
        p = min(by[r["id"]], key=lambda x: _apart(x, o, a), default=None)
        why = "" if p and not p["stray"] else "far from the rest (left out)" if p else "the exporter did not take it"
        if p:
            by[r["id"]].remove(p)
            d, t = _apart(p, o, a)
            own, turned = max(own, d), max(turned, t)
            if d >= FAR or t >= TURNED:
                off.append({"record": r["id"], "model": p["model"], "units": round(d, 1), "axes": round(t, 3)})
        if why:
            lost[why] += 1
            if len(sample[why]) < 20:
                sample[why].append(r["id"])
    out = {"records": sum(use.values()), "use": dict(use), "models_wanted": n, "models_placed": n - sum(lost.values()), "lost": dict(lost),
           "lost_records": dict(sample), "largest_origin_difference": round(own, 3), "largest_axes_difference": round(turned, 6),
           "agrees": not off, "off": len(off), "off_records": sorted(off, key=lambda x: (-x["units"], -x["axes"]))[:20]}
    tw = os.path.join(base, "maps", result["export"]["name"] + ".tworld")
    if os.path.isfile(tw):
        o, a = tworld_instances(tw)
        rows = [r for r in placed["placed"] if not r["stray"]]
        hit, worst = found_in(rows, o, a)
        out["tworld"] = {"instances": len(o), "placements": len(rows), "found": sum(hit), "largest_origin_difference": round(worst, 3),
                         "not_found": collections.Counter(r["model"].rsplit("/", 1)[-1] for r, h in zip(rows, hit) if not h).most_common(12)}
    return out


def off_told(c):
    """What compare() found when the exporter's places are not ours, as text."""
    return "the exporter puts %s of %d models somewhere else than MapForge does, up to %.1f units off%s" % (
        c.get("off", "some"), c["models_wanted"], c["largest_origin_difference"],
        " and turned or sized in another way" if c["largest_axes_difference"] >= TURNED else "") + (
        ": " + ", ".join(x["record"] for x in c["off_records"][:3]) if c.get("off_records") else "")


def spawns(map_path):
    """[(origin, yaw)] of the player starts of a .map."""
    out = []
    for e in limits.read_map(map_path):
        k = e["keys"]
        if k.get("classname") in limits.SPAWNS and k.get("origin"):
            out.append(([float(v) for v in k["origin"].split()[:3]], float(k.get("angle") or 0)))
    return out
