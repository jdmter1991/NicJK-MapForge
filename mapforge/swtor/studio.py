"""The user's own Durasteel Studio and Duracrete: checked by looking at files, used only through a separate worker process.

Durasteel Studio is (c) Mauii, all rights reserved. MapForge holds none of its code; it runs the copy that the user has."""
import ctypes
import hashlib
import json
import os
import subprocess
import sys
import time

from .. import config, procs
from . import files, project

NEEDED = ("swtormap.py", "swtorarea.py", "swtordata.py", "swtorchar.py", "swtormapx.py", "gamedata.py", "tworld.py", os.path.join("swtor", "area.py"))
ROOT = config.ROOT


class WorkerError(Exception):
    pass


def folder_of(path):
    """The folder with the exporter's modules, from the Studio's own folder or from that folder itself; '' when not there."""
    for d in (path, os.path.join(path or "", "modules", "jka_classic", "studio"), os.path.join(path or "", "studio")):
        if d and os.path.isfile(os.path.join(d, NEEDED[0])) and os.path.isfile(os.path.join(d, NEEDED[1])):
            return os.path.normpath(d)
    return ""


def commit_of(path):
    d = os.path.abspath(path)
    while True:
        g = os.path.join(d, ".git")
        if os.path.exists(g):
            break
        up = os.path.dirname(d)
        if up == d:
            return ""
        d = up
    try:
        if os.path.isfile(g):
            with open(g, encoding="utf-8") as f:
                g = os.path.normpath(os.path.join(d, f.read().split(":", 1)[1].strip()))
        with open(os.path.join(g, "HEAD"), encoding="utf-8") as f:
            head = f.read().strip()
        if not head.startswith("ref:"):
            return head[:40]
        ref = head[4:].strip()
        p = os.path.join(g, *ref.split("/"))
        if os.path.isfile(p):
            with open(p, encoding="utf-8") as f:
                return f.read().strip()[:40]
        with open(os.path.join(g, "packed-refs"), encoding="utf-8") as f:
            for line in f:
                if line.strip().endswith(" " + ref):
                    return line.split()[0][:40]
    except (OSError, IndexError):
        pass
    return ""


def probe(path, compiler=""):
    """{ok, folder, missing, commit, code} - code changes when any of its Python files does."""
    d = folder_of(path)
    if not d:
        return {"ok": False, "folder": "", "missing": list(NEEDED), "commit": "", "code": "", "compiler": compiler_of(compiler, "")}
    missing = [n for n in NEEDED if not os.path.isfile(os.path.join(d, n))]
    h = hashlib.sha256()
    for dp, dn, fn in os.walk(d):
        dn[:] = sorted(x for x in dn if x != "__pycache__")
        for n in sorted(fn):
            if n.endswith(".py"):
                with open(os.path.join(dp, n), "rb") as f:
                    h.update(os.path.relpath(os.path.join(dp, n), d).replace("\\", "/").encode() + b"\0" + f.read().replace(b"\r\n", b"\n"))
    return {"ok": not missing, "folder": d, "missing": missing, "commit": commit_of(d), "code": h.hexdigest()[:16],
            "compiler": compiler_of(compiler, d)}


def compiler_of(path, studio=""):
    """duracrete.exe from a file or folder setting, else from the Studio's own compiler folder."""
    cand = []
    if path:
        cand += [path] if path.lower().endswith(".exe") else [os.path.join(path, *p, "duracrete.exe") for p in ((), ("bin",), ("compiler",))]
    if studio:
        cand.append(os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(studio))), "compiler", "duracrete.exe"))
    return next((os.path.normpath(c) for c in cand if os.path.isfile(c)), "")


def request(mode, cfg, **args):
    """The request a worker gets: every path that it may use is in it."""
    assets, st, comp, base = (config.path(cfg, k) for k in ("swtor_assets", "swtor_studio", "swtor_compiler", "swtor_base_game"))
    work = project.work_folder(cfg)
    p = folder_of(st)
    if not p:
        raise WorkerError("Durasteel Studio is not set (Settings: SWTOR - Durasteel Studio)")
    return dict(args, mode=mode, assets=assets, studio=p, compiler=compiler_of(comp, p), base_game=base, cache=os.path.join(work, "studio"),
                tmp=os.path.join(work, "tmp"))


class Memory:
    """How much memory a process and all that it starts took at most, measured by Windows for the whole group (a job object)."""

    def __init__(self, pid):
        self.job, self.k = None, None
        if os.name != "nt":
            return
        from ctypes import wintypes as w
        k = self.k = ctypes.WinDLL("kernel32")
        k.CreateJobObjectW.restype = k.OpenProcess.restype = w.HANDLE
        k.CreateJobObjectW.argtypes, k.OpenProcess.argtypes = [w.LPVOID, w.LPCWSTR], [w.DWORD, w.BOOL, w.DWORD]
        k.AssignProcessToJobObject.argtypes, k.CloseHandle.argtypes = [w.HANDLE, w.HANDLE], [w.HANDLE]
        k.QueryInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD, w.LPVOID]
        h = k.OpenProcess(0x0101, False, pid)                   # (terminate and set quota: what the call below asks for)
        self.job = k.CreateJobObjectW(None, None)
        if not (h and self.job and k.AssignProcessToJobObject(self.job, h)):
            self.close()
        if h:
            k.CloseHandle(h)

    def peak(self):
        """Bytes, or None when it is not known."""
        d = (ctypes.c_size_t * 18)()                            # JOBOBJECT_EXTENDED_LIMIT_INFORMATION: PeakJobMemoryUsed is its last field
        return int(d[17]) if self.job and self.k.QueryInformationJobObject(self.job, 9, d, ctypes.sizeof(d), None) else None

    def close(self):
        if self.job:
            self.k.CloseHandle(self.job)
        self.job = None


def run(req, folder, python="", timeout=None, log=print, quiet=False):
    """Run one worker to its end and return what it found. One process per call: the exporter keeps state in its modules."""
    os.makedirs(folder, exist_ok=True)
    os.makedirs(req["tmp"], exist_ok=True)
    os.makedirs(req["cache"], exist_ok=True)
    rq, rs = os.path.join(folder, req["mode"] + ".request.json"), os.path.join(folder, req["mode"] + ".result.json")
    if os.path.exists(rs):
        os.remove(rs)
    files.write_json(rq, dict(req, result=rs), indent=1)
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8", TEMP=req["tmp"], TMP=req["tmp"],
               JKA_STUDIO_DATA=req["cache"], OMP_NUM_THREADS="2", OPENBLAS_NUM_THREADS="2", MKL_NUM_THREADS="2")
    # (the Studio's model exports go straight into the installed game unless this names another folder)
    env["DURASTEEL_EXPORT_BASE"] = req.get("export") or req["tmp"]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
    p = subprocess.Popen([python or sys.executable, "-B", "-u", "-m", "mapforge.swtor.worker", rq], cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=flags)
    mem, timer, late = Memory(p.pid), None, []
    if timeout:
        import threading
        timer = threading.Timer(timeout, lambda: (late.append(1), procs.kill_tree(p.pid)))
        timer.start()
    tail = []
    t0 = time.time()
    try:
        for raw in iter(p.stdout.readline, b""):
            line = raw.decode("utf-8", errors="replace").rstrip()
            if line:
                tail = (tail + [line])[-25:]
                if not quiet:
                    log(line)
        code = p.wait()
    except BaseException:
        procs.kill_tree(p.pid)
        raise
    finally:
        p.stdout.close()
        peak = mem.peak()
        mem.close()
        if timer:
            timer.cancel()
    if late:
        raise WorkerError("%s took longer than %d s and was stopped" % (req["mode"], timeout))
    try:
        with open(rs, encoding="utf-8") as f:
            out = json.load(f)
    except (OSError, ValueError):
        raise WorkerError("%s ended with code %s after %.0f s: %s" % (req["mode"], code, time.time() - t0, tail[-1] if tail else "no output"))
    if out.get("error"):
        raise WorkerError(out["error"])
    return dict(out, memory_peak=peak)
