"""The pk3 of one target: exactly what the map needs, nothing of the source. Checked before it is written, from its folder, and
again when it is finished: opened as the game would, with nothing but the original game's files beside it (check_pk3)."""
import glob
import hashlib
import io
import json
import os
import re
import struct
import zipfile
import zlib

from . import limits, swmap, targets
from .files import replace, write_json

TEXT = (".shader", ".efx", ".arena", ".swmap", ".cfg", ".txt", ".str", ".wnt")
IMAGES = (".dds", ".jpg", ".png", ".tga")
# what the reading of a damaged file ends with
DAMAGE = (zipfile.BadZipFile, zlib.error, struct.error, EOFError, NotImplementedError, RuntimeError, LookupError, TypeError, ValueError)
# the renderer's own names, no files
BUILT_IN = ("$", "*", "system/", "textures/system/", "textures/common/", "gfx/")


def wanted(res, base, target):
    """The files of an export that belong into its pk3, relative to its base folder. Later steps (.bsp, routes) included."""
    t = targets.TARGETS[target]
    name = res["name"]
    out = []

    def add(rel):
        rel = rel.replace("\\", "/")
        if rel not in out and os.path.isfile(os.path.join(base, rel)):
            out.append(rel)
    for f in sorted(glob.glob(os.path.join(base, "maps", glob.escape(name) + ".*"))):
        add("maps/" + os.path.basename(f))
    for rel in res.get("extra_files") or []:
        add(rel)
    add("shaders/%s.shader" % res["shader"])
    add("scripts/%s.arena" % name)
    add("botroutes/%s.wnt" % name)
    for d in (res.get("mdir"), res.get("tdir"), res.get("edir"), res.get("sdir")):
        for dp, dn, fn in os.walk(os.path.join(base, *d.split("/"))) if d else ():
            dn.sort()
            for n in sorted(fn):
                add(os.path.relpath(os.path.join(dp, n), base))
    keep = []
    names = {os.path.splitext(r)[0].lower() for r in out if r.lower().endswith(".dds")}
    for r in out:
        low = r.lower()
        # (.prt: the map compiler's portals, but also the particles of the native effects)
        if low.endswith(t["forbidden"]) or (low.endswith(".prt") and low.startswith("maps/")) or ".map." in low or low.endswith("_part.json") or low.endswith("shaderlist.txt"):
            continue
        if low.endswith(t["enhanced"]) if t["enhanced"] else False:
            continue
        if not t["enhanced"] and low.endswith(".png") and os.path.splitext(low)[0] in names:
            continue                                     # (NicJK's renderer takes the .dds first)
        keep.append(r)
    return keep


def stock_files(base_game):
    """Every file name in the original game's archives, lower case."""
    out = set()
    for p in sorted(glob.glob(os.path.join(base_game, "assets*.pk3"))):
        with zipfile.ZipFile(p) as z:
            out |= {n.lower() for n in z.namelist()}
    return out


def stock_shaders(base_game):
    """Every shader name in the original game's archives, lower case."""
    out = set()
    for p in sorted(glob.glob(os.path.join(base_game, "assets*.pk3"))):
        with zipfile.ZipFile(p) as z:
            for n in z.namelist():
                if n.lower().endswith(".shader"):
                    out |= {s.lower() for s in limits.shader_names(z.read(n).decode("latin-1"))}
    return out


class Folder:
    """The files of a base folder, read by the names that they have in a pk3."""

    def __init__(self, base):
        self.base = base

    def open(self, name):
        return open(os.path.join(self.base, *name.split("/")), "rb")

    def read(self, name):
        with self.open(name) as f:
            return f.read()


def tworld_materials(f):
    """The materials that a cooked world names, from its open file."""
    h = f.read(112)
    if h[:4] != b"TWLD":
        raise ValueError("not a .tworld")
    n = struct.unpack_from("<I", h, 8)[0]
    d = f.read(n * 80)
    if len(d) < n * 80:
        raise ValueError("it was cut short")
    return [d[i * 80:i * 80 + 64].split(b"\0")[0].decode("latin-1") for i in range(len(d) // 80)]


def tfx_effects(d):
    """The converted effects that a .tfx names."""
    if d[:4] != b"TFX1" or len(d) < 12:
        return []
    n = struct.unpack_from("<I", d, 4)[0]
    return [d[12 + i * 64:76 + i * 64].split(b"\0")[0].decode("latin-1") for i in range(min(n, (len(d) - 12) // 64))]


def shader_images(text):
    """{shader: images it loads} of a .shader file."""
    text = re.sub(r"//[^\n]*", "", text)
    out, depth, name, last = {}, 0, "", ""
    for line in text.splitlines():
        t = line.split()
        if not t:
            continue
        if t[0] == "{":
            if depth == 0:
                name = last
                out[name] = []
            depth += 1
        elif t[0] == "}":
            depth -= 1
        elif depth == 0:
            last = t[0]
        elif depth == 2 and t[0].lower() in ("map", "clampmap", "animmap", "clampanimmap") and len(t) > 1:
            out[name] += t[2:] if "anim" in t[0].lower() else [t[1]]
        elif depth == 1 and t[0].lower() == "skyparms" and len(t) > 1 and t[1] not in ("-", "full"):
            out[name] += [t[1] + s for s in ("_rt", "_lf", "_bk", "_ft", "_up", "_dn")]
    return out


def _effect_blocks(text, word):
    """The names in the `word [ ... ]` lists of an .efx."""
    return [n for block in re.findall(r"(?i)\b%s\s*\[([^\]]*)\]" % word, text) for n in block.split()]


def closure(files, src, stock, bsp="", shaders=(), needs=None):
    """What the packed files name and nobody has: [(kind, name, who names it)], and the files that cannot be read: ("damaged", name, why).
    src: Folder, or the open pk3 (ZipFile has the same open and read). stock, shaders: what the original game has, its files and its
    shaders. needs: a set that gets the names that come from the original game."""
    src = Folder(src) if isinstance(src, str) else src
    own = {f.lower() for f in files}
    have = own | stock
    stems, own_stems = ({os.path.splitext(f)[0] for f in x if f.endswith(IMAGES)} for x in (have, own))
    missing, needs = [], set() if needs is None else needs
    defined, mine, named = {s.lower() for s in shaders}, set(), []

    def effect(v, who):
        v = re.sub(r"\.efx$", "", v.lower().replace("\\", "/"))
        if not v.startswith("effects/"):
            v = "effects/" + v
        if v + ".efx" not in have:
            missing.append(("effect", v[8:], who))
        elif v + ".efx" not in own:
            needs.add(v + ".efx")

    def sound(v, who):
        both = {os.path.splitext(v.lower())[0] + e for e in (".wav", ".mp3")}
        if not both & have:
            missing.append(("sound", v, who))
        elif not both & own:
            needs.update(both & have)

    def model(v, who):
        if v.lower() not in have:
            missing.append(("model", v, who))
        elif v.lower() not in own:
            needs.add(v.lower())

    def look(f):
        nonlocal missing, named
        low = f.lower()
        if low.endswith(".shader"):
            for sh, imgs in shader_images(src.read(f).decode("latin-1")).items():
                defined.add(sh.lower())
                mine.add(sh.lower())
                for i in imgs:
                    stem = os.path.splitext(i.lower())[0]
                    if stem not in stems and not i.lower().startswith(BUILT_IN):
                        missing.append(("image", i, sh))
                    elif stem in stems and stem not in own_stems:
                        needs.add(stem)
        elif re.fullmatch(r"swtorfx/[^/]+\.json", low):
            for n in json.loads(src.read(f).decode("utf-8")).get("files", ()):        # what the effect tool wrote; its short names are left out for a map
                if n.lower() not in have and n != "ext_data/swtorfx.cfg":
                    missing.append(("effect file", n, f))
        elif low.endswith(".swfx") and not any(n.startswith("swtorfx/") and n.endswith(".prt") for n in have):
            m = re.search(r'(?m)^f _fxResourceName "([^"\n]*\.prt)"', src.read(f).decode("utf-8", errors="replace"))
            if m:                                          # (not one particle file, but an effect with particles)
                missing.append(("particle", m.group(1), f))
        elif low.endswith(".snd"):
            missing += [("sound", n, f) for n in re.findall(r"(?m)^file (\S+)", src.read(f).decode("utf-8", errors="replace")) if n.lower() not in have]
        elif low.endswith(".efx"):
            t = src.read(f).decode("latin-1")
            named += [(s, f) for s in _effect_blocks(t, "shaders?")]
            for m in _effect_blocks(t, "models?"):
                model(m, f)
            for s in _effect_blocks(t, "sounds?"):
                sound(s, f)
            for w in ("playfx", "deathfx", "emitfx", "impactfx"):
                for e in _effect_blocks(t, w):
                    effect(e, f)
        elif low.endswith(".tworld"):
            with src.open(f) as h:
                named += [(m, f) for m in tworld_materials(h)]
        elif low.endswith(".tfx"):
            for e in tfx_effects(src.read(f)):
                effect(e, f)
        elif low.endswith(".swmap"):
            r = swmap.read_text(src.read(f).decode("utf-8"))
            if r["fallback"] and r["fallback"].lower() not in have:
                missing.append(("converted effects", r["fallback"], f))
            if any(n.startswith("swtorfx/") for n in have):       # (without the effect tools a map holds the placements only)
                missing += [("native effect", "swtorfx/%s.swfx" % e["key"], f) for e in r["effects"] if "swtorfx/%s.swfx" % e["key"] not in have]
        elif low.endswith(".arena"):
            m = re.search(r'(?m)^\s*map\s+"?([^"\s]+)', src.read(f).decode("latin-1"))
            if m and "maps/%s.bsp" % m.group(1).lower() not in have and bsp:
                missing.append(("map", m.group(1), f))
        elif low.endswith(".tshadow") and low[:-8] + "_shadow.dds" not in have:
            missing.append(("image", f[:-8] + "_shadow.dds", f))

    def compiled():
        nonlocal named
        with src.open(bsp) as h:
            c = limits.bsp_counts(h)
        # (the compiler's own names; and what the game draws nothing for)
        named += [(s, bsp) for s in c["_shaders"] if s.lower() not in ("noshader", "flareshader")]
        for block in re.findall(r"\{([^{}]*)\}", c["_ents"]):
            k = dict(re.findall(r'"([^"]*)"\s+"([^"]*)"', block))
            who = k.get("classname", "?")
            for key in ("model", "model2"):
                v = k.get(key, "")
                if v and not v.startswith("*") and who != "misc_model" and v.lower().endswith((".md3", ".glm")):
                    model(v, who)
            if k.get("noise", "").lower().endswith((".wav", ".mp3")):
                sound(k["noise"], who)
            if k.get("fxFile"):
                effect(k["fxFile"], who)
    for f in files:
        try:
            look(f)
        except DAMAGE as e:
            missing.append(("damaged", f, str(e)))
    if bsp:
        try:
            compiled()
        except DAMAGE as e:
            missing.append(("damaged", bsp, str(e)))
    for s, who in named:
        n = s.lower()
        stem = os.path.splitext(n)[0]
        if n not in defined and stem not in stems and not n.startswith(BUILT_IN):
            missing.append(("shader", s, who))
        elif n not in mine and stem not in own_stems and not n.startswith(BUILT_IN):
            needs.add(n)
    return sorted(set(missing))


def lacks(rows):
    """What closure() found, as text."""
    return ["%s is damaged (%s)" % (n, who) if kind == "damaged" else "%s %s is missing (named by %s)" % (kind, n, who) for kind, n, who in rows]


def leaks(files, src):
    """Text files that name a folder of this PC."""
    src = Folder(src) if isinstance(src, str) else src
    return [f for f in files if f.lower().endswith(TEXT) and re.search(rb"(?i)(?<![a-z])[a-z]:[\\/](?![\\/])", src.read(f))]


def inside(rel, base):
    """Is this a plain relative name of a file that lies below base, links followed?"""
    if not rel or "\\" in rel or ":" in rel or any(p in ("", ".", "..") for p in rel.split("/")):
        return False
    root = os.path.normcase(os.path.realpath(base))
    return os.path.normcase(os.path.realpath(os.path.join(base, rel))).startswith(root + os.sep)


def _names(files, target):
    """What is wrong with the names alone."""
    t, bad = targets.TARGETS[target], []
    twice = {x for x in (f.lower() for f in files) if sum(f.lower() == x for f in files) > 1} if len({f.lower() for f in files}) < len(files) else ()
    for f in files:
        if len(f) > 63:
            bad.append("%s: the game reads names of 63 characters at most" % f)
        if f.lower() in twice:
            bad.append("%s: two files differ only in their case" % f)
        if t["enhanced"] and f.lower().endswith(t["enhanced"]):
            bad.append("%s is read by NicJK only" % f)
    return bad


def check(files, base, target, stock, bsp, shaders=(), needs=None):
    """Problems that stop the packaging, as text."""
    # (a name that leads out of the base folder would put another file of this PC into the pk3, or one beside the game's folder)
    out = [f for f in files if not inside(f, base)]
    if out:
        return ["%s: the name leads out of the map's folder" % f for f in out]
    bad = ["%s is missing: the map was not compiled" % bsp] if bsp not in files else []
    bad += _names(files, target)
    bad += ["%s names a folder of this PC" % f for f in leaks(files, base)]
    if bsp in files:
        bad += lacks(closure(files, base, stock, bsp, shaders, needs))
    return bad


def check_pk3(path, base_game, target=""):
    """The finished pk3 with nothing but the original game's files beside it, as a clean installation has them. Reads the pk3
    itself, not the folder that it was made from. -> {map, target, files, bytes, problems, notes}"""
    stock = stock_files(base_game)
    if not stock:
        raise ValueError("no assets*.pk3 of the original game in '%s'" % base_game)
    shaders = stock_shaders(base_game)
    bad, notes = [], []
    out = {"map": "", "target": target, "files": 0, "bytes": 0, "problems": bad, "notes": notes}
    try:
        z = zipfile.ZipFile(path)
    except DAMAGE as e:
        bad.append("it is no pk3, or its end is missing (%s)" % e)
        return out
    with z:
        names = [i.filename for i in z.infolist() if not i.is_dir()]
        out.update(files=len(names), bytes=sum(i.file_size for i in z.infolist()))
        for i in z.infolist():
            try:
                with z.open(i) as h:
                    while h.read(1 << 20):
                        pass
            except DAMAGE as e:
                bad.append("%s is damaged (%s)" % (i.filename, e))
        if bad:
            return out
        maps = [n for n in names if re.fullmatch(r"maps/[^/]+\.bsp", n.lower())]
        if len(maps) != 1:
            bad.append("%d maps in it, one is expected" % len(maps))
            return out
        name = out["map"] = maps[0][5:-4]
        target = out["target"] = target or ("base_ja" if name.endswith(targets.TARGETS["base_ja"]["suffix"]) else "nicjk")
        bad += ["%s: not a plain relative name" % n for n in names if "\\" in n or ":" in n or any(p in ("", ".", "..") for p in n.split("/"))]
        bad += _names(names, target)
        # (the .prt of the native effects are particles, those in maps/ the compiler's portals)
        bad += ["%s belongs to the making of the map, not to the map" % n for n in names if n.lower().endswith(targets.TARGETS[target]["forbidden"]) or re.fullmatch(r"maps/.*\.prt", n.lower())]
        bad += ["%s takes the place of a file of the game" % n for n in names if n.lower() in stock]
        bad += ["%s names a folder of this PC" % n for n in leaks(names, z)]
        own = {s for n in names if n.lower().endswith(".shader") for s in limits.shader_names(z.read(n).decode("latin-1"))}
        bad += ["the shader %s takes the place of one of the game" % s for s in sorted(own) if s.lower() in shaders]
        rows = closure(names, z, stock, maps[0], shaders)
        bad += lacks(rows)
        if any(r[0] == "damaged" for r in rows):
            return out
        low = {n.lower() for n in names}
        with z.open(maps[0]) as h:
            c = limits.bsp_counts(io.BufferedReader(h))
        if not re.search(r'"classname"\s+"info_player_(?:start|deathmatch)"', c["_ents"]):
            bad.append("the map has no player start")
        if "scripts/%s.arena" % name.lower() not in low:
            notes.append("no .arena: the map is not in the game's list of maps")
        if "botroutes/%s.wnt" % name.lower() not in low:
            notes.append("no bot routes")
        if not {"levelshots/%s%s" % (name.lower(), e) for e in (".jpg", ".png", ".tga")} & low:
            notes.append("no loading picture: the game shows its own")
        if any(n.endswith(".swmap") for n in low) and not any(n.endswith(".swfx") for n in low):
            notes.append("native effects are placed, their files are not in the pk3")
        if any(n.endswith(".swfx") for n in low) and not any("files" in json.loads(z.read(n)) for n in names if re.fullmatch(r"swtorfx/[^/]+\.json", n.lower())):
            notes.append("the effect tool gave no list of its files: a particle, model or sound of an effect that is not in the pk3 would not be noticed here")
    beside = os.path.splitext(path)[0] + ".json"
    if os.path.isfile(beside):                       # (what nothing names, as the collision and the cooked world, is in the manifest)
        try:
            with open(beside, encoding="utf-8") as f:
                man = json.load(f)
            listed = {x["path"] for x in man["files"]}
        except (ValueError, KeyError, TypeError):
            bad.append("the manifest beside it is damaged")
            return out
        bad += ["%s is in the manifest and not in the pk3" % n for n in sorted(listed - set(names))] + ["%s is in the pk3 and not in the manifest" % n for n in sorted(set(names) - listed)]
        if man.get("sha256") != sha(path):
            bad.append("the pk3 is not the one that its manifest describes")
    else:
        notes.append("no manifest beside it: a missing collision or world file would not be noticed")
    return out


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def write(files, base, pk3, manifest, log=print, changed=None):
    """The same files give the same pk3: sorted, with a fixed date. The manifest stands beside it. changed: {name: contents} of files that go in
    otherwise than they lie in the export."""
    os.makedirs(os.path.dirname(pk3), exist_ok=True)
    tmp = pk3 + ".tmp"
    listed = []
    with zipfile.ZipFile(tmp, "w") as z:
        for i, rel in enumerate(sorted(files)):
            full = os.path.join(base, rel)
            zi = zipfile.ZipInfo(rel, (2000, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_STORED if rel.lower().endswith((".png", ".jpg", ".mp3")) else zipfile.ZIP_DEFLATED
            zi.external_attr = 0o644 << 16
            data = (changed or {}).get(rel)
            if data is None:
                with open(full, "rb") as f:
                    data = f.read()
            z.writestr(zi, data)
            listed.append({"path": rel, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
            if i % 50 == 0:
                log("packing %d / %d" % (i, len(files)))
    with zipfile.ZipFile(tmp) as z:
        broken = z.testzip()
        if broken:
            raise ValueError("the pk3 is damaged at " + broken)
    replace(tmp, pk3)
    manifest = dict(manifest, pk3=os.path.basename(pk3), bytes=os.path.getsize(pk3), sha256=sha(pk3), files=listed)
    write_json(pk3[:-4] + ".json", manifest, indent=1)
    return manifest
