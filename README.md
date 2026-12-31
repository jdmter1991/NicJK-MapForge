# NicJK MapForge

[Download MapForge for Windows x64](https://github.com/jdmter1991/NicJK-MapForge/releases/download/latest-build/MapForge-windows-x64.zip) · [Desktop build instructions](desktop/README.md)

Extract the complete ZIP to a writable folder and run **MapForge.exe**. The download includes the Python service and UI. Set your paths in Settings. Bring your own game files. The SWTOR and experimental Quake importers are available alongside the WoW workflow.

One tool with a user interface for the whole **game map → NicJK Jedi Academy map** pipeline:
export a World of Warcraft map with our wow.export fork, build the cooked world (tworld) and the collision BSP,
place the player starts, bake the lighting (sun shadow, vertex AO, DevoGI global illumination), test the map in
the game with screenshots and package it as a pk3. Several maps run as a batch queue; every step shows its
progress and log, failed jobs continue from the step that failed, and a running job can be paused (its processes
are suspended, for example while recording) and resumed.

It also builds **maps made in Blender** with their own pipeline (the Naboo Theed port: `.blend` → cooked world,
collision, bot routes, spawns, the source scene's own lighting, pk3), relights compiled **BSP maps** with DevoGI (DevoQ3Map2's `-devogi` lightmap bake), tests and packages them,
and **prebakes** DevoGI lighting for many maps at once, like DevoJK's Precompile tool. Quake 1 maps and areas of
Star Wars: The Old Republic have their own tabs.

![Queue with a finished map, its export summary, player starts and game-test contact sheet](docs/screenshots/queue_done.png)

## What it does

| Step | What runs | Output |
|---|---|---|
| **wow.export + WoW data** | starts the wow.export build set in Settings (if it is not running) and loads the WoW data (Blizzard CDN or a local install) | |
| **Export** | wow.export's Maps tab → *Jedi Academy (tworld)* export of the chosen tiles: terrain with baked textures, buildings, doodads, liquids, collision meshes; then `JATWorldBuilder` writes the world file and, through the BSP tools, the collision BSP and player starts. The playable area comes from WoW's own world map (`UiMapAssignment`). | `maps/<name>.tworld`, `.bsp`, `shaders/<name>.shader`, `textures/wow/<map>/…`, `scripts/<name>.arena`; WoW's look (see [docs/wow.md](docs/wow.md)): `.twlight` (WoW's light and whole day), sky box with day slices and `.twsky` live sky, `.twweather` + weather effects and sounds, WoW terrain texturing, `.twpfx` map particle effects (`.efx` and exact `.m2fx`) |
| **Collision BSP + player starts** | checks the BSP and its starts; if the export did not write them (or *rebuild* is ticked) runs `write_collision_bsp_wow.py` and `fix_spawns.py --box <playable area>` itself. Draws a picture of the starts. | `maps/<name>.bsp` with `info_player_*` |
| **Lighting** | `wow_bake.py` (`vendor/ja_map/devogi`): sun shadow map, vertex AO and DevoGI vertex GI from WoW's own sun / ambient light and the map's textures; the files are installed next to the world file | `maps/<name>_shadow.dds`, `.tshadow`, `.tao`, `.tgi`, `.tgix`, `_gi.dds` |
| **DevoGI lightmap bake** (BSP maps) | `mapcompiler -game ja -devogi [-fast\|-extreme] [-live] maps/<path>.bsp` (DevoQ3Map2), on a copy of the BSP at its in-game path | `maps/<path>_LO_GI.DAT` / `_HI_GI.DAT` |
| **Game test** | waits for `bench.lock` and for any running NicJK game, adds its own lock line, runs the NicJK build on the map (`devmap`) with your console script, collects the screenshots and the console log, makes a contact sheet, removes only its own lock line. WoW maps run with WoW's lighting, live sky, weather and map effects at noon, the real weather looked up for a fixed place (never the machine's own), on the *NicJK build for WoW maps* if set | `work/jobs/<id>/shots/`, `contact_sheet.jpg`, `qconsole.log` |
| **Package** | zips the map's files (world, BSP, lighting, shaders, textures, arena, a level shot from the first screenshot); for WoW maps also every file the build report lists (effects, weather, sky, terrain) | `work/pk3/zz_<name>.pk3` |

## Requirements

- Windows 10/11, Python 3.10+ with **numpy** and **Pillow** (the BSP writer, player starts and lighting bake need them;
  the tool's own server uses only the standard library).
- Our **wow.export fork** with the Jedi Academy exporter (`src/js/3D/exporters/JATWorldBuilder.js`), as an NW.js
  build folder whose `package.json` has `--remote-debugging-port=<port> --remote-allow-origins=*` in its
  `chromium-args`. Use its own copy (its own `name`, so its own settings and cache) rather than the one you work in:
  MapForge changes its export settings and shows the map it exports.
- For lighting: `vendor/ja_map/devogi` (`wow_bake.py` and its `bin/` executables; `build.bat` rebuilds them).
- For BSP maps: DevoQ3Map2's `mapcompiler.exe` (`tools\build_devoq3map2.bat <DevoQ3Map2 source>` builds it with
  CMake and Visual Studio 2022).
- For the game test: Jedi Academy's `GameData` (with `base/`) and a NicJK build folder (`nicjk.x86_64.exe`, its
  renderers and `nicjk/` game DLLs). MapForge copies those into its own test home (`work/ja_home`), so it never
  writes into your game install. WoW maps need a build with NicJK's WoW lighting, sky, weather and map effects
  (NicJK_Unlimited since `0ea001e43`); set it as *NicJK build for WoW maps* if the main build is older.

## Start

```
MapForge.bat
```

It starts the local server (http://127.0.0.1:8765, this machine only) and opens it in an Edge app window (or the
default browser). Close the console window to quit; queued jobs, logs and results are kept in `work/` and a job that
was running continues from its last step after a restart (*Retry*).

First open **Settings** and fill in the paths; each one is checked (ok / missing):

![Settings](docs/screenshots/settings.png)

The values go to `config.local.json` (not committed). `config.json` has the defaults.

## Use

1. **Start wow.export** (header button) if it is not running, then **Load WoW data**. The header pill turns green
   with the WoW build.
2. **WoW map** tab: *Load list*, search, click a map. The JA map name (`wow_<map>`), title and texture quality can be
   changed. *Pick tiles* shows the map's 64 × 64 tile grid: click or drag to select tiles; no selection exports
   every tile with terrain.

   ![Map and tile picker](docs/screenshots/new_map.png)

3. **Steps and options**: lighting (DevoGI GI + sun shadow + AO, shadow + AO, shadow only, none), GI rays, shadow map
   size, *rebuild from the last export* (re-runs the tworld/BSP build from wow.export's staging files without
   exporting tiles again), game test on/off and its console commands, pk3 on/off.
4. **Add to queue**. Jobs run one at a time, top to bottom. **Batch list** adds many maps at once, one per line:

   ```
   id|folder|name|title|quality|tiles
   3070|3070|wow_seatofpantheon|Seat of the Pantheon|2048|
   0|Azeroth|wow_stormwind|Stormwind|2048|1967,1968,1969,1970,2031,2032,2033,2034
   ```

   (tiles: indices `y * 64 + x`, empty = every tile). This is the format of the earlier `ja_map_batch.sh` lists.
5. Each job shows its steps with status, time and progress; click it for the step logs and results (export summary,
   player-start map, lighting files, contact sheet, console warnings, pk3).

### BSP maps

The game uses a DevoGI bake only when it is named after the BSP's in-game path (`maps/mp/duel1.bsp` →
`maps/mp/duel1_LO_GI.DAT`, in the search path or a pk3), only for the byte-identical BSP, and only under 2 GB. *fast*
and *extreme* bakes are accepted at any in-game DevoGI settings; a *normal* bake must match them, or the game offers
to rebake. So the BSP tab takes the **in-game path** (read from the file's path after `maps/` when left empty) and, for
stock or already-released maps, **include the BSP in the pk3** can be unticked: the pk3 then holds only the bake.

### Blender maps (Naboo Theed)

The **Blender map** tab runs a map's own pipeline from a **recipe** (`recipes/<name>.json`): the commands of each
stage, with paths relative to the pipeline's project folder. `recipes/naboo_theed.json` holds the Naboo Theed port's
chain (`naboo/tools`, as in its `rebuild_world_chain.sh`):

| Stage | What runs |
|---|---|
| Blender export (off by default) | one Blender session, read-only on the `.blend`: `export_region.py` (objects, materials, textures, collision, spawn candidates), `export_extras*.py` (sky, terrain, water, detail, far), `export_scatter.py`, `bake_sky.py`, `export_object_materials.py`, `audit_sky_probe.py`; then the material and ground bakes |
| Cook | seed the files no stage writes (portals, doors, music, sky box, arena, level shots) from the reference game folder; `cook_v1.py` → `maps/naboo_theed.tworld` and its side files, textures to DDS, vertex AO, sky occlusion |
| Collision, routes, spawns | collision terrain and water, floor fill, `write_collision_bsp.py`, bot routes, spawns, BSP again |
| Source lighting | Naboo keeps the lighting of its source scene: glow lights, leaf translucency, billboard cards, sun shadow (main and detail), lamp occlusion, fog, GI inputs and the vertex GI bake (*bake*: hours; *reuse*: the last bake's saved parts, seconds, valid while the world is unchanged; *skip*) |
| Game test | the map with its renderer settings (`r_tworldInstancing`, `r_tworldShadows`, `r_tworldPBR`) |
| Package | the map's own packer (`build_pk3.py`: map pk3 + texture pk3s, each under the engine's zip limit) |

The map is written into MapForge's own game folder (*Test home*), never into the project's game folder. The project
folder of a recipe is remembered in `config.local.json` (`blend_projects`). A new Blender map gets its own recipe
file. A failed or interrupted stage continues after its last finished command when retried; *Run from this step*
starts it over.

![Blender map tab with a finished Naboo Theed build](docs/screenshots/blend.png)

### DevoGI prebake (many maps at once)

The **DevoGI prebake** tab works like DevoJK's *Precompile* tool, so players don't wait for the game to bake a map on
first load:

1. It lists every map the game can load: the original game's and those in map packs (pk3 files and loose maps) in
   `base` and the mod folder. Each line shows the pk3 it comes from, or its existing bakes and their size. Rend2 maps
   (`*.hdr` / `*.raw` lightmaps) are marked *not recommended*, and **All** skips them.
2. Tick maps (**All**, **None**, **Not baked**, or the filter), choose **Low spec**, **High spec** or **Both**.
3. **Prebake**: the maps bake one after another with DevoQ3Map2 (one job each in the queue, with its log), and
   **Stop** ends the bake that runs and the ones still waiting.

The bake settings come from the player's NicJK config (Settings: *Player config*, by default
`<GameData>/<mod>/<mod>.cfg`): every `r_devoGI_*` setting found there, and the game's own default for the rest
(scale 12, 128 rays, 16 bounces, ...), all passed to DevoQ3Map2. So the files are exactly what the game expects;
change bake settings in the game first, then prebake. The files go to `maps/<map>_LO_GI.DAT` / `_HI_GI.DAT` in
the *Prebake output folder* (by default the test home's mod folder; set it to the game's mod folder to bake for
play). Maps inside pk3 files are read from there; nothing is extracted.

The computer doesn't go to sleep while any job runs. **Go to sleep after the bake is finished** counts down 30
seconds when the queue is done, then puts the computer to sleep; **Cancel** (or Esc) keeps it awake, **Sleep now**
doesn't wait. **Guess missing lights** (off by default, as in DevoJK's tool) is for old maps made before DevoJK.

![DevoGI prebake](docs/screenshots/prebake.png)

### Controls

- **Pause / Resume** (running job): suspends the step's processes (the bake, the game, or wow.export's own processes
  during an export) and thaws them again: the work continues where it was. **Hold** keeps a queued job from starting.
- **Queue: running / held** (header): hold stops the queue from starting the next job.
- **Stop**: ends the step's processes. An export already inside wow.export cannot be cancelled from outside: restart
  wow.export to stop it.
- **Retry** (failed, stopped, interrupted): continues from the step that did not finish. In the job details,
  **Run from this step** re-runs from any step (for example the lighting after a new bake tool, or only the test).
- **↑ ↓ ×**: reorder or remove a job (its logs; the map files stay).

### Quake 1 maps

The **Quake 1** tab converts Quake 1 maps (BSP29, BSP2, 2PSB, from paks, pk3s or loose files) into Jedi Academy /
NicJK maps: editable `.map` source recovered from the BSP, compiled with the map compiler, in two material profiles
(Classic Quake and nQuake HD), with JA entities, NicJK bot routes for multiplayer maps, a game test with a bot match,
and a pk3. Scan finds every map in the Quake install; tick maps or whole campaigns and build them as queue jobs.
Details: [docs/quake1.md](docs/quake1.md); single-player campaign status: [docs/quake1_campaigns.md](docs/quake1_campaigns.md).

### SWTOR maps

The **SWTOR** tab makes maps from the areas of your own Star Wars: The Old Republic installation, for NicJK (instanced
world, shared collision, native effects) and for the original Jedi Academy (one ordinary BSP inside its limits). Pick an
area, its rooms or a box on the plan, and the layers; your copy of Durasteel Studio reads the archives and exports,
Duracrete compiles, both in processes of their own. The same on the command line: `python -m mapforge.swtor`.
Details: [docs/swtor.md](docs/swtor.md).

### Shared machines

The game test follows the `bench.lock` convention: it waits while the lock file has lines from anyone else or while
any `nicjk*` game process runs, adds one line with its tag (`mapforge: game test <map> <time>`) for the run and
removes only that line afterwards (the file is never deleted).

## Layout

```
MapForge.bat              start
mapforge/                 server (standard library only)
  server.py               HTTP API + UI files
  jobs.py                 queue, persistence, the pipeline steps
  cdp.py                  DevTools client for wow.export
  procs.py                process trees, suspend / resume (Windows)
  config.py               settings
  quake/                  Quake 1 importer: paks, BSP reader, brush recovery, materials, entities, bot routes, build, game test
  swtor/                  SWTOR maps: project, source index, steps, limits, effect placements, package, what is missing, walk, game test; worker.py runs the user's Studio
ui/                       the interface (HTML / CSS / JS, no build step)
wowexport_scripts/        JavaScript run inside wow.export: status, data source, map and tile lists, export
vendor/ja_map/            collision BSP writer + player starts (snapshot, GPL-2.0)
tools/                    build_devoq3map2.bat, ui_screenshots.py (the README pictures)
work/                     jobs, logs, staging export, test home, pk3s (not committed)
```

### API

The interface uses a small JSON API that scripts can use too: `GET /api/state`, `POST /api/jobs`
(`{kind: "wow", map: {id, dir, name, title, quality, tiles}, options}`, `{kind: "list", text}` or
`{kind: "bsp", map: {bsp, name}}`), `POST /api/jobs/<id>/{pause,resume,stop,retry,remove,up,down}`,
`GET /api/log?job=&step=&offset=`, `POST /api/queue {running}`, `GET /api/wow/maps`, `GET /api/wow/tiles?dir=`.
SWTOR maps: `GET /api/swtor/{status,areas,area,points,region,squares,assets,projects,project,report,effects,missing,doubles,log}`,
`POST /api/swtor/{project,estimate,spawns,build,adopt,repeat,open}` (`mapforge/swtor/api.py`).

## Tested

- **Seat of the Pantheon** (WoW map 3070, all 21 tiles, 2048 textures): export 12 min, collision BSP with 32 player
  starts, DevoGI GI + sun shadow + AO bake 2 min, game test with 4 screenshots (the renderer loaded the AO, GI and
  shadow files), 27 MB pk3. Pause / resume during the export, and *Retry* after closing the tool mid-step.
- **mp/duel1** (stock BSP) relit with DevoQ3Map2 `-devogi -fast`: 73 min on a busy machine, `_LO_GI.DAT` in a pk3.
  The DevoGI port of NicJK loads such a bake with no rebake.
- **Prebake** of `mp/duel1` from the game's pk3 with a test config's settings: `maps/mp/duel1_LO_GI.DAT`, and
  `mapcompiler -devogi -check` reports it *ok* for those settings and *settings changed* for others.

### wow.export restarts

wow.export keeps the code it loaded at start (its Maps tab keeps the exporter). Before an export, MapForge compares
wow.export's code (`src/js/**/*.js`: the exporter, the light model, the map viewer) with the start time of the
wow.export set in Settings and restarts that instance when they are newer and it is idle (setting *Restart wow.export after exporter
changes*). Other wow.export instances are never touched.

- **Naboo Theed** from its pipeline's export (Blender export not re-run): cook 12 min (world file, 1,171 materials,
  DDS textures, vertex AO, sky occlusion), collision, routes and spawns 29 min, source lighting 23 min (GI from the
  last bake's saved parts), game test (76,954 placements, AO, GI, sky occlusion, sun shadows, 836 lamps, PBR load),
  map pk3 1.4 GB + texture pk3 1.4 GB. The full GI bake (about 3.5 hours) and the Blender export stage were not run.

## Known limits

- SWTOR maps: see [docs/swtor.md](docs/swtor.md), section 7.
- Prebake does not yet ask about bakes whose textures or shaders changed since (DevoJK's tool asks when it opens);
  `mapcompiler -devogi -check` tells. Sleep after the bake was not tried for real on the test machine (other work ran).
- The game test uses the renderer set in Settings. A BSP map's DevoGI bake only shows in game with a renderer that
  has DevoGI (the DevoGI port of NicJK), and WoW maps' own lighting (`maps/<name>.twlight`, packed with the map) needs
  the renderer's WoW lighting mode (`r_tworldWoWLight`); with an older renderer the test still runs, lit the old way.
- An export running inside wow.export can be paused but not cancelled from the tool.
- Windows only (process suspend / resume, the launcher, Edge app window). The pipeline scripts themselves are not.

## Licence

GPL-2.0 (`LICENSE`). See `CREDITS.md`: wow.export (MIT) is driven from outside and not included; the BSP tools are
from NicJK; DevoGI and DevoQ3Map2 are by **Devoted** (DevoJK).
