"""The local web server behind the interface: the UI files and a small JSON API over the job queue.
Listens on 127.0.0.1 only."""
import json
import mimetypes
import os
import subprocess
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import cdp, config, jobs, procs, recipes

UI = os.path.join(config.ROOT, "ui")


class App:
    def __init__(self):
        self.store = jobs.Store()
        self.runner = jobs.Runner(self.store)
        self.wow = {}
        self.cache_file = os.path.join(jobs.WORK, "wow_cache.json")
        try:
            with open(self.cache_file, encoding="utf-8") as f:
                self.cache = json.load(f)
        except (OSError, ValueError):
            self.cache = {}
        threading.Thread(target=self._watch_wow, daemon=True).start()

    def cache_get(self, key):
        return self.cache.get(key)

    def cache_put(self, key, value):
        self.cache[key] = value
        with open(self.cache_file, "w", encoding="utf-8") as f:
            json.dump(self.cache, f)

    def _watch_wow(self):
        import time
        while True:
            self.wow = jobs.wow_status(config.load())
            time.sleep(3)

    def state(self):
        c = config.load()
        active = self.runner.active
        return {"jobs": [self.store.jobs[j] for j in self.store.order if j in self.store.jobs],
                "active": active[0] if active else None, "activeStep": active[1].step if active else None,
                "queueRunning": self.store.queue_running, "wow": self.wow, "labels": jobs.LABELS, "steps": jobs.STEPS,
                "checks": config.check(c), "lock": jobs._lock_lines(config.path(c, "bench_lock")) if c.get("bench_lock") else [],
                "games": [n for _, n in procs.by_name_prefix("nicjk")],
                "sleepAt": self.runner.sleep_at, "sleepWhenDone": self.runner.sleep_when_done, "now": __import__("time").time()}


APP = None


class Handler(BaseHTTPRequestHandler):
    server_version = "MapForge"

    def log_message(self, fmt, *a):
        pass

    def _send(self, code, body, ctype="application/json"):
        if not isinstance(body, (bytes, bytearray)):
            body = json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _file(self, path):
        if not os.path.isfile(path):
            return self._send(404, {"error": "not found"})
        with open(path, "rb") as f:
            data = f.read()
        self._send(200, data, mimetypes.guess_type(path)[0] or "application/octet-stream")

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        return json.loads(self.rfile.read(n).decode("utf-8"))

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        p = u.path
        try:
            if p == "/" or p.startswith("/ui/"):
                rel = "index.html" if p == "/" else p[4:]
                full = os.path.normpath(os.path.join(UI, rel))
                if not full.startswith(UI):
                    return self._send(403, {"error": "no"})
                return self._file(full)
            if p == "/api/state":
                return self._send(200, APP.state())
            if p == "/api/config":
                c = config.load()
                return self._send(200, {"values": c, "fields": config.FIELDS, "checks": config.check(c)})
            if p == "/api/log":
                f = os.path.join(APP.store.dir(q["job"]), q["step"] + ".log")
                off = int(q.get("offset") or 0)
                if not os.path.isfile(f):
                    return self._send(200, {"text": "", "offset": 0})
                with open(f, "rb") as fh:
                    size = os.path.getsize(f)
                    if off > size:
                        off = 0
                    if not q.get("offset") and size > 400000:
                        off = size - 400000
                    fh.seek(off)
                    data = fh.read()
                return self._send(200, {"text": data.decode("utf-8", errors="replace"), "offset": off + len(data)})
            if p.startswith("/job/"):  # files of a job: /job/<id>/<file>
                _, _, jid, *rest = p.split("/")
                base = APP.store.dir(jid)
                full = os.path.normpath(os.path.join(base, *map(urllib.parse.unquote, rest)))
                if not full.startswith(os.path.normpath(base)):
                    return self._send(403, {"error": "no"})
                return self._file(full)
            if p.startswith("/api/quake/local/"):
                return self._quake_local("GET",p[len("/api/quake/local/"):],q)
            if p == "/api/quake/inventory":
                from .quake import inventory as qinv
                if not os.path.exists(qinv.DB):
                    return self._send(200, {"maps": {}, "quake_root": qinv.DEFAULT_ROOT, "scanned": None})
                return self._send(200, qinv.load())
            if p == "/api/quake/report":
                from .quake import build as qb, inventory as qinv
                b = qb.Build(q["item"], q.get("profile", "classic"))
                return self._send(200, b.report())
            if p == "/api/recipes":
                c = config.load()
                out = []
                for n in recipes.names():
                    r = recipes.load(n)
                    out.append({"name": n, "map": r.get("map"), "title": r.get("title"), "comment": r.get("_comment", ""),
                                "project": recipes.project_default(c, n), "ref": "",
                                "stages": {k: len(v) for k, v in (r.get("stages") or {}).items()}})
                return self._send(200, out)
            if p == "/api/prebake/maps":
                c = config.load()
                r = jobs.list_maps(c)
                vals, found, cfgfile = jobs.devogi_settings(c)
                r.update(settings=vals, fromConfig=sorted(found), config=cfgfile, configExists=os.path.isfile(cfgfile))
                return self._send(200, r)
            if p == "/api/wow/maps":
                # from wow.export when it answers; else the last list it gave (work/wow_cache.json)
                try:
                    r = cdp.script(int(config.load().get("cdp_port")), "list_maps", timeout=180)
                    if isinstance(r, list) and r:
                        APP.cache_put("maps", r)
                except Exception as e:
                    r = {"error": str(e)}
                if isinstance(r, dict) and APP.cache_get("maps"):
                    return self._send(200, APP.cache_get("maps"))
                return self._send(200, r)
            if p == "/api/wow/tiles":
                key = "tiles/" + q["dir"].lower()
                try:
                    r = cdp.script(int(config.load().get("cdp_port")), "list_tiles", {"dir": q["dir"]}, timeout=60)
                    APP.cache_put(key, r)
                except Exception as e:
                    r = APP.cache_get(key) or {"error": str(e)}
                return self._send(200, r)
            if p.startswith("/api/swtor/"):
                return self._swtor(lambda api: api.get(p[11:], q))
            return self._send(404, {"error": "unknown " + p})
        except Exception as e:
            return self._send(500, {"error": "%s: %s" % (type(e).__name__, e)})

    def _swtor(self, call):
        from .swtor import api, build as sb, library as sl, project as sp, studio as ss
        try:
            return self._send(200, call(api))
        except (api.Bad, sp.ProjectError, sb.Failed, ss.WorkerError, sl.LibraryError) as e:
            return self._send(400, {"error": str(e)})

    def _swtor_post(self, name):
        try:
            b = self._body()
        except ValueError as e:                          # (no JSON, or no text at all)
            return self._send(400, {"error": "what was sent is no JSON: %s" % e})
        # (a web page elsewhere could send a form here; the tool's own page has this origin or none)
        o = self.headers.get("Origin")
        if o and urllib.parse.urlparse(o).netloc != self.headers.get("Host"):
            return self._send(403, {"error": "not from another site"})
        return self._swtor(lambda api: api.post(name, b, APP.store, APP.runner))

    def _quake_local(self,method,action,query=None):
        try:
            host=self.headers.get("Host","")
            origin=self.headers.get("Origin")
            if (urllib.parse.urlparse("//"+host).hostname not in ("localhost","127.0.0.1","::1")
                or origin and urllib.parse.urlparse(origin).netloc!=host):
                return self._send(403,{"error":"Use the local MapForge page"})
            if method=="POST":
                if self.headers.get_content_type()!="application/json" or not 0<=int(self.headers.get("Content-Length","0"))<=524288:
                    return self._send(400,{"error":"Use a small JSON request"})
                query=self._body()
            from .quake import studio
            result=studio.api(method,action,query)
        except (ValueError,TypeError,KeyError,OSError) as exc:
            return self._send(400,{"error":str(exc)[:480]})
        return self._send(200,result)

    def do_POST(self):
        p = urllib.parse.urlparse(self.path).path
        try:
            if p.startswith("/api/quake/local/"):
                return self._quake_local("POST",p[len("/api/quake/local/"):])
            if p.startswith("/api/swtor/"):
                return self._swtor_post(p[11:])
            b = self._body()
            r, s = APP.runner, APP.store
            if p == "/api/jobs":
                kind = b.get("kind", "wow")
                if kind == "list":
                    made = [s.add("wow", m, b.get("options")) for m in jobs.parse_list(b["text"])]
                    r.wake.set()
                    return self._send(200, {"added": len(made)})
                m = b["map"]
                if kind == "blend":
                    rcp = recipes.load(m["recipe"])
                    proj = (m.get("project") or "").strip().strip('"') or recipes.project_default(config.load(), m["recipe"])
                    if not proj or not os.path.isdir(proj):
                        return self._send(400, {"error": "the project folder does not exist: %s" % (proj or "(not set)")})
                    m = {"recipe": m["recipe"], "project": proj, "ref": (m.get("ref") or "").strip().strip('"'),
                         "name": rcp["map"], "title": rcp.get("title") or rcp["map"]}
                    j = s.add("blend", m, b.get("options"))
                    r.wake.set()
                    return self._send(200, j)
                if kind == "wow":
                    m = {"id": int(m["id"]), "dir": m["dir"], "name": m.get("name") or "wow_" + jobs.slug(m["dir"]),
                         "title": m.get("title") or m["dir"], "quality": int(m.get("quality") or 1024), "tiles": m.get("tiles") or None}
                else:
                    bsp = m["bsp"].strip().strip('"')
                    if not os.path.isfile(bsp):
                        return self._send(400, {"error": "no such file: " + bsp})
                    # the in-game path: what follows maps/ in the file's path (mp/duel1), else the file name
                    ingame = (m.get("ingame") or "").strip().strip("/").replace("\\", "/")
                    if ingame.lower().endswith(".bsp"):
                        ingame = ingame[:-4]
                    if not ingame:
                        parts = os.path.normpath(bsp).replace("\\", "/").split("/")
                        low = [x.lower() for x in parts]
                        k = len(low) - 1 - low[::-1].index("maps") if "maps" in low else len(parts) - 1
                        ingame = "/".join(parts[k + 1:]) if k < len(parts) - 1 else parts[-1]
                        ingame = ingame[:-4] if ingame.lower().endswith(".bsp") else ingame
                    m = {"bsp": bsp, "ingame": ingame, "name": m.get("name") or jobs.slug(ingame.replace("/", "_")), "title": m.get("title") or ingame}
                j = s.add(kind, m, b.get("options"))
                r.wake.set()
                return self._send(200, j)
            if p.startswith("/api/jobs/"):
                _, _, _, jid, act = p.split("/")
                if act == "pause":
                    return self._send(200, {"msg": r.pause(jid)})
                if act == "resume":
                    return self._send(200, {"msg": r.resume(jid)})
                if act == "stop":
                    return self._send(200, {"msg": r.stop(jid)})
                if act == "retry":
                    return self._send(200, {"msg": r.retry(jid, b.get("from"))})
                if act == "options":
                    j = s.jobs[jid]
                    j["options"].update({k: v for k, v in b.items() if k in jobs.DEFAULT_OPTIONS})
                    s.save(j)
                    return self._send(200, {"msg": "saved"})
                if act == "remove":
                    if r.active and r.active[0] == jid:
                        return self._send(400, {"error": "stop it first"})
                    s.remove(jid)
                    return self._send(200, {"msg": "removed"})
                if act in ("up", "down"):
                    s.move(jid, -1 if act == "up" else 1)
                    return self._send(200, {"msg": "moved"})
                if act == "open":
                    os.startfile(s.dir(jid))
                    return self._send(200, {"msg": "opened"})
            if p == "/api/quake/scan":
                from .quake import inventory as qinv
                root = (b.get("root") or "").strip().strip('"') or None
                db = qinv.scan(root or (qinv.load()["quake_root"] if os.path.exists(qinv.DB) else qinv.DEFAULT_ROOT))
                return self._send(200, {"maps": len(db["maps"]), "seconds": db["seconds"]})
            if p == "/api/quake/add":
                from .quake import inventory as qinv
                path = b["path"].strip().strip('"')
                if not os.path.exists(path):
                    return self._send(400, {"error": "no such file or folder: " + path})
                db = qinv.load()
                db.setdefault("extra_sources", []).append(os.path.abspath(path))
                qinv.save(db)
                db = qinv.scan(db["quake_root"])
                return self._send(200, {"maps": len(db["maps"])})
            if p == "/api/quake/build":
                # one job per map and profile, in the order given (a campaign, a selection or the whole library)
                from .quake import inventory as qinv, build as qb
                db = qinv.load()
                made = []
                profiles = {"both": ["classic", "nquake"]}.get(b.get("profile"), [b.get("profile") or "classic"])
                for key in b.get("items") or []:
                    it = db["maps"][key]
                    for prof in profiles:
                        name, _ = qb.names_for(it, prof)
                        m = {"item": key, "profile": prof, "name": name, "type": it["type"],
                             "title": "%s (%s) - %s" % (name, prof, it.get("message") or it["map"])}
                        made.append(s.add("quake", m, b.get("options")))
                r.wake.set()
                return self._send(200, {"added": len(made)})
            if p == "/api/quake/open":
                from .quake import build as qb
                d = os.path.join(qb.ROOT, "work", "quake", b.get("what") or "pk3")
                os.makedirs(d, exist_ok=True)
                os.startfile(d)
                return self._send(200, {"msg": "opened"})
            if p == "/api/prebake":
                # one job per map, in the order given; they run one after another
                made = []
                for path in b.get("maps") or []:
                    path = path.strip().strip("/")
                    m = {"ingame": path, "name": jobs.slug(path.replace("/", "_")), "title": path + " (prebake)", "bsp": b.get("files", {}).get(path, "")}
                    made.append(s.add("prebake", m, {"spec": b.get("spec", "low"), "guess": bool(b.get("guess"))}))
                r.sleep_when_done = bool(b.get("sleep")) and bool(made)
                r.wake.set()
                return self._send(200, {"added": len(made)})
            if p == "/api/prebake/stop":
                n = 0
                for j in list(s.jobs.values()):
                    if j["kind"] == "prebake" and j["state"] in ("queued", "held", "running", "paused"):
                        r.stop(j["id"])
                        n += 1
                r.sleep_when_done = False
                return self._send(200, {"msg": "stopped %d prebake jobs" % n})
            if p == "/api/sleep":
                if b.get("action") == "now":
                    r.sleep_at = None
                    r.sleep_when_done = False
                    procs.sleep_computer()
                else:
                    r.sleep_at = None
                    r.sleep_when_done = bool(b.get("when_done")) if "when_done" in b else False
                return self._send(200, {"sleepAt": r.sleep_at, "sleepWhenDone": r.sleep_when_done})
            if p == "/api/queue":
                s.queue_running = bool(b.get("running"))
                s.save()
                r.wake.set()
                return self._send(200, {"running": s.queue_running})
            if p == "/api/config":
                config.save_local(b)
                c = config.load()
                return self._send(200, {"values": c, "checks": config.check(c)})
            if p == "/api/wow/launch":
                jobs.launch_wowexport(config.load())
                return self._send(200, {"msg": "starting wow.export"})
            if p == "/api/wow/open":
                c = config.load()
                return self._send(200, {"msg": cdp.script(int(c.get("cdp_port")), "open_source", {"source": c.get("wow_source") or "cdn"}, timeout=120)})
            if p == "/api/open":
                path = b.get("path", "")
                if os.path.exists(path):
                    if os.path.isfile(path):
                        subprocess.Popen(["explorer", "/select,", path])
                    else:
                        os.startfile(path)
                return self._send(200, {"msg": "ok"})
            return self._send(404, {"error": "unknown " + p})
        except Exception as e:
            return self._send(500, {"error": "%s: %s" % (type(e).__name__, e)})


def open_window(url):
    edge = [p for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe") if os.path.isfile(p)]
    if edge:
        prof = os.path.join(jobs.WORK, "edge_profile")
        subprocess.Popen([edge[0], "--app=" + url, "--user-data-dir=" + prof, "--window-size=1500,960", "--no-first-run"])
    else:
        import webbrowser
        webbrowser.open(url)


def running_server(url):
    """True when a MapForge server already answers at url."""
    import urllib.request
    try:
        with urllib.request.urlopen(url + "api/state", timeout=3) as r:
            return r.status == 200 and b"jobs" in r.read(4096)
    except Exception:
        return False


class _Server(ThreadingHTTPServer):
    # on Windows SO_REUSEADDR lets a second server bind the same port; a second MapForge must fail instead
    allow_reuse_address = False


def main():
    global APP
    c = config.load()
    port = int(c.get("port") or 8765)
    url = "http://127.0.0.1:%d/" % port
    if running_server(url):
        # MapForge is already running (it may have been started without a window): just open a window to it
        print("NicJK MapForge is already running at %s: opening its window" % url, flush=True)
        if "--no-window" not in sys.argv:
            open_window(url)
        return
    APP = App()
    try:
        srv = _Server(("127.0.0.1", port), Handler)
    except OSError as e:
        print("cannot use port %d (%s): another program has it; change \"port\" in config.local.json" % (port, e), flush=True)
        sys.exit(1)
    print("NicJK MapForge: %s  (close this window to quit)" % url, flush=True)
    if "--no-window" not in sys.argv:
        open_window(url)
    srv.serve_forever()
