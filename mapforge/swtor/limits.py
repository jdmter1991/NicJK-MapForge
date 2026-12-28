"""What each game can hold, checked on the exported .map before hours go into its compile, and again on the .bsp.

base_ja's numbers are those of Raven's original multiplayer source (jediAcademy source dump); nicjk's those of NicJK where they
differ. A check is an "error" when the game refuses the map, drops to the menu, crashes or loses what is past the number, and
a "warning" when the map loads but something is missing or slow. A name in capitals is the constant in the source of the game, or of
Duracrete (q3map2.h). Every row says which stage refuses the number and which part of the work makes it."""
import glob
import os
import re
import struct

import numpy as np

from . import targets

LIMITS = {
    "base_ja": {"entities": 1022 - 32, "models": 510, "sounds": 255, "fx": 63, "gamestate": 16000, "misc_static": 4000, "images": 2048,
                "route_file": 524288},
    "nicjk": {"entities": 2046 - 32, "models": 510, "sounds": 255, "fx": 63, "gamestate": 16000, "misc_static": 98304, "images": 16384,
              "route_file": 524288},
}
# room that a match itself needs beside the map: bodies, missiles, dropped weapons, bots' sabers
ENTITY_RESERVE = {"base_ja": 220, "nicjk": 400}
# what the game's own code and players put into the config strings before a map adds anything (measured roughly, not exact)
GAMESTATE_RESERVE = 6000

# entities that do not take a server slot: compiled into the .bsp, read by the client, or removed as they spawn
FREE = {"worldspawn", "misc_model", "misc_model_static", "light", "lightjunior", "func_group", "info_null", "_decal", "misc_skyportal_orient",
        "misc_weather_zone", "info_player_intermission_red", "info_player_intermission_blue"}

# the classes of the original game's spawn table (g_spawn.c) that a converted map can hold; NPC_* apart
STOCK_CLASSES = set("""emplaced_gun func_bobbing func_breakable func_button func_door func_glass func_group func_pendulum func_plat func_rotating
func_static func_timer func_train func_usable func_wall fx_rain fx_runner fx_snow fx_spacedust gametype_item info_camp info_jedimaster_start
info_notnull info_null info_player_deathmatch info_player_duel info_player_duel1 info_player_duel2 info_player_intermission
info_player_intermission_blue info_player_intermission_red info_player_siegeteam1 info_player_siegeteam2 info_player_start
info_player_start_blue info_player_start_red info_siege_decomplete info_siege_objective info_siege_radaricon item_botroam light
misc_g2model misc_ammo_floor_unit misc_bsp misc_faller misc_holocron misc_maglock misc_model misc_model_ammo_power_converter
misc_model_health_power_converter misc_model_shield_power_converter misc_model_static misc_portal_camera misc_portal_surface
misc_shield_floor_unit misc_siege_item misc_skyportal misc_skyportal_orient misc_teleporter_dest misc_turret misc_turretg2
misc_weapon_shooter misc_weather_zone path_corner point_combat ref_tag ref_tag_huge shooter_blaster target_activate target_counter
target_deactivate target_delay target_escapetrig target_give target_interest target_kill target_laser target_level_change
target_location target_play_music target_position target_print target_push target_random target_relay target_remove_powerups
target_score target_screenshake target_scriptrunner target_siege_end target_speaker target_teleporter team_ctf_blueplayer
team_ctf_bluespawn team_ctf_redplayer team_ctf_redspawn terrain trigger_always trigger_asteroid_field trigger_hurt
trigger_hyperspace trigger_lightningstrike trigger_multiple trigger_once trigger_push trigger_shipboundary trigger_space
trigger_teleport waypoint waypoint_navgoal waypoint_navgoal_1 waypoint_navgoal_2 waypoint_navgoal_4 waypoint_navgoal_8 waypoint_small
worldspawn _decal lightjunior""".split())
# in NicJK's table and not in the original's; its table is larger, so any other class is only reported
NICJK_CLASSES = {"misc_model_breakable", "misc_cubemap", "misc_exploding_crate", "misc_gas_tank", "func_door_secret", "fx_wind",
                 "target_autosave", "target_secret", "target_restrict", "trigger_location", "trigger_newpush", "trigger_koth"}
SPAWNS = {"info_player_start", "info_player_deathmatch"}


# Who refuses the map, crashes or loses something at a number, in the order in which a map meets them.
STAGES = {"bsp": "the compiler, surfaces (-bsp)", "vis": "the compiler, visibility (-vis)", "light": "the compiler, light (-light)", "server": "the game as it starts the map",
          "client": "the game as a player's client loads the map", "draw": "the game as it draws", "bots": "the bots", "tools": "old map tools"}


def item(name, used, most, level, text, stage="server", source=""):
    """stage: a key of STAGES. source: which part of the work the number comes from, so that one knows what to take less of."""
    return {"limit": name, "used": int(used), "max": int(most), "level": level, "text": text, "stage": stage, "source": source}


def grade(name, used, most, text, near=0.85, over="error", stage="server", source=""):
    """One line of the report: over the number, near it, or fine."""
    if used > most:
        return item(name, used, most, over, "%s: %s of %s. %s" % (name, format(int(used), ","), format(int(most), ","), text), stage, source)
    return item(name, used, most, "warning" if used > near * most else "ok", "%s: %s of %s" % (name, format(int(used), ","), format(int(most), ",")), stage, source)


def read_map(path):
    """The entities of a .map with their keys, and the number of brushes, sides and patches of each, with its largest brush and patch."""
    ents, cur, depth, sides, patch = [], None, 0, 0, False
    kv = re.compile(rb'\s*"([^"]*)"\s+"([^"]*)"')
    with open(path, "rb") as f:
        for line in f:
            s = line.strip()
            if not s or s.startswith(b"//"):
                continue
            c = s[:1]
            if c == b"{":
                depth += 1
                if depth == 1:
                    cur = {"keys": {}, "brushes": 0, "patches": 0, "sides": 0, "longest": 0, "widest": 0, "patch": 0}
                elif depth == 2:
                    sides, patch = 0, False
            elif c == b"}":
                if depth == 1:
                    ents.append(cur)
                elif depth == 2 and sides:
                    cur["brushes"] += 1
                    cur["sides"] += sides
                    cur["widest"] = max(cur["widest"], sides)
                depth -= 1
            elif depth == 1 and c == b'"':
                m = kv.match(line)
                if m:
                    cur["keys"][m.group(1).decode("latin-1")] = m.group(2).decode("latin-1")
                    cur["longest"] = max(cur["longest"], len(m.group(2)))
            elif depth == 2 and s.startswith(b"patchDef"):
                cur["patches"] += 1
                patch = True
            elif patch:
                m = re.match(rb"\(\s*(\d+)\s+(\d+)", s)            # (its first row: how many control points it has)
                if m and c == b"(":
                    cur["patch"] = max(cur["patch"], int(m.group(1)), int(m.group(2)))
            elif depth in (2, 3) and c == b"(":
                sides += 1
    if depth:
        raise ValueError("%s ends inside an entity: it was cut short" % path)
    return ents


def _files(base, exts):
    for dp, _, fn in os.walk(base):
        for n in fn:
            if n.lower().endswith(exts):
                yield os.path.relpath(os.path.join(dp, n), base).replace("\\", "/")


def shader_names(text):
    text = re.sub(r"//[^\n]*", "", text)
    out, depth, last = [], 0, ""
    for t in re.findall(r"[{}]|[^\s{}]+", text):
        if t == "{":
            if depth == 0 and last:
                out.append(last)
            depth += 1
        elif t == "}":
            depth -= 1
        elif depth == 0:
            last = t
    return out


def md3_surfaces(path):
    """[(vertices, indexes)] of an MD3's surfaces."""
    with open(path, "rb") as f:
        d = f.read()
    if d[:4] != b"IDP3" or len(d) < 108:
        raise ValueError("not an MD3: " + path)
    n, off = struct.unpack_from("<i", d, 84)[0], struct.unpack_from("<i", d, 100)[0]
    out = []
    for _ in range(n):
        if off + 108 > len(d) or d[off:off + 4] != b"IDP3":
            raise ValueError("a damaged MD3: " + path)
        nv, nt = struct.unpack_from("<2i", d, off + 80)
        out.append((nv, nt * 3))
        off += struct.unpack_from("<i", d, off + 104)[0]
    return out


# The map format's own numbers in the original source (qfiles.h). Neither the game nor Duracrete checks them, other tools do.
DECLARED = {"brushes": 0x8000, "brush sides": 0x20000, "planes": 0x20000, "nodes": 0x20000, "leafs": 0x20000, "leaf faces": 0x20000,
            "leaf brushes": 0x40000, "shaders": 0x400, "surfaces": 0x20000, "draw vertices": 0x80000, "draw indexes": 0x80000, "entities": 0x40000}


def _declared(counts):
    return [grade("%s (declared by the format)" % k, counts[k], DECLARED[k], "The game does not check this number; old map tools do.", over="warning", stage="tools",
                  source="collision of the models and the ground" if k in ("brushes", "brush sides", "planes", "leaf brushes") else "models and ground")
            for k in DECLARED if k in counts]


def _entity_checks(target, ents):
    L = LIMITS[target]
    out = []
    cls = lambda e: e["keys"].get("classname", "")
    kept = [e for e in ents if cls(e).lower() not in FREE]
    brush = [e for e in ents if (e["brushes"] or e["patches"] or str(e["keys"].get("model", "")).startswith("*")) and
             cls(e).lower() not in ("worldspawn", "func_group", "_decal", "misc_weather_zone")]
    room = L["entities"] - ENTITY_RESERVE[target]
    kinds = {}
    for e in kept:
        kinds[cls(e)] = kinds.get(cls(e), 0) + 1
    most = ", ".join("%d %s" % (n, k) for k, n in sorted(kinds.items(), key=lambda x: -x[1])[:4])
    out.append(grade("entities (MAX_GENTITIES)", len(kept), room,
                     "The game stops with \"G_Spawn: no free entities\" at %d; %d are kept free for a match. Most are: %s." % (L["entities"], ENTITY_RESERVE[target], most),
                     source="doors, effects, sounds, people, player starts"))
    out.append(grade("brush entities (MAX_SUBMODELS)", len(brush), L["models"], "The game stops loading the map.", source="doors, lifts, breakables"))
    models = {e["keys"].get(k) for e in kept for k in ("model", "model2") if e["keys"].get(k) and not e["keys"][k].startswith("*")}
    out.append(grade("model names (MAX_MODELS)", len(models) + len(brush), L["models"], "Models and brush entities share this table.", source="doors, lifts, breakables"))
    sounds = {str(e["keys"][k]).lower() for e in kept for k in ("noise", "soundset", "sound", "sounds") if e["keys"].get(k)}
    out.append(grade("sounds (MAX_SOUNDS)", len(sounds), L["sounds"] - 60, "The game's own sounds need about 60 of %d." % L["sounds"], over="warning", source="sounds, doors"))
    fx = {e["keys"].get("fxFile", "").lower() for e in kept if e["keys"].get("fxFile")}
    out.append(grade("effect files (MAX_FX)", len(fx), L["fx"], "The game stops with an overflow of the effects' table.", source="converted effects (fx_files_max)"))
    text = sum(len(x) + 1 for x in models | sounds | fx) + sum(6 for _ in brush)
    out.append(grade("names sent to a client (MAX_GAMESTATE_CHARS)", text, L["gamestate"] - GAMESTATE_RESERVE,
                     "The names of models, sounds and effects share one block of %d characters with the server's settings." % L["gamestate"],
                     stage="client", source="doors, sounds, converted effects"))
    long_e = [e for e in ents if len(e["keys"]) > 64 or sum(len(k) + len(v) + 2 for k, v in e["keys"].items()) > 4096]
    out.append(grade("entities with too many keys (MAX_SPAWN_VARS)", len(long_e), 0, "64 keys and 4,096 characters are the most for one entity.", source="the exporter's entities"))
    tok = max([e["longest"] for e in ents] or [0])
    out.append(grade("the longest value (MAX_TOKEN_CHARS)", tok, 1023, "A longer one is cut.", source="the title, the exporter's entities"))
    static = sum(1 for e in ents if cls(e).lower() == "misc_model_static")
    if static:
        out.append(grade("client-side models (misc_model_static)", static, L["misc_static"], "The game drops to the menu.", stage="client", source="models"))
    far = [e for e in ents if e["keys"].get("origin") and any(abs(float(v)) > 65536 for v in e["keys"]["origin"].split()[:3])]
    out.append(grade("entities outside the world (MAX_WORLD_COORD)", len(far), 0, "The world ends at 65,536 units from its middle.", stage="bsp", source="the region: choose a smaller one"))
    spawns = sum(1 for e in ents if cls(e).lower() in SPAWNS)
    if not spawns:
        out.append(item("player starts", 0, 128, "error", "player starts: none. Nobody can enter the map.", source="player starts (spawns)"))
    else:
        out.append(grade("player starts (MAX_SPAWN_POINTS)", spawns, 128, "The game picks from the first 128.", near=1.0, over="warning", source="player starts"))
    unknown = {}
    for e in kept:
        c = cls(e)
        if c.lower() not in STOCK_CLASSES and not (c.lower().startswith("npc_")) and not (target == "nicjk" and c.lower() in NICJK_CLASSES):
            unknown[c] = unknown.get(c, 0) + 1
    if unknown:
        out.append(item("entity classes that the game does not have", len(unknown), 0, "error" if target == "base_ja" else "warning",
                        "unknown entity classes, they would be missing in the game: " + ", ".join("%d %s" % (n, c) for c, n in sorted(unknown.items())),
                        source="the exporter's entities"))
    return out


def check_files(target, base):
    """The numbers that lie in the files beside the map: names, pictures, what belongs to the other target."""
    L = LIMITS[target]
    out, names, skies = [], [], 0
    for s in glob.glob(os.path.join(base, "shaders", "*.shader")):
        with open(s, encoding="latin-1") as f:
            t = f.read()
        names += shader_names(t)
        skies += len(re.findall(r"(?im)^\s*(?:q3map_skylight|q3map_sun\w*|sun)\s", t))
    pngs = {os.path.splitext(p)[0] for p in _files(base, (".png", ".jpg", ".tga", ".dds"))}
    out.append(grade("images (MAX_DRAWIMAGES)", len(pngs), L["images"] - 600, "About 600 of %d are needed by the game itself." % L["images"], stage="client",
                     source="materials of the models, ground, effects"))
    long_n = sorted({n for n in names if len(n) > 63} | {p for p in _files(base, (".png", ".jpg", ".tga", ".md3", ".efx", ".wav", ".mp3", ".bsp", ".map")) if len(p) > 63})
    out.append(grade("names of 64 characters or more (MAX_QPATH)", len(long_n), 0, "The compiler stops at such a shader, the game does not find such a file: " + ", ".join(long_n[:3]),
                     stage="bsp", source="names of the exporter"))
    out.append(grade("lights in the sky (MAX_SKIES)", skies, 32, "The compiler lets no more than 32 shine.", over="warning", stage="light", source="the sky"))
    if target == "base_ja":
        # (maps/<name>.prt are the compiler's portals, not particles; the package leaves them out)
        bad = sorted(f for f in _files(base, targets.TARGETS[target]["enhanced"]) if not re.fullmatch(r"maps/[^/]*\.prt", f.lower()))
        out.append(grade("files that only NicJK reads", len(bad), 0, "They must not be in a base_ja map: " + ", ".join(bad[:3]), stage="client", source="the exporter"))
    return out


def check_export(target, map_path, base, routes="", placed=None):
    """Everything that can be known before the compile. placed: the origins of the models. -> rows of item(), errors first."""
    ents = read_map(map_path)
    L = LIMITS[target]
    out = _entity_checks(target, ents)
    if target == "base_ja":
        out += _declared({"brushes": sum(e["brushes"] for e in ents), "brush sides": sum(e["sides"] for e in ents)})
    out.append(grade("sides of one brush (MAX_BUILD_SIDES)", max([e["widest"] for e in ents] or [0]), 1024, "The compiler stops at such a brush.", stage="bsp", source="collision of the models"))
    out.append(grade("points of a curve along one side (MAX_PATCH_SIZE)", max([e["patch"] for e in ents] or [0]), 31, "The compiler stops at such a curve.", stage="bsp", source="the exporter"))
    if placed:
        far = max(max(abs(v) for v in o) for o in placed)
        out.append(grade("the farthest model from the middle (MAX_WORLD_COORD)", far, 65536, "The world ends at 65,536 units from its middle.", stage="bsp",
                         source="the region: choose a smaller one"))
    out += check_files(target, base)
    used_md3 = {e["keys"].get(k, "") for e in ents for k in ("model", "model2") if e["keys"].get("classname") != "misc_model"}
    big = []
    for m in sorted(x for x in used_md3 if x.lower().endswith(".md3")):
        p = os.path.join(base, *m.split("/"))
        if os.path.isfile(p):
            big += [m for nv, ni in md3_surfaces(p) if nv >= 1000 or ni > 6000]
    out.append(grade("model surfaces that are too large (SHADER_MAX_VERTEXES)", len(big), 0, "The game drops to the menu at 1,000 vertices or more than 6,000 indexes: " + ", ".join(big[:3]),
                     stage="client", source="models that are entities"))
    if routes:
        out.append(grade("bot route file", os.path.getsize(routes), L["route_file"] - 1, "The game reads less than 524,288 bytes.", stage="bots", source="the bot routes"))
    return order(out)


LUMPS = {0: "entities", 1: "shaders", 2: "planes", 3: "nodes", 4: "leafs", 5: "leaf faces", 6: "leaf brushes", 7: "models", 8: "brushes", 9: "brush sides",
         10: "draw vertices", 11: "draw indexes", 12: "fogs", 13: "surfaces", 14: "lightmaps", 15: "light grid", 16: "visibility", 17: "light grid array"}
SIZES = {1: 72, 2: 16, 3: 36, 4: 48, 5: 4, 6: 4, 7: 40, 8: 12, 9: 12, 10: 80, 11: 4, 12: 72, 13: 148, 14: 49152, 15: 30, 17: 2}


def bsp_counts(path):
    """The counts of a .bsp, given by its path or as an open file. "_ents", "_surf", "_shaders" and "_leafs" hold what else is looked at."""
    if hasattr(path, "read"):
        return _bsp_counts(path, getattr(path, "name", "the .bsp"))
    with open(path, "rb") as f:
        return _bsp_counts(f, path)


def _bsp_counts(f, name):
    h = f.read(8 + 18 * 8)
    if len(h) < 152 or h[:4] != b"RBSP" or struct.unpack_from("<i", h, 4)[0] != 1:
        raise ValueError("%s is not a Jedi Academy .bsp" % name)
    lumps = [struct.unpack_from("<2i", h, 8 + 8 * i) for i in range(18)]
    size = f.seek(0, 2)
    if any(o < 0 or n < 0 or o + n > size for o, n in lumps):
        raise ValueError("%s was cut short" % name)
    out = {LUMPS[i]: (n // SIZES[i] if i in SIZES else n) for i, (_, n) in enumerate(lumps)}
    got = {}
    for i in sorted((0, 1, 4, 13, 16), key=lambda i: lumps[i][0]):          # (in the order of the file: a packed one is read once)
        f.seek(lumps[i][0])
        got[i] = f.read(lumps[i][1] if i != 16 else min(8, lumps[i][1]))
    out["bytes"] = size
    out["_ents"] = got[0].split(b"\0")[0].decode("latin-1")
    out["_shaders"] = [got[1][i:i + 64].split(b"\0")[0].decode("latin-1") for i in range(0, len(got[1]) - 71, 72)]
    out["_leafs"] = np.frombuffer(got[4][:out["leafs"] * 48], "<i4").reshape(-1, 12)
    out["_surf"] = np.frombuffer(got[13][:out["surfaces"] * 148], "<i4").reshape(-1, 37)
    out["clusters"] = struct.unpack_from("<i", got[16])[0] if len(got[16]) == 8 else 0
    return out


def portals_of(path):
    """(clusters, portals) of the compiler's portal file, or (0, 0)."""
    try:
        with open(path, encoding="ascii", errors="replace") as f:
            h = [f.readline().strip() for _ in range(3)]
        return (int(h[1]), int(h[2])) if h[0] == "PRT1" else (0, 0)
    except (OSError, ValueError):
        return 0, 0


def check_bsp(target, path):
    """The compiled map against the numbers of the game and of the compiler. -> (rows, counts)"""
    c = bsp_counts(path)
    ents, surf, leafs = c.pop("_ents"), c.pop("_surf"), c.pop("_leafs")
    c.pop("_shaders")
    rows = []
    for block in re.findall(r"\{([^{}]*)\}", ents):
        k = dict(re.findall(r'"([^"]*)"\s+"([^"]*)"', block))
        rows.append({"keys": k, "brushes": 0, "patches": 0, "sides": 0, "longest": max([len(v) for v in k.values()] or [0])})
    out = _entity_checks(target, rows)
    c["areas"] = int(leafs[:, 1].max()) + 1 if len(leafs) else 0
    c["portals"] = portals_of(path[:-4] + ".prt")[1]
    out.append(grade("areas (MAX_MAP_AREAS)", c["areas"], 256, "The compiler knows no more, nor does the original game.", stage="bsp", source="doors with area portals"))
    out.append(grade("fog volumes (MAX_RBSP_FOGS)", c["fogs"], 30, "Those beyond look wrong.", over="warning", stage="bsp", source="fog, water"))
    out.append(grade("visibility clusters (MAX_MAP_VISCLUSTERS)", c["clusters"], 16384, "The compiler stops with \"MAX_MAP_VISIBILITY exceeded\".", stage="vis", source="the region's size, doorways"))
    out.append(grade("portals (MAX_PORTALS)", c["portals"], 0x20000, "The compiler stops with \"MAX_PORTALS\".", stage="vis", source="the region's size, doorways"))
    # (the compiler makes the grid coarser until it fits, so a full one is as it should be)
    out.append(grade("points of the light grid (MAX_MAP_LIGHTGRID)", c["light grid array"], 0x100000, "The compiler stops.", near=1.0, stage="light", source="the region's size"))
    out.append(grade("lightmaps (MAX_LIGHTMAPS)", c["lightmaps"], 256, "The game reads no more.", stage="client", source="the light step"))
    out.append(grade("light grid cells", c["light grid"], 65535, "Their numbers are 16 bit.", stage="client", source="the light step"))
    out.append(grade("inline models (MAX_SUBMODELS)", c["models"], 511, "The game stops loading the map.", source="doors, lifts, breakables"))
    if len(surf):
        soup = surf[surf[:, 2] == 3]
        n = int(((soup[:, 4] >= 1000) | (soup[:, 6] > 6000)).sum()) if len(soup) else 0
        out.append(grade("surfaces that are too large (SHADER_MAX_VERTEXES)", n, 0, "The game drops to the menu at 1,000 vertices or more than 6,000 indexes.", stage="client",
                         source="models and ground"))
    out.append(grade("surfaces (MAX_DRAWSURFS)", c["surfaces"], 65536, "More than that in one view are not drawn.", over="warning", stage="draw", source="models and ground"))
    # (the original reads a file by numbers of 32 bits with a sign; NicJK reads one of just under 4 GB)
    out.append(grade("bytes of the .bsp", c["bytes"], 0x7fffffff if target == "base_ja" else 0xffffffff, "The game cannot read a larger file.", source="models, ground and their collision"))
    if target == "base_ja":
        out += _declared(c)
    c["entities_total"] = len(rows)
    return order(out), c


# What the compiler says when it stops: (its words, the stage, what they mean and what helps).
FAULTS = [
    (r"MAX_PORTALS\b(?!_ON)", "vis", "more than 131,072 portals: switch the layer Doorways off or choose a smaller region"),
    (r"too many portals", "vis", "one leaf has more than 1,024 portals: switch the layer Doorways off or choose a smaller region"),
    (r"MAX_MAP_VISIBILITY exceeded", "vis", "more than 16,384 clusters: choose a smaller region"),
    (r"(?:MAX_BUILD_SIDES|MAX_BRUSH_SIDES)", "bsp", "a brush with more than 1,024 sides: leave out the model that it is made of"),
    (r"(?:MAX_PATCH_SIZE|MAX_EXPANDED_AXIS)", "bsp", "a curved surface with too many points"),
    (r"(?:MAX_SURFACE_VERTS|MAX_INDEXES exceeded)", "bsp", "a surface with too many vertices"),
    (r"MAX_MAP_LIGHTGRID", "light", "the light grid has more than 1,048,576 points"),
    (r"(?:MAX_TW_VERTS|MAX_TRACE_TEST_NODES|MAX_LIGHTMAP_SHADERS)", "light", "too much for the light step in one place"),
    (r"(?i)(?:bad_alloc|out of memory|safe_[mc]alloc failed|not enough memory)", "", "the memory of this PC was not enough: choose a smaller region, or a preset with less"),
    (r"(?i)\*{2,}\s*leaked|LEAKED", "bsp", "the map leaks: something stands outside its outer walls"),
]


def compiler_fault(text):
    """The stage and the meaning of what the compiler said, or ''. The stage of a fault without its own is the last one that began."""
    for rx, stage, means in FAULTS:
        m = re.search(rx, text)
        if m:
            if not stage:
                at, stage = max((text.rfind(w, 0, m.start()), k) for k, w in (("vis", "--- Vis"), ("light", "--- Light"), ("light", "--- SetupGrid")))
                stage = stage if at >= 0 else "bsp"
            return "%s: %s" % (STAGES[stage], means)
    return ""


def order(rows):
    return sorted(rows, key=lambda r: {"error": 0, "warning": 1, "ok": 2}[r["level"]])


def told(r):
    """A row for people: with the stage that refuses it and where the number comes from."""
    more = [x for x in (("at " + STAGES.get(r["stage"], r["stage"])) if r.get("stage") else "", ("from " + r["source"]) if r.get("source") else "") if x]
    return r["text"] + (" [%s]" % ", ".join(more) if more else "")


def broken(rows):
    return [told(r) for r in rows if r["level"] == "error"]
