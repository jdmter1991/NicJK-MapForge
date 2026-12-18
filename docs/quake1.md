# Quake 1 → Jedi Academy / NicJK

MapForge converts Quake 1 maps into ordinary Jedi Academy maps: an editable `.map` source, a BSP compiled
with the map compiler, shaders and textures in two material profiles, NicJK bot routes for multiplayer maps,
an arena entry, a level shot and a pk3. One importer handles every map; nothing is converted by hand.

Code: `mapforge/quake/` (`pak.py`, `bsp.py`, `brushes.py`, `textures.py`, `entities.py`, `convert.py`,
`botroutes.py`, `build.py`, `gametest.py`, `inventory.py`). In the interface: the **Quake 1** tab.

## 1. Supported formats

| Source | Read by |
|---|---|
| BSP29 (id Software, all original maps) | `bsp.py` |
| BSP2 and 2PSB (large-map formats: rerelease, MachineGames and Dawn of the Machine maps) | `bsp.py` |
| `.pak` (PACK) archives | `pak.py` |
| `.pk3` / `.kpf` (zip) archives | `pak.py` |
| loose `maps/*.bsp` | `pak.py` |

The format comes from the file header, not the file extension. Half-Life (BSP30) and Quake 2 (IBSP38) files are
recognised and listed as unsupported. `.lit` colour light files are not needed because the map compiler relights
the map. Editable `.map` sources (the rerelease CTF pack ships some) are listed in the inventory. The importer
still builds from the BSP, so every map goes through the same path.

## 2. Source discovery and the inventory

`python -m mapforge.quake.inventory scan [quake root]`, or **Scan Quake** in the interface, walks the Quake
install:

- the original game folders (`id1`, `hipnotic`, `rogue`, `mg3`, `arena`, `fortress`, `prox`, `qw`, …);
- the rerelease folders (`rerelease/id1`, `hipnotic`, `rogue`, `dopa`, `mg1`, `mg3`, `ctf`).

It opens every pak and pk3 and reads every loose map. Each map gets a record in `work/quake/inventory.json`:

| Field | What it holds |
|---|---|
| Source | the container, entry and BSP format |
| Classification | campaign, and type: `sp`, `dm`, `ctf`, `mp`, `horde`, `bmodel`, `test` |
| Contents | entity, monster and deathmatch-spawn counts, the map's title |
| `ja_name` | the namespaced JA map name |
| `status` | converted, compiled, materials, bot routes, packaged, tested |

Rescanning keeps every map's status. **Add maps…** (or `inventory add <path>`) registers another `.bsp`, pak,
pk3 or folder; it is scanned with the install from then on.

The original and rerelease copies of a map are both listed. The rerelease copy is the default build source, and
the original is marked `superseded_by`. The Quake install is only ever read.

JA map names: `q1_base_e1m1`, `q1_hipnotic_hip1m1`, `q1_rogue_r1m1`, `q1_dotp_e5m1`, `q1_dotm_mge1m1`,
`q1_dawn_map1`, `q1_ctf_ctf1`, `q1_arena_<map>`, `q1_<qw map>`. Custom maps can keep their own name (`ninpib`).
A build adds the profile: `_classic` or `_nquake`.

## 3. Geometry recovery

A compiled Quake BSP no longer holds brushes, but its hull-0 node tree splits space into convex leafs. Every
leaf with solid, sky or liquid contents is therefore a convex volume, which is a brush. `brushes.py` walks the
tree, splitting a bounding box by each node plane, so every leaf comes out as an exact polytope with its faces
already pruned. Brush models (doors, plats, triggers) are recovered the same way from their own head nodes.

Each brush side lies on the BSP plane that made it. The face Quake drew on that plane, facing out of the volume
with the largest overlap, gives the side its texture and its texture axes. The texture axes are written as a
`brushDef` texture matrix relative to q3map2's own axis base, so the texture alignment survives exactly, including
non-axial and Valve 220 projections. Sides that were never drawn get `caulk`.

Liquids become non-solid water, slime or lava brushes; the texture on their surface decides which. Sky leafs
become sky brushes. The map keeps the Quake scale (1 Quake unit = 1 JA unit) and coordinates.

**Known limitation:** Quake `clip` brushes exist only in the player hulls (hull 1 and 2), not in hull 0, so they
are not recovered yet. Players can reach a few spots that an invisible wall blocked in Quake.

## 4. Compiling

The map compiler set in Settings (DevoQ3Map2's `mapcompiler.exe`) runs on the `.map` with the package folder as
its game folder:

```
-bsp  -meta -patchmeta -samplesize 16
-vis  [-fast]
-light -fast -patchshadows -gamma 1.6    (full lighting: -samples 2 -bounce 1 -dirty)
```

Quake lights are carried over: linear falloff (q3map2's linear light is Quake's formula), `wait` becomes `fade`,
and `_color` is kept. The compile log is kept next to the map.

## 5. Material profiles

| Profile | Images |
|---|---|
| `CLASSIC_QUAKE` | The map's own miptex pixels through the Quake palette. Fullbright palette entries (224–255) become a glow layer, like the software renderer. |
| `NQUAKE_HD` | The genuine replacement from the installed nQuake / ezQuake texture packs (`qw/textures.pk3`, `qw/nquake.pk3`, `qw/textures/`): the map's own folder first, then the shared one. `_luma` images become the glow layer. A texture with no replacement keeps its classic image, and the material report lists it as `classic (no nQuake replacement)`. Nothing is upscaled and called HD. |

Images and shaders are namespaced by package (`textures/<pack>/<name>`, `shaders/<pack>.shader`), so the classic
and HD packages of a map can be installed together.

Special textures:

| Quake texture | JA shader |
|---|---|
| `*water`, `*slime`, `*lava` | liquid shaders with turbulence. The map's `wateralpha` is kept. |
| `*teleport` | non-solid |
| `sky*` | two scrolling layers, solid back plus alpha clouds |
| `+0…+9` | animation frames (`animMap`, 5 fps) |
| `{…` | alpha-tested fences |
| `trigger`, `clip`, `skip` | tool shaders |

The build report lists every texture with its source.

## 6. Entity conversion (multiplayer)

`entities.py` translates each Quake class into a working JA multiplayer entity:

| Quake | JA multiplayer |
|---|---|
| spawns | `info_player_deathmatch` / `start`, `team_CTF_*spawn`; `info_intermission` → `info_player_intermission` |
| doors | `func_door` (speed, wait, lip, START_OPEN). `func_door_secret` → a shootable or targeted `func_door`. |
| movers | `func_button`, `func_plat`, `func_train` (the train's origin is set to the model's mins, as Quake moves it) |
| triggers | `trigger_multiple` / `once` / `hurt` / `teleport` (+ `misc_teleporter_dest`). `trigger_push` → a linear `trigger_push` with its `target_position`. |
| relays and targets | `trigger_relay` → `target_relay`; `info_null` → `target_position` |
| static brush entities | `func_wall` → static brushes; `func_illusionary` → non-solid brushes |
| lights | `light` (see 4) |
| ambient sounds | looping `target_speaker` playing the Quake sound (copied into `sound/q1/`) |
| weapons, ammo, health, armour, powerups | JA equivalents (table in `entities.py`) |

Single-player-only classes (monsters, keys, level changes) are listed in the report as `sp-only`. Classes with no
JA equivalent are listed as `dropped`, for example `misc_explobox` for now.

## 7. NicJK bot routes

`botroutes.py` writes `botroutes/<map>.wnt` in NicJK's own format (`codemp/game/ai_wpnav.c`, `LoadPathData`). It
uses the same rules as the Naboo generator:

- **Waypoints:** a grid on every floor Quake draws, plus every spawn point, item and teleporter end.
- **Walk links:** continuous floor, steps of at most 18 units, a clear body line, no liquid or `trigger_hurt`.
- **Drop links:** one way, down to 320 units.
- **Force-jump links** (`N-999`): up to 112 units.
- **Teleporter links:** from each teleporter to its destination.

The chain only steps along walk links. The grid spacing grows until the chain fits NicJK's 4096 waypoints. The
report counts how many spawns and items are on the route. Single-player campaign maps get no routes.

## 8. Building: steps and batches

| Step | What it does |
|---|---|
| convert | `.map`, images, shaders, sounds, arena, report |
| compile | the map compiler |
| routes | multiplayer maps only |
| test | game test |
| package | `work/quake/pk3/<pack>.pk3` with a level shot from the first test screenshot |

In the **Quake 1** tab: tick maps or a whole campaign (the campaign's checkbox), choose **Classic**, **nQuake HD**
or **Both**, then **Build**. Every map and profile becomes one queue job. A failed job is retried from its failed
step (*Retry*), so the maps that already built are not rebuilt.

From the command line:

```
python -m mapforge.quake.build <inventory id> --profile classic|nquake [--steps convert,compile,routes,package]
```

## 9. Game test

`python -m mapforge.quake.gametest <pk3…> --maps a,b [--bots N]` uses its own test home (`work/quake/ja_home`):

- It copies the NicJK engine in, by default from the Steam install's CI build, so neither the Steam install nor
  MapForge's other test home is touched.
- It waits for `bench.lock` and for any running NicJK client, then adds and later removes its own lock line.
- Per map, it takes screenshots from spread-out spawn points, then plays a bot match on a listen server.
- The result in `work/quake/tests/<map>/` holds the screenshots, the console log, `games.log` and
  `result.json`: console errors, clients joined and kills (bots fight only if they move along the routes).

## 10. Single-player campaigns

The single-player campaign adapter is a separate layer. It runs on the JA single-player runtime, not NicJK
multiplayer, and is not part of the multiplayer builds above. It covers:

- monsters as NPCs;
- the Quake arsenal;
- keys, level changes and secrets;
- episode hubs;
- Dawn of the Machine's loop and persistent upgrades.

Its status and plan are in `docs/quake1_campaigns.md`. Until a campaign map has been through that adapter and
played from start to end, the inventory does not mark it complete.

## 11. Troubleshooting

| Problem | Where to look |
|---|---|
| Compile failed | `work/quake/build/<pack>/maps/<map>_compile.log` (the last stage's output) |
| A texture looks wrong in the HD build | the report's `materials`: the source of each texture |
| An entity does not work | the report's `entities`: what each Quake class became |
| Bots stand still | `<map>_routes.json`: points, links, spawns and items on the route; the test's `games.log` |
| A map is missing from the list | Scan Quake again; the bmodel and test filters hide item models and developer maps |
