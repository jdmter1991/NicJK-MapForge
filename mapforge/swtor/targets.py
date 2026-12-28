"""The two games that a map can be made for, and what the exporter is asked for each.

nicjk    NicJK's cooked world: every visible model instanced, shared collision, native effects.
base_ja  the original Jedi Academy 1.01 multiplayer game: one ordinary .bsp with everything inside its limits."""
import copy

TARGETS = {
    "nicjk": {
        "label": "NicJK",
        "suffix": "",
        "spec": {"cooked": True, "shared_col": "auto", "fx_client": True, "fx_max": 0, "npc_max": 64, "texsize": 2048, "groundres": 1024},
        "music": 600,
        "no_breakables": False,
        "forbidden": (".map", ".orig", ".tor", ".obj", ".mtl", ".srf", ".log", ".bak", ".tmp"),
        "enhanced": (),
    },
    "base_ja": {
        "label": "Base Jedi Academy",
        "suffix": "_bja",
        # (48 files and 200 emitters: MAX_FX and the entities are shared with the game's own and with doors, NPCs and sounds)
        "spec": {"cooked": False, "shared_col": "off", "fx_client": False, "fx_max": 200, "fx_files_max": 48, "npc_max": 16, "texsize": 1024,
                 "groundres": 512, "editable": False, "lods": False, "cull": True, "model_brushes": True},
        "music": 120,
        "no_breakables": True,
        "forbidden": (".map", ".orig", ".tor", ".obj", ".mtl", ".srf", ".log", ".bak", ".tmp"),
        # data that only NicJK reads
        "enhanced": (".dds", ".tworld", ".tlights", ".tshadow", ".tlod", ".tcol", ".theight", ".tfx", ".swmap", ".swfx", ".prt", ".swmdl", ".snd", ".tsky", ".tlampocc"),
    },
}

PRESETS = {
    "fidelity": {"label": "Fidelity", "nicjk": {"spec": {"texsize": 8192, "groundres": 2048}, "light": "fast"},
                 "base_ja": {"spec": {"texsize": 2048, "groundres": 1024}, "light": "fast"}},
    "optimised": {"label": "Optimised", "nicjk": {"spec": {}, "light": "fast"}, "base_ja": {"spec": {}, "light": "fast"}},
    "draft": {"label": "Draft (quick)", "nicjk": {"spec": {"texsize": 512, "groundres": 512}, "music": 0, "light": "quick"},
              "base_ja": {"spec": {"texsize": 256, "groundres": 256}, "music": 0, "light": "quick"}},
    "studio_cooked": {"label": "Studio cooked",
                      "nicjk": {"spec": {"room_light": True, "edge_clip": True, "texsize": 8192}, "light": "quick"},
                      "base_ja": {"spec": {"room_light": True, "edge_clip": True}, "light": "quick"}},
    "studio": {"label": "Studio (BSP lighting)",
               "nicjk": {"spec": {"cooked": False, "shared_col": "off", "room_light": True, "edge_clip": True,
                                  "texsize": 8192, "lods": True, "editable": False, "cull": True, "model_brushes": True,
                                  "ambient": 62}, "light": "quick"},
               "base_ja": {"spec": {"room_light": True, "edge_clip": True, "ambient": 62}, "light": "quick"}},
}

# What a project may change for one target, with the values that make sense.
OVERRIDES = {"stair_ramps": (False, True), "indoor": (False, True), "grate_clip": (False, True), "skyportal": (False, True),
             "room_light": (False, True), "edge_clip": (False, True), "sky_radius": (1, 8192), "texsize": (64, 8192), "groundres": (64, 4096), "npc_max": (0, 256), "fx_max": (0, 1200), "fx_files_max": (1, 63),
             "music": (0, 3600), "light_scale": (0.05, 20.0), "ambient": (0, 255), "fog_scale": (0.05, 20.0),
             "light": ("quick", "fast", "best"), "shared_col": ("auto", "also", "only", "off"), "fog": ("auto", "on", "off"), "solid": (False, True)}
# (to the exporter a number of 0 means "as many as fit"; here it means none, so the option itself is switched off)
NONE_AT_ZERO = {"fx_max": "effects", "npc_max": "npcs"}


def resolve(name, preset, overrides=None):
    """The target's settings with the preset and the project's own changes. ValueError for a value it cannot have."""
    if name not in TARGETS:
        raise ValueError("unknown target '%s' (%s)" % (name, ", ".join(TARGETS)))
    if preset not in PRESETS:
        raise ValueError("unknown preset '%s' (%s)" % (preset, ", ".join(PRESETS)))
    t = copy.deepcopy(TARGETS[name])
    p = PRESETS[preset][name]
    t.update({k: copy.deepcopy(v) for k, v in p.items() if k != "spec"})
    t["spec"].update(p["spec"])
    t["name"] = name
    for k, v in (overrides or {}).items():
        if k not in OVERRIDES:
            raise ValueError("%s: unknown override '%s'" % (name, k))
        r = OVERRIDES[k]
        if isinstance(r[0], (str, bool)):
            if v not in r:
                raise ValueError("%s: %s must be one of %s" % (name, k, ", ".join(map(str, r))))
        elif isinstance(v, bool) or not isinstance(v, (int, float)) or not r[0] <= v <= r[1]:
            raise ValueError("%s: %s must be between %s and %s" % (name, k, r[0], r[1]))
        if name == "base_ja" and k == "shared_col" and v != "off":
            raise ValueError("base_ja: shared collision files are read by NicJK only")
        if name == "nicjk" and k in ("fx_max", "fx_files_max"):
            raise ValueError("nicjk: %s is for base_ja only: NicJK's client plays every effect, none of them is an entity" % k)
        if k in ("light", "music"):
            t[k] = v
        elif k in NONE_AT_ZERO and v == 0:
            t["spec"][NONE_AT_ZERO[k]] = False
        else:
            t["spec"][k] = v
    return t


# what the settings mean, for the lists that people see
MEANS = {"stair_ramps": "ramps over stairs", "indoor": "indoor lighting", "skyportal": "sky portal", "sky_radius": "sky radius",
         "room_light": "use room lighting", "edge_clip": "clip exposed edges", "grate_clip": "clip grates", "texsize": "largest side of a texture (pixels)", "groundres": "side of a ground patch's texture (pixels)", "npc_max": "people at most", "fx_max": "converted effects at most (0: every one)",
         "fx_files_max": "different converted effects at most", "music": "seconds of music at most", "light": "the compiler's light step", "light_scale": "strength of the lamps", "ambient": "light without a source",
         "fog_scale": "how far the fog reaches", "shared_col": "collision shared by the copies of a model", "fog": "fog", "solid": "models are solid"}


def differences(target):
    """What the presets change: [{"key", "text", "<preset>": value}], only the settings in which they are not all the same."""
    flat = {p: {**{k: v for k, v in resolve(target, p).items() if k in ("music", "light")}, **resolve(target, p)["spec"]} for p in PRESETS}
    keys = sorted({k for f in flat.values() for k in f})
    return [dict({"key": k, "text": MEANS.get(k, k)}, **{p: flat[p].get(k) for p in PRESETS}) for k in keys if len({str(f.get(k)) for f in flat.values()}) > 1]


def map_name(project_id, target):
    """The map's name. The targets differ in it: a client must never meet the other target's .bsp under the same name."""
    return "swtor_" + short_id(project_id, target)


def short_id(project_id, target):
    return project_id + TARGETS[target]["suffix"]
