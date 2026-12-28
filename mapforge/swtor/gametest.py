"""One converted map in the game: a clean home folder with nothing but the engine and the map, screenshots, a bot match, the log.

It waits its turn at the shared lock and ends only the process that it started."""
import glob
import os
import re
import shutil
import subprocess
import time

from .. import bench, procs
from . import files

CLIENTS = ("nicjk.", "nicjk_", "openjk.", "jamp", "taystjk.")
GAMES = ("nicjk", "openjk", "taystjk", "jamp", "jasp", "mbii")
BAD = re.compile(r"^(?:\^\d)*\s*(?:ERROR:|Error:|\*{4,}\s*$)|G_Spawn: no free|doesn't have a spawn function|overflow|Com_Error|recursive error|"
                 r"Couldn't load maps|Can't find map|(?:too many|MAX_\w+ (?:hit|exceeded))", re.I)
MISS = re.compile(r"Couldn't find image|Can't find|not found|failed to load|Couldn't load", re.I)


def clients():
    out = []
    for p in CLIENTS:
        out += [(pid, n) for pid, n in procs.by_name_prefix(p) if "ded" not in n.lower()]
    return sorted(set(out))


def running():
    """Every game and dedicated server: all of them hold the pk3 files of their folder open."""
    return sorted({x for p in GAMES for x in procs.by_name_prefix(p)})


def claim(lock, tag, text, wait, log=print, sleep=time.sleep, idle=True, settle=3, note=None):
    """The shared lock, and with `idle` only while no game is on the screen. None when neither came within `wait` seconds.
    note(line) is called before a line goes into the lock."""
    t0 = time.time()
    while True:
        busy = clients() if idle else []
        if not busy:
            mine = bench.try_claim(lock, tag, text, settle, note) if lock else "-"
            if mine:
                return mine
        if time.time() - t0 >= wait:
            return None
        log("waiting: " + (", ".join(n for _, n in busy) if busy else "bench.lock is held"))
        sleep(min(15, max(1, wait - (time.time() - t0))))


def exe_of(engine, target):
    names = ("nicjk.x86_64.exe", "nicjk.x86.exe") if target == "nicjk" else ("jamp.exe", "openjk.x86_64.exe", "openjk.x86.exe")
    return next((os.path.join(engine, n) for n in names if engine and os.path.isfile(os.path.join(engine, n))), "")


def prepare(home, engine, mod, pk3):
    """A home folder that holds the engine's own files and one pk3. Returns the folder that the game writes to."""
    marker = os.path.join(home, "mapforge_swtor_test_home.txt")
    if os.path.isdir(home) and os.listdir(home) and not os.path.isfile(marker):
        raise ValueError("%s is not empty and not a test home of this tool" % home)
    shutil.rmtree(home, ignore_errors=True)
    os.makedirs(os.path.join(home, "base"), exist_ok=True)
    with open(marker, "w", encoding="utf-8") as f:
        f.write("Made and emptied by MapForge's SWTOR game test.\n")
    for n in sorted(os.listdir(engine)):
        if n.lower().endswith((".exe", ".dll")):
            shutil.copy2(os.path.join(engine, n), os.path.join(home, n))
    for sub in {mod or "base", "base"}:
        src = os.path.join(engine, sub)
        for f in glob.glob(os.path.join(src, "*.dll")) if os.path.isdir(src) else ():
            os.makedirs(os.path.join(home, sub), exist_ok=True)
            shutil.copy2(f, os.path.join(home, sub, os.path.basename(f)))
    shutil.copy2(pk3, os.path.join(home, "base", os.path.basename(pk3)))
    write = os.path.join(home, mod or "base")
    os.makedirs(write, exist_ok=True)
    return write


def script(starts, seconds):
    """A console script: the player starts seen in turn, then the bots alone, then the end."""
    c = ["wait 200", "team free", "wait 120", "cg_draw2D 0"]
    for o, yaw in starts[:4]:
        c += ["setviewpos %d %d %d %d" % (o[0], o[1], o[2] + 16, yaw), "wait 100", "screenshot", "wait 60"]
    c += ["cg_draw2D 1", "team s", "wait %d" % (60 * max(5, seconds)), "screenshot", "wait 60", "quit"]
    return "; ".join(c)


def command(exe, home, base_parent, mod, target, name, bots, port, renderer="rd-vulkant"):
    a = [exe, "+set", "fs_basepath", base_parent, "+set", "fs_homepath", home, "+set", "fs_cdpath", home]
    if mod:
        a += ["+set", "fs_game", mod]
    if target == "nicjk":
        a += ["+set", "cl_renderer", renderer, "+set", "r_tworld", "1"]
    a += ["+set", "r_mode", "-1", "+set", "r_customwidth", "1280", "+set", "r_customheight", "720", "+set", "r_fullscreen", "0", "+set", "r_ext_multisample", "0",
          "+set", "cl_discordRichPresence", "0", "+set", "in_mouse", "0", "+set", "in_nograb", "1", "+set", "s_volume", "0", "+set", "s_musicvolume", "0", "+set", "com_maxfps", "60", "+set", "logfile", "2", "+set", "sv_pure", "0",
          "+set", "sv_maxclients", "32", "+set", "g_gametype", "0", "+set", "g_log", "games.log", "+set", "g_logSync", "1", "+set", "net_port", str(port),
          "+set", "bot_minplayers", str(bots + 1 if bots else 0), "+devmap", name, "+exec", "mf_swtor_test.cfg"]
    return a


def judge(name, log_text, games_text, code, late, shots, bots):
    """What the run says about the map. `problems` make it fail, `notes` do not."""
    problems, notes = [], []
    # (NicJK writes the date before each line of its log, sometimes twice)
    lines = [re.sub(r"^(?:\d{4}-\d\d-\d\d \d\d:\d\d:\d\d ?)+", "", re.sub(r"\^\d", "", x)).strip() for x in log_text.splitlines()]
    if late:
        problems.append("the game did not end by itself and was stopped")
    elif code not in (0, None):
        problems.append("the game ended with code %s" % code)
    if not any(re.search(r"^Server:\s*%s$" % re.escape(name), x, re.I) or ("maps/%s.bsp" % name) in x.lower() for x in lines):
        problems.append("the log does not show that the map was loaded")
    problems += sorted({x[:200] for x in lines if BAD.search(x)})[:20]
    notes += sorted({x[:200] for x in lines if MISS.search(x) and not BAD.search(x)})[:40]
    if not shots:
        problems.append("no screenshot was made")
    flat = [s for s in shots if _flat(s)]
    if flat:
        problems.append("%d of %d screenshots show one colour only" % (len(flat), len(shots)))
    joined = len(set(re.findall(r"ClientBegin: (\d+)", games_text)))
    kills = len(re.findall(r"Kill: ", games_text))
    if bots and joined < 2:
        problems.append("no bot joined")
    return {"passed": not problems, "problems": problems, "notes": notes, "joined": joined, "kills": kills}


def _flat(path):
    try:
        from PIL import Image
        import numpy as np
        a = np.asarray(Image.open(path).convert("RGB").resize((64, 36)), np.float32)
        return float(a.std()) < 2.0
    except Exception:
        return True


def run(pk3, name, target, engine, base_game, home, out_dir, starts, bots=4, seconds=90, log=print, cmd=None, port=29197, renderer="rd-vulkant", limit=None):
    """-> the result, also written to out_dir/result.json. The caller holds the shared lock (claim)."""
    mod = "nicjk" if target == "nicjk" else ""
    exe = exe_of(engine, target)
    if not exe and not cmd:
        raise ValueError("no engine for %s in %s" % (target, engine or "(not set)"))
    os.makedirs(out_dir, exist_ok=True)
    late, code = False, None
    write = prepare(home, engine, mod, pk3)
    with open(os.path.join(write, "mf_swtor_test.cfg"), "w", encoding="ascii") as f:
        f.write('set mfgo "%s"\nvstr mfgo\n' % script(starts, seconds))
    args = cmd or command(os.path.join(home, os.path.basename(exe)), home, os.path.dirname(base_game), mod, target, name, bots, port, renderer)
    log("game: " + name)
    p = subprocess.Popen(args, cwd=home, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        code = p.wait(timeout=limit or 180 + seconds * 2)
    except subprocess.TimeoutExpired:
        late = True
    finally:
        if p.poll() is None:
            procs.kill_tree(p.pid)
            p.wait()
    text = {}
    for n in ("qconsole.log", "games.log"):
        f = os.path.join(write, n)
        text[n] = ""
        if os.path.isfile(f):
            with open(f, encoding="utf-8", errors="replace") as h:
                text[n] = h.read()
            shutil.copy2(f, os.path.join(out_dir, n))
    shots = []
    for i, s in enumerate(sorted(glob.glob(os.path.join(write, "screenshots", "*.*")), key=os.path.getmtime), 1):
        d = os.path.join(out_dir, "shot_%02d%s" % (i, os.path.splitext(s)[1]))
        shutil.copy2(s, d)
        shots.append(d)
    r = judge(name, text["qconsole.log"], text["games.log"], code, late, shots, bots)
    r.update(shots=shots, target=target, map=name)
    files.write_json(os.path.join(out_dir, "result.json"), r, indent=1)
    return r
