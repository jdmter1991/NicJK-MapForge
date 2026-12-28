"""A SWTOR map project: one JSON file, the only thing that has to be kept to make the map again."""
import contextlib
import copy
import os
import re

from .. import config
from . import SCHEMA, files, layers, library, targets

KEYS = {"schema", "id", "title", "area", "region", "layers", "excluded", "doors", "preset", "overrides", "targets", "spawns", "legacy_effects", "effect_collections",
        "bots", "test", "notes"}
# (28 letters: with the longest suffix of a target the exporter still keeps the whole name, so two projects never share a map)
ID = re.compile(r"[a-z](?:[a-z0-9_]{0,26}[a-z0-9])?\Z")
AREA = re.compile(r"\d{10,20}\Z")
ROOM = re.compile(r"[A-Za-z0-9_-]{1,120}\Z")
RECORD = re.compile(r"[0-9a-f]{16}\Z")

DEFAULT = {
    "schema": SCHEMA, "id": "", "title": "", "area": {"id": "", "name": ""}, "region": {"rooms": ["*"], "box": None},
    "layers": {}, "excluded": [], "doors": {"default": "auto"}, "preset": "optimised", "overrides": {}, "targets": ["nicjk"], "spawns": [],
    "legacy_effects": True, "effect_collections": [], "bots": 4, "test": {"seconds": 90},
}


SUFFIXES = [t["suffix"] for t in targets.TARGETS.values() if t["suffix"]]
# names that Windows keeps for devices: a file or folder of that name, with whatever ending, cannot be made or is no file
DEVICES = {"con", "prn", "aux", "nul", *("%s%d" % (x, n) for x in ("com", "lpt") for n in range(1, 10))}


class ProjectError(ValueError):
    pass


def work_folder(cfg):
    """The folder for everything that MapForge keeps about the SWTOR maps. A ProjectError when none is set: an empty path would be the
    folder that the program happens to be in."""
    d = str(config.path(cfg, "swtor_work") or "").strip()
    if not d:
        raise ProjectError("no work folder is set (Settings: SWTOR - work folder)")
    return d


def folder(cfg):
    return os.path.join(work_folder(cfg), "projects")


@contextlib.contextmanager
def changing(cfg):
    """Held from the look at what is saved to the save: otherwise two that save at the same moment, from two windows or from the command
    line, would both find an id free, or one would write over what the other just changed."""
    try:
        lock = files.hold(os.path.join(folder(cfg), "projects.lock"), 30)
    except files.Busy:
        raise ProjectError("another save of a project has been going on for 30 s: try again")
    with lock:
        yield


def slug(text, end=""):
    """A project id from any text; `end` is kept whole."""
    s = "_".join(re.findall(r"[a-z0-9]+", (text or "").lower())) or "map"
    s = (s if s[0].isalpha() else "m_" + s)[:28 - len(end)].strip("_")
    for t in SUFFIXES:
        while s.endswith(t):
            s = s[:-len(t)].strip("_") or "map"
    return "m_" + s if s + end in DEVICES else s + end


def free_id(text, taken):
    """An id from the text that is not taken yet: the name, else the name with a number."""
    s, n = slug(text), 1
    while s in taken:
        n += 1
        s = slug(text, "_%d" % n)
    return s


def only(where, value, allowed):
    """An object with none but these keys: a misspelt one would otherwise be a choice that nobody sees being dropped."""
    if not isinstance(value, dict):
        raise ProjectError("%s: an object" % where)
    unknown = sorted(str(k) for k in set(value) - set(allowed))
    if unknown:
        raise ProjectError("%s: unknown key %s (known: %s)" % (where, ", ".join(unknown), ", ".join(allowed)))


def check(p):
    """The project made complete, or a ProjectError that says what is wrong with it."""
    if not isinstance(p, dict):
        raise ProjectError("a project is a JSON object")
    if p.get("schema") != SCHEMA:
        raise ProjectError("schema is %r, this version reads %s" % (p.get("schema"), SCHEMA))
    unknown = sorted(set(p) - KEYS)
    if unknown:
        raise ProjectError("unknown key: " + ", ".join(unknown))
    q = copy.deepcopy(DEFAULT)
    q.update(copy.deepcopy(p))

    def need(ok, text):
        if not ok:
            raise ProjectError(text)
    need(isinstance(q["id"], str) and ID.match(q["id"]), "id: lower-case letters, digits and _, 28 at most, a letter first and no _ at the end")
    need(q["id"] not in DEVICES, "id: Windows keeps the name %s for a device" % q["id"])
    need(not q["id"].endswith(tuple(SUFFIXES)), "id: it cannot end in %s, which marks the maps of another target" % " or ".join(SUFFIXES))
    a = q["area"]
    only("area", a, ("id", "name"))
    need(isinstance(a.get("id"), str) and AREA.match(a["id"]),
         "area.id: the area's 64-bit id as a string (names are not unique, and a number loses its last digits in a browser)")
    need(isinstance(a.setdefault("name", ""), str), "area.name: a text")
    q["title"] = q["title"].strip() if isinstance(q["title"], str) else q["title"]
    q["title"] = q["title"] or str(a.get("name") or q["id"])[:80]
    need(isinstance(q["title"], str) and len(q["title"]) <= 80 and not re.search(r'["\\;%\x00-\x1f]', q["title"]),
         "title: at most 80 characters, without quotes, \\, ; and % (it goes into the game's text files)")
    r = q["region"]
    only("region", r, ("rooms", "box"))
    need(isinstance(r.get("rooms"), list) and r["rooms"], "region.rooms: a list of rooms, or [\"*\"] for all")
    need(r["rooms"] == ["*"] or all(isinstance(x, str) and ROOM.match(x) for x in r["rooms"]), "region.rooms: a room's name is letters, digits and _")
    need(len(set(r["rooms"])) == len(r["rooms"]), "region.rooms: a room is listed twice")
    b = r.setdefault("box", None)
    if b is not None:
        need(isinstance(b, list) and len(b) in (4, 6) and all(isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) < 1e5 for v in b),
             "region.box: [x0, z0, x1, z1] or [x0, z0, x1, z1, y0, y1] in SWTOR units")
        need(b[0] < b[2] and b[1] < b[3] and (len(b) == 4 or b[4] < b[5]), "region.box: the first corner must be the smaller one")
    bad = sorted(set(q["layers"]) - set(layers.LAYERS)) if isinstance(q["layers"], dict) else ["(not an object)"]
    need(not bad, "layers: unknown " + ", ".join(bad))
    need(all(isinstance(v, bool) for v in q["layers"].values()), "layers: true or false")
    q["layers"] = {**layers.defaults(), **q["layers"]}
    need(isinstance(q["excluded"], list), "excluded: a list of record ids")
    q["excluded"] = sorted({str(x).lower() for x in q["excluded"]})
    need(all(RECORD.match(x) for x in q["excluded"]), "excluded: a record id is 16 hex digits")
    d = q["doors"]
    need(isinstance(d, dict) and all(v in ("auto", "open", "closed", "out") for v in d.values()) and all(k == "default" or RECORD.match(k) for k in d),
         "doors: {\"default\": auto, open, closed or out, \"<record id>\": ...}")
    need(d.get("default", "auto") != "out", "doors: the default cannot be out")
    need(isinstance(q["targets"], list) and q["targets"] and all(isinstance(t, str) for t in q["targets"]) and len(set(q["targets"])) == len(q["targets"]),
         "targets: nicjk, base_ja or both")
    need(isinstance(q["preset"], str), "preset: " + ", ".join(targets.PRESETS))
    only("overrides", q["overrides"], targets.TARGETS)
    need(all(isinstance(v, dict) for v in q["overrides"].values()), "overrides: {\"<target>\": {...}}")
    try:
        # (those of a target that is not chosen as well: they are kept for the day it is)
        for t in [*q["targets"], *q["overrides"]]:
            targets.resolve(t, q["preset"], q["overrides"].get(t))
    except ValueError as e:
        raise ProjectError(str(e))
    need(isinstance(q["spawns"], list) and len(q["spawns"]) <= 128 and
         all(isinstance(s, list) and len(s) == 4 and all(isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) < 1e5 for v in s) for s in q["spawns"]),
         "spawns: at most 128 of [x, y, z, yaw]: SWTOR units, y is up; the yaw in degrees as in the map")
    need(isinstance(q["legacy_effects"], bool), "legacy_effects: true or false")
    c = q["effect_collections"]
    need(isinstance(c, list) and len(c) <= 64 and all(isinstance(x, str) and library.ID.match(x) for x in c) and len(set(c)) == len(c),
         "effect_collections: ids of collections of the effect library, each once")
    need(isinstance(q["bots"], int) and not isinstance(q["bots"], bool) and 0 <= q["bots"] <= 31, "bots: 0 to 31")
    t = q["test"]
    only("test", t, ("seconds",))
    need(isinstance(t.get("seconds", 90), int) and 10 <= t.get("seconds", 90) <= 900, "test: {\"seconds\": 10 to 900}")
    need(isinstance(q.get("notes", ""), str), "notes: a text")
    return q


def load(path):
    try:
        return check(files.read_json(path))
    except ProjectError:
        raise
    except ValueError as e:                              # (no JSON, or no text at all)
        raise ProjectError("%s is not JSON: %s" % (path, e))


def save(p, path):
    q = check(p)
    files.write_json(path, q, indent=1)
    return q
