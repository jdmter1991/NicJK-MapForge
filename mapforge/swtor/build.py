"""The steps of a SWTOR map, each with a remembered state: scan, extract, convert, effects, compile, package, test, install.

A step is done when it ended well, its inputs are still the same and its files are still there; then it is not run again.
work/<id>/state.json holds that for the steps that both targets share (scan, extract) and for each target's own. The effects are
a step of their own: a new effect tool or another collection of effects needs neither an export nor a compile."""
import contextlib
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import threading
import time
import traceback

import numpy as np

from .. import bench, config, procs
from . import finishing
from . import SCHEMA, audit, files, gametest, library, limits, nav, overlays, package, project, scene, source, space, studio, swmap, targets, walk

STEPS = ("scan", "extract", "convert", "effects", "compile", "package", "test", "install")
NEEDS = {"scan": (), "extract": ("scan",), "convert": ("extract",), "effects": ("convert",), "compile": ("convert",), "package": ("effects", "compile"), "test": ("package",), "install": ("test",)}
SHARED = ("scan", "extract")
USUAL = STEPS[:-1]          # what "all" means: a map is installed only when that is asked for by name
VERSION = 3                 # raise it when a step's result changes for the same input
ARCHIVES = "the game's archives"
READ = 1800                 # seconds after which the interface gives up a process that reads the archives
# the effect tool as "python -m swtorfx.pack", with the effects' names from its input: a command line of Windows ends at 32,767 characters
FX_TOOL = "import runpy, sys; sys.argv += sys.stdin.read().splitlines(); runpy.run_module('swtorfx.pack', run_name='__main__', alter_sys=True)"


class Failed(Exception):
    """A step did not reach its goal; the text is for the person."""


def this_process():
    return {"pid": os.getpid(), "born": procs.start_time(os.getpid())}


def alive(who):
    """Does the process of this_process() still run? The system gives a number again, so its start has to fit as well."""
    pid, born = who.get("pid"), who.get("born")
    if not procs.IS_WIN:
        try:
            os.kill(pid, 0)
            return True
        except (OSError, TypeError):
            return False
    if not any(p == pid for p, _, _ in procs.processes()):
        return False
    now = procs.start_time(pid)
    return born is None or now is None or abs(now - born) < 1


def drop_claim(work, lock):
    """Take a line out of the lock that a stopped run of this project left there; the line of one that still runs stays."""
    f = os.path.join(work, "claim.json")
    try:
        c = files.read_json(f)
    except (OSError, ValueError):
        return False
    if c["pid"] != os.getpid() and alive(c):
        return False
    if lock:
        bench.release(lock, c["line"])
    os.remove(f)
    return True


def step_state(r):
    """The state of a saved step. One that says "running" and whose process is gone was ended from outside."""
    s = (r or {}).get("status") or ""
    return "interrupted" if s == "running" and not alive(r) else s


def before(step):
    """Every step that this one rests on, in their order."""
    out = set()
    for s in NEEDS[step]:
        out |= {s, *before(s)}
    return [s for s in STEPS if s in out]


def digest(*parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _file_state(p):
    st = os.stat(p)
    return [os.path.getsize(p), int(st.st_mtime)]


class Build:
    def __init__(self, proj, target, cfg=None, log=print, options=None):
        self.p = project.check(proj)
        self.target = target
        if target not in targets.TARGETS:
            raise Failed("unknown target '%s'" % target)
        self.cfg = cfg or config.load()
        self.log = log
        self.opt = options or {}
        self.t = targets.resolve(target, self.p["preset"], self.p["overrides"].get(target))
        self.assets = source.assets_of(config.path(self.cfg, "swtor_assets"))
        self.studio = studio.probe(config.path(self.cfg, "swtor_studio"), config.path(self.cfg, "swtor_compiler"))
        self.base_game = config.path(self.cfg, "swtor_base_game")
        for text in wrong_folders(self.cfg, self.assets, self.studio["folder"]):
            raise ValueError(text)
        self.work = os.path.join(project.folder(self.cfg), self.p["id"])
        self.out = os.path.join(config.path(self.cfg, "swtor_out"), self.p["id"], target)
        self.name = targets.map_name(self.p["id"], target)
        self.python = config.path(self.cfg, "python")
        self.state_file = os.path.join(self.work, "state.json")
        self.then = ""              # (archives that _changed tries for a moment)

    # --- state
    def state(self):
        """{step: its record}; nothing when the file is not there or damaged."""
        try:
            s = files.read_json(self.state_file)
        except (OSError, ValueError):
            return {}
        return s if isinstance(s, dict) and all(isinstance(x, dict) for x in s.values()) else {}

    def key(self, step):
        return step if step in SHARED else step + "." + self.target

    def _save(self, step, **kw):
        s = self.state()
        s[self.key(step)] = kw
        files.write_json(self.state_file, s, indent=1)

    def record(self, step):
        return self.state().get(self.key(step)) or {}

    def earlier(self):
        """The fingerprint of the earlier version of the game that the project stays with (adopt), or ''."""
        return self.state().get("earlier", {}).get("archives") or ""

    def _stay_with(self, archives):
        s = self.state()
        s.pop("earlier", None)
        files.write_json(self.state_file, dict(s, earlier={"archives": archives}) if archives else s, indent=1)

    def archives(self):
        """The fingerprint of the archives that the project rests on: those that are there, or the earlier ones that it stays with."""
        return self.then or self.earlier() or source.fingerprint(self.assets)

    def parts(self, step):
        """What the step's result depends on, each thing by its name for people. A step names the ones that it rests on by their digest."""
        if not self.assets:
            raise Failed("the game's Assets folder is not set (Settings: SWTOR - Assets folder)")
        if not self.studio["ok"]:
            raise Failed("Durasteel Studio is not complete: " + (", ".join(self.studio["missing"][:4]) or "not set"))
        p, ended = self.p, lambda s: self.record(s).get("ended")
        if step == "scan":
            return {"MapForge": VERSION, "step": "scan", ARCHIVES: self.archives(), "the Studio": self.studio["code"], "the area": p["area"]["id"]}
        if step == "extract":
            return {"the scan": self.inputs("scan"), "the region": p["region"], "the layers": p["layers"], "the excluded records": p["excluded"]}
        # (a step that was made again has other files, also for the same input: when it ended belongs to what comes after it)
        if step == "convert":
            z = os.path.join(self.base_game, "assets0.pk3")
            return {"the extract": self.inputs("extract"), "the preset and its overrides": {k: self.t[k] for k in ("spec", "music", "no_breakables")}, "the doors": p["doors"], "the player starts": p["spawns"],
                    "the title": p["title"], "the name": self.name, "the compiler": bool(self.studio["compiler"]), "the original game": _file_state(z) if os.path.isfile(z) else None}
        if step == "effects":
            return {"the conversion": [self.inputs("convert"), ended("convert")], "NicJK's effect tools": self._fx_tools(), "legacy_effects": p["legacy_effects"],
                    "the effect collections": [[c["id"], c["sha256"]] for c in self._collections()]}
        if step == "compile":
            comp = self.studio["compiler"]
            return {"the conversion": [self.inputs("convert"), ended("convert")], "the compiler": _file_state(comp) if comp else None, "the light": self.t["light"], "bots": p["bots"] > 0}
        if step == "package":
            return {"the effects": [self.inputs("effects"), ended("effects")], "the compile": [self.inputs("compile"), ended("compile")]}
        if step == "test":
            return {"the package": [self.inputs("package"), self.record("package").get("result", {}).get("sha256")], "the game": self._engine(), "bots": p["bots"], "the test": p["test"]}
        return {"the test": self.inputs("test"), "the install folder": config.path(self.cfg, "swtor_install")}

    def inputs(self, step):
        return digest(*self.parts(step).values())

    def _fx_tools(self):
        """The state of the effect tools' own files; none for a target that they do nothing for."""
        d = os.path.join(config.path(self.cfg, "swtor_fx_tools"), "swtorfx")
        return [[n, *_file_state(os.path.join(d, n))] for n in sorted(os.listdir(d)) if n.endswith(".py")] if self.target == "nicjk" and os.path.isdir(d) else []

    def _collections(self):
        if self.target != "nicjk":
            return []
        try:
            return library.chosen(self.cfg, self.p["effect_collections"])
        except library.LibraryError as e:
            raise Failed(str(e))

    def valid(self, step):
        """'' when the step's result can be used as it is, else why not."""
        r = self.record(step)
        if r.get("status") != "done":
            return step_state(r) or "not done"
        try:
            now = self.parts(step)
            if r.get("inputs") != digest(*now.values()):
                return self._changed(step, r, now)
        except (Failed, OSError) as e:
            return str(e)
        if step == "scan" and self.earlier():            # (the area's index may be one of the present archives by now: another project shares it)
            return ""
        for f, size in (r.get("files") or {}).items():
            if not os.path.isfile(f) or size not in (-1, os.path.getsize(f)):
                return "%s is missing or changed" % os.path.basename(f)
        return ""

    def _changed(self, step, r, now):
        """Which input of a finished step is another one now. A patch of the game is called by its name, also in a state of an older
        version, which holds one sum of all inputs: there the archives that the export was made of are tried."""
        old = r.get("parts") or {}
        other = [k for k, v in now.items() if k in old and digest(v) != old[k]]
        if not old:
            self.then = self._report("convert").get("source") or ""
            try:
                other = [ARCHIVES] if self.then and self.inputs(step) == r.get("inputs") else []
            finally:
                self.then = ""
        return "changed: " + ", ".join(k + " (a patch of the game)" if k == ARCHIVES else k for k in other) if other else "its input changed"

    def status(self):
        out = {}
        for s in STEPS:
            r = self.record(s)
            why = self.valid(s)
            out[s] = {"state": "done" if not why else ("changed" if r.get("status") == "done" else step_state(r) or "to do"), "why": why if r else "",
                      "message": r.get("message") or "", "result": r.get("result") or {}, "seconds": r.get("seconds"), "ended": r.get("ended")}
        return out

    @contextlib.contextmanager
    def alone(self):
        """One run of a project at a time: a second one would write into the same folders."""
        try:
            lock = files.hold(os.path.join(self.work, "run.lock"), float(self.opt.get("wait", 0)), lambda: self.log("waiting: another run of this project is going on"))
        except files.Busy:
            raise Failed("another run of the project %s is going on" % self.p["id"])
        with lock:
            yield

    def _done(self, step, parts, message, result, made, ended, seconds):
        # (the compiler step may take a .map's hint brushes out: there only that it exists counts)
        made = {os.path.abspath(f): -1 if f.endswith(".map") else os.path.getsize(f) for f in made}
        self._save(step, status="done", inputs=digest(*parts.values()), parts={k: digest(v) for k, v in parts.items()}, message=message, result=result, ended=ended, seconds=seconds, files=made)

    # --- running
    def run(self, steps, force=False):
        """The steps in their order. A finished one is kept unless `force`; a step whose predecessor is not finished stops the run."""
        self.forced = force
        with self.alone():
            self._run(steps, force)

    def _run(self, steps, force):
        for s in STEPS:
            if s not in steps:
                continue
            if not force and not self.valid(s):
                self.log("%s: kept (nothing changed)" % s)
                continue
            for b in before(s):
                why = self.valid(b)
                if why:
                    raise Failed("%s needs %s first (%s)" % (s, b, why))
            if self.earlier() and s == "scan":           # (it reads the archives that are there now)
                self._stay_with("")
            elif self.earlier() and s in ("extract", "convert"):
                raise Failed("%s reads the game's archives, and this project stays with the export of an earlier version of the game. To go on with the present one, make its "
                             "first step again: build %s --steps scan --force" % (s, self.p["id"]))
            self.log("=== %s (%s)" % (s, self.target if s not in SHARED else "both targets"))
            t0 = time.time()
            parts = self.parts(s)
            inputs = digest(*parts.values())
            self._save(s, status="running", inputs=inputs, started=t0, **this_process())
            try:
                message, result, made = getattr(self, "step_" + s)()
                self._done(s, parts, message, result, made, time.time(), round(time.time() - t0, 1))
            except Exception as e:
                text = str(e)
                if not isinstance(e, (Failed, studio.WorkerError, ValueError, OSError)):      # (a fault of this program: where, for its log)
                    self.log(traceback.format_exc())
                    text = "%s: %s" % (type(e).__name__, e)
                try:
                    self._save(s, status="failed", inputs=inputs, message=text[:1000], started=t0, ended=time.time(), seconds=round(time.time() - t0, 1),
                               result=getattr(e, "result", None) or {})
                except OSError as x:                    # (something holds state.json: the step still says why it failed)
                    self.log("the state could not be saved: %s" % x)
                raise Failed("%s: %s" % (s, text)) from e
            except BaseException:
                self._save(s, status="interrupted", inputs=inputs, message="the run was ended", ended=time.time(), seconds=round(time.time() - t0, 1))
                raise
            self.log("%s: %s" % (s, message))

    @contextlib.contextmanager
    def bench(self, what, idle):
        """The shared lock for as long as the block runs. Its line is also kept in a file: when this process is stopped from outside,
        the next one (or the queue) takes the line out again."""
        lock = config.path(self.cfg, "bench_lock")
        drop_claim(self.work, lock)
        f = os.path.join(self.work, "claim.json")
        # (kept before the line is in the lock: a run that is ended while it still waits for others leaves no line that nobody knows)
        note = lambda line: files.write_json(f, dict(this_process(), line=line))
        mine = None
        try:
            mine = gametest.claim(lock, str(self.cfg.get("lock_tag") or "mapforge"), what, float(self.opt.get("wait", 0)), self.log, idle=idle, note=note)
            if not mine:
                raise Failed("not started: bench.lock is held or a game is running. Run this step again when it is free")
            yield
        finally:
            if lock and mine:
                bench.release(lock, mine)
            if os.path.exists(f):
                os.remove(f)

    def _worker(self, mode, folder, timeout=None, **args):
        rq = studio.request(mode, self.cfg, **args)
        rq["assets"] = self.assets
        rq["export"] = self.out
        self.log("Studio %s%s, archives %s" % (rq["studio"], " @ " + self.studio["commit"][:10] if self.studio["commit"] else "", self.assets))
        return studio.run(rq, folder, self.python, timeout, self.log)

    def index_file(self):
        return index_file(self.cfg, self.p["area"]["id"])

    # --- the steps: each returns (message, result, files)
    def step_scan(self):
        f = self.index_file()
        r = scan_area(self.cfg, self.p["area"]["id"], self.log, self.forced)        # (projects of the same area share the index)
        n = sum(x["records"] for x in r["rooms"])
        return ("%d rooms, %s records, %d effects by name" % (len(r["rooms"]), format(n, ","), len(r["effects"])),
                {"rooms": len(r["rooms"]), "records": n, "effects": len(r["effects"]), "missing_assets": r["missing_assets"]}, [f])

    def step_extract(self):
        d = os.path.join(self.work, "extract")
        os.makedirs(d, exist_ok=True)
        r = self._worker("extract", d, area=self.p["area"]["id"], rooms=self.p["region"]["rooms"], box=self.p["region"]["box"], layers=self.p["layers"],
                         excluded=self.p["excluded"], out=d)
        if not r["use"].get("used"):
            raise Failed("nothing of the area is left: check the rooms, the box and the layers")
        twice = audit.overlaps(d)
        text = "%s records, %s used: %d models, %d effect placements" % (format(r["records"], ","), format(r["use"]["used"], ","), r["models"], r["effects"])
        if twice["count"]:
            text += "; %d stand where another one does" % twice["count"]
        for x in twice["rooms"]:
            if x["states"]:                              # (SWTOR shows one of them at a time)
                text += "; %s look like two states of one place: choose one" % " and ".join(x["rooms"])
        return (text, {k: r[k] for k in ("rooms", "records", "use", "layers", "models", "effects", "effect_names", "effects_missing", "ids_twice", "seconds")}, r["files"])

    def _convert_args(self):
        p = self.p
        rooms = p["region"]["rooms"]
        out = []
        if len(rooms) > 1:
            out = [r["room"] for r in files.read_json(self.index_file())["rooms"] if r["room"] not in rooms]
        doors = dict(p["doors"])
        return dict(area=p["area"]["id"], rooms=rooms, rooms_out=out, box=p["region"]["box"], layers=p["layers"], excluded=p["excluded"], title=p["title"], spawns=p["spawns"],
                    doors_default=doors.pop("default", "auto"), doors=doors, target=self.t, name=targets.short_id(p["id"], self.target), out=self.out)

    def export_dir(self):
        return os.path.join(self.out, self.name)

    def step_convert(self):
        source.guard_output(self.out, self.assets, self.studio["folder"])
        if os.path.isdir(self.export_dir()):                 # (an older export's files would be packed with the new ones)
            shutil.rmtree(self.export_dir())
        self._forget("convert.json", "placed.json", "effects.json", "compile.json", "compiler.log")
        os.makedirs(self.out, exist_ok=True)
        r = self._worker("convert", self.out, **self._convert_args())
        e = r["export"]
        base = os.path.join(e["folder"], "base")
        if os.path.normcase(os.path.abspath(e["folder"])) != os.path.normcase(os.path.abspath(self.export_dir())):
            raise Failed("the exporter wrote to %s, expected %s" % (e["folder"], self.export_dir()))
        extract = os.path.join(self.work, "extract")
        placed = files.read_json(r["placed"])
        cmp_ = scene.compare(extract, placed, r, base)
        rep = {"schema": SCHEMA, "target": self.target, "map": self.name, "spec": r["spec"], "centre": r["centre"], "export": e, "converted": r["effects"], "compare": cmp_,
               "losses": scene.losses(extract, r), "limits": limits.check_export(self.target, e["map"], base, placed=[x["origin"] for x in placed["placed"] if not x["stray"]]),
               "doors": r["doors"], "strays": r["strays"], "source_counts": r["source_counts"], "seconds": r["seconds"], "memory_peak": r.get("memory_peak"),
               "studio": {k: self.studio[k] for k in ("commit", "code")}, "source": source.fingerprint(self.assets)}
        files.write_json(self.report_file("convert"), rep, indent=1)
        if not cmp_["agrees"]:                               # (the report stays, to be read)
            raise Failed("%s. Effects, player starts and bot routes would not stand where the map does: is this another version of the Studio? convert.json names the records; "
                         "one that alone is wrong can be excluded" % scene.off_told(cmp_))
        msg, res, made = self._converted_told(rep)
        for x in res["broken"]:
            self.log("LIMIT " + x)
        for x in rep["losses"]:
            self.log("NOT IN THE MAP: %s%s: %s" % ("%d " % x["count"] if x["count"] else "", x["what"], x["why"]))
        for x in e.get("notes") or []:
            self.log("NOTE of the exporter: " + x)
        return msg, res, made

    def _converted_told(self, rep):
        """(message, result, files) of a conversion, out of its report."""
        e, cmp_, lost, bad, n = rep["export"], rep["compare"], rep["losses"], limits.broken(rep["limits"]), rep["source_counts"]
        base, rp = os.path.join(e["folder"], "base"), self.report_file("convert")
        made = [e["map"], rp, os.path.join(self.out, "placed.json")] + [f for f in (os.path.join(base, x) for x in e.get("extra_files") or [] if not _of_effects(x)) if os.path.isfile(f)]
        res = {"placed": cmp_["models_placed"], "wanted": cmp_["models_wanted"], "lost": cmp_["lost"], "losses": lost, "limits": rep["limits"], "broken": bad,
               "stats": {k: (e.get("stats") or {}).get(k) for k in ("placed", "models", "triangles", "spawn_points", "effects_client", "effects", "fog", "sky")},
               "notes": e.get("notes") or [], "report": rp, "map": e["map"], "seconds": rep["seconds"], "memory_peak": rep.get("memory_peak")}
        msg = "%d of %d models" % (cmp_["models_placed"], cmp_["models_wanted"])
        if not n["spawns"] + n["own_spawns"]:
            msg += "; the source has no player start here, the exporter chose some places (see 'spawns')"
        if lost:
            msg += "; not in the map: " + ", ".join(("%d " % x["count"] if x["count"] else "") + x["what"] for x in lost)
        if bad:
            msg += "; %d limit%s broken: %s" % (len(bad), "s" if len(bad) > 1 else "", bad[0])
        return msg, res, made

    def report_file(self, step):
        return os.path.join(self.out, step + ".json")

    def _report(self, step):
        """The saved report of a step, or {}."""
        try:
            r = files.read_json(self.report_file(step))
        except (OSError, ValueError):
            return {}
        return r if isinstance(r, dict) else {}

    def placed(self):
        """What the exporter placed: [{id, model, origin, axes, stray}]."""
        try:
            return files.read_json(os.path.join(self.out, "placed.json"))["placed"]
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise Failed("the list of what was placed is missing or damaged, convert again (%s)" % e)

    def report_of(self, step):
        """(the saved report of a step, or {}; '' when it tells of the project as it is now, else why it does not). A step that failed
        over what it found has left its report as well."""
        rep, r = self._report(step), self.record(step)
        if rep and step_state(r) == "failed" and r.get("started") and os.path.getmtime(self.report_file(step)) > r["started"] - 1:
            return rep, ""
        return rep, self.valid(step)

    def _forget(self, *names):
        """Take files of an earlier run out of the output folder: they tell of an export that is made anew."""
        for n in names:
            if os.path.isfile(os.path.join(self.out, n)):
                os.remove(os.path.join(self.out, n))

    def step_effects(self):
        """The map's effects: placements and files for NicJK, for the original game the list of what stands in for them."""
        c = self._convert_result()
        e, base = c["export"], os.path.join(c["export"]["folder"], "base")
        # (what an earlier run put there, or the conversion itself in older versions)
        for x in {*(self._report("effects").get("files") or []), *(x for x in e.get("extra_files") or [] if _of_effects(x))}:
            f = os.path.join(base, *x.split("/"))
            if package.inside(x, base) and os.path.isfile(f):
                os.remove(f)
        self._forget("effects.json")
        out, made, without = self._effects(os.path.join(self.work, "extract"), c, base)
        rows = limits.check_files(self.target, base)
        bad = limits.broken(rows)
        rep = {"schema": SCHEMA, "target": self.target, "map": self.name, "effects": out, "files": made, "without": without, "limits": rows, "broken": bad}
        files.write_json(self.report_file("effects"), rep, indent=1)
        if bad:
            x = Failed("%d limit%s broken: %s" % (len(bad), "s" if len(bad) > 1 else "", bad[0]))
            x.result = {"effects": out, "limits": rows, "broken": bad}
            raise x
        return out["text"], {"effects": out, "limits": rows, "broken": bad}, [self.report_file("effects")] + [os.path.join(base, x) for x in made]

    def _effects(self, extract, c, base):
        """nicjk: maps/<name>.swmap. base_ja: a list of what is replaced or left out. c: the report of the conversion; its "converted" says what
        became of each effect as a file for the original game. -> (what was done, the files made, the converted files that stay out of the pk3)"""
        centre, e, converted = c["centre"], c["export"], c["converted"]
        src = files.read_json(os.path.join(extract, "effects.json"))
        # (records of effects that name none or stand nowhere; the extract keeps them in its list only)
        rows, bent, left = [], [], [{"record": x["id"], "effect": x["path"], "why": x["why"]} for x in scene.records(os.path.join(extract, "records.jsonl"))
                                    if x["layer"] == "fx" and x["use"] == "not converted"]
        total = len(src) + len(left)
        for x in src:
            w = [*x["world"], [0, 0, 0, 1]]
            why = "the archives have no such effect" if not x["in_archives"] else "hidden in the source" if x["hidden"] else ""
            if self.target == "nicjk" and finishing.EVENT.search(x["path"].split("/")[-1]):
                why = "event-only effect, omitted from ambient playback"
            if not why:
                try:
                    axes, scale, off = space.axes_and_scale(w)
                    row = {"path": x["path"], "record": x["record"], "origin": space.point([w[0][3], w[1][3], w[2][3]], centre), "axes": axes, "scale": scale,
                           **{k: x[k] for k in ("respawn", "random", "near", "far")}}
                    if min(abs(s) for s in scale) < 1e-6:
                        raise ValueError("its size is 0")
                    swmap.line_of(row)
                    rows.append(row)
                    if off > 0.1:
                        bent.append({"record": x["record"], "effect": x["path"], "degrees": round(off, 1)})
                except (ValueError, np.linalg.LinAlgError) as err:
                    why = "it cannot be written: %s" % err
            if why:
                left.append({"record": x["record"], "effect": x["path"], "why": why})
        tfx = "maps/%s.tfx" % self.name
        has_tfx = os.path.isfile(os.path.join(base, *tfx.split("/")))
        st = e.get("stats") or {}
        out, made_files, without = {"source": total, "left_out": left, "bent": bent}, [], []
        legacy = self._converted(rows, {r["record"]: r for r in left}, converted, st)
        if self.target == "nicjk":
            if has_tfx and not self.p["legacy_effects"]:
                with open(os.path.join(base, *tfx.split("/")), "rb") as h:
                    without, has_tfx = [tfx] + ["effects/%s.efx" % x for x in package.tfx_effects(h.read())], False
            sets = self._collections()
            names = sorted({r["path"] for r in rows} | {x["path"] for c in sets for x in c["effects"]})
            packed, why = self._effect_files(names, base)
            made_files += packed
            if packed:                                   # (a placement whose effect has no file would play nothing)
                none = [r for r in rows if "swtorfx/%s.swfx" % swmap.key_of(r["path"]) not in packed]
                left += [{"record": r["record"], "effect": r["path"], "why": "NicJK's effect tool made no file of it"} for r in none]
                rows = [r for r in rows if r not in none]
            if rows:
                swmap.write(os.path.join(base, "maps", self.name + ".swmap"), self.name, c["source"], rows, tfx if has_tfx else "")
                made_files.append("maps/%s.swmap" % self.name)
            with open(os.path.join(self.out, "effects_needed.txt"), "w", encoding="ascii", newline="\n") as h:
                h.write("".join(n + "\n" for n in names))
            old = {"placed": sum(1 for x in legacy if x["becomes"]), "left_out": [x for x in legacy if not x["becomes"]]} if has_tfx else None
            more = [{k: c[k] for k in ("id", "title", "sha256", "abilities", "unnamed")} | {"effects": len(c["effects"])} for c in sets]
            out.update(native=len(rows), names=len(names), fallback=has_tfx, legacy=old, files=len(packed), files_note=why, collections=more,
                       archives=source.fingerprint(self.assets) if packed else "",          # (the files are made of the archives that are there now)
                       text="%d native effect placements of %d (%d effects%s)%s%s%s" % (
                len(rows), total, len(names), "" if packed or not names else ", their files not packed: " + why, ", %d converted ones for old clients" % old["placed"] if old else "",
                ", %d turned as near as a rotation can" % len(bent) if bent else "", ", with the collections " + ", ".join(c["id"] + (" (%s)" % library.told(c) if library.told(c) else "") for c in sets) if sets else ""))
        else:
            made = [x for x in legacy if x["becomes"]]
            out["left_out"] = left = [x for x in legacy if not x["becomes"]]
            f = os.path.join(self.out, "effects_replaced.json")
            files.write_json(f, {"note": "The original game has no native SWTOR effects: a converted .efx file stands in for each one under \"replaced\", played by an fx_runner at its place. "
                                         "It shows particles only: no light, sound or model that the effect has beside them.",
                                 "emitters": int(st.get("effects") or 0), "limits": {k: self.t["spec"].get(k) for k in ("effects", "fx_max", "fx_files_max") if k in self.t["spec"]},
                                 "exporter": {k: v for k, v in st.items() if "effect" in k}, "replaced": made, "left_out": left}, indent=1)
            out.update(native=0, replaced=len(made), list=f, text="%d of %d effects replaced by converted ones%s" % (len(made), total, ", %d left out" % len(left) if left else ""))
        return out, made_files, without

    def _converted(self, rows, left, converted, stats):
        """[{record, effect, becomes, why}] for every effect of the extract: the converted file that plays it or why there is none."""
        got = {x["record"]: x for x in converted}
        off = "" if self.p["layers"]["fx"] and self.t["spec"].get("effects", True) else "effects are switched off for this target"
        out = []
        for x in [*rows, *left.values()]:
            r = {"record": x["record"], "effect": x.get("path") or x["effect"], "becomes": ""}
            c = got.get(x["record"])
            if x["record"] in left and not (c and c["becomes"]):
                r["why"] = left[x["record"]]["why"]
            elif c:
                r.update({k: c[k] for k in ("becomes", "why", "every_ms") if k in c})
            else:
                r["why"] = off or ("the exporter stopped in the effects: %s" % stats["effect_error"] if stats.get("effect_error") else "the exporter did not take it")
            out.append(r)
        return sorted(out, key=lambda x: x["record"])

    def _effect_files(self, names, base):
        """The native effects as files that NicJK plays, by its own tool (tools/swtorfx) in a process of its own. -> (files, why there are none)"""
        tools = config.path(self.cfg, "swtor_fx_tools")
        if not names:
            return [], "no effects"
        if not os.path.isfile(os.path.join(tools, "swtorfx", "pack.py")):
            return [], "NicJK's effect tools are not set"
        d = os.path.join(self.out, "effects")
        if os.path.isdir(d):
            shutil.rmtree(d)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
        p = subprocess.run([self.python or sys.executable, "-B", "-c", FX_TOOL, self.assets, d, self.name, "--studio", self.studio["folder"]], cwd=tools, input="\n".join(names).encode("utf-8"),
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=flags, timeout=900 + 5 * len(names), env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        text = p.stdout.decode("utf-8", errors="replace").strip()
        for line in text.splitlines():
            self.log("effects: " + line)
        if p.returncode:
            raise Failed("the effect tool stopped: " + (text.splitlines() or ["code %d" % p.returncode])[-1])
        out = []
        for dp, _, fn in os.walk(d):
            for n in sorted(fn):
                rel = os.path.relpath(os.path.join(dp, n), d).replace("\\", "/")
                if rel == "ext_data/swtorfx.cfg":        # (short names for effects: one file for the whole game, a map has none)
                    continue
                dst = os.path.join(base, *rel.split("/"))
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.move(os.path.join(dp, n), dst)
                out.append(rel)
        shutil.rmtree(d)
        return sorted(out), ""

    def _convert_result(self):
        c = self._report("convert")
        if "export" not in c:
            raise Failed("there is no conversion, or its report is damaged")
        if "converted" not in c:                         # (older versions kept it in the worker's own answer only)
            c["converted"] = files.read_json(os.path.join(self.out, "convert.result.json"))["effects"]
        return c

    def step_compile(self):
        c = self._convert_result()
        bad = limits.broken(c["limits"])
        if bad:
            raise Failed("not compiled, %s would refuse the map: %s" % (targets.TARGETS[self.target]["label"], " | ".join(bad)))
        if not self.studio["compiler"]:
            raise Failed("Duracrete was not found (Settings: SWTOR - Duracrete)")
        with self.bench("compile " + self.name, idle=False):
            self._forget("compile.json", "compiler.log")
            try:
                r = self._worker("compile", self.out, export_result=c["export"], layers=self.p["layers"], light=self.t["light"], cpu="two", out=self.out)
            except studio.WorkerError as e:
                said = limits.compiler_fault("%s\n%s" % (self.compiler_log(), e))
                raise Failed("%s%s" % (e, " (%s)" % said if said else ""))
        from .recipes import RECIPES
        from . import starts
        area = self.p["area"]["id"]
        fleet = area == RECIPES["imperial_fleet"]["area"]
        relocate = (self.p["preset"] in ("studio", "studio_cooked") or any(v["area"] == area for v in RECIPES.values()))
        relocate = relocate and not self.p["spawns"] and self.p["layers"].get("spawns", True)
        corrected = []
        if relocate or fleet:
            apt = RECIPES["coruscant_apartment"]
            seed = [(0, -3, 12190)] if area == apt["area"] and self.p["region"]["box"] == apt["section"] else None
            fury = RECIPES["fury_warrior"]
            if area == fury["area"] and self.p["region"]["box"] == fury["section"] and not self.p["spawns"]:
                # No player markers. The automatic candidates land on the outside
                # of the hull. Start the floor search in the central passage.
                seed = [(-1495, 677, 27)]
            spec = self.t["spec"]
            corrected = starts.repair(r["bsp"], fleet=fleet, relocate=relocate, at=seed,
                                      roof=spec.get("indoor"), shared=spec.get("shared_col") == "only")
            if relocate:
                self.log("Studio floor check: %d new player starts" % len(corrected) if corrected else "No better starts found. Keeping compiled starts.")
        checks, counts = limits.check_bsp(self.target, r["bsp"])
        res = {"counts": counts, "limits": checks, "broken": limits.broken(checks), "notes": r.get("notes") or [], "memory": r.get("memory"), "seconds": r["seconds"],
               "memory_peak": r.get("memory_peak")}
        res["corrected_starts"] = corrected
        if self.p["bots"]:
            res["routes"] = self._routes(os.path.join(c["export"]["folder"], "base"), r["bsp"], c["export"]["map"], self._route_file(c), corrected)
        try:
            res["walk"] = walk.check(r["bsp"], self._route_file(c) if self.p["bots"] else "", corrected or scene.spawns(c["export"]["map"]))
        except Exception as e:                           # (a check beside the map: the map is good without it)
            self.log(traceback.format_exc())
            res["walk"] = {"error": "%s: %s" % (type(e).__name__, e)}
        files.write_json(self.report_file("compile"), res, indent=1)
        if res["broken"]:
            x = Failed("the compiled map breaks a limit: " + " | ".join(res["broken"]))
            x.result = res
            raise x
        return self._compiled_told(c, res)

    def _compiled_told(self, c, res):
        """(message, result, files) of a compile, out of its report."""
        bsp, text = c["export"]["map"][:-4] + ".bsp", "%.1f MB, %s surfaces" % (res["counts"]["bytes"] / 1e6, format(res["counts"]["surfaces"], ","))
        made = [bsp]
        if "routes" in res:
            if "error" in res["routes"]:
                text += "; NO BOT ROUTES: " + res["routes"]["error"]
            else:
                text += ", %d waypoints" % res["routes"]["entries"]
                made.append(self._route_file(c))
        if (res.get("walk") or {}).get("text"):
            text += "; " + res["walk"]["text"]
        return text, res, made

    def _route_file(self, c):
        return os.path.join(c["export"]["folder"], "base", "botroutes", self.name + ".wnt")

    def compiler_log(self):
        """What the compiler said the last time, or ''."""
        try:
            with open(os.path.join(self.out, "compiler.log"), encoding="utf-8", errors="replace") as f:
                return f.read()
        except OSError:
            return ""

    def compiler_said(self):
        """(its log, what stopped it or '', what a compile that came to its end warned of or ''). A report beside the log: it came to its end."""
        t = self.compiler_log()
        said = limits.compiler_fault(t)
        return (t, "", said) if self._report("compile") else (t, said, "")

    def _routes(self, base, bsp, map_, out, corrected=None):
        """The bots' routes of a compiled map, or {"error": why there are none}: the map is good without them, and its compile
        may have taken an hour."""
        if os.path.exists(out):
            os.remove(out)
        try:
            tris = nav.shared_collision(base, self.name) if self.target == "nicjk" else None
            if tris is None or not len(tris):
                tris = nav.bsp_triangles(bsp)
            if tris is None or not len(tris):
                return {"error": "the map has no floor to walk on"}
            starts = corrected or scene.spawns(map_)
            r = nav.routes(tris, starts, out, self.log)
            if r["anchors_on_route"] < len(starts):
                self.log("NOTE %d of %d player starts are not on the bots' routes" % (len(starts) - r["anchors_on_route"], len(starts)))
            return r
        except Exception as e:
            self.log(traceback.format_exc())
            for f in (out, out + ".json"):
                if os.path.exists(f):
                    os.remove(f)
            return {"error": "%s: %s" % (type(e).__name__, e)}

    def pk3(self):
        return os.path.join(self.out, "zz_%s.pk3" % self.name)

    def step_package(self):
        c = self._convert_result()
        base = os.path.join(c["export"]["folder"], "base")
        bsp = "maps/%s.bsp" % self.name
        fx = self._report("effects")
        names = package.wanted(dict(c["export"], extra_files=[*(c["export"].get("extra_files") or []), *(fx.get("files") or [])]), base, self.target)
        names = [n for n in names if n not in (fx.get("without") or [])]
        stock, shaders, needs = package.stock_files(self.base_game), package.stock_shaders(self.base_game), set()
        self._refuse(package.check(names, base, self.target, stock, bsp, shaders, needs))
        changed = self._stains(names, base)
        names = sorted(set(names) | set(changed))
        man = package.write(names, base, self.pk3(), dict(self.manifest(c, fx.get("effects") or c.get("effects") or {}), from_the_game=sorted(needs)), self.log, changed)
        # (once more from the finished file, as a clean installation reads it)
        opened = package.check_pk3(self.pk3(), self.base_game, self.target) if stock else {"problems": [], "notes": ["not opened: the original game's files are not set"]}
        self._refuse(opened["problems"])
        for n in opened["notes"]:
            self.log("NOTE " + n)
        return ("%d files, %.1f MB, complete with only the original game beside it" % (len(names), man["bytes"] / 1e6) if stock else "%d files, %.1f MB" % (len(names), man["bytes"] / 1e6),
                {"pk3": self.pk3(), "sha256": man["sha256"], "files": len(names), "bytes": man["bytes"], "notes": opened["notes"]}, [self.pk3(), self.pk3()[:-4] + ".json"])

    def _stains(self, names, base):
        """{name: contents}: the cooked world and its shaders with the stains on floors and walls put right (see overlays.py). NicJK only: the
        other target has no cooked world."""
        out = {}

        def read(n):
            if n not in out:
                with open(os.path.join(base, n), "rb") as f:
                    return f.read()
            return out[n]
        for w in [n for n in names if n.lower().endswith(".tworld")] if self.target == "nicjk" else []:
            for s in [n for n in names if n.lower().endswith(".shader")]:
                try:
                    text, world, done = overlays.repair(read(s).decode("latin-1"), read(w))
                except ValueError as e:
                    raise Failed("%s: %s" % (w, e))
                if done:
                    out[s], out[w] = text.encode("latin-1"), world
                    self.log("%d stain%s on floors and walls put right: %s" % (len(done), "s" if len(done) > 1 else "", ", ".join(done[:5])))
        if self.target == "base_ja":
            names = [name for name in names if name.endswith(".shader")]
        out.update(finishing.materials(names, read, cooked=self.target == "nicjk"))
        for tf in names:
            if tf.endswith(".tfx"):
                out.update(finishing.effects(tf, set(names), read, self.log))
        return out

    def _refuse(self, bad):
        if bad:
            for b in bad[:40]:
                self.log("  " + b)
            raise Failed("%d problem%s: %s" % (len(bad), "s" if len(bad) > 1 else "", bad[0]))

    def manifest(self, c, fx):
        """What stands beside the pk3: the whole project, what it was made from and with, and what of the source is not in it. `repeat` makes
        the project again from it."""
        k = self._report("compile")
        comp = self.studio["compiler"]
        missing = [{"what": "effects", "count": len(fx["left_out"]), "why": ", ".join(sorted({x["why"] for x in fx["left_out"]}))[:300]}] if fx.get("left_out") else []
        return {"schema": SCHEMA, "map": self.name, "title": self.p["title"], "target": self.target, "area": self.p["area"], "region": self.p["region"], "preset": self.p["preset"],
                "project": self.p, "centre": c["centre"], "source": c["source"], "studio": c["studio"],
                "tools": {"mapforge": mapforge_code(), "compiler": package.sha(comp) if comp else "", "effect_tools": digest([_content(x) for x in self._fx_files()]) if self._fx_files() else ""},
                "limits": c["limits"], "counts": {x: k["counts"].get(x) for x in ("bytes", "entities_total", "brushes", "surfaces", "lightmaps")} if k.get("counts") else None,
                "took": {n: {x: r.get(x) for x in ("seconds", "memory_peak")} for n, r in (("convert", c), ("compile", k))},
                "effects": {x: fx.get(x) for x in ("source", "native", "names", "fallback", "replaced", "collections", "archives")},
                "not_in_the_map": [{x: r[x] for x in ("what", "count", "why")} for r in c.get("losses") or []] + missing +
                                  [{"what": "models", "count": n, "why": w} for w, n in (c["compare"].get("lost") or {}).items()],
                "made_with": ["Durasteel Studio (c) Mauii, the user's own copy", "Duracrete, the JKA map compiler (GPL-2.0)", "NicJK MapForge (GPL-2.0)"],
                "private": "holds converted data of Star Wars: The Old Republic, made from the user's own installation: not for publishing"}

    def _fx_files(self):
        d = os.path.join(config.path(self.cfg, "swtor_fx_tools"), "swtorfx")
        return [os.path.join(d, x[0]) for x in self._fx_tools()]

    # --- an export that is there already
    def adopt(self, earlier=False):
        """Take the finished export, and the compiled map, that lie in the output folder as this project's: made by another version of
        MapForge, or their dates changed. Only what was asked for in the same words, from the same archives, by the same Studio.
        earlier: also when the game was patched since. The project then stays with that export and its archives until its scan is made
        again: effects, compile, package and test go on, what reads the area anew does not. -> [(step, '' or why not)]"""
        with self.alone():
            out, was = [], self._report("convert").get("source")
            staying = bool(earlier and was and not self.earlier() and was != source.fingerprint(self.assets))
            if staying:
                self._stay_with(was)
            for step in ("convert", "compile"):
                try:
                    why = self.valid(step) and self._adopt(step)
                except (LookupError, TypeError) as e:    # (edited, or of a version that wrote other things)
                    why = "its report does not hold all that is needed (%s: %s)" % (type(e).__name__, e)
                out.append((step, why))
                if why:
                    break
            if staying and out[0][1]:                    # (it was for nothing)
                self._stay_with("")
            return out

    def _adopt(self, step):
        why = next(("%s: %s" % (b, self.valid(b)) for b in before(step) if self.valid(b)), "")
        try:
            rep = self._convert_result() if step == "convert" else self._report("compile")
            was = files.read_json(os.path.join(self.out, step + ".request.json"))
        except (Failed, OSError, ValueError, KeyError) as e:
            return "there is no finished one (%s)" % e
        if why or not rep:
            return why or "there is no finished one"
        ended = os.path.getmtime(self.report_file(step))
        if step == "convert":
            now = json.loads(json.dumps(self._convert_args()))
            other = [k for k in now if k not in ("target", "out") and now[k] != was.get(k)]
            t = was.get("target") or {}
            other += ["target." + k for k in ("spec", "music", "no_breakables") if json.loads(json.dumps(self.t[k])) != t.get(k)]
            if bool(was.get("compiler")) != bool(self.studio["compiler"]):
                other.append("compiler")
            if other:
                return "it was asked for in other words: " + ", ".join(other)
            if rep["source"] != self.archives():
                return "it was made from other archives"
            if rep["studio"]["code"] != self.studio["code"]:
                return "it was made by another version of the Studio"
            if not rep["compare"]["agrees"]:
                return scene.off_told(rep["compare"])
            if rep["map"] != self.name or not os.path.isfile(rep["export"]["map"]):
                return "its .map is not there"
            if not os.path.isfile(os.path.join(self.out, "placed.json")):
                return "placed.json is not there"
            gone = [x for x in rep["export"].get("extra_files") or [] if not _of_effects(x) and not os.path.isfile(os.path.join(rep["export"]["folder"], "base", *x.split("/")))]
            if gone:
                return "%s is not there" % gone[0]
            told = self._converted_told(rep)
        else:
            c = self._convert_result()
            bsp, comp = c["export"]["map"][:-4] + ".bsp", self.studio["compiler"]
            if was.get("light") != self.t["light"] or not comp:
                return "it was compiled with another light step" if comp else "Duracrete was not found"
            if not os.path.isfile(bsp) or os.path.getmtime(bsp) < max(os.path.getmtime(self.report_file("convert")), os.path.getmtime(comp)):
                return "its .bsp is not there, or older than the conversion or the compiler"
            if bool(self.p["bots"]) != ("routes" in rep) or rep["broken"]:
                return "it was made with%s bot routes" % ("out" if self.p["bots"] else "") if not rep["broken"] else rep["broken"][0]
            told = self._compiled_told(c, rep)
        self._done(step, self.parts(step), told[0] + " (an export that was there)", told[1], told[2], ended, rep.get("seconds"))
        return ""

    def _engine(self):
        k = ("swtor_nicjk", "nicjk_build") if self.target == "nicjk" else ("swtor_ja",)
        return next((config.path(self.cfg, x) for x in k if config.path(self.cfg, x)), "")

    def step_test(self):
        c = self._convert_result()
        home = os.path.join(project.work_folder(self.cfg), "test_home", self.target)
        source.guard_output(home, self.assets, self.studio["folder"])
        with self.bench("game test " + self.name, idle=True):
            r = gametest.run(self.pk3(), self.name, self.target, self._engine(), self.base_game, home, os.path.join(self.out, "test"),
                             self._report("compile").get("corrected_starts") or scene.spawns(c["export"]["map"]), self.p["bots"], int(self.p["test"].get("seconds", 90)), self.log,
                             renderer=str(self.cfg.get("renderer") or "rd-vulkant"))
        if not r["passed"]:
            x = Failed(r["problems"][0])
            x.result = r
            raise x
        return "passed: %d screenshots, %d joined, %d kills" % (len(r["shots"]), r["joined"], r["kills"]), r, [os.path.join(self.out, "test", "result.json")]

    def step_install(self):
        """Copy the tested pk3 into the game folder that the person set for it. Asked for by name, never part of 'all'."""
        dst = config.path(self.cfg, "swtor_install")
        if not dst:
            raise Failed("no folder is set for finished maps (Settings: SWTOR - install folder)")
        if self.record("package")["result"]["sha256"] != package.sha(self.pk3()):
            raise Failed("the pk3 is not the one that was tested")
        busy = gametest.running()
        if busy:
            raise Failed("a game or a server is running (%s): it holds its pk3 files open" % ", ".join(n for _, n in busy))
        os.makedirs(dst, exist_ok=True)
        f = os.path.join(dst, os.path.basename(self.pk3()))
        try:
            shutil.copy2(self.pk3(), f + ".tmp")
            files.replace(f + ".tmp", f)
        finally:
            if os.path.exists(f + ".tmp"):
                os.remove(f + ".tmp")
        return "installed: " + f, {"installed": f}, [f]


def _of_effects(name):
    """Is this file of a map one that the step effects makes?"""
    return name.startswith(("swtorfx/", "shaders/swtorfx_")) or name.endswith(".swmap")


def _content(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read().replace(b"\r\n", b"\n")).hexdigest()


def mapforge_code():
    """Which MapForge this is: the commit, and a digest of the files of the SWTOR part, which may be ahead of it."""
    d = os.path.dirname(os.path.abspath(__file__))
    return {"commit": studio.commit_of(d), "code": digest([[n, _content(os.path.join(d, n))] for n in sorted(os.listdir(d)) if n.endswith(".py")])}


def suggest_spawns(b, count=8):
    """Player starts for a map whose source has none: spread over the largest piece of floor that can be walked, by the collision of
    a finished nicjk conversion. -> [[x, y, z, yaw]] in the project's units."""
    c = b._convert_result()
    tris = nav.shared_collision(os.path.join(c["export"]["folder"], "base"), b.name)
    if tris is None:
        raise Failed("the suggestion needs the collision files of a nicjk conversion")
    f = os.path.join(b.work, "suggest.%d.%d.wnt" % (os.getpid(), threading.get_ident()))       # (two may ask at once)
    try:
        nav.routes(tris, [], f, b.log)
        pts = nav.spread(*nav.read_wnt(f), count)
    finally:
        for x in (f, f + ".json"):
            if os.path.exists(x):
                os.remove(x)
    mid = [sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)]
    return [[round(float(v), 3) for v in space.back(p, c["centre"])] + [round(math.degrees(math.atan2(mid[1] - p[1], mid[0] - p[0])), 1)] for p in pts]


def wrong_folders(cfg, assets, studio_folder):
    """What is wrong with the two folders that MapForge writes to, as text."""
    out = []
    for k, name in (("swtor_work", "work folder"), ("swtor_out", "output folder")):
        try:
            source.guard_output(config.path(cfg, k), assets, studio_folder, name=name)
        except ValueError as e:
            out.append(str(e))
    return out


def index_file(cfg, aid):
    return os.path.join(project.work_folder(cfg), "index", "%s.json" % aid)


def _reader(folder, what, log, timeout):
    """The lock of one kind of reading, held until it is closed: its request and its answer lie in this folder, so no other run, in whatever
    process, may use it at the same time."""
    try:
        return files.hold(os.path.join(folder, "lock"), timeout, lambda: log("waiting: another run reads %s" % what))
    except files.Busy:
        raise Failed("another run has been reading %s for %d s" % (what, timeout))


def _kept(f, now):
    """What an earlier reading left in f, when it was made from the same archives by the same Studio."""
    try:
        old = files.read_json(f)
    except (OSError, ValueError):
        return None
    return old if isinstance(old, dict) and old.get("made_from") == now else None


def _index(cfg, f, what, log, force, timeout, make):
    """The file f of the index, made by make(assets, the folder of its run) when it is not there or the game or the Studio changed."""
    st = studio.probe(config.path(cfg, "swtor_studio"))
    assets = source.assets_of(config.path(cfg, "swtor_assets"))
    if not assets:
        raise Failed("the game's Assets folder is not set (Settings: SWTOR - Assets folder)")
    now = digest(VERSION, source.fingerprint(assets), st["code"])
    old = None if force else _kept(f, now)
    if old:
        return old
    d = os.path.join(os.path.dirname(f), "run", os.path.basename(f)[:-5])
    waited = []
    with _reader(d, what, lambda text: (waited.append(1), log(text)), timeout):
        old = _kept(f, now) if waited or not force else None
        if old:                                          # (another run made it in the meantime)
            return old
        r = make(assets, d)
        r["made_from"] = now
        files.write_json(f, r, separators=(",", ":"))
    return r


def scan_area(cfg, aid, log=print, force=False, timeout=None):
    """The source index of an area, made again when the game or the Studio changed. The same source gives the same file. timeout: the
    seconds after which a reading is stopped (none for a build: a large area on a slow disk may take long)."""
    def make(assets, d):
        rq = studio.request("scan", cfg, area=str(aid))
        rq["assets"], rq["export"] = assets, config.path(cfg, "swtor_out")
        r = studio.run(rq, d, config.path(cfg, "python"), timeout, log)
        if r.get("area") != str(aid):
            raise Failed("the reader answered with area %s instead of %s" % (r.get("area"), aid))
        r.pop("seconds", None)
        return r
    return _index(cfg, index_file(cfg, aid), "this area", log, force, timeout, make)


def list_areas(cfg, log=print, force=False, timeout=900):
    """The areas of the installed game, kept until its archives or the Studio change."""
    def make(assets, d):
        rq = studio.request("areas", cfg)
        rq["assets"], rq["export"] = assets, config.path(cfg, "swtor_out")
        return {"areas": studio.run(rq, d, config.path(cfg, "python"), timeout, log)["areas"]}
    return _index(cfg, index_file(cfg, "areas"), "the areas of the game", log, force, timeout, make)["areas"]


def estimate(proj, target, cfg=None, log=print, timeout=300):
    b = Build(proj, target, cfg, log)
    if len(b.p["region"]["rooms"]) > 1 and not os.path.isfile(b.index_file()):
        scan_area(b.cfg, b.p["area"]["id"], log, timeout=READ)
    d = os.path.join(b.work, "estimate", target)
    with _reader(d, "this project", log, timeout):
        return b._worker("estimate", d, timeout, **b._convert_args())["estimate"]
