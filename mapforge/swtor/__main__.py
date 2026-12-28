"""python -m mapforge.swtor <command>

  check                         what of the installation, the Studio, the compiler and the game files is there
  settings [name [value]]       the settings of this part; with a value it is changed ("" empties it)
  presets                       what the presets change for each target
  areas [text]                  the areas of the game, or those whose name, places, art name or id holds the text
  rooms <area id>               an area's rooms (makes its source index when there is none)
  region <area id> [--rooms a,b] [--box x0,z0,x1,z1[,y0,y1]] [--squares SIDE]   what a region holds, or the squares of an area
  assets <area id or project>   what an area or a project needs of the archives, and what they do not have
  collections                   the collections of the effect library
  new <area id> --id <name> [--title T] [--rooms a,b] [--box ...] [--targets nicjk,base_ja] [--preset P] [--layers npcs,-fx]
  set <project> [--title ... --rooms ... --box ...|none --targets ... --preset ... --layers ... --exclude ids --include ids --doors D
                --override target.name=value --collections a,b --bots N]   change a saved project
  list                          the projects
  status <project>              the state of every step
  estimate <project>            the exporter's estimate of size and compile memory
  spawns <project> [--count N] [--save]   player starts for a map whose source has none (needs a converted nicjk target)
  build <project> [<project> ...] [--target T] [--steps all|scan,extract,...] [--force] [--wait SECONDS] [--dry-run]
  adopt <project> [--target T] [--earlier]   take the finished export and compile in the output folder as they are, when they were made from the
                                same; --earlier: also when the game was patched since. The project then stays with that export
  missing <project> [--target T] [--all] [--out FILE]   what of the records is not in the map, at which stage and why
  doubles <project> [--exclude] what stands in the same place twice; --exclude leaves the second ones out of the project
  limits <project> [--target T] every number that was checked, with the stage that refuses it
  walk <project> [--target T]   player starts and bot routes of the compiled map against its walls and floors
  log <project> [--target T] [--lines N]   what the compiler said the last time
  pk3 <file>                    open a finished pk3 with nothing but the original game's files beside it
  repeat <manifest> [--id NAME] make the project again from the .json beside a pk3, and say what is different here
  compare <manifest> <manifest> which files of two packages differ
  swmap <file>                  check a .swmap file

A project is the id of a saved one or a path to its .json. "all" is every step except install.
Ends with 0 when everything went well, 1 when a step failed or something is wrong, 2 for wrong use."""
import argparse
import json
import os
import sys

from .. import config
from . import audit, build, library, limits, package, project, repeat, scene, source, studio, swmap, targets, walk


def say(*a):
    try:
        print(*a, flush=True)
    except OSError:                  # (the reader is gone, as with "| head": a build goes on without it)
        sys.stdout = open(os.devnull, "w", encoding="utf-8")


def cmd_check(a, cfg):
    st = studio.probe(config.path(cfg, "swtor_studio"), config.path(cfg, "swtor_compiler"))
    assets = source.assets_of(config.path(cfg, "swtor_assets"))
    base = config.path(cfg, "swtor_base_game")
    say("archives      %s" % (("%s: %d files, fingerprint %s" % (assets, len(source.archives(assets)), source.fingerprint(assets))) if assets
                              else "not set; found: " + (", ".join(source.detect()) or "none")))
    say("Studio        %s" % ("%s, commit %s, code %s" % (st["folder"], st["commit"][:10] or "unknown", st["code"]) if st["ok"] else "missing: " + ", ".join(st["missing"])))
    say("Duracrete     %s" % (st["compiler"] or "not found"))
    say("base folder   %s" % (base if os.path.isfile(os.path.join(base, "assets0.pk3")) else "assets0.pk3 not found in '%s'" % base))
    say("work, output  %s, %s" % (config.path(cfg, "swtor_work"), config.path(cfg, "swtor_out")))
    say("install       %s" % (config.path(cfg, "swtor_install") or "never (no folder set)"))
    bad = build.wrong_folders(cfg, assets, st["folder"])
    for b in bad:
        say("PROBLEM       " + b)
    return 0 if assets and st["ok"] and st["compiler"] and not bad and os.path.isfile(os.path.join(base, "assets0.pk3")) else 1


def cmd_areas(a, cfg):
    t = (a.text or "").lower()
    n = 0
    for x in build.list_areas(cfg, say):
        if t in " ".join([x["name"], x["art"], x["hint"], x["id"], *x["places"]]).lower():
            at = [p for p in x["places"] if t and t in p.lower()][:3]
            say("%s  %4d rooms  %6d models  %s%s%s" % (x["id"], x["rooms"], x["models"], x["name"], " (%s)" % x["hint"] if x["hint"] else "", ": " + ", ".join(at) if at else ""))
            n += 1
    say("%d areas" % n)
    return 0 if n else 1


def cmd_rooms(a, cfg):
    r = build.scan_area(cfg, a.area, say, force=False)
    for x in sorted(r["rooms"], key=lambda x: -x["records"]):
        b = x["box"]
        say("%-44s %-9s %6d records  %-40s %s" % (x["room"], x["kind"], x["records"], ", ".join("%s %d" % (k, v) for k, v in sorted(x["layers"].items(), key=lambda y: -y[1])[:4]),
                                               "x %.0f..%.0f z %.0f..%.0f" % (b[0], b[2], b[1], b[3]) if b else ""))
    say("%d rooms, %d effects by name (%d not in the archives), %d missing assets" % (len(r["rooms"]), len(r["effects"]),
                                                                                    sum(not e["in_archives"] for e in r["effects"]), r["missing_assets"]))
    return 0


def path_of(cfg, name):
    return name if name.lower().endswith(".json") else os.path.join(project.folder(cfg), name + ".json")


def projects(cfg):
    out = []
    d = project.folder(cfg)
    for n in sorted(os.listdir(d)) if os.path.isdir(d) else ():
        if n.endswith(".json"):
            try:
                out.append(project.load(os.path.join(d, n)))
            except (project.ProjectError, OSError) as e:
                out.append({"id": n[:-5], "error": str(e)})
    return out


def numbers(text):
    return [float(x) for x in text.split(",")]


def choices(a, p):
    """The project with what the command line changes of it."""
    p = dict(p)
    if a.title is not None:
        p["title"] = a.title
    region = dict(p.get("region") or {"rooms": ["*"], "box": None})
    if a.rooms:
        region["rooms"] = ["*"] if a.rooms in ("*", "all") else a.rooms.split(",")
    if a.box:
        region["box"] = None if a.box == "none" else numbers(a.box)
    p["region"] = region
    if a.targets:
        p["targets"] = a.targets.split(",")
    if a.preset:
        p["preset"] = a.preset
    if a.bots is not None:
        p["bots"] = a.bots
    if a.layers:
        p["layers"] = dict(p.get("layers") or {}, **{x.lstrip("-"): not x.startswith("-") for x in a.layers.split(",")})
    if a.collections is not None:
        p["effect_collections"] = [x for x in a.collections.split(",") if x]
    if a.exclude or a.include:
        p["excluded"] = sorted((set(p.get("excluded") or []) | set((a.exclude or "").lower().split(","))) - set((a.include or "").lower().split(",")) - {""})
    if a.doors:
        p["doors"] = dict(p.get("doors") or {}, default=a.doors)
    for x in a.override or ():
        k, eq, v = x.partition("=")
        t, dot, k = k.partition(".")
        if not eq or not dot:
            raise project.ProjectError("--override is <target>.<name>=<value>, or without a value to take it out")
        o = dict(p.get("overrides") or {})
        o[t] = {n: w for n, w in (o.get(t) or {}).items() if n != k}
        if v:
            try:
                o[t][k] = json.loads(v)
            except ValueError:
                o[t][k] = v
        p["overrides"] = {n: w for n, w in o.items() if w}
    return p


def cmd_new(a, cfg):
    area = next((x for x in build.list_areas(cfg, say) if x["id"] == a.area), None)
    if not area:
        raise project.ProjectError("no area %s in this installation" % a.area)
    p = choices(a, {"schema": project.SCHEMA, "id": a.id or project.slug(area["name"]), "title": area["name"], "area": {"id": area["id"], "name": area["name"]}})
    f = path_of(cfg, p["id"])
    with project.changing(cfg):
        if os.path.exists(f) and not a.force:
            raise project.ProjectError("%s exists already (--force replaces it)" % f)
        project.save(p, f)
    say("saved " + f)
    return 0


def cmd_set(a, cfg):
    f = path_of(cfg, a.project)
    with project.changing(cfg):
        old = project.load(f)
        new = project.check(choices(a, old))
        if new != old:
            project.save(new, f)
    for k in new:
        if new[k] != old.get(k):
            say("%s: %s -> %s" % (k, json.dumps(old.get(k)), json.dumps(new[k])))
    say("saved " + f if new != old else "nothing changed")
    return 0


def cmd_settings(a, cfg):
    names = [k for k in config.FIELDS if k.startswith("swtor_")]
    if a.name and a.name not in names:
        raise project.ProjectError("no setting '%s' (%s)" % (a.name, ", ".join(names)))
    if a.value is not None:
        config.save_local({a.name: a.value})
        cfg = config.load()
    state = config.check(cfg)
    for k in [a.name] if a.name else names:
        say("%-20s %-8s %s" % (k, state.get(k, ""), cfg.get(k) or ""))
    return 0


def cmd_presets(a, cfg):
    for t in targets.TARGETS:
        say("%s%s" % ("%-12s" % t, "".join("%-14s" % targets.PRESETS[p]["label"] for p in targets.PRESETS)))
        for r in targets.differences(t):
            say("  %-10s%s%s" % (r["key"], "".join("%-14s" % (r[p],) for p in targets.PRESETS), r["text"]))
    return 0


def told(counts):
    return ", ".join("%s %s" % (format(n, ","), k) for k, n in sorted(counts.items(), key=lambda x: -x[1])) or "nothing"


def cmd_region(a, cfg):
    index = build.scan_area(cfg, a.area, say)
    rooms = a.rooms.split(",") if a.rooms else ["*"]
    unknown = set(rooms) - {"*"} - {r["room"] for r in index["rooms"]}
    if unknown:
        raise project.ProjectError("no such room: " + ", ".join(sorted(unknown)))
    if a.squares:
        for s in audit.squares(index, rooms, a.squares):
            say("%-28s %s" % (",".join("%g" % v for v in s["box"]), told(s["counts"])))
        return 0
    r = audit.region(index, rooms, numbers(a.box) if a.box else None)
    say(told(r["counts"]))
    if r["extent"]:
        say("x %g..%g, z %g..%g, y %g..%g: %s x %s units of the map" % (r["extent"][0], r["extent"][2], r["extent"][1], r["extent"][3], *r["extent"][4:], *(format(v, ",") for v in r["map_units"])))
    for x in r["rooms"][:40]:
        say("  %-40s %s" % (x["room"], told(x["counts"])))
    return 0 if r["counts"] else 1


def cmd_assets(a, cfg):
    if project.AREA.match(a.what):
        r = audit.assets(build.scan_area(cfg, a.what, say))
    else:
        b = build.Build(project.load(path_of(cfg, a.what)), "nicjk", cfg, say)
        if b.valid("extract"):
            raise build.Failed("the project needs its extract first (%s)" % b.valid("extract"))
        r = audit.assets(build.scan_area(cfg, b.p["area"]["id"], say), audit.used_assets(os.path.join(b.work, "extract")))
    for k in r["kinds"]:
        say("%-8s %6d assets %8d uses  %d missing" % (k["kind"], k["assets"], k["uses"], k["missing"]))
    for x in r["missing"] + r["effects_missing"]:
        say("MISSING %s (%d uses)" % (x["path"], x["uses"]))
    say("%d missing, %d effects missing, %d known to the game's server only" % (len(r["missing"]), len(r["effects_missing"]), r["server_only"]))
    return 1 if r["missing"] else 0


def cmd_collections(a, cfg):
    if not library.folder(cfg):
        raise library.LibraryError("no library is set (swtor_fx_library)")
    for c in library.collections(cfg):
        say("%-34s %s" % (c["id"], c.get("error") or "%s: %d effects%s" % (c["title"], len(c["effects"]), " (%s)" % library.told(c) if library.told(c) else "")))
    return 0


def one(a, cfg):
    p = project.load(path_of(cfg, a.project))
    t = a.target or p["targets"][0]
    if t not in p["targets"]:
        raise project.ProjectError("the project does not have the target '%s'" % t)
    return build.Build(p, t, cfg, say)


def cmd_missing(a, cfg):
    b = one(a, cfg)
    if not os.path.isfile(os.path.join(b.work, "extract", "records.jsonl")):
        raise build.Failed("the project needs its extract first")
    rows = audit.diagnostic(b)
    for x in audit.summary(rows):
        say("%7s  %-9s %-10s %s" % (format(x["count"], ","), x["stage"], x["layer"], x["why"]))
    for x in rows if a.all else [x for x in rows if x["stage"] in ("convert", "effects")][:100]:
        say("  %s  %-9s %-10s %-26s %s: %s" % (x["record"], x["stage"], x["layer"], "x %g y %g z %g" % tuple(x["at"]) if x["at"] else "", x["asset"], x["why"]))
    if a.out:
        build.files.write_json(a.out, rows, indent=1)
        say("written: " + a.out)
    for x in audit.basis(b):
        say(x)
    return 0


def cmd_doubles(a, cfg):
    f = path_of(cfg, a.project)
    p = project.load(f)
    d = os.path.join(build.Build(p, p["targets"][0], cfg).work, "extract")
    if not os.path.isfile(os.path.join(d, "records.jsonl")):
        raise build.Failed("the project needs its extract first")
    r = audit.overlaps(d)
    for x in r["rooms"]:
        say("%s: %d things twice, %.0f%% of the smaller one%s" % (" and ".join(x["rooms"]), x["doubles"], 100 * x["share"], ": looks like two states of one place, choose one of the rooms" if x["states"] else ""))
    for x in r["doubles"][:40]:
        say("  %s stands where %s does: %s" % (", ".join(x["drop"][:6]), x["keep"], x["asset"]))
    say("%d records stand where another one does" % r["count"])
    if a.exclude and r["count"]:
        with project.changing(cfg):
            p = project.load(f)
            project.save(dict(p, excluded=sorted({*p["excluded"], *(i for x in r["doubles"] for i in x["drop"])})), f)
        say("excluded, saved: " + f)
    return 0


def cmd_limits(a, cfg):
    b = one(a, cfg)
    n = 0
    for step in ("convert", "effects", "compile"):
        rep, why = b.report_of(step)
        if why:
            say("%-8s %s" % (step, "these numbers are of an earlier run (%s):" % why if rep else "no numbers: " + why))
        for r in rep.get("limits") or []:
            n += r["level"] == "error"
            say("%-8s %-8s %s" % (step, r["level"], limits.told(r)))
    return 1 if n else 0


def cmd_walk(a, cfg):
    b = one(a, cfg)
    c = b._convert_result()
    bsp, w = c["export"]["map"][:-4] + ".bsp", b._route_file(c)
    if not os.path.isfile(bsp):
        raise build.Failed("there is no compiled map (%s)" % (b.valid("compile") or os.path.basename(bsp) + " is not there"))
    if b.valid("compile"):
        say("the compiled map is an earlier one (%s)" % b.valid("compile"))
    r = walk.check(bsp, w if os.path.isfile(w) else "", scene.spawns(c["export"]["map"]))
    for k, v in r.items():
        if k not in ("places", "text"):
            say("%-24s %s" % (k, v))
    for k, v in (r.get("places") or {}).items():
        for x in v[:10]:
            say("  %-22s %s%s" % (k, "  ->  ".join("%g %g %g" % tuple(p) for p in x["at"]), "  (%s units higher it is free)" % x["raise_by"] if x.get("raise_by") else ""))
    say(r["text"] or r.get("note") or "nothing found")
    return 0


def cmd_pk3(a, cfg):
    r = package.check_pk3(a.file, config.path(cfg, "swtor_base_game"))
    say("%s for %s: %d files, %.1f MB unpacked" % (r["map"] or "?", r["target"], r["files"], r["bytes"] / 1e6))
    for x in r["problems"]:
        say("PROBLEM " + x)
    for x in r["notes"]:
        say("note    " + x)
    if not r["problems"]:
        say("complete with nothing but the original game's files beside it")
    return 1 if r["problems"] else 0


def cmd_repeat(a, cfg):
    p, other = repeat.project_of(a.file, cfg)
    if a.id:
        p = project.check(dict(p, id=a.id))
    f = path_of(cfg, p["id"])
    with project.changing(cfg):
        if os.path.exists(f) and project.load(f) != p:
            raise project.ProjectError("another project %s exists already: give this one another name (--id)" % p["id"])
        project.save(p, f)
    say("saved " + f)
    for x in other:
        say("DIFFERENT HERE: " + x)
    say("build it: python -m mapforge.swtor build %s --target %s --steps scan,extract,convert,effects,compile,package" % (p["id"], repeat.read(a.file)["target"]))
    return 0


def cmd_compare(a, cfg):
    r = repeat.compare(a.one, a.two)
    for x in r["made"]:
        say("made differently: " + x)
    for k, v in r["files"].items():
        say("%-10s %d%s" % (k, len(v), ": " + ", ".join(v[:12]) + (" ..." if len(v) > 12 else "") if v and k != "same" else ""))
    return 0 if r["equal"] else 1


def cmd_status(a, cfg):
    p = project.load(path_of(cfg, a.project))
    for t in p["targets"]:
        b = build.Build(p, t, cfg)
        say("%s  %s  %s%s" % (p["id"], targets.TARGETS[t]["label"], b.name, "  (stays with the export of an earlier version of the game, archives %s)" % b.earlier() if b.earlier() else ""))
        for s, x in b.status().items():
            say("  %-8s %-12s %s" % (s, x["state"], x["why"] if x["state"] == "changed" else x["message"] or x["why"]))
            for y in x["result"].get("losses") or []:
                say("           not in the map: %s%s: %s" % ("%d " % y["count"] if y["count"] else "", y["what"], y["why"]))
            for y in x["result"].get("notes") or [] if s == "convert" else ():
                say("           note: " + y)
    return 0


def cmd_build(a, cfg):
    """One project after the other; one that fails does not stop the next."""
    steps = build.USUAL if a.steps == "all" else tuple(x.strip() for x in a.steps.split(","))
    bad = [s for s in steps if s not in build.STEPS]
    if bad:
        raise project.ProjectError("unknown step: %s (%s)" % (", ".join(bad), ", ".join(build.STEPS)))
    todo, code = [], 0
    for p in [project.load(path_of(cfg, x)) for x in a.project]:
        if a.target and a.target not in p["targets"]:
            raise project.ProjectError("%s does not have the target '%s'" % (p["id"], a.target))
        todo += [(p, n, t) for n, t in enumerate([a.target] if a.target else p["targets"])]
    for p, n, t in todo:
        b = build.Build(p, t, cfg, say, {"wait": a.wait})
        if a.dry_run:
            for s in build.STEPS:
                if s in steps:
                    why = b.valid(s)
                    say("%s %s %-8s %s" % (p["id"], t, s, "keep" if not why and not a.force else "run (%s)" % (why or "forced")))
            continue
        try:
            # (what both targets share is forced once, not for each of them)
            b.run([s for s in steps if not (a.force and n and s in build.SHARED)], a.force)
        except build.Failed as e:
            say("FAILED %s %s: %s" % (p["id"], t, e))
            code = 1
    return code


def main(argv=None):
    ap = argparse.ArgumentParser(prog="mapforge.swtor", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    add = sub.add_parser
    add("check")
    x = add("settings"); x.add_argument("name", nargs="?"); x.add_argument("value", nargs="?")
    add("presets")
    x = add("areas"); x.add_argument("text", nargs="?")
    x = add("rooms"); x.add_argument("area")
    x = add("region"); x.add_argument("area"); x.add_argument("--rooms"); x.add_argument("--box"); x.add_argument("--squares", type=float)
    x = add("assets"); x.add_argument("what")
    add("collections")
    for n in ("new", "set"):
        x = add(n)
        x.add_argument("area" if n == "new" else "project")
        for k in ("title", "rooms", "box", "targets", "preset", "layers", "collections", "exclude", "include", "doors"):
            x.add_argument("--" + k)
        x.add_argument("--bots", type=int); x.add_argument("--override", action="append")
        if n == "new":
            x.add_argument("--id"); x.add_argument("--force", action="store_true")
    add("list")
    x = add("status"); x.add_argument("project")
    x = add("estimate"); x.add_argument("project"); x.add_argument("--target")
    x = add("spawns"); x.add_argument("project"); x.add_argument("--count", type=int, default=8); x.add_argument("--save", action="store_true")
    x = add("build"); x.add_argument("project", nargs="+"); x.add_argument("--target"); x.add_argument("--steps", default="all")
    x.add_argument("--force", action="store_true"); x.add_argument("--wait", type=float, default=0); x.add_argument("--dry-run", action="store_true")
    for n in ("adopt", "missing", "limits", "walk", "log"):
        x = add(n); x.add_argument("project"); x.add_argument("--target")
        if n == "adopt":
            x.add_argument("--earlier", action="store_true")
        if n == "missing":
            x.add_argument("--all", action="store_true"); x.add_argument("--out")
        if n == "log":
            x.add_argument("--lines", type=int, default=60)
    x = add("doubles"); x.add_argument("project"); x.add_argument("--exclude", action="store_true")
    x = add("pk3"); x.add_argument("file")
    x = add("repeat"); x.add_argument("file"); x.add_argument("--id")
    x = add("compare"); x.add_argument("one"); x.add_argument("two")
    x = add("swmap"); x.add_argument("file")
    # (a value such as "-fx" or "-12,-8,4,4" is no option of its own: argparse wants it in one piece with its name)
    argv, out = list(sys.argv[1:] if argv is None else argv), []
    while argv:
        x = argv.pop(0)
        out.append("%s=%s" % (x, argv.pop(0)) if x in ("--box", "--layers") and argv else x)
    a = ap.parse_args(out)
    cfg = config.load()
    try:
        if a.cmd == "adopt":
            p = project.load(path_of(cfg, a.project))
            for t in [a.target] if a.target else p["targets"]:
                b = build.Build(p, t, cfg, say)
                for step, why in b.adopt(a.earlier):
                    say("%s %-8s %s" % (t, step, "NOT TAKEN: " + why if why else "done"))
            if b.earlier():
                say("the project stays with the archives %s until its first step is made again: build %s --steps scan --force" % (b.earlier(), p["id"]))
            return 0
        if a.cmd == "log":
            t, stopped, warned = one(a, cfg).compiler_said()
            say("\n".join(t.splitlines()[-a.lines:]) or "no compile yet")
            if stopped or warned:
                say("STOPPED AT " + stopped if stopped else "it came to its end, with a warning: " + warned)
            return 0
        f = globals().get("cmd_" + a.cmd)
        if f:
            return f(a, cfg)
        if a.cmd == "list":
            for p in projects(cfg):
                say("%-34s %s" % (p["id"], p.get("error") or "%s: %s, %s" % (p["area"]["name"] or p["area"]["id"], ", ".join(p["region"]["rooms"]), "+".join(p["targets"]))))
            return 0
        if a.cmd == "estimate":
            p = project.load(path_of(cfg, a.project))
            say(json.dumps(build.estimate(p, a.target or p["targets"][0], cfg, lambda *_: None), indent=1))
            return 0
        if a.cmd == "spawns":
            f = path_of(cfg, a.project)
            s = build.suggest_spawns(build.Build(project.load(f), "nicjk", cfg, say), a.count)
            for x in s:
                say("  x %.3f  y %.3f  z %.3f  yaw %.1f" % tuple(x))
            if a.save:
                with project.changing(cfg):
                    project.save(dict(project.load(f), spawns=s), f)
                say("saved: convert the map again")
            return 0
        if a.cmd == "swmap":
            r = swmap.read(a.file)
            say("%s: %d placements of %d effects%s" % (r["map"], len(r["effects"]), len({e["path"] for e in r["effects"]}), ", fallback " + r["fallback"] if r["fallback"] else ""))
            return 0
        return 2
    except (project.ProjectError, library.LibraryError) as e:
        say("WRONG: %s" % e)
        return 2
    except (build.Failed, studio.WorkerError, ValueError, OSError) as e:
        say("FAILED: %s" % e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
