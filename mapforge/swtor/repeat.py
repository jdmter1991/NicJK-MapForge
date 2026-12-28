"""A map again from the manifest beside its pk3: the project it was made of, what is different on this PC, and two packages compared."""
from .. import config
from . import build, files, package, project, source, studio, targets


def _wrong(m):
    """What keeps this from being a manifest that can be worked with, or ''. Someone may have edited it, or it is of a later version."""
    def rows(v, *keys):
        return isinstance(v, list) and all(isinstance(x, dict) and all(isinstance(x.get(k), str) for k in keys) for x in v)
    if not isinstance(m, dict) or not isinstance(m.get("map"), str):
        return "it is no object with a \"map\""
    if m.get("target") not in list(targets.TARGETS):
        return "target: %s" % " or ".join(targets.TARGETS)
    if not rows(m.get("files"), "path", "sha256"):
        return "files: a list, each with path and sha256"
    for k, sub in (("tools", "mapforge"), ("studio", ""), ("effects", "")):
        if not isinstance(m.get(k) or {}, dict) or (sub and not isinstance((m.get(k) or {}).get(sub) or {}, dict)):
            return "%s: an object" % (k if not isinstance(m.get(k) or {}, dict) else k + "." + sub)
    if not rows((m.get("effects") or {}).get("collections") or [], "id", "sha256"):
        return "effects.collections: a list, each with id and sha256"
    return ""


def read(path):
    """The manifest of a pk3 (its .json, or the .pk3 itself beside it)."""
    if path.lower().endswith(".pk3"):
        path = path[:-4] + ".json"
    try:
        m = files.read_json(path)
    except (OSError, ValueError) as e:
        raise project.ProjectError("%s cannot be read: %s" % (path or "no file", e))
    why = _wrong(m)
    if why:
        raise project.ProjectError("%s is not the manifest of a map (%s)" % (path, why))
    return m


def project_of(path, cfg):
    """(the project, [what is different here]) - with the same archives, Studio, compiler and MapForge the same files are expected."""
    m = read(path)
    if "project" not in m:
        raise project.ProjectError("this manifest is of an older version: it does not hold the project")
    p = project.check(m["project"])
    st = studio.probe(config.path(cfg, "swtor_studio"), config.path(cfg, "swtor_compiler"))
    assets = source.assets_of(config.path(cfg, "swtor_assets"))
    b = build.Build(p, m["target"], cfg)
    mine = b._fx_files()
    was, now = m.get("tools") or {}, build.mapforge_code()
    rows = [("the game's archives", m.get("source"), source.fingerprint(assets) if assets else ""), ("Durasteel Studio", (m.get("studio") or {}).get("code"), st["code"]),
            ("Duracrete", was.get("compiler"), package.sha(st["compiler"]) if st["compiler"] else ""), ("MapForge", (was.get("mapforge") or {}).get("code"), now["code"]),
            ("NicJK's effect tools", was.get("effect_tools") or "", build.digest([build._content(x) for x in mine]) if mine else "")]
    out = ["%s: %s there, %s here" % (n, str(a or "none")[:16], str(c or "none")[:16]) for n, a, c in rows if (a or "") != (c or "")]
    have = {c["id"]: c["sha256"] for c in b._collections()} if not p["effect_collections"] or config.path(cfg, "swtor_fx_library") else {}
    out += ["the effect collection %s" % c["id"] for c in (m.get("effects") or {}).get("collections") or [] if have.get(c["id"]) != c["sha256"]]
    return p, out


def compare(one, two):
    """Two packages by their manifests. -> {equal, made: [what they were made from differently], files: {same, changed, only the first, only the second}}"""
    a, b = read(one), read(two)
    x, y = ({f["path"]: f["sha256"] for f in m["files"]} for m in (a, b))
    out = {"same": sorted(k for k in x if y.get(k) == x[k]), "changed": sorted(k for k in x if k in y and y[k] != x[k]), "only first": sorted(set(x) - set(y)), "only second": sorted(set(y) - set(x))}
    made = [k for k in ("target", "source", "studio", "tools", "project", "centre") if a.get(k) != b.get(k)]
    return {"equal": not (out["changed"] or out["only first"] or out["only second"]), "made": made, "files": out}
