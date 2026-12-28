"""Settings: config.json (defaults, in the repository) overlaid by config.local.json (this machine's paths, not committed).

Relative paths are relative to the repository folder."""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_FILE = os.path.join(ROOT, "config.json")
LOCAL_FILE = os.path.join(ROOT, "config.local.json")

# key: (label, help) - shown in the settings panel in this order
FIELDS = {
    "python": ("Python", "Interpreter with numpy and Pillow; runs the collision BSP writer, player starts and lighting bake."),
    "wowexport_runtime": ("wow.export runtime", "Folder with nw.exe and package.json of a wow.export build (our fork) started with --remote-debugging-port."),
    "cdp_port": ("wow.export DevTools port", "The --remote-debugging-port in that package.json."),
    "wow_source": ("WoW data source", "'local:<WoW install folder>' or 'cdn' (retail build from Blizzard's CDN)."),
    "restart_wowexport_on_change": ("Restart wow.export after exporter changes", "true: before an export, restart the wow.export above if its exporter files are newer than it (it keeps the code it loaded). Only when it is idle."),
    "staging_dir": ("wow.export export folder", "Optional: where wow.export writes the tile OBJs (its Export Directory). Empty keeps the instance's own setting."),
    "ja_map_tools": ("Collision BSP tools", "Folder with write_collision_bsp_wow.py, fix_spawns.py and wow_map_config.json."),
    "devogi_tools": ("tworld lighting tools", "Folder with wow_bake.py (sun shadow, vertex AO, DevoGI vertex GI). Empty: the lighting step is skipped."),
    "devoq3map2": ("DevoQ3Map2 mapcompiler", "mapcompiler.exe from DevoQ3Map2 (DevoGI BSP lightmap bake, for BSP maps)."),
    "player_config": ("Player config (DevoGI prebake)", "The NicJK config whose r_devoGI_* settings the prebake uses, so the files match what the game expects. Empty: <GameData>/<mod>/<mod>.cfg."),
    "prebake_out": ("Prebake output folder", "Mod folder that gets maps/<map>_LO_GI.DAT. Empty: the test home's mod folder. Set it to your game's mod folder to bake for play."),
    "blender": ("Blender", "blender.exe, for Blender map recipes whose project config does not name one."),
    "ja_basepath": ("Jedi Academy GameData", "fs_basepath: the GameData folder with base/."),
    "nicjk_build": ("NicJK build", "Folder with nicjk.x86_64.exe, its renderers and <mod>/ game DLLs. Copied into the test home."),
    "nicjk_build_wow": ("NicJK build for WoW maps", "Optional: a NicJK build with WoW's lighting, live sky, weather and map effects (NicJK_Unlimited since 0ea001e43) for the WoW map tests. Empty: the NicJK build above."),
    "ja_home": ("Test home", "fs_homepath of the test game. Maps are written into <home>/<mod>/."),
    "mod": ("Mod folder", "fs_game (nicjk)."),
    "renderer": ("Renderer", "cl_renderer for the test (rd-vulkant)."),
    "bench_lock": ("bench.lock", "Shared lock file: the tool waits while other lines are in it and adds its own during a game run. Empty: no lock."),
    "lock_tag": ("Lock tag", "The tag of this tool's line in bench.lock."),
    "game_timeout": ("Game test timeout (s)", "The test game is ended after this many seconds."),
    "pk3_dir": ("pk3 output folder", "Packaged maps go here."),
    "pk3_dir_wow": ("WoW map pk3 install folder", "Optional: a finished WoW map's pk3 (its game test passed) is also copied here, e.g. your game's base folder; only while no game runs. Empty: not installed."),
    "swtor_assets": ("SWTOR - Assets folder", "The Assets folder of Star Wars: The Old Republic, or the game's folder. Only read."),
    "swtor_studio": ("SWTOR - Durasteel Studio", "Your own copy of Durasteel Studio (Mauii): the folder with modules/jka_classic/studio. It reads the archives and converts the maps, in its own process; nothing is written into it."),
    "swtor_compiler": ("SWTOR - Duracrete", "duracrete.exe or its folder: the map compiler. Empty: the Studio's own compiler folder."),
    "swtor_base_game": ("SWTOR - Jedi Academy base folder", "The base folder with the original assets0.pk3 to assets3.pk3. Maps are converted, compiled and checked against these files; only read."),
    "swtor_work": ("SWTOR - work folder", "Source index, extracts, step states and the test homes."),
    "swtor_out": ("SWTOR - output folder", "Exports, compiled maps and pk3s. Never a game's folder."),
    "swtor_fx_tools": ("SWTOR - NicJK effect tools", "Optional: NicJK's tools folder (with swtorfx/pack.py). NicJK maps then carry the native effect files; empty: only their placements and a list of the effects they need."),
    "swtor_fx_library": ("SWTOR - effect library", "Optional: the library folder of NicJK's effect workspace. A project can take whole collections of effects into its map's package."),
    "swtor_fx_workspace": ("SWTOR - effect workspace", "Optional: the address of the running effect workspace (http://127.0.0.1:8830), to look at an effect from here."),
    "swtor_nicjk": ("SWTOR - NicJK build for tests", "Optional: a NicJK build with the native SWTOR effects. Empty: the NicJK build above."),
    "swtor_ja": ("SWTOR - original game for tests", "Folder with the original jamp.exe (1.01), for the test of base_ja maps."),
    "swtor_install": ("SWTOR - install folder", "Optional: where the install step copies a map that passed its game test. Empty: maps are never installed."),
    "port": ("UI port", "The local port of this tool's interface (restart to apply)."),
}

DEFAULTS = {
    "python": sys.executable,
    "wowexport_runtime": "",
    "cdp_port": 9446,
    "wow_source": "cdn",
    "restart_wowexport_on_change": True,
    "staging_dir": "",
    "ja_map_tools": "vendor/ja_map",
    "devogi_tools": "vendor/ja_map/devogi",
    "devoq3map2": "",
    "player_config": "",
    "prebake_out": "",
    "blender": "",
    "blend_projects": {},
    "ja_basepath": "",
    "nicjk_build": "",
    "nicjk_build_wow": "",
    "ja_home": "work/ja_home",
    "mod": "nicjk",
    "renderer": "rd-vulkant",
    "bench_lock": "",
    "lock_tag": "mapforge",
    "game_timeout": 300,
    "pk3_dir": "work/pk3",
    "pk3_dir_wow": "",
    "swtor_assets": "",
    "swtor_studio": "",
    "swtor_compiler": "",
    "swtor_base_game": "",
    "swtor_work": "work/swtor",
    "swtor_out": "work/swtor/out",
    "swtor_fx_tools": "",
    "swtor_fx_library": "",
    "swtor_fx_workspace": "",
    "swtor_nicjk": "",
    "swtor_ja": "",
    "swtor_install": "",
    "port": 8765,
}

PATH_KEYS = {"blender", "python", "wowexport_runtime", "staging_dir", "ja_map_tools", "devogi_tools", "devoq3map2", "ja_basepath",
             "nicjk_build", "nicjk_build_wow", "ja_home", "bench_lock", "pk3_dir", "pk3_dir_wow", "swtor_assets", "swtor_studio", "swtor_compiler",
             "swtor_base_game", "swtor_work", "swtor_out", "swtor_fx_tools", "swtor_fx_library", "swtor_nicjk", "swtor_ja", "swtor_install"}


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def load():
    c = dict(DEFAULTS)
    c.update(_read(DEFAULT_FILE))
    c.update(_read(LOCAL_FILE))
    return c


def save_local(values):
    cur = _read(LOCAL_FILE)
    for k, v in values.items():
        if k in DEFAULTS:
            if isinstance(DEFAULTS[k], bool):
                cur[k] = v if isinstance(v, bool) else str(v).strip().lower() in ("1", "true", "yes", "on")
            elif isinstance(DEFAULTS[k], int) and str(v).strip().lstrip("-").isdigit():
                cur[k] = int(v)
            else:
                cur[k] = v
    with open(LOCAL_FILE, "w", encoding="utf-8") as f:
        json.dump(cur, f, indent=1)


def path(c, key):
    """A path setting made absolute (relative to the repository)."""
    v = str(c.get(key) or "").strip()
    if not v:
        return ""
    v = os.path.expandvars(os.path.expanduser(v))
    return os.path.normpath(v if os.path.isabs(v) else os.path.join(ROOT, v))


def check(c):
    """Per setting: ok / missing / not set, for the settings panel."""
    from .swtor import source, studio  # (they read this module)
    out = {}
    need = {
        "python": lambda p: os.path.isfile(p),
        "wowexport_runtime": lambda p: os.path.isfile(os.path.join(p, "nw.exe")) and os.path.isfile(os.path.join(p, "package.json")),
        "ja_map_tools": lambda p: os.path.isfile(os.path.join(p, "write_collision_bsp_wow.py")) and os.path.isfile(os.path.join(p, "fix_spawns.py")),
        "devogi_tools": lambda p: os.path.isfile(os.path.join(p, "wow_bake.py")),
        "devoq3map2": lambda p: os.path.isfile(p),
        "ja_basepath": lambda p: os.path.isdir(os.path.join(p, "base")),
        "nicjk_build": lambda p: os.path.isfile(os.path.join(p, "nicjk.x86_64.exe")),
        "nicjk_build_wow": lambda p: os.path.isfile(os.path.join(p, "nicjk.x86_64.exe")),
        "bench_lock": lambda p: os.path.isdir(os.path.dirname(p)),
        "swtor_assets": lambda p: bool(source.assets_of(p)),
        "swtor_studio": lambda p: bool(studio.folder_of(p)),
        "swtor_compiler": lambda p: bool(studio.compiler_of(p)),
        "swtor_base_game": lambda p: os.path.isfile(os.path.join(p, "assets0.pk3")),
        "swtor_fx_tools": lambda p: os.path.isfile(os.path.join(p, "swtorfx", "pack.py")),
        "swtor_fx_library": lambda p: os.path.isdir(p),
        "swtor_nicjk": lambda p: os.path.isfile(os.path.join(p, "nicjk.x86_64.exe")),
        "swtor_ja": lambda p: os.path.isfile(os.path.join(p, "jamp.exe")),
        "swtor_install": lambda p: os.path.isdir(p),
    }
    for k, test in need.items():
        p = path(c, k)
        out[k] = "not set" if not p else ("ok" if test(p) else "missing")
    return out
