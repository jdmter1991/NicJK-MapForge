"""What a record of a SWTOR room is, by its asset, and which layer switches it."""
import re

# layer: (label, on by default, what happens to it)
LAYERS = {
    "props": ("Models", True, "placed"),
    "terrain": ("Ground", True, "placed"),
    "lights": ("Lights", True, "lights the map"),
    "fx": ("Effects", True, "maps/<name>.swmap; converted effects for old clients"),
    "water": ("Water", True, "placed"),
    "audio": ("Sounds and ambience", True, "placed"),
    "movers": ("Doors, lifts, breakables", True, "placed as entities"),
    "portals": ("Doorways between rooms", True, "hints for the visibility step"),
    "spawns": ("Player starts", True, "placed"),
    "zones": ("Map zones", False, "location names"),
    "npcs": ("People", False, "the game's own NPCs stand in"),
    "encounter": ("Encounters", False, "not converted"),
    "cinematic": ("Cinematic stages", False, "not converted"),
    "helpers": ("Editor helpers", False, "never drawn in SWTOR"),
    "diagnostic": ("Other records", False, "listed only"),
}

BY_EXT = {"gr2": "props", "mag": "props", "spn_p": "props", "hms": "terrain", "lit": "lights", "fxp": "fx", "prt": "fx", "wws": "audio",
          "sfq": "audio", "amk": "audio", "apl": "helpers", "wtr": "water", "p": "portals", "trg": "zones", "rgn": "zones",
          "spn_pt": "spawns", "spn_rez": "spawns", "spn_med": "spawns", "spn_rly": "spawns",
          "spn_c": "npcs", "spn_lst": "npcs", "spn_grp": "npcs", "spn_crf": "npcs", "spn_veh": "npcs", "spn_mov": "npcs",
          "enc": "encounter", "stg": "cinematic", "cvr": "helpers", "mpn": "helpers", "cos": "diagnostic", "fol": "diagnostic"}

WHY = {"apl": "a place for decorations in a stronghold",
       "cos": "an acting mark for people", "fol": "a path follower: moves what hangs on it",
       "enc": "encounter logic", "stg": "a cinematic's stage", "cvr": "a cover point", "mpn": "a mark on the game's map"}

# The names of record fields are not stored: a record holds the sdbm hash of the lower-case name without spaces. These names
# give exactly the hashes that the rooms hold (tools/maps/field_names.py in swtor_work).
FIELD_NAMES = ("position", "rotation", "scale", "parentinstance", "fxspecname", "fxrespawndelay", "fxrandomdelay",
               "fxminspawndistance", "fxmaxspawndistance", "hidden", "tag", "comment", "selectable", "width", "height", "depth",
               "range", "color", "path", "playevent", "rampmap", "portaltag", "portaltarget", "autogroundsnap")


def sdbm(name):
    h = 0
    for c in name.lower().encode("latin-1"):
        h = (c + h * 65599) & 0xFFFFFFFF
    return h


FIELD = {n: sdbm(n) for n in FIELD_NAMES}
NAME_OF = {v: k for k, v in FIELD.items()}


def ext_of(path):
    name = (path or "").rsplit("/", 1)[-1]
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def layer_of(path, has_terrain=False, helper=None):
    """-> (layer, reason or ''). helper: the exporter's own test for models that SWTOR never draws."""
    if has_terrain:
        return "terrain", ""
    if not path:
        return "diagnostic", "the area's table has no asset for this record"
    e = ext_of(path)
    if e == "gr2" and helper and helper(path):
        return "helpers", "a helper model"
    if e not in BY_EXT:
        return "diagnostic", "unknown kind ." + e
    return BY_EXT[e], WHY.get(e, "")


def defaults():
    return {k: v[1] for k, v in LAYERS.items()}


def named_fields(fields):
    """A record's fields for people and files: known names, else the hash."""
    out = {}
    for h, v in fields.items():
        if isinstance(v, (tuple, list)):
            v = [round(float(x), 6) for x in v]
        elif isinstance(v, float):
            v = round(v, 6)
        elif isinstance(v, str):
            v = re.sub(r"[\x00-\x1f]", " ", v)[:400]
        out[NAME_OF.get(h) or "%08x" % h] = v
    return out
