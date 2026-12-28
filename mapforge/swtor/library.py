"""The effect library that NicJK's effect workspace keeps: collections of effects, one JSON file each. MapForge only reads them.

Paths and keys are those of the game's archives, the same that a .swmap and the effect tool use, so an effect that was picked in
the workspace is the effect that is packed here."""
import hashlib
import json
import os
import re

from .. import config
from . import swmap

FORMAT, VERSION = "swfx-collection", 1
ID = re.compile(r"[a-z][a-z0-9_]{0,47}\Z")
MOST = 2000


class LibraryError(ValueError):
    pass


def folder(cfg):
    """The folder of the collections; the setting may name the library that it is in."""
    d = config.path(cfg, "swtor_fx_library")
    sub = os.path.join(d, "collections") if d else ""
    return sub if sub and os.path.isdir(sub) else d


def read(path):
    """{id, title, build, effects: [{path, key}], abilities, unnamed, sha256} of a collection. LibraryError when it is not one.
    `unnamed` effects have a key but no known path, `abilities` are lists of such keys: neither can be packed, both are counted."""
    who = os.path.basename(path)
    try:
        with open(path, "rb") as f:
            raw = f.read(8 << 20)
        c = json.loads(raw.decode("utf-8"))
    except FileNotFoundError:
        raise LibraryError("the library has no collection %s" % who[:-5])
    except (OSError, ValueError) as e:
        raise LibraryError("%s: %s" % (who, e))
    if not isinstance(c, dict) or c.get("format") != FORMAT or c.get("version") != VERSION:
        raise LibraryError("%s is not a collection of version %d" % (who, VERSION))
    items = c.get("items")
    if c.get("id") != who[:-5] or not isinstance(items, list) or len(items) > MOST or not all(isinstance(x, dict) for x in items):
        raise LibraryError("%s: its id is not its file name, or its items are no list of at most %d" % (who, MOST))
    fx, abilities, unnamed = {}, 0, 0
    for x in items:
        if x.get("type") == "ability":
            abilities += 1
            continue
        if x.get("type") != "effect":
            continue
        if x.get("path") == "" and re.fullmatch(r"[0-9a-f]{16}", str(x.get("key"))):
            unnamed += 1
            continue
        try:
            p = swmap.canonical(str(x.get("path") or ""))
        except ValueError as e:
            raise LibraryError("%s: %s" % (who, e))
        if swmap.key_of(p) != x.get("key"):
            raise LibraryError("%s: the key of %s is not that of its path" % (who, p))
        fx[p] = x["key"]
    return {"id": c["id"], "title": str(c.get("title") or c["id"])[:120], "build": str(c.get("build") or ""), "effects": [{"path": p, "key": k} for p, k in sorted(fx.items())],
            "abilities": abilities, "unnamed": unnamed, "sha256": hashlib.sha256(raw).hexdigest()}


def told(c):
    """What of a collection a map's package cannot take, or ''."""
    out = ["%d effects without a known name" % c["unnamed"]] if c["unnamed"] else []
    out += ["%d abilities" % c["abilities"]] if c["abilities"] else []
    return ", ".join(out) + " cannot be packed" if out else ""


def collections(cfg):
    """Every collection of the library, a damaged one with its "error"."""
    d, out = folder(cfg), []
    for n in sorted(os.listdir(d)) if d and os.path.isdir(d) else ():
        if n.endswith(".json") and ID.match(n[:-5]):
            try:
                out.append(read(os.path.join(d, n)))
            except LibraryError as e:
                out.append({"id": n[:-5], "error": str(e)})
    return out


def chosen(cfg, ids):
    """The collections of a project, all of them or an error that names the one that is not there."""
    if ids and not folder(cfg):
        raise LibraryError("the project has effect collections, but no library is set (Settings: SWTOR - effect library)")
    return [read(os.path.join(folder(cfg), i + ".json")) for i in ids]


def address(cfg, key="", collection=""):
    """Where the effect workspace shows an effect or a collection, or '' without a workspace."""
    a = str(cfg.get("swtor_fx_workspace") or "").strip()
    if not re.match(r"http://(?:127\.0\.0\.1|localhost|\[::1\])(?::\d{1,5})?/?\Z", a):
        return ""
    return a.rstrip("/") + "/" + ("#effect=" + key if key else "#collection=" + collection if collection else "")
