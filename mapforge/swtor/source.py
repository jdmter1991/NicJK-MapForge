"""The game's installation: where it is, and a fingerprint of its archives. Nothing here writes to it."""
import hashlib
import os
import re


def is_assets(folder):
    try:
        return any(n.lower().endswith(".tor") for n in os.listdir(folder))
    except OSError:
        return False


def assets_of(folder):
    """The Assets folder of an installation or of a folder inside it, or ''."""
    folder = (folder or "").strip().strip('"')
    if not folder:
        return ""
    for d in (folder, os.path.join(folder, "Assets"), os.path.join(os.path.dirname(folder), "Assets")):
        if is_assets(d):
            return os.path.normpath(d)
    return ""


def _steam_libraries():
    out = []
    try:
        import winreg
        for root, key in ((winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam"), (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam")):
            try:
                with winreg.OpenKey(root, key) as k:
                    for name in ("SteamPath", "InstallPath"):
                        try:
                            out.append(winreg.QueryValueEx(k, name)[0])
                        except OSError:
                            pass
            except OSError:
                pass
    except ImportError:
        pass
    for s in list(out):
        try:
            with open(os.path.join(s, "steamapps", "libraryfolders.vdf"), encoding="utf-8", errors="replace") as f:
                out += [m.replace("\\\\", "\\") for m in re.findall(r'"path"\s+"([^"]+)"', f.read())]
        except OSError:
            pass
    return out


def detect():
    """Installations that are there: Steam's libraries, then the launcher's usual folders."""
    name = "Star Wars - The Old Republic"
    cand = [os.path.join(s, "steamapps", "common", name) for s in _steam_libraries()]
    cand += [os.path.join(p, "Electronic Arts", "BioWare", "Star Wars - The Old Republic") for p in
             (os.environ.get("ProgramFiles(x86)") or "", os.environ.get("ProgramFiles") or "") if p]
    found = []
    for c in cand:
        a = assets_of(c)
        if a and os.path.normcase(a) not in {os.path.normcase(x) for x in found}:
            found.append(a)
    return found


def archives(assets):
    out = []
    for n in sorted(os.listdir(assets)):
        if n.lower().endswith(".tor"):
            st = os.stat(os.path.join(assets, n))
            out.append({"name": n, "bytes": st.st_size, "modified": int(st.st_mtime)})
    return out


def fingerprint(assets):
    """Changes with every patch: from the archives' names, sizes and dates (their 60 GB are not read)."""
    a = archives(assets)
    if not a:
        raise ValueError("no .tor archives in " + (assets or "(not set)"))
    t = "\n".join("%s %d %d" % (x["name"], x["bytes"], x["modified"]) for x in a)
    return hashlib.sha256(t.encode()).hexdigest()[:16]


def _parts(p):
    return [x for x in re.split(r"[\\/]+", os.path.normcase(os.path.abspath(p))) if x]


def guard_output(folder, *read_only, name="output folder"):
    """Raise when a folder is no place for output: none at all, a game's folder, the archives or the Studio."""
    if not str(folder or "").strip():
        raise ValueError("no %s is set (Settings: SWTOR - %s)" % (name, name))
    full = os.path.abspath(folder)
    parts = _parts(full)
    if "gamedata" in parts or "steamapps" in parts:
        raise ValueError("%s is inside a game's folder: maps are built elsewhere and installed only after their test" % full)
    d = full
    while True:
        if os.path.isfile(os.path.join(d, "assets0.pk3")):
            raise ValueError("%s is inside a game's base folder" % full)
        up = os.path.dirname(d)
        if up == d:
            break
        d = up
    for r in read_only:
        if r and _parts(r) == parts[:len(_parts(r))]:
            raise ValueError("%s is inside %s, which is only read" % (full, r))
    return full
