"""The interface's side of the SWTOR maps: /api/swtor/... Every call that reads the game's archives runs a worker with a time limit."""
import math
import os
import threading

from .. import config
from .recipes import RECIPES
from . import __main__ as cli
from . import audit, build, files, layers, library, limits, project, repeat, source, studio, swmap, targets

OPTIONS = ("sw_compile", "sw_test", "sw_install")
_busy = threading.Lock()


class Bad(Exception):
    pass


def _one(fn, *a, **k):
    """One reader of the archives at a time: a second click waits instead of starting a second worker."""
    with _busy:
        return fn(*a, **k)


def _load(cfg, pid):
    if not isinstance(pid, str) or not project.ID.match(pid):
        raise Bad("no such project")
    f = cli.path_of(cfg, pid)
    if not os.path.isfile(f):
        raise Bad("no such project: " + pid)
    return project.load(f)


def _target(name, usual):
    """The target that a call names, or the usual one."""
    if name in (None, ""):
        return usual
    if not isinstance(name, str) or name not in targets.TARGETS:
        raise Bad("target: %s" % " or ".join(targets.TARGETS))
    return name


def _of(b, key, kind, text):
    """A field of what the page sent, which may be left out (None then) but be of no other kind."""
    v = b.get(key)
    if v is not None and not isinstance(v, kind):
        raise Bad("%s: %s" % (key, text))
    return v


def _area(cfg, q):
    """The source index of the area that a call names. Reading an area takes seconds to minutes; more than half an hour is a fault."""
    if not project.AREA.match(q.get("id", "")):
        raise Bad("no such area")
    return _one(build.scan_area, cfg, q["id"], print, False, build.READ)


def status(cfg):
    st = studio.probe(config.path(cfg, "swtor_studio"), config.path(cfg, "swtor_compiler"))
    assets = source.assets_of(config.path(cfg, "swtor_assets"))
    base = config.path(cfg, "swtor_base_game")
    bad = []
    if not assets:
        bad.append("the game's Assets folder is not set" + ("; found: " + ", ".join(source.detect()) if source.detect() else ""))
    if not st["ok"]:
        bad.append("Durasteel Studio is not set or not complete")
    if not st["compiler"]:
        bad.append("Duracrete was not found: maps can be converted, not compiled")
    if not os.path.isfile(os.path.join(base, "assets0.pk3")):
        bad.append("the base folder with the original assets0.pk3 is not set")
    bad += build.wrong_folders(cfg, assets, st["folder"])
    return {"assets": assets, "archives": len(source.archives(assets)) if assets else 0, "studio": st["folder"], "commit": st["commit"][:10], "compiler": st["compiler"],
            "out": config.path(cfg, "swtor_out"), "install": config.path(cfg, "swtor_install"), "problems": bad,
            "layers": {k: {"label": v[0], "on": v[1], "text": v[2]} for k, v in layers.LAYERS.items()},
            "recipes": RECIPES, "presets": {k: v["label"] for k, v in targets.PRESETS.items()}, "differences": {t: targets.differences(t) for t in targets.TARGETS}, "overrides": _overrides(),
            "stages": limits.STAGES, "left": audit.STAGES, "library": library.folder(cfg), "collections": [c | {"told": "" if "error" in c else library.told(c)} for c in library.collections(cfg)], "workspace": library.address(cfg), "targets": {k: v["label"] for k, v in targets.TARGETS.items()}, "steps": list(build.STEPS)}


def _overrides():
    """What a project may change for one target: {target: [{key, text, of (values) or min and max, now}]}; "now" is what the presets give."""
    out = {}
    for t in targets.TARGETS:
        out[t] = []
        for k, r in targets.OVERRIDES.items():
            if (t == "nicjk" and k in ("fx_max", "fx_files_max")) or (t == "base_ja" and k == "shared_col"):
                continue
            now = {p: (lambda x: x.get(k, x["spec"].get(k)))(targets.resolve(t, p)) for p in targets.PRESETS}
            out[t].append(dict({"key": k, "text": targets.MEANS[k], "now": now}, **({"of": list(r)} if isinstance(r[0], (str, bool)) else {"min": r[0], "max": r[1]})))
    return out


def _brief(cfg, p):
    if p.get("error"):
        return p
    out = {"id": p["id"], "title": p["title"], "area": p["area"], "rooms": p["region"]["rooms"], "box": p["region"]["box"], "targets": {}}
    for t in p["targets"]:
        s = build.Build(p, t, cfg).state()
        out["targets"][t] = {k: build.step_state(s.get(k if k in build.SHARED else k + "." + t)) for k in build.STEPS}
    return out


def report(cfg, pid, target):
    """The state of every step, and of the finished ones what they found. One that tells of an earlier state of the project says so ("earlier")."""
    p = _load(cfg, pid)
    b = build.Build(p, target, cfg)
    was = b._report("convert").get("source")
    out = {"project": p, "map": b.name, "steps": b.status(), "folder": b.out, "earlier": b.earlier(),
           "patched": bool(was and not b.earlier() and b.assets and was != source.fingerprint(b.assets))}
    for n in ("convert", "effects", "compile"):
        r, why = b.report_of(n)
        if r:
            out[n] = {k: r.get(k) for k in ("compare", "limits", "effects", "losses", "strays", "doors", "source_counts", "counts", "routes", "walk", "notes") if k in r}
            if why:
                out[n]["earlier"] = why
            if n == "convert":
                out[n]["notes"] = (r.get("export") or {}).get("notes")
            fx = out[n].get("effects") or {}
            for d in (fx, fx.get("legacy") or {}):
                if "left_out" in d:
                    d.update(left_out=d["left_out"][:200], left_out_all=len(d["left_out"]))
    # (a conversion of an older version holds its effects itself)
    old = out.get("convert", {}).pop("effects", None)
    if old and "effects" not in out:
        out["effects"] = {"effects": old}
    return out


def _extract(cfg, pid):
    p = _load(cfg, pid)
    b = build.Build(p, p["targets"][0], cfg)
    d = os.path.join(b.work, "extract")
    if not os.path.isfile(os.path.join(d, "records.jsonl")):
        raise Bad("the project has no extract yet: build its first steps")
    return b, d


def _effects(cfg, pid):
    """The effects of a project, each with its places and where the effect workspace shows it."""
    _, d = _extract(cfg, pid)
    rows = files.read_json(os.path.join(d, "effects.json"))
    out = {}
    for x in rows:
        k = swmap.key_of(x["path"])
        e = out.setdefault(x["path"], {"path": x["path"], "key": k, "in_archives": x["in_archives"], "at": [], "uses": 0, "open": library.address(cfg, k)})
        e["uses"] += 1
        if len(e["at"]) < 400:
            e["at"].append([round(row[3], 2) for row in x["world"]])
    return sorted(out.values(), key=lambda e: (-e["uses"], e["path"]))


def _numbers(name, text, n):
    """The numbers of a field, n of them, with commas between."""
    try:
        v = [float(x) for x in text.split(",")]
    except ValueError:
        v = []
    if len(v) not in n or not all(math.isfinite(x) and abs(x) <= 1e5 for x in v):
        raise Bad("%s: %s number%s between -100,000 and 100,000, not '%s'" % (name, " or ".join(map(str, n)), "s" if max(n) > 1 else "", text[:60]))
    return v


def get(path, q, cfg=None):
    cfg = cfg or config.load()
    if path == "status":
        return status(cfg)
    if path == "areas":
        return {"areas": _one(build.list_areas, cfg, print, q.get("refresh") == "1")}
    if path == "area":
        r = _area(cfg, q)
        rooms = [{k: v for k, v in x.items() if k != "points"} for x in r["rooms"]]
        return {"area": q["id"], "rooms": rooms, "missing_assets": r["missing_assets"], "effects": [{k: e[k] for k in ("path", "uses", "in_archives")} for e in r["effects"]]}
    if path == "points":
        r = _area(cfg, q)
        want = None if q.get("rooms", "*") == "*" else set(q["rooms"].split(","))
        pts = [p for x in r["rooms"] if (want is None and x["kind"] == "outdoor") or (want and x["room"] in want) for p in x["points"]]
        if not pts and want is None:
            pts = [p for x in r["rooms"] for p in x["points"]]
        step = max(1, len(pts) // 40000)
        return {"points": pts[::step], "all": len(pts)}
    if path in ("region", "squares", "assets"):
        rooms = [x for x in q.get("rooms", "").split(",") if x] or ["*"]
        if path == "region":
            box = _numbers("box", q["box"], (4, 6)) if q.get("box") else None
            r = audit.region(_area(cfg, q), rooms, box)
            return dict(r, rooms=r["rooms"][:60])
        if path == "squares":
            side = _numbers("side", q.get("side", ""), (1,))[0]
            if side < 1:
                raise Bad("side: a square is 1 to 100,000 units wide")
            return {"squares": audit.squares(_area(cfg, q), rooms, side)[:400]}
        index = _area(cfg, q)
        r = audit.assets(index)
        return dict(r, missing=r["missing"][:500], effects_missing=r["effects_missing"][:500])
    if path == "effects":
        return {"effects": _effects(cfg, q.get("id"))}
    if path == "missing":
        _extract(cfg, q.get("id"))
        b = build.Build(_load(cfg, q["id"]), _target(q.get("target"), "nicjk"), cfg)
        rows = audit.diagnostic(b)
        # (what the person left out himself is only counted)
        return {"summary": audit.summary(rows), "basis": audit.basis(b), "rows": [x for x in rows if x["stage"] != "project" and x["layer"] != "helpers"][:3000]}
    if path == "doubles":
        r = audit.overlaps(_extract(cfg, q.get("id"))[1])
        return dict(r, doubles=r["doubles"][:2000])
    if path == "log":
        t, stopped, warned = build.Build(_load(cfg, q.get("id")), _target(q.get("target"), "nicjk"), cfg).compiler_said()
        return {"log": t[-200000:], "stopped": stopped, "warned": warned}
    if path == "projects":
        return {"projects": [_brief(cfg, p) for p in cli.projects(cfg)]}
    if path == "project":
        return _load(cfg, q.get("id"))
    if path == "report":
        return report(cfg, q.get("id"), _target(q.get("target"), "nicjk"))
    raise Bad("unknown " + path)


def _taken(cfg):
    """The ids of the saved projects."""
    d = project.folder(cfg)
    return {n[:-5].lower() for n in os.listdir(d) if n.lower().endswith(".json")} if os.path.isdir(d) else set()


def post(path, b, store, runner, cfg=None):
    cfg = cfg or config.load()
    if not isinstance(b, dict):
        raise Bad("what was sent is no JSON object")
    if path == "project":
        # (open: the id of the project that the page shows. Only that one is written over; everything else is a new project)
        p, opened = dict(_of(b, "project", dict, "an object") or {}, schema=project.SCHEMA), _of(b, "open", str, "a text") or ""
        with project.changing(cfg):
            if not p.get("id"):
                area = p.get("area")
                p["id"] = project.free_id(str(p.get("title") or (area.get("name") if isinstance(area, dict) else "") or ""), _taken(cfg))
            p = project.check(p)
            f = cli.path_of(cfg, p["id"])
            if os.path.isfile(f):
                if p["id"] != opened:
                    raise Bad("a project '%s' exists already: open it to change it, or choose another id" % p["id"])
                if project.load(f)["area"]["id"] != p["area"]["id"]:
                    raise Bad("the project '%s' is one of another area: choose another id" % p["id"])
            return project.save(p, f)
    if path == "estimate":
        p = _load(cfg, b.get("id"))
        return _one(build.estimate, p, _target(b.get("target"), p["targets"][0]), cfg)
    if path == "spawns":
        n = b.get("count")
        if n is not None and (isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= 128):
            raise Bad("count: a number from 1 to 128")
        s = build.suggest_spawns(build.Build(_load(cfg, b.get("id")), "nicjk", cfg), n or 8)
        with project.changing(cfg):                      # (that took a while: what was saved in the meantime stays)
            return project.save(dict(_load(cfg, b["id"]), spawns=s), cli.path_of(cfg, b["id"]))
    if path == "build":
        p = _load(cfg, b.get("id"))
        o = b.get("options") or {}
        wrong = [str(k) for k, v in o.items() if k not in OPTIONS or not isinstance(v, bool)] if isinstance(o, dict) else ["options"]
        if wrong:
            raise Bad("not an option, or not true or false: %s (options: %s)" % (", ".join(sorted(wrong)), ", ".join(OPTIONS)))
        if (o.get("sw_test") and not o.get("sw_compile", True)) or (o.get("sw_install") and not o.get("sw_test")):
            raise Bad("a game test needs the compile, an install needs the game test")
        want = _of(b, "targets", list, "a list") or p["targets"]
        for t in want:
            if t not in p["targets"]:
                raise Bad("the project does not have the target %s" % t)
        made = []
        for t in want:
            m = {"project": p["id"], "target": t, "name": targets.map_name(p["id"], t), "title": "%s (%s)" % (p["title"], targets.TARGETS[t]["label"])}
            made.append(store.add("swtor", m, o)["id"])
        runner.wake.set()
        return {"added": len(made), "jobs": made}
    if path == "adopt":
        p = _load(cfg, b.get("id"))
        a = build.Build(p, _target(b.get("target"), p["targets"][0]), cfg)
        r = _one(a.adopt, bool(_of(b, "earlier", bool, "true or false")))
        return {"steps": [{"step": s, "why": w} for s, w in r], "earlier": a.earlier()}
    if path == "repeat":
        p, other = repeat.project_of((_of(b, "file", str, "a path") or "").strip().strip('"'), cfg)
        with project.changing(cfg):
            f = cli.path_of(cfg, p["id"])
            if not os.path.isfile(f) or project.load(f) != p:
                p = dict(p, id=project.free_id(p["id"], _taken(cfg)))
                p = project.save(p, cli.path_of(cfg, p["id"]))
        return {"project": p, "different": other}
    if path == "open":
        p = _load(cfg, b.get("id"))
        d = build.Build(p, _target(b.get("target"), p["targets"][0]), cfg).out
        if not os.path.isdir(d):
            raise Bad("nothing was made yet")
        os.startfile(d)
        return {"msg": "opened"}
    raise Bad("unknown " + path)
