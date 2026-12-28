"""maps/<name>.swmap: where a map's SWTOR effects stand, for NicJK's native effect runtime.

Text, one statement a line, "//" to the end of a line is a comment, in this order:

  swmap 1                       the version. A reader that does not know it leaves the file alone
  map <name>
  units 310                     JA units in one SWTOR unit; the size of an effect at scale 1
  source <fingerprint>          the game version that the placements were read from
  fallback <file>               optional: converted effects (.tfx) for clients without the native runtime. A client that plays
                                this .swmap must not load that file; one that cannot play it uses that file alone
  effects <n>
  fx "<path>" <key> <origin x y z> <axes: 9 numbers> <scale x y z> <respawn> <random> <near> <far> <record>

path    the effect's canonical path: lower case, "/art/fx/fxspec/....fxspec"
key     its archive key, 16 hex digits: the file swtorfx/<key>.swfx
origin  JA units, already in the map's space
axes    where the source's own x, y and z point there, three unit vectors (always a rotation, determinant +1). A placement whose
        axes are not at right angles (turned, below something scaled unevenly) has the nearest rotation here
scale   along those axes; negative where the source mirrors
respawn, random, near, far    the placement's "FX Respawn Delay", "FX Random Delay", "FX Min Spawn Distance" and "FX Max Spawn
        Distance" as SWTOR has them, not converted: their units are not known for certain (seconds, SWTOR units)
record  the placement's 64-bit id in SWTOR, 16 hex digits"""
import math
import re
import shlex

VERSION = 1
UNITS = 310
MAX_PLACEMENTS = 32768
FXSPECS = "/art/fx/fxspec/"


def canonical(name):
    """An effect's name as a room writes it -> its path in the archives. ValueError when it is not one."""
    p = (name or "").strip().replace("\\", "/").lower()
    if not p or "\0" in p or re.match(r"^[a-z]:", p) or p.startswith("//") or len(p) > 500 or re.search(r'["\x00-\x1f]', p):
        raise ValueError("not an effect's name: %r" % (name,))
    if not p.endswith(".fxspec"):
        p += ".fxspec"
    parts = [x for x in p.split("/") if x]
    if any(x in (".", "..") for x in parts):
        raise ValueError("not an effect's name: %r" % (name,))
    if parts[0] == "resources":
        parts = parts[1:]
    p = "/" + "/".join(parts)
    return p if p.startswith(FXSPECS) else FXSPECS + p[1:]


def _rot(x, k):
    return ((x << k) | (x >> (32 - k))) & 0xFFFFFFFF


def key_of(path):
    """The archives' key of a canonical path: Bob Jenkins' lookup3 (public domain) of "/resources" + path, 16 hex digits."""
    d = ("/resources" + path).encode("latin-1", "replace")
    m = 0xFFFFFFFF
    a = b = c = (0xDEADBEEF + len(d)) & m
    i = 0

    def word(k):
        return int.from_bytes(d[k:k + 4], "little")
    while len(d) - i > 12:
        a, b, c = (a + word(i)) & m, (b + word(i + 4)) & m, (c + word(i + 8)) & m
        a = ((a - c) & m) ^ _rot(c, 4); c = (c + b) & m
        b = ((b - a) & m) ^ _rot(a, 6); a = (a + c) & m
        c = ((c - b) & m) ^ _rot(b, 8); b = (b + a) & m
        a = ((a - c) & m) ^ _rot(c, 16); c = (c + b) & m
        b = ((b - a) & m) ^ _rot(a, 19); a = (a + c) & m
        c = ((c - b) & m) ^ _rot(b, 4); b = (b + a) & m
        i += 12
    if len(d) > i:
        a, b, c = (a + word(i)) & m, (b + word(i + 4)) & m, (c + word(i + 8)) & m
        for x, y, z, k in (("c", "b", "b", 14), ("a", "c", "c", 11), ("b", "a", "a", 25), ("c", "b", "b", 16), ("a", "c", "c", 4), ("b", "a", "a", 14), ("c", "b", "b", 24)):
            v = {"a": a, "b": b, "c": c}
            v[x] = ((v[x] ^ v[y]) - _rot(v[z], k)) & m
            a, b, c = v["a"], v["b"], v["c"]
    return "%08x%08x" % (b, c)


def number(v):
    v = float(v)
    if not math.isfinite(v):
        raise ValueError("not a finite number")
    t = ("%.6f" % v).rstrip("0").rstrip(".")
    return "0" if t in ("-0", "") else t


def line_of(p):
    """The line of one placement: a dict with path, origin, axes (3x3 rows), scale, respawn, random, near, far, record.
    ValueError says why it cannot have one."""
    n = [*p["origin"], *[v for row in p["axes"] for v in row], *p["scale"], *(p.get(k) or 0 for k in ("respawn", "random", "near", "far"))]
    line = 'fx "%s" %s %s %s' % (p["path"], key_of(p["path"]), " ".join(number(v) for v in n), p["record"].lower())
    if not line.isascii():
        raise ValueError("the path has other letters than ASCII")
    _placement(shlex.split(line))
    return line


def write(path, name, source, placements, fallback=""):
    """placements: as line_of takes them. In the order of the record ids, so that the same source gives the same file."""
    if len(placements) > MAX_PLACEMENTS:
        raise ValueError("%d effect placements: a .swmap holds %d" % (len(placements), MAX_PLACEMENTS))
    out = ["swmap %d" % VERSION, "map " + name, "units %d" % UNITS, "source " + source]
    if fallback:
        out.append("fallback " + fallback)
    out.append("effects %d" % len(placements))
    for p in sorted(placements, key=lambda x: (x["record"], x["path"])):
        try:
            out.append(line_of(p))
        except ValueError as e:
            raise ValueError("the effect of record %s (%s): %s" % (p["record"], p["path"], e))
    text = "\n".join(out) + "\n"
    read_text(text)
    with open(path, "w", encoding="ascii", newline="\n") as f:
        f.write(text)
    return text


def _placement(t):
    """The words of an fx line -> the placement. ValueError says what is wrong with it."""
    if len(t) != 23:
        raise ValueError("%d fields, 23 are needed" % len(t))
    try:
        n = [float(x) for x in t[3:22]]
    except ValueError:
        raise ValueError("not a number")
    if not all(math.isfinite(x) for x in n):
        raise ValueError("not a finite number")
    if canonical(t[1]) != t[1]:
        raise ValueError("the path is not in its canonical form")
    if key_of(t[1]) != t[2]:
        raise ValueError("the key does not belong to the path")
    if not re.fullmatch(r"[0-9a-f]{16}", t[22]):
        raise ValueError("the record id is not 16 hex digits")
    a = [n[3:6], n[6:9], n[9:12]]
    for r in range(3):
        for s in range(3):
            if abs(sum(a[r][j] * a[s][j] for j in range(3)) - (r == s)) > 1e-3:
                raise ValueError("the axes are not a rotation")
    if sum(a[0][j] * (a[1][j - 2] * a[2][j - 1] - a[1][j - 1] * a[2][j - 2]) for j in range(3)) < 0:
        raise ValueError("the axes are mirrored, not a rotation")
    return {"path": t[1], "key": t[2], "origin": n[0:3], "axes": a, "scale": n[12:15], "respawn": n[15], "random": n[16], "near": n[17],
            "far": n[18], "record": t[22]}


def read(path):
    with open(path, encoding="ascii") as f:
        return read_text(f.read())


def read_text(text):
    """-> {version, map, units, source, fallback, effects: [...]}. ValueError names the line when something is wrong."""
    out = {"fallback": "", "effects": []}
    count = None
    for i, raw in enumerate(text.splitlines(), 1):
        line = raw.split("//", 1)[0].strip()
        if not line:
            continue

        def bad(why):
            return ValueError("line %d: %s" % (i, why))
        t = shlex.split(line)
        k = t[0]
        if "version" not in out:
            if k != "swmap" or len(t) != 2 or t[1] != str(VERSION):
                raise bad("not a version %d .swmap" % VERSION)
            out["version"] = VERSION
        elif k in ("map", "source", "fallback") and len(t) == 2 and count is None:
            out[k] = t[1]
        elif k == "units" and len(t) == 2 and count is None:
            out["units"] = float(t[1])
        elif k == "effects" and len(t) == 2 and count is None:
            count = int(t[1])
        elif k == "fx":
            if count is None:
                raise bad("an effect before the line 'effects <n>'")
            try:
                out["effects"].append(_placement(t))
            except ValueError as e:
                raise bad(e)
        else:
            raise bad("unknown statement '%s'" % k)
    if "version" not in out:
        raise ValueError("an empty file")
    for k in ("map", "units", "source"):
        if k not in out:
            raise ValueError("no line '%s'" % k)
    if count != len(out["effects"]):
        raise ValueError("%s effects announced, %d there" % (count, len(out["effects"])))
    return out
