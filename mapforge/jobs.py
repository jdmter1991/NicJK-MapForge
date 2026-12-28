"""The job queue and the pipeline steps.

A job is one map. Its steps run in order; each step's state, log and results are kept in work/jobs/<id>/, so a job
that failed (or was interrupted by closing the tool) continues from the step that did not finish. Jobs run one at a
time, in queue order: wow.export and the test game are single instances.

WoW map:  source -> export -> collision -> lighting -> test -> package
BSP map:  bsplight -> test -> package
SWTOR:    scan -> extract -> convert -> effects -> compile -> package -> test -> install (mapforge/swtor)
"""
import datetime
import glob
import json
import os
import re
import shutil
import subprocess
import threading
import time
import traceback
import uuid
import zipfile

from . import bench, cdp, config, procs, recipes

ROOT = config.ROOT
WORK = os.path.join(ROOT, "work")
JOBS = os.path.join(WORK, "jobs")

STEPS = {"wow": ["source", "export", "collision", "lighting", "test", "package"],
         "bsp": ["bsplight", "test", "package"],
         "prebake": ["prebake"],
         "blend": ["blend_export", "cook", "blend_collision", "source_light", "test", "package"],
         "quake": ["q_convert", "q_compile", "q_lightmaps", "q_routes", "q_test", "q_package"],
         "swtor": ["s_scan", "s_extract", "s_convert", "s_effects", "s_compile", "s_package", "s_test", "s_install"]}
LABELS = {"prebake": "DevoGI prebake", "blend_export": "Blender export", "cook": "Cook (tworld + textures)",
          "blend_collision": "Collision, routes, spawns", "source_light": "Source lighting bake", "source": "wow.export + WoW data", "export": "Export (tiles -> tworld)", "collision": "Collision BSP + player starts",
          "lighting": "Lighting bake", "bsplight": "DevoGI lightmap bake", "test": "Game test", "package": "Package pk3",
          "q_convert": "Quake import (brushes, materials, entities)", "q_compile": "Compile (q3map2 bsp, vis, light)", "q_lightmaps": "Quake's own baked light",
          "q_routes": "NicJK bot routes", "q_test": "Game test (screenshots, bots)", "q_package": "Package pk3",
          "s_scan": "Source index", "s_extract": "Extract (records, effects)", "s_convert": "Convert (Durasteel Studio)", "s_effects": "Effects", "s_compile": "Compile (Duracrete), bot routes",
          "s_package": "Package pk3", "s_test": "Game test", "s_install": "Install"}

DEFAULT_TEST = ("togglemenu; team free; wait 300; cg_thirdperson 1; cg_thirdpersonangle 0; wait 120; screenshot; wait 100; "
                "cg_thirdpersonangle 180; wait 60; screenshot; wait 100; cg_thirdperson 0; noclip; wait 30; +moveup; wait 120; "
                "-moveup; +lookdown; wait 25; -lookdown; wait 60; screenshot; wait 100; +left; wait 90; -left; wait 60; screenshot; wait 100")

# the game test of a WoW map: NicJK's WoW lighting, live sky, weather and map effects (wow-lighting, in NicJK since
# 0ea001e43). The real weather is looked up for a fixed place, never the machine's own (no IP geolocation in tests).
WOW_TEST_ARGS = ["+set", "r_tworld", "1", "+set", "r_tworldWoWLight", "1", "+set", "r_tworldShadows", "1",
                 "+set", "r_tworldWoWGI", "1", "+set", "r_tworldWoWWeather", "1", "+set", "g_wowLocation", "51.5,-0.13",
                 "+set", "cg_m2fxMapDistance", "4096",
                 # tests run without MSAA (the player's config has 8x, too much for the test machine's GPU); defaults untouched
                 "+set", "r_ext_multisample", "0"]

DEFAULT_OPTIONS = {"lighting": "devogi", "rays": 128, "shadow_size": 8192, "rebuild": False, "rebuild_collision": False,
                   "test": True, "test_cmds": DEFAULT_TEST, "package": True, "bsp_preset": "normal", "bsp_live": False,
                   "ship_bsp": True, "spec": "low", "guess": False, "q_light": "fast", "q_bots": 6,
                   "blend_stages": ["cook", "blend_collision", "source_light"], "gi_mode": "bake", "tag": "mapforge",
                   "sw_compile": True, "sw_test": False, "sw_install": False}


class StepError(Exception):
    pass


class Stopped(Exception):
    pass


def now():
    return time.time()


def stamp():
    return datetime.datetime.now().strftime("%H:%M:%S")


def slug(s):
    return re.sub(r"[^a-z0-9_]+", "", s.lower().replace(" ", "_").replace("-", "_"))


class Store:
    """Jobs in memory, mirrored to work/jobs/<id>/job.json and the order to work/queue.json."""

    def __init__(self):
        os.makedirs(JOBS, exist_ok=True)
        self.lock = threading.RLock()
        self.jobs = {}
        self.order = []
        self.queue_running = True
        q = self._read(os.path.join(WORK, "queue.json")) or {}
        self.queue_running = q.get("running", True)
        for jid in q.get("order", []):
            j = self._read(os.path.join(JOBS, jid, "job.json"))
            if not j:
                continue
            if j["state"] in ("running", "paused"):
                j["state"] = "interrupted"
                for s in j["steps"].values():
                    if s["status"] in ("running", "paused"):
                        s["status"] = "interrupted"
                        s["msg"] = "the tool was closed while this ran; Retry continues here"
            for k in STEPS.get(j["kind"], ()):              # (a job of an older version does not have every step of today)
                j["steps"].setdefault(k, {"status": "skipped" if j["state"] == "done" else "pending", "msg": "", "progress": None, "started": None, "ended": None})
            self.jobs[jid] = j
            self.order.append(jid)

    @staticmethod
    def _read(p):
        try:
            with open(p, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def dir(self, jid):
        return os.path.join(JOBS, jid)

    def save(self, j=None):
        with self.lock:
            if j is not None:
                os.makedirs(self.dir(j["id"]), exist_ok=True)
                tmp = os.path.join(self.dir(j["id"]), "job.json.tmp")
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(j, f, indent=1)
                dst = os.path.join(self.dir(j["id"]), "job.json")
                # Windows refuses the rename while another program (a
                # watcher, an editor, antivirus) has job.json open: retry,
                # and never let a status save end a long job.
                for attempt in range(20):
                    try:
                        os.replace(tmp, dst)
                        break
                    except PermissionError:
                        time.sleep(0.25)
                else:
                    try:
                        with open(dst, "w", encoding="utf-8") as f:
                            json.dump(j, f, indent=1)
                    except OSError:
                        pass
            with open(os.path.join(WORK, "queue.json"), "w", encoding="utf-8") as f:
                json.dump({"order": self.order, "running": self.queue_running}, f, indent=1)

    def add(self, kind, map_info, options):
        jid = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
        opts = dict(DEFAULT_OPTIONS)
        opts.update({k: v for k, v in (options or {}).items() if k in DEFAULT_OPTIONS})
        j = {"id": jid, "kind": kind, "created": now(), "map": map_info, "options": opts, "state": "queued",
             "steps": {k: {"status": "pending", "msg": "", "progress": None, "started": None, "ended": None} for k in STEPS[kind]},
             "result": {}}
        with self.lock:
            self.jobs[jid] = j
            self.order.append(jid)
            self.save(j)
        return j

    def remove(self, jid):
        with self.lock:
            self.jobs.pop(jid, None)
            if jid in self.order:
                self.order.remove(jid)
            self.save()
        shutil.rmtree(self.dir(jid), ignore_errors=True)

    def move(self, jid, d):
        with self.lock:
            i = self.order.index(jid)
            k = max(0, min(len(self.order) - 1, i + d))
            self.order.insert(k, self.order.pop(i))
            self.save()

    def log(self, jid, step, text):
        line = "[%s] %s\n" % (stamp(), text.rstrip("\n"))
        with open(os.path.join(self.dir(jid), step + ".log"), "a", encoding="utf-8", errors="replace") as f:
            f.write(line)


class Ctx:
    """What a step works with: its job, the settings, logging, progress, processes and pause / stop."""

    def __init__(self, runner, job, step):
        self.r, self.job, self.step = runner, job, step
        self.cfg = config.load()
        self.dir = runner.store.dir(job["id"])
        self.proc = None
        self.extra_pids = []  # processes to suspend on pause besides self.proc's tree (wow.export)

    # --- reporting
    def log(self, text):
        for line in str(text).splitlines() or [""]:
            self.r.store.log(self.job["id"], self.step, line)

    def progress(self, frac=None, msg=None):
        s = self.job["steps"][self.step]
        if frac is not None:
            s["progress"] = max(0.0, min(1.0, float(frac)))
        if msg is not None:
            s["msg"] = msg
        self.r.dirty(self.job)

    # --- settings
    def p(self, key):
        return config.path(self.cfg, key)

    @property
    def name(self):
        return self.job["map"]["name"]

    @property
    def mapfile(self):
        """The map's path under maps/ without .bsp, as the game loads it (mp/duel1); the name for WoW maps."""
        return self.job["map"].get("ingame") or self.name

    @property
    def game(self):
        return os.path.join(self.p("ja_home"), self.cfg.get("mod") or "nicjk")

    # --- pause / stop
    def check(self):
        while self.r.pause_flag(self.job["id"]):
            time.sleep(0.5)
        if self.r.stop_flag(self.job["id"]):
            raise Stopped()

    def sleep(self, secs):
        end = now() + secs
        while now() < end:
            self.check()
            time.sleep(min(0.5, max(0.0, end - now())))

    # --- processes
    def run(self, args, cwd=None, env=None, timeout=None, progress_re=True, ok_codes=(0,)):
        """Run a program; its output goes to the step's log line by line. Raises StepError on a bad exit code."""
        self.check()
        self.log("$ " + subprocess.list2cmdline([str(a) for a in args]))
        e = dict(os.environ)
        e["PYTHONUNBUFFERED"] = "1"
        e.update(env or {})
        self.proc = subprocess.Popen([str(a) for a in args], cwd=cwd, env=e, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        t0 = now()
        tail = []
        killer = None
        if timeout:
            def _kill(p=self.proc):
                procs.kill_tree(p.pid)
            killer = threading.Timer(timeout, _kill)
            killer.start()
        try:
            for raw in iter(self.proc.stdout.readline, b""):
                line = raw.decode("utf-8", errors="replace").rstrip()
                if not line:
                    continue
                self.log(line)
                tail = (tail + [line])[-30:]
                if progress_re:
                    m = re.findall(r"(\d+)\s*/\s*(\d+)", line)
                    pc = re.search(r"(\d+(?:\.\d+)?)\s*%\s*$", line)
                    if m and int(m[-1][1]) > 0 and int(m[-1][0]) <= int(m[-1][1]):
                        self.progress(int(m[-1][0]) / int(m[-1][1]), line[:160])
                    elif pc and float(pc.group(1)) <= 100:
                        self.progress(float(pc.group(1)) / 100, line.strip()[:160])
                    else:
                        self.progress(None, line[:160])
            code = self.proc.wait()
        finally:
            if killer:
                killer.cancel()
            pid = self.proc.pid
            self.proc = None
        if self.r.stop_flag(self.job["id"]):
            raise Stopped()
        self.log("exit code %s after %.0f s" % (code, now() - t0))
        if ok_codes is not None and code not in ok_codes:
            prog = args[2] if len(args) > 2 and args[1] == "-u" else args[0]
            raise StepError("%s failed (exit code %s): %s" % (os.path.basename(str(prog)), code, tail[-1] if tail else "no output"))
        return code

    def py(self, script, *args, **kw):
        py = self.p("python") or "python"
        return self.run([py, "-u", script] + list(args), **kw)


class Runner:
    def __init__(self, store):
        self.store = store
        self.active = None  # (job id, Ctx)
        self._pause = set()
        self._stop = set()
        self._suspended = {}  # job id -> pids
        self._last_save = 0
        self.wake = threading.Event()
        self.sleep_when_done = False
        self.sleep_at = None  # time the computer goes to sleep (a 30 s countdown the interface can cancel)
        threading.Thread(target=self._loop, daemon=True).start()

    # --- control
    def pause_flag(self, jid):
        return jid in self._pause

    def stop_flag(self, jid):
        return jid in self._stop

    def dirty(self, job):
        if now() - self._last_save > 1.0:
            self._last_save = now()
            self.store.save(job)

    def pause(self, jid):
        j = self.store.jobs.get(jid)
        if not j:
            return "no such job"
        if j["state"] == "queued":
            j["state"] = "held"
            self.store.save(j)
            return "held in the queue"
        if not self.active or self.active[0] != jid:
            return "not running"
        ctx = self.active[1]
        self._pause.add(jid)
        pids = []
        if ctx.proc:
            pids += procs.tree(ctx.proc.pid)
        pids += ctx.extra_pids
        n = procs.suspend(pids)
        self._suspended[jid] = pids
        j["state"] = "paused"
        j["steps"][ctx.step]["status"] = "paused"
        self.store.save(j)
        ctx.log("paused (%d processes suspended)" % n)
        return "paused, %d processes suspended" % n

    def resume(self, jid):
        j = self.store.jobs.get(jid)
        if not j:
            return "no such job"
        if j["state"] == "held":
            j["state"] = "queued"
            self.store.save(j)
            self.wake.set()
            return "back in the queue"
        n = procs.resume(self._suspended.pop(jid, []))
        self._pause.discard(jid)
        if self.active and self.active[0] == jid:
            j["state"] = "running"
            j["steps"][self.active[1].step]["status"] = "running"
            self.active[1].log("resumed (%d processes)" % n)
        self.store.save(j)
        return "resumed"

    def stop(self, jid):
        j = self.store.jobs.get(jid)
        if not j:
            return "no such job"
        if not self.active or self.active[0] != jid:
            if j["state"] in ("queued", "held"):
                j["state"] = "stopped"
                self.store.save(j)
            return "stopped"
        ctx = self.active[1]
        self._stop.add(jid)
        if jid in self._suspended:
            procs.resume(self._suspended.pop(jid))
        self._pause.discard(jid)
        if ctx.proc:
            procs.kill_tree(ctx.proc.pid)
        return "stopping"

    def retry(self, jid, from_step=None):
        """Queue a stopped / failed / interrupted / finished job again; done steps are kept unless from_step is given."""
        j = self.store.jobs.get(jid)
        if not j or (self.active and self.active[0] == jid):
            return "running" if j else "no such job"
        reset = False
        for k in STEPS[j["kind"]]:
            s = j["steps"][k]
            if k == from_step:
                reset = True
            if reset or s["status"] not in ("done", "skipped"):
                if reset:  # run over: a recipe stage starts again from its first command
                    (j["result"].get("recipe_done") or {}).pop(k if k != "blend_collision" else "collision", None)
                    if j["kind"] == "swtor":  # its steps keep a result whose input did not change, unless told to run again
                        j["result"]["forced"] = sorted(set(j["result"].get("forced") or []) | {k})
                s.update(status="pending", msg="", progress=None)
        j["state"] = "queued"
        self.store.save(j)
        self.wake.set()
        return "queued"

    # --- the loop
    def _next(self):
        if not self.store.queue_running:
            return None
        for jid in list(self.store.order):
            j = self.store.jobs.get(jid)
            if j and j["state"] == "queued":
                return j
        return None

    def _loop(self):
        busy = False
        while True:
            j = self._next()
            if not j:
                if busy:
                    busy = False
                    procs.keep_awake(False)
                    if self.sleep_when_done:  # the queue ran dry: count down, then sleep (cancel in the interface)
                        self.sleep_when_done = False
                        self.sleep_at = now() + 30
                if self.sleep_at and now() >= self.sleep_at:
                    self.sleep_at = None
                    procs.sleep_computer()
                self.wake.wait(1.0)
                self.wake.clear()
                continue
            if not busy:
                busy = True
                procs.keep_awake(True)  # no sleep while a job runs
            self._run_job(j)

    def _run_job(self, j):
        jid = j["id"]
        self._stop.discard(jid)
        j["state"] = "running"
        self.store.save(j)
        for step in STEPS[j["kind"]]:
            s = j["steps"][step]
            if s["status"] in ("done", "skipped"):
                continue
            ctx = Ctx(self, j, step)
            self.active = (jid, ctx)
            s.update(status="running", started=now(), ended=None, progress=None, msg="")
            self.store.save(j)
            ctx.log("=== %s: %s" % (LABELS[step], j["map"].get("title") or j["map"]["name"]))
            try:
                r = STEP_FUNCS[step](ctx)
                s["status"] = "skipped" if r == "skipped" else "done"
                if s["status"] == "done":
                    s["progress"] = 1.0
                ctx.log("=== %s %s" % (LABELS[step], s["status"]))
            except Stopped:
                s["status"] = "stopped"
                s["msg"] = "stopped"
                j["state"] = "stopped"
                ctx.log("=== stopped")
            except StepError as e:
                s["status"] = "failed"
                s["msg"] = str(e)[:500]
                j["state"] = "failed"
                ctx.log("=== FAILED: %s" % e)
            except Exception as e:  # a bug or an unexpected state: keep the trace in the log
                s["status"] = "failed"
                s["msg"] = "%s: %s" % (type(e).__name__, e)
                j["state"] = "failed"
                ctx.log("=== FAILED (unexpected):\n" + traceback.format_exc())
            s["ended"] = now()
            self.active = None
            self.store.save(j)
            if j["state"] in ("failed", "stopped"):
                break
        else:
            j["state"] = "done"
        self._stop.discard(jid)
        self._pause.discard(jid)
        self.store.save(j)


# ---------------------------------------------------------------------------------------------------------- steps

def _cdp_port(ctx):
    return int(ctx.cfg.get("cdp_port") or 9446)


def _wow_pids(ctx):
    rt = ctx.p("wowexport_runtime")
    return procs.by_image(os.path.join(rt, "nw.exe")) if rt else []


def wow_status(cfg):
    port = int(cfg.get("cdp_port") or 9446)
    try:
        return cdp.script(port, "status", timeout=5)
    except Exception as e:
        return {"error": str(e)}


def launch_wowexport(cfg):
    rt = config.path(cfg, "wowexport_runtime")
    if not rt or not os.path.isfile(os.path.join(rt, "nw.exe")):
        raise StepError("the wow.export runtime folder is not set (Settings)")
    # wow.export outlives the tool: its own process group, no console, and out of the tool's job object if allowed
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    for extra in (getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0x01000000), 0):
        try:
            subprocess.Popen([os.path.join(rt, "nw.exe"), "."], cwd=rt, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             stdin=subprocess.DEVNULL, creationflags=flags | extra)
            return
        except OSError:
            if not extra:
                raise


# wow.export keeps the code it loaded at start (its Maps tab keeps the exporter): after a change the instance must restart


def _restart_if_stale(ctx, port):
    rt = ctx.p("wowexport_runtime")
    pids = _wow_pids(ctx)
    if not rt or not pids or not ctx.cfg.get("restart_wowexport_on_change", True):
        return
    started = min((t for t in (procs.start_time(p) for p in pids) if t), default=None)
    # any of wow.export's code (the exporter, the light model, the map viewer...) newer than the running instance
    newer = []
    if started:
        for dp, _, fs in os.walk(os.path.join(rt, "src", "js")):
            newer += [os.path.relpath(os.path.join(dp, f), rt).replace("\\", "/") for f in fs
                      if f.endswith(".js") and os.path.getmtime(os.path.join(dp, f)) > started]
    newer = newer[:6] + (["..."] if len(newer) > 6 else [])
    if not newer:
        return
    try:
        st = cdp.script(port, "status", timeout=10)
    except Exception:
        st = {}
    if st.get("busy") or (st.get("mf") or {}).get("state") == "running":
        ctx.log("the exporter changed since wow.export started (%s), but it is busy: not restarting it" % ", ".join(newer))
        return
    ctx.log("the exporter changed since wow.export started (%s): restarting this wow.export (%s)" % (", ".join(newer), rt))
    procs.kill(pids)
    ctx.sleep(2)


def step_source(ctx):
    port = _cdp_port(ctx)
    _restart_if_stale(ctx, port)
    try:
        cdp.page(port)
        ctx.log("wow.export answers on port %d" % port)
    except Exception:
        ctx.log("wow.export is not running on port %d: starting %s" % (port, ctx.p("wowexport_runtime")))
        launch_wowexport(ctx.cfg)
        for i in range(120):
            ctx.sleep(1)
            try:
                cdp.page(port)
                break
            except Exception:
                ctx.progress(None, "waiting for wow.export to start (%d s)" % i)
        else:
            raise StepError("wow.export did not open its DevTools port %d within 2 minutes" % port)
        ctx.sleep(3)
    st = None
    for i in range(60):  # a starting wow.export can be too busy to answer for a while
        try:
            st = cdp.script(port, "status", timeout=10)
            break
        except Exception as e:
            ctx.progress(None, "waiting for wow.export to answer (%s)" % e)
            ctx.sleep(2)
    if st is None:
        raise StepError("wow.export does not answer on port %d" % port)
    if not st.get("casc"):
        src = ctx.cfg.get("wow_source") or "cdn"
        for i in range(30):  # right after a start, wow.export's start screen may not be up yet
            try:
                r = cdp.script(port, "open_source", {"source": src}, timeout=120)
            except Exception as e:  # the call can time out while the load it started goes on
                r = "load requested (%s)" % e
            if not str(r).startswith("no source-select"):
                break
            ctx.sleep(2)
        ctx.log("loading the WoW data (%s): %s" % (src, r))
        if str(r).startswith("no "):
            raise StepError("could not load the WoW data: " + str(r))
    t0 = now()
    while True:
        ctx.sleep(2)
        try:
            st = cdp.script(port, "status", timeout=10)
        except Exception as e:
            ctx.progress(None, "waiting for wow.export (%s)" % e)
            continue
        if st.get("casc") and not st.get("loading") and not st.get("busy"):
            break
        ctx.progress(None, "%s %s" % (st.get("loading") or "loading", st.get("loadingProgress") or ""))
        if now() - t0 > 3600:
            raise StepError("the WoW data did not finish loading within an hour")
    ctx.job["result"]["source"] = {"build": st.get("build"), "exportDirectory": st.get("exportDirectory")}
    ctx.log("WoW data loaded (build %s)" % st.get("build"))


def step_export(ctx):
    port = _cdp_port(ctx)
    m = ctx.job["map"]
    o = ctx.job["options"]
    os.makedirs(os.path.join(ctx.game, "maps"), exist_ok=True)
    tools = ctx.p("ja_map_tools")
    args = {"job": ctx.job["id"], "id": int(m["id"]), "dir": m["dir"], "name": m["name"], "title": m.get("title") or m["name"],
            "quality": int(m.get("quality") or 1024), "tiles": m.get("tiles") or None, "game": ctx.game, "tools": tools,
            "python": ctx.p("python") or "python", "staging": ctx.p("staging_dir") or None,
            "buildOnly": bool(o.get("rebuild") and ctx.job["result"].get("export", {}).get("staging"))}
    ctx.extra_pids = _wow_pids(ctx)
    poll = cdp.script(port, "export_poll", timeout=10)
    mf = (poll or {}).get("mf") or {}
    if mf.get("state") == "running" and mf.get("job") == ctx.job["id"]:
        ctx.log("this job's export is still running in wow.export: following it")
    else:
        r = cdp.script(port, "export_start", args, timeout=30)
        if r.get("error"):
            raise StepError(r["error"])
        ctx.log("export started (%s); staging folder %s" % ("rebuild from the staging export" if args["buildOnly"] else
                                                          "%s tiles" % (len(args["tiles"]) if args["tiles"] else "all"), r.get("staging")))
    t0 = now()
    last = None
    fails = 0
    while True:
        ctx.sleep(2)
        try:
            poll = cdp.script(port, "export_poll", timeout=15)
            fails = 0
        except Exception as e:
            fails += 1
            if fails > 150:
                raise StepError("lost wow.export for 5 minutes (%s)" % e)
            continue
        mf = poll.get("mf") or {}
        if mf.get("job") != ctx.job["id"]:
            raise StepError("wow.export lost this job's export (was it restarted?)")
        msg = (poll.get("toast") or {}).get("message") or poll.get("loading") or ""
        if msg != last:
            last = msg
            ctx.log("wow.export: " + msg)
            frac = None
            mm = re.search(r"(\d[\d,]*)\s*/\s*(\d[\d,]*)", msg)
            if mm:
                a, b = int(mm.group(1).replace(",", "")), int(mm.group(2).replace(",", ""))
                frac = a / b if b else None
            ctx.progress(frac, msg[:160])
        if mf.get("state") != "running":
            break
    ctx.job["result"].setdefault("export", {})["staging"] = mf.get("staging")
    if mf.get("state") == "failed":
        raise StepError("export failed: " + (mf.get("error") or "?").splitlines()[0])
    res = mf.get("result") or {}
    ctx.job["result"]["export"].update(res)
    ctx.job["result"]["export"]["seconds"] = round(now() - t0)
    ctx.log("map %s: %s meshes, %s placements, %s materials, %s collision triangles, %s player starts" % (
        res.get("map"), res.get("meshes"), res.get("instances"), res.get("materials"), (res.get("collision") or {}).get("triangles"), res.get("spawns")))
    for i in res.get("issues") or []:
        ctx.log("  issue: " + i)
    tw = os.path.join(ctx.game, "maps", ctx.name + ".tworld")
    if not os.path.isfile(tw):
        raise StepError("the export finished but %s is missing" % tw)
    ctx.progress(1.0, "%s placements, %s starts" % (res.get("instances"), res.get("spawns")))


def _play_box(ctx):
    rep = Store._read(os.path.join(ctx.game, "maps", ctx.name + "_tworld_report.json")) or {}
    return rep.get("playBox") or ctx.job["result"].get("export", {}).get("playBox")


def step_collision(ctx):
    tools = ctx.p("ja_map_tools")
    tw = os.path.join(ctx.game, "maps", ctx.name + ".tworld")
    bsp = os.path.join(ctx.game, "maps", ctx.name + ".bsp")
    exp = ctx.job["result"].get("export", {})
    box = _play_box(ctx)
    box_args = ["--box"] + [str(round(v)) for v in box] if box else []
    if exp.get("bsp") and os.path.isfile(bsp) and not ctx.job["options"].get("rebuild_collision"):
        ctx.log("the export already wrote the collision BSP and the player starts (%s)" % bsp)
    else:
        staging = exp.get("staging")
        if not staging or not os.path.isfile(os.path.join(staging, "collision", "collision_tris.npy")):
            raise StepError("no collision triangles from the export (%s); run the export again" % staging)
        ctx.progress(0.1, "writing the collision BSP")
        ctx.py(os.path.join(tools, "write_collision_bsp_wow.py"), staging, ctx.name, "--mapdir", os.path.join(staging, "maps"),
               "--out", bsp, "--sky", "textures/wow/%s/sky" % re.sub(r"^wow_", "", ctx.name))
        ctx.progress(0.6, "placing the player starts")
        ctx.py(os.path.join(tools, "fix_spawns.py"), tw, bsp, *box_args)
    # a picture of the starts for the interface (computed again without writing: fix_spawns --dry)
    try:
        ctx.py(os.path.join(tools, "fix_spawns.py"), tw, bsp, *box_args, "--dry", "--debug", os.path.join(ctx.dir, "spawns.png"))
    except StepError as e:
        ctx.log("(no start picture: %s)" % e)
    ents = _entities(bsp)
    starts = [e for e in ents if e.get("classname", "").startswith("info_player")]
    ctx.job["result"]["collision"] = {"bsp": bsp, "bytes": os.path.getsize(bsp), "starts": len(starts), "playBox": box}
    if not starts:
        raise StepError("the BSP has no player starts")
    ctx.progress(1.0, "%d player starts, BSP %.1f MB" % (len(starts), os.path.getsize(bsp) / 1e6))


def _entities(bsp):
    """The entity lump of a Jedi Academy BSP as a list of dicts."""
    import struct
    with open(bsp, "rb") as f:
        head = f.read(8 + 8 * 18)
        off, ln = struct.unpack_from("<ii", head, 8)
        f.seek(off)
        text = f.read(ln).decode("latin1", errors="replace")
    out = []
    for block in re.findall(r"\{([^{}]*)\}", text):
        out.append(dict(re.findall(r'"([^"]*)"\s+"([^"]*)"', block)))
    return out


def step_lighting(ctx):
    mode = ctx.job["options"].get("lighting", "devogi")
    if mode == "none":
        ctx.log("lighting: none (the renderer's default light)")
        return "skipped"
    tools = ctx.p("devogi_tools")
    if not tools or not os.path.isfile(os.path.join(tools, "wow_bake.py")):
        ctx.log("the lighting tools (wow_bake.py) are not set in Settings: skipped")
        ctx.progress(None, "skipped: wow_bake.py not set")
        return "skipped"
    steps = {"shadow_ao": "shadow,ao", "devogi": "shadow,ao,devogi", "shadow": "shadow"}.get(mode, mode)
    out = os.path.join(ctx.dir, "light")
    o = ctx.job["options"]
    ctx.py(os.path.join(tools, "wow_bake.py"), ctx.game, ctx.name, out, "--steps", steps, "--rays", str(int(o.get("rays") or 128)),
           "--shadow-size", str(int(o.get("shadow_size") or 8192)), cwd=tools)
    maps = os.path.join(ctx.game, "maps")
    installed = []
    for sub in steps.split(","):
        for f in sorted(glob.glob(os.path.join(out, sub, "*"))):
            if os.path.isfile(f):
                shutil.copy2(f, os.path.join(maps, os.path.basename(f)))
                installed.append("maps/" + os.path.basename(f))
    if not installed:
        raise StepError("the bake wrote no files into %s" % out)
    ctx.log("installed next to the world file: " + ", ".join(installed))
    tm = Store._read(os.path.join(out, "work", "timings.json"))
    ctx.job["result"]["lighting"] = {"mode": mode, "files": installed, "timings": tm}
    ctx.progress(1.0, "%d files installed (%s)" % (len(installed), steps))


def step_bsplight(ctx):
    exe = ctx.p("devoq3map2")
    if not exe or not os.path.isfile(exe):
        raise StepError("DevoQ3Map2's mapcompiler.exe is not set in Settings (tools/build_devoq3map2.bat builds it)")
    src = ctx.job["map"]["bsp"]
    maps = os.path.join(ctx.game, "maps")
    os.makedirs(maps, exist_ok=True)
    # the bake is only used when it sits next to the BSP's in-game path (maps/mp/duel1.bsp -> maps/mp/duel1_LO_GI.DAT)
    # and the BSP is byte for byte the one baked
    bsp = os.path.join(maps, *ctx.mapfile.split("/")) + ".bsp"
    os.makedirs(os.path.dirname(bsp), exist_ok=True)
    if os.path.normcase(os.path.abspath(src)) != os.path.normcase(os.path.abspath(bsp)):
        shutil.copy2(src, bsp)
        ctx.log("copied %s -> %s" % (src, bsp))
    o = ctx.job["options"]
    args = [exe, "-game", "ja", "-fs_basepath", ctx.p("ja_basepath"), "-fs_game", ctx.cfg.get("mod") or "nicjk", "-devogi"]
    if o.get("bsp_preset") == "fast":
        args.append("-fast")
    elif o.get("bsp_preset") == "extreme":
        args.append("-extreme")
    if o.get("bsp_live"):
        args.append("-live")
    args.append(bsp)
    stem = bsp[:-4]
    before = set(glob.glob(stem + "*"))
    ctx.run(args, cwd=os.path.dirname(exe))
    new = sorted(set(glob.glob(stem + "*_GI.DAT")) | (set(glob.glob(stem + "*")) - before))
    rel = lambda f: os.path.relpath(f, ctx.game).replace("\\", "/")
    ctx.job["result"]["bsplight"] = {"files": [rel(f) for f in new]}
    if not any(f.upper().endswith("_GI.DAT") for f in new):
        raise StepError("the bake wrote no %s_LO_GI.DAT / _HI_GI.DAT" % rel(stem))
    big = [f for f in new if os.path.getsize(f) >= 2 ** 31]
    if big:  # the game's filesystem reads files with 32-bit sizes
        raise StepError("%s is 2 GB or larger: the game cannot read it (bake at a lower quality)" % rel(big[0]))
    ctx.progress(1.0, ", ".join(os.path.basename(f) for f in new))


# --- DevoGI prebake (DevoJK's Precompile tool: bake maps one after another with the player's settings)

# the game's defaults (NicJK DevoGI port, tr_devogi.cpp) and the matching mapcompiler option of each setting
DEVOGI_SETTINGS = [  # cvar, default, option
    ("r_devoGI_scale", "12", "-scale"), ("r_devoGI_rays", "128", "-rays"), ("r_devoGI_bounces", "16", "-bounces"),
    ("r_devoGI_liveBounces", "24", "-livebounces"), ("r_devoGI_lampBoost", "1.5", "-lampboost"),
    ("r_devoGI_normalMaps", "1", "-normalmaps"), ("r_devoGI_liveSky", "6", "-livesky"), ("r_devoGI_aa", "2.0", "-aa"),
    ("r_devoGI_sheen", "0.12", "-sheen"), ("r_devoGI_intensity", "1.0", "-intensity"), ("r_devoGI_exposure", "1.0", "-exposure"),
    ("r_devoGI_sky", "0.5", "-sky"), ("r_devoGI_saturation", "1.6", "-saturation"), ("r_devoGI_ao", "1.6", "-ao"),
    ("r_devoGI_aoDistance", "256", "-aodistance"), ("r_devoGI_aoDirect", "0.15", "-aodirect"),
    ("r_devoLights_glow", "4000", "-glow"), ("r_devoGI_relight", "1", "-relight"), ("r_devoGI_entityLights", "1", "-entitylights"),
]


def player_config(cfg):
    p = config.path(cfg, "player_config")
    if not p:
        base = config.path(cfg, "ja_basepath")
        p = os.path.join(base, cfg.get("mod") or "nicjk", (cfg.get("mod") or "nicjk") + ".cfg") if base else ""
    return p


def devogi_settings(cfg):
    """The bake settings the game will use: the player's config (seta lines), else the game's defaults."""
    vals = {c: d for c, d, _ in DEVOGI_SETTINGS}
    p = player_config(cfg)
    found = {}
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            for line in f:
                m = re.match(r'\s*seta?\s+(\S+)\s+"?([^"\r\n]*)"?', line)
                if m and m.group(1).lower() in {c.lower() for c in vals}:
                    key = next(c for c in vals if c.lower() == m.group(1).lower())
                    vals[key] = found[key] = m.group(2).strip()
    except OSError:
        pass
    return vals, found, p


def step_prebake(ctx):
    exe = ctx.p("devoq3map2")
    if not exe or not os.path.isfile(exe):
        raise StepError("DevoQ3Map2's mapcompiler.exe is not set in Settings (tools/build_devoq3map2.bat builds it)")
    out_root = ctx.p("prebake_out") or ctx.game
    path = ctx.mapfile
    vals, found, cfgfile = devogi_settings(ctx.cfg)
    ctx.log("settings from %s: %s" % (cfgfile, ", ".join("%s %s" % (k, v) for k, v in found.items()) or "none there, the game's defaults"))
    o = ctx.job["options"]
    specs = {"low": [False], "high": [True], "both": [False, True]}.get(o.get("spec", "low"), [False])
    made = []
    for i, live in enumerate(specs):
        dat = os.path.join(out_root, "maps", *path.split("/")) + ("_HI_GI.DAT" if live else "_LO_GI.DAT")
        os.makedirs(os.path.dirname(dat), exist_ok=True)
        args = [exe, "-game", "ja", "-fs_basepath", ctx.p("ja_basepath"), "-fs_game", ctx.cfg.get("mod") or "nicjk", "-devogi"]
        for c, _, opt in DEVOGI_SETTINGS:
            args += [opt, vals[c]]
        if o.get("guess"):
            args.append("-guesslights")
        if live:
            args.append("-live")
        args += ["-out", dat]
        src = ctx.job["map"].get("bsp") or ""
        args.append(src if src and os.path.isfile(src) else "maps/%s.bsp" % path)  # a pk3 map is read from the game's files
        ctx.progress(i / len(specs), "baking %s (%s spec)" % (path, "high" if live else "low"))
        ctx.run(args, cwd=os.path.dirname(exe))
        if not os.path.isfile(dat):
            raise StepError("the bake wrote no %s" % dat)
        made.append(dat)
    ctx.job["result"]["prebake"] = {"files": made, "settings": vals, "config": cfgfile}
    ctx.progress(1.0, ", ".join("%s (%.0f MB)" % (os.path.basename(f), os.path.getsize(f) / 1e6) for f in made))


def list_maps(cfg):
    """Every map the game can load from base/ and the mod folder (pk3s, then loose files; later ones win), with the
    state of its bakes in the prebake folder. Rend2 maps (external *.hdr / *.raw lightmaps) are marked."""
    base = config.path(cfg, "ja_basepath")
    mod = cfg.get("mod") or "nicjk"
    out_root = config.path(cfg, "prebake_out") or os.path.join(config.path(cfg, "ja_home"), mod)
    maps, extra = {}, set()
    for folder in [os.path.join(base, "base"), os.path.join(base, mod)] if base else []:
        if not os.path.isdir(folder):
            continue
        for pk in sorted(glob.glob(os.path.join(folder, "*.pk3")), key=lambda x: os.path.basename(x).lower()):
            try:
                names = zipfile.ZipFile(pk).namelist()
            except (OSError, zipfile.BadZipFile):
                continue
            for n in names:
                low = n.lower()
                if low.startswith("maps/") and low.endswith(".bsp"):
                    maps[n[5:-4]] = {"path": n[5:-4], "source": os.path.relpath(pk, base).replace("\\", "/")}
                elif low.startswith("maps/") and low.endswith((".hdr", ".raw")):
                    extra.add(low[5:].split("/")[0])
        for f in glob.glob(os.path.join(folder, "maps", "**", "*.bsp"), recursive=True):
            rel = os.path.relpath(f, os.path.join(folder, "maps")).replace("\\", "/")[:-4]
            maps[rel] = {"path": rel, "source": os.path.relpath(f, base).replace("\\", "/"), "file": f}
    out = []
    for k in sorted(maps, key=str.lower):
        m = maps[k]
        m["rend2"] = k.lower().split("/")[-1] in extra or k.lower() in extra
        for spec, suf in (("low", "_LO_GI.DAT"), ("high", "_HI_GI.DAT")):
            dat = os.path.join(out_root, "maps", *k.split("/")) + suf
            m[spec] = {"bytes": os.path.getsize(dat), "time": os.path.getmtime(dat)} if os.path.isfile(dat) else None
        out.append(m)
    return {"maps": out, "out": out_root}


# --- game test

def _lock_lines(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return [l.rstrip("\n") for l in f if l.strip()]
    except OSError:
        return []


def _sync_engine(ctx, home):
    src = ctx.p("nicjk_build")
    if ctx.job["kind"] == "wow" and ctx.p("nicjk_build_wow"):  # a build with WoW's lighting / sky / weather / effects
        src = ctx.p("nicjk_build_wow")
    if not src or not os.path.isfile(os.path.join(src, "nicjk.x86_64.exe")):
        raise StepError("the NicJK build folder is not set in Settings")
    mod = ctx.cfg.get("mod") or "nicjk"
    os.makedirs(os.path.join(home, mod), exist_ok=True)
    files = [("nicjk.x86_64.exe", ""), ("SDL2.x86_64.dll", ""), ("OpenALSoft.x86_64.dll", "")]
    files += [(os.path.basename(f), "") for f in glob.glob(os.path.join(src, "rd-*_x86_64.dll"))]
    files += [(n, mod) for n in ("cgamex86_64.dll", "uix86_64.dll", "jampgamex86_64.dll")]
    # the test home is shared by every kind of job: when the last copy came from another build, copy all of this one
    mark = os.path.join(home, "mapforge_engine.txt")
    try:
        with open(mark, encoding="utf-8") as fh:
            other = os.path.normcase(os.path.abspath(fh.read().strip())) != os.path.normcase(os.path.abspath(src))
    except OSError:
        other = True
    n = 0
    for f, sub in files:
        a, b = os.path.join(src, sub, f), os.path.join(home, sub, f)
        if os.path.isfile(a) and (other or not os.path.isfile(b) or os.path.getmtime(a) > os.path.getmtime(b) + 1 or os.path.getsize(a) != os.path.getsize(b)):
            shutil.copy2(a, b)
            n += 1
    if n:
        ctx.log("copied %d engine files from %s into the test home" % (n, src))
    with open(mark, "w", encoding="utf-8") as fh:
        fh.write(src)


def step_test(ctx):
    o = ctx.job["options"]
    if not o.get("test"):
        return "skipped"
    home = ctx.p("ja_home")
    mod = ctx.cfg.get("mod") or "nicjk"
    lock = ctx.p("bench_lock")
    tag = ctx.cfg.get("lock_tag") or "mapforge"
    mine = None
    t0 = now()
    while True:
        busy = procs.by_name_prefix("nicjk")
        if not busy:
            if not lock:
                break
            mine = bench.try_claim(lock, tag, "game test %s %s" % (ctx.name, stamp()), settle=1)
            if mine:
                break
        others = _lock_lines(lock) if lock else []
        why = ("a game is running: " + ", ".join(n for _, n in busy)) if busy else ("bench.lock: " + " | ".join(others))
        ctx.progress(None, "waiting (%d s): %s" % (now() - t0, why[:140]))
        ctx.sleep(10)
    try:
        _sync_engine(ctx, home)
        shots = os.path.join(home, mod, "screenshots")
        # the player's own screenshots (/here marks and others) stay: only the files this run writes are collected
        before = set(glob.glob(os.path.join(shots, "*")))
        qlog = os.path.join(home, mod, "qconsole.log")
        if os.path.exists(qlog):
            os.remove(qlog)
        cmds = (o.get("test_cmds") or DEFAULT_TEST).replace('"', "'").replace("\n", " ")
        with open(os.path.join(home, mod, "mapforge_test.cfg"), "w", encoding="utf-8") as f:
            f.write('set mfgo "wait 600; %s; wait 60; quit"\nvstr mfgo\n' % cmds)
        args = [os.path.join(home, "nicjk.x86_64.exe"), "+set", "fs_basepath", ctx.p("ja_basepath"), "+set", "fs_homepath", home,
                "+set", "fs_game", mod, "+set", "cl_renderer", ctx.cfg.get("renderer") or "rd-vulkant",
                "+set", "r_mode", "-1", "+set", "r_ext_multisample", "0", "+set", "r_fullscreen", "0", "+set", "r_customwidth", "1280", "+set", "r_customheight", "720",
                "+set", "s_volume", "0", "+set", "s_musicvolume", "0", "+set", "sv_pure", "0", "+set", "sv_maxclients", "8",
                "+set", "g_gametype", "0", "+set", "bot_minplayers", "0", "+set", "g_inactivity", "0", "+set", "net_port", "29191",
                "+set", "logfile", "2", "+set", "com_maxfps", "60", "+set", "cg_thirdPersonAlpha", "1",
                "+devmap", ctx.mapfile, "+exec", "mapforge_test.cfg"]
        if ctx.job["kind"] == "blend":  # the map's own renderer settings (the Naboo cooked world: instancing, shadows, PBR)
            args[-4:-4] = recipes.load(ctx.job["map"]["recipe"]).get("game_args") or []
        if ctx.job["kind"] == "wow":  # WoW's light, sky, weather and effects; noon, so the shots and level shot are lit
            args[-4:-4] = WOW_TEST_ARGS + ["+set", "r_tworldWoWTime", str(o.get("wow_time", 1440))]
        ctx.progress(0.2, "game running")
        timeout = int(ctx.cfg.get("game_timeout") or 300)
        if ctx.job["kind"] == "blend":  # big cooked worlds load for minutes
            timeout = max(timeout, int(recipes.load(ctx.job["map"]["recipe"]).get("test_timeout") or 0))
        ctx.run(args, cwd=home, timeout=timeout, progress_re=False, ok_codes=None)
    finally:
        if mine:
            bench.release(lock, mine)
    out = os.path.join(ctx.dir, "shots")
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out)
    got = []
    new = [s for s in glob.glob(os.path.join(home, mod, "screenshots", "*")) if s not in before]
    for i, s in enumerate(sorted(new, key=os.path.getmtime), 1):
        d = os.path.join(out, "shot_%02d%s" % (i, os.path.splitext(s)[1].lower()))
        shutil.copy2(s, d)
        got.append(os.path.basename(d))
    warn = []
    if os.path.exists(qlog):
        shutil.copy2(qlog, os.path.join(ctx.dir, "qconsole.log"))
        with open(qlog, encoding="utf-8", errors="replace") as f:
            for line in f:
                l = line.strip()
                if re.search(r"error|couldn't|not found|warning", l, re.I) and not re.search(r"sound|music|\.wav|\.mp3", l, re.I):
                    warn.append(l[:200])
    for w in warn[:40]:
        ctx.log("console: " + w)
    sheet = _contact_sheet(ctx, [os.path.join(out, g) for g in got])
    ctx.job["result"]["test"] = {"shots": got, "sheet": sheet, "warnings": warn[:40]}
    if not got:
        raise StepError("the game wrote no screenshots (did the map load? see qconsole.log in the job folder)")
    short = ctx.mapfile.split("/")[-1]
    if any(re.search(r"^(ERROR|Couldn't load|.*Drop)", w) and short in w for w in warn):
        raise StepError("the game reported an error for the map: " + next(w for w in warn if short in w))
    ctx.progress(1.0, "%d screenshots" % len(got))


def _contact_sheet(ctx, files):
    if not files:
        return None
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        ctx.log("(Pillow is not installed for the tool's Python: no contact sheet)")
        return None
    ims = [Image.open(f).convert("RGB") for f in files]
    w = 640
    th = [im.resize((w, round(im.height * w / im.width))) for im in ims]
    cols = 2 if len(th) > 1 else 1
    rows = (len(th) + cols - 1) // cols
    h = max(t.height for t in th)
    sheet = Image.new("RGB", (cols * w + (cols + 1) * 8, rows * h + (rows + 1) * 8 + 28), (24, 24, 28))
    d = ImageDraw.Draw(sheet)
    d.text((10, 8), "%s  %s" % (ctx.job["map"].get("title") or ctx.name, datetime.datetime.now().strftime("%Y-%m-%d %H:%M")), fill=(230, 230, 230))
    for i, t in enumerate(th):
        sheet.paste(t, (8 + (i % cols) * (w + 8), 36 + (i // cols) * (h + 8)))
    p = os.path.join(ctx.dir, "contact_sheet.jpg")
    sheet.save(p, quality=88)
    return "contact_sheet.jpg"


# --- package

def step_package(ctx):
    if not ctx.job["options"].get("package", True):
        return "skipped"
    if ctx.job["kind"] == "blend":  # the map's own packer (Naboo: build_pk3.py, split under the engine's 2 GB zip limit)
        out = ctx.p("pk3_dir") or os.path.join(WORK, "pk3")
        os.makedirs(out, exist_ok=True)
        t0 = now()
        recipes.run_stage(ctx, "package", StepError)
        made = [f for f in glob.glob(os.path.join(out, "*.pk3")) if os.path.getmtime(f) >= t0 - 1]
        ctx.job["result"]["package"] = {"pk3": out, "files": len(made), "bytes": sum(os.path.getsize(f) for f in made),
                                        "pk3s": [os.path.basename(f) for f in made]}
        if not made:
            raise StepError("the packer wrote no pk3 into %s" % out)
        ctx.progress(1.0, ", ".join("%s (%.0f MB)" % (os.path.basename(f), os.path.getsize(f) / 1e6) for f in made))
        return None
    g = ctx.game
    name = ctx.name
    mapfile = ctx.mapfile
    files = []

    def add(rel):
        if os.path.isfile(os.path.join(g, rel)) and rel not in files:
            files.append(rel)

    stem = os.path.join(g, "maps", *mapfile.split("/"))
    ship_bsp = ctx.job["kind"] == "wow" or ctx.job["options"].get("ship_bsp", True)
    for f in sorted(glob.glob(stem + ".*") + glob.glob(stem + "_*")):
        b = os.path.basename(f)
        if b.endswith((".bak", ".tmp")) or b.endswith("_tworld_report.json") or ".ents." in b:
            continue
        if not ship_bsp and not b.upper().endswith("_GI.DAT"):
            continue  # a stock / existing map: only its bake goes into the pk3
        add(os.path.relpath(f, g).replace("\\", "/"))
    if ship_bsp:
        add("scripts/%s.arena" % name)
    if ctx.job["kind"] == "wow":
        add("shaders/%s.shader" % name)
        add("shaders/wowmap_sys.shader")
        tex = os.path.join(g, "textures", "wow", re.sub(r"^wow_", "", name))
        for dp, _, fs in os.walk(tex):
            for f in fs:
                add(os.path.relpath(os.path.join(dp, f), g).replace("\\", "/"))
        for f in glob.glob(os.path.join(g, "textures", "wowmap_sys", "*")):
            add(os.path.relpath(f, g).replace("\\", "/"))
        # everything else the builder wrote for this map (its report lists it): the particle effects (.efx and the
        # exact .m2fx data, their shaders, textures and models), the weather and its sounds, the sky box and live sky
        # model, WoW's terrain texturing and day light
        rep = Store._read(os.path.join(g, "maps", name + "_tworld_report.json")) or {}
        listed = [f for f in rep.get("files") or [] if not f.endswith("_report.json")]  # (exporters' own reports)
        if not listed:
            ctx.log("(the build report lists no files: built before wow.export recorded them, so only the map's own "
                    "folders are packed; export the map again for its effects, weather and sky)")
        missing = [f for f in listed if not os.path.isfile(os.path.join(g, f))]
        for f in listed:
            add(f.replace("\\", "/").lstrip("/"))
        for f in missing[:20]:
            ctx.log("  listed by the build but missing: " + f)
        if missing:
            ctx.log("%d listed files are missing in %s" % (len(missing), g))
    # the level shot (map menu / loading screen): the first test screenshot
    shots = (ctx.job["result"].get("test") or {}).get("shots") or []
    if shots and ship_bsp:
        try:
            from PIL import Image
            os.makedirs(os.path.join(g, "levelshots"), exist_ok=True)
            Image.open(os.path.join(ctx.dir, "shots", shots[0])).convert("RGB").resize((640, 480)).save(
                os.path.join(g, "levelshots", name + ".jpg"), quality=90)
        except Exception as e:
            ctx.log("(no level shot: %s)" % e)
    if ship_bsp:
        add("levelshots/%s.jpg" % name)
    if ship_bsp and not any(f.endswith(".bsp") for f in files):
        raise StepError("maps/%s.bsp is missing in %s" % (mapfile, g))
    if not files:
        raise StepError("nothing to pack for maps/%s" % mapfile)
    outdir = ctx.p("pk3_dir") or os.path.join(WORK, "pk3")
    os.makedirs(outdir, exist_ok=True)
    pk3 = os.path.join(outdir, "zz_%s.pk3" % name)
    tmp = pk3 + ".tmp"
    total = len(files)
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for i, rel in enumerate(files):
            ctx.check()
            z.write(os.path.join(g, rel), rel)
            if i % 25 == 0:
                ctx.progress(i / total, "packing %d / %d" % (i, total))
    os.replace(tmp, pk3)
    with open(os.path.join(ctx.dir, "pk3_files.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(files) + "\n")
    size = os.path.getsize(pk3)
    ctx.log("%s: %d files, %.1f MB" % (pk3, len(files), size / 1e6))
    ctx.job["result"]["package"] = {"pk3": pk3, "files": len(files), "bytes": size}
    inst = ctx.p("pk3_dir_wow") if ctx.job["kind"] == "wow" else ""
    if inst and ctx.job["steps"]["test"]["status"] != "done":
        ctx.log("WoW PK3 saved but not installed: the game test did not pass or was skipped")
        inst = ""
    if inst:
        # straight into the game (Settings: WoW map pk3 install folder), only while no game runs: a running game
        # holds its pk3s open, and a pk3 must never change under it
        t0 = now()
        while True:
            busy = procs.by_name_prefix("nicjk") + procs.by_name_prefix("jamp")
            if not busy:
                break
            ctx.progress(None, "waiting to install (%d s): a game is running (%s)" % (now() - t0, ", ".join(n for _, n in busy)[:120]))
            ctx.sleep(15)
        os.makedirs(inst, exist_ok=True)
        dst = os.path.join(inst, os.path.basename(pk3))
        shutil.copy2(pk3, dst + ".tmp")
        os.replace(dst + ".tmp", dst)
        ctx.log("installed: " + dst)
        ctx.job["result"]["package"]["installed"] = dst
    ctx.progress(1.0, "%d files, %.1f MB%s" % (len(files), size / 1e6, ", installed" if inst else ""))


def _blend_stage(stage):
    def f(ctx):
        if stage not in (ctx.job["options"].get("blend_stages") or []):
            ctx.log("stage not selected for this job")
            return "skipped"
        return recipes.run_stage(ctx, stage if stage != "blend_collision" else "collision", StepError)
    return f


# --- Quake 1 maps (mapforge/quake): each step is the build module's own step, run as a process so its log streams
def _quake(step):
    def f(ctx):
        m = ctx.job["map"]
        py = ctx.p("python") or "python"
        args = [py, "-u", "-m", "mapforge.quake.build", m["item"], "--profile", m["profile"], "--steps", step]
        if step == "compile":
            args += ["--light", ctx.job["options"].get("q_light") or "fast"]
        if step == "routes" and m.get("type") not in ("dm", "mp", "ctf"):
            ctx.log("a %s map gets no multiplayer bot routes" % m.get("type"))
            return "skipped"
        ctx.run(args, cwd=ROOT)
    return f


def step_q_test(ctx):
    if not ctx.job["options"].get("test"):
        return "skipped"
    m = ctx.job["map"]
    py = ctx.p("python") or "python"
    ctx.run([py, "-u", "-m", "mapforge.quake.build", m["item"], "--profile", m["profile"], "--steps", "package"], cwd=ROOT)
    pk3 = os.path.join(WORK, "quake", "pk3", m["name"] + ".pk3")
    bots = int(ctx.job["options"].get("q_bots") or 0) if m.get("type") in ("dm", "mp", "ctf") else 0
    ctx.progress(None, "waiting for the bench / running the game")
    ctx.run([py, "-u", "-m", "mapforge.quake.gametest", pk3, "--maps", m["name"], "--bots", str(bots)], cwd=ROOT, timeout=1800)


# --- SWTOR maps (mapforge/swtor): each step is the build module's own, as a process. A step whose input did not change is kept.
def _swtor(step):
    def f(ctx):
        from .swtor import build as sb
        o = ctx.job["options"]
        if step in sb.STEPS[sb.STEPS.index("compile"):] and not o.get("sw_compile", True):
            ctx.log("not wanted: this job ends with the conversion")
            return "skipped"
        if step in ("test", "install") and not o.get("sw_test"):
            ctx.log("not wanted: no game test in this job" + (", and only a tested map is installed" if step == "install" else ""))
            return "skipped"
        if step == "install" and not o.get("sw_install"):
            return "skipped"
        m = ctx.job["map"]
        args = [ctx.p("python") or "python", "-u", "-m", "mapforge.swtor", "build", m["project"], "--target", m["target"], "--steps", step, "--wait", "21600"]
        forced = ctx.job["result"].get("forced") or []
        if "s_" + step in forced:
            args.append("--force")
        try:
            ctx.run(args, cwd=ROOT)
        finally:
            # (a stopped compile or test cannot take its own line out of bench.lock)
            sb.drop_claim(os.path.join(ctx.p("swtor_work"), "projects", m["project"]), ctx.p("bench_lock"))
        ctx.job["result"]["forced"] = [x for x in forced if x != "s_" + step]
        r = Store._read(os.path.join(ctx.p("swtor_work"), "projects", m["project"], "state.json")) or {}
        done = r.get(step if step in sb.SHARED else step + "." + m["target"]) or {}
        res = done.get("result") or {}
        ctx.job["result"].setdefault("swtor", {})[step] = {"message": done.get("message", ""), "broken": res.get("broken") or [], "pk3": res.get("pk3", ""),
                                                           "losses": ["%s%s: %s" % ("%d " % x["count"] if x["count"] else "", x["what"], x["why"]) for x in res.get("losses") or []]}
        ctx.progress(1.0, done.get("message", "")[:300])
    return f


STEP_FUNCS = {**{"s_" + s: _swtor(s) for s in ("scan", "extract", "convert", "effects", "compile", "package", "test", "install")},
              "q_convert": _quake("convert"), "q_compile": _quake("compile"), "q_lightmaps": _quake("lightmaps"), "q_routes": _quake("routes"),
              "q_test": step_q_test, "q_package": _quake("package"),
              "blend_export": _blend_stage("blend_export"), "cook": _blend_stage("cook"),
              "blend_collision": _blend_stage("blend_collision"), "source_light": _blend_stage("source_light"),
              "prebake": step_prebake, "source": step_source, "export": step_export, "collision": step_collision, "lighting": step_lighting,
              "bsplight": step_bsplight, "test": step_test, "package": step_package}


def parse_list(text):
    """The batch list format (wow_work/shots/jamap_list.txt): id|dir|name|title|quality|tiles"""
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        p = (line.split("|") + [""] * 6)[:6]
        if not p[0].strip().isdigit():
            raise ValueError("not a map line: " + line)
        tiles = [int(t) for t in p[5].split(",") if t.strip()] or None
        out.append({"id": int(p[0]), "dir": p[1].strip(), "name": p[2].strip() or "wow_" + slug(p[1]), "title": p[3].strip() or p[1].strip(),
                    "quality": int(p[4] or 1024), "tiles": tiles})
    return out
