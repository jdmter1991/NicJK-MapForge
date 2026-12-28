# Star Wars: The Old Republic → NicJK / Jedi Academy

MapForge makes Jedi Academy maps from the areas of your own Star Wars: The Old Republic installation: a whole area,
some of its rooms, or a box cut out of them, as one of two targets or both.

| Target | What is made |
|---|---|
| **NicJK** (`nicjk`) | the cooked world (`.tworld`, every visible model instanced), shared collision (`.tcol`, `.theight`), native effects (`.swmap` and the effect files), a `.bsp` for what the game needs from one, bot routes |
| **Base Jedi Academy** (`base_ja`) | the original 1.01 multiplayer game: one ordinary `.bsp` with everything in it, inside the old limits, none of the files that only NicJK reads. The map's name ends in `_bja`, so that a client never meets the other target's `.bsp` under the same name |

Code: `mapforge/swtor/`. In the interface: the **SWTOR** tab. On the command line: `python -m mapforge.swtor`.

## Start with a Studio map

In **SWTOR → Studio starting map**, pick Fury Warrior, Coruscant Apartment, Imperial Fleet, Jedi Temple Ruins or Tython.
This fills the room selection, bounds and project settings. Tython covers the Temple and Gnarls. Review the
selection and estimate before building. Choosing a map never starts a compile or installs a package.

**Studio (BSP lighting)** uses Duracrete room lighting for Fury and the apartment. **Studio cooked** keeps the
NicJK world and shared collision for the larger maps. The original game target always uses a standalone BSP.
Both Studio presets use quick lighting and clip exposed edges. Custom projects still start on Optimised.

The worker checks for additional room files and uses the terrain texture weights at their original density.
Cooked exports omit occluder materials, support additive light shafts, adjust indoor ambient light and repair
sky walls. MapForge restores decal blending when packaging, omits event-only placements from ambient playback
and separates long-lived particles in legacy effects. These changes leave the Studio installation untouched.

On Studio builds, automatic player starts are checked against the compiled floor before route generation.
Hand-placed starts are preserved. Imperial Fleet keeps the platforms and omits the guessed lift call triggers.
A map with no suitable new positions keeps its compiled starts. Check the build report and game test before installing.

## 1. What it needs

MapForge holds no code and no data of the following; it uses the copies that you have.

| Setting | What |
|---|---|
| SWTOR - Assets folder | the game's `.tor` archives. Only read |
| SWTOR - Durasteel Studio | your copy of Durasteel Studio by **Mauii** (all rights reserved): it reads the archives and exports the map |
| SWTOR - Duracrete | the map compiler `duracrete.exe` ([Duracrete](https://github.com/Mauii/Duracrete), GPL-2.0). Empty: the Studio's own `compiler` folder |
| SWTOR - Jedi Academy base folder | the original `assets0.pk3` to `assets3.pk3`, to convert, compile and check against. Only read |
| SWTOR - work / output folder | index, extracts and states / exports, maps and pk3s. Without a work folder nothing is read or written. A folder inside a game (`GameData`, `steamapps`, beside an `assets0.pk3`) is refused |
| SWTOR - NicJK effect tools | optional: NicJK's `tools` folder with `swtorfx/pack.py`. Without it a NicJK map holds the effects' placements and `effects_needed.txt`, not the effect files |
| SWTOR - NicJK build / original game for tests | for the game test |
| SWTOR - effect library | optional: the library of NicJK's effect workspace, or the folder `collections` in it. A project can take whole collections of it into its package |
| SWTOR - effect workspace | optional: the workspace's address on this PC (`http://127.0.0.1:8830`). The effects of a project then have a link that opens each one there |
| SWTOR - install folder | optional. Empty: nothing is ever installed |

The Studio runs in a process of its own (`mapforge/swtor/worker.py`, the only file that imports it), one for each call,
below normal priority. It is told to export into MapForge's output folder: without that it writes into the installed game.
`python -m mapforge.swtor check` shows what is there and what is missing, `settings` shows and changes the settings.

The assets folder may be any folder with the game's `.tor` archives, so a copy of them on another drive does as well. Files that
were already taken out of the archives cannot be used: the Studio reads archives only.

## 2. Steps

| Step | What it does | Result |
|---|---|---|
| scan | reads every record of the area | `index/<area>.json`: rooms, layers, positions, assets, effects, and what the archives do not have. Projects of the same area share it; it is read again when the game or the Studio changed, or with `--force` |
| extract | the records of the chosen rooms, each with what becomes of it: `used`, `outside`, `layer off`, `excluded`, `not converted` and why. Things that stand in the same place twice are counted | `extract/records.jsonl`, `extract/effects.json` |
| convert | the Studio's export, the cooked world; then every used model is looked up in the export, what the exporter left out is listed (`losses`), and every limit is checked | `convert.json` |
| effects | for NicJK the `.swmap`, the effect files and those of the chosen collections; for the original game what stands in for each effect. It does not touch the export: other effects, or other effect tools, need no new conversion and no new compile | `effects.json` |
| compile | Duracrete with two threads, the bot routes, and a walk over the finished map (section 5). Holds `bench.lock` | `.bsp`, `.wnt`, `compile.json`, `compiler.log` |
| package | the pk3, when nothing that it names is missing and nothing in it does not belong there; then the finished file is opened again with only the original game's files beside it (section 5) | `zz_<map>.pk3` and its manifest `zz_<map>.json` |
| test | the map in the game: a clean home folder, screenshots at the player starts, a match of bots, the log. Holds `bench.lock` | `test/result.json` |
| install | copies the pk3 to the install folder | only for the pk3 that passed its test, only when asked for by name |

A step is kept when its inputs (the archives, the Studio's code, the project, the steps before it) and its files are the
same as when it ended; else it says what changed ("changed: the doors", "changed: Duracrete"). A step that was made again, also
by force, makes the ones after it due.
scan and extract are shared by both targets. A failed or interrupted step is taken up again by the next run. One run of a
project goes on at a time (`run.lock`), one reader of an area (a second one waits and takes what the first found), and one change of
the project files. `compile` and `test` do not start while somebody else holds `bench.lock`. An area that a click on the page has to
read is given up after half an hour; a build waits as long as it takes.

A report tells of the run that wrote it. A step that starts takes away its own old report, the conversion those of the effects and the
compile as well. When the project changed since, `limits`, `walk` and the page say "of an earlier run" and what changed, and `missing`
uses only the part that is still true and says so in its first lines.

Some of MapForge's own code is an input too, so an update of MapForge can make a step due whose export is still good. `adopt
<project>` (in the report: "Take the files that are there") takes the finished export and compile as they are, when they were asked
for in the same words, from the same archives, by the same Studio; else it says what differs. Nothing is made or changed by it.

**A patch of the game** changes the archives, and so every step is due: "changed: the game's archives (a patch of the game)". `adopt
<project> --earlier` (in the report: "Stay with the export of the earlier game") keeps a finished export as the map of the game before
the patch. Effects, compile, package and test go on with it. extract and convert refuse, because they would mix two versions of the
game. The `.swmap` and the manifest name the archives that the map is from (`source`). Effect files are always made from the archives
that are there; the manifest names those as `effects.archives`. To go on with the present game, make the first step again: `build
<project> --steps scan --force`.

The exporter goes on when a part of it fails: the sounds, the water, the doors, the sky. The convert step says so in its
message ("not in the map: ..."), in the log, in `status` and in the report of the interface, with the exporter's own notes. A
map whose routes cannot be made is still a finished compile; the message then says NO BOT ROUTES and why.

## 3. The project file

`<work>/projects/<id>.json` is all that has to be kept to make a map again:

```json
{
 "schema": "mapforge.swtor/1",
 "id": "korriban_16",
 "title": "Korriban, base room",
 "area": {"id": "4611686022825732973", "name": "Korriban"},
 "region": {"rooms": ["baseroom"], "box": [0, 0, 16, 16]},
 "targets": ["nicjk", "base_ja"],
 "preset": "optimised"
}
```

| Key | Meaning |
|---|---|
| `id` | names the files and the map (`swtor_<id>`): lower-case letters, digits and `_`, 28 at most, not ending in `_` or `_bja`, and no name that Windows keeps for a device (`con`, `nul`, `com1` ...) |
| `area.id` | a string: names are not unique, and a number of 64 bits loses its last digits in a browser |
| `region.rooms` | rooms by name, or `["*"]` |
| `region.box` | `[x0, z0, x1, z1]` or `[x0, z0, x1, z1, y0, y1]` in SWTOR units (y is up; one unit is 310 of the map) |
| `layers` | `{"npcs": true, ...}`; the rest keep their defaults |
| `excluded` | record ids (16 hex digits) that are left out, of whatever kind. What hangs on one of them stays where it is |
| `doors` | `{"default": "auto", "<record id>": "open"}`: `auto` (open where there is floor on both sides), `open`, `closed`, and `out` for a single one |
| `preset`, `overrides` | `fidelity`, `optimised`, `draft`; `{"nicjk": {"texsize": 4096}}`. `fx_max` and `fx_files_max` are for `base_ja` only; `fx_max` 0 means no effects, `npc_max` 0 no people |
| `spawns` | own player starts `[x, y, z, yaw]`, stood on the floor below. An area without any of its own gets some from the exporter; `spawns <project> --save` spreads better ones over the largest walkable floor |
| `legacy_effects` | converted effects for clients without the native ones |
| `effect_collections` | ids of collections of the effect library (`nicjk` only). Their effects are packed, not placed: a script or a person can play them, nothing plays them by itself. Abilities, and effects whose name the workspace does not know, cannot be packed: they are counted in the message of the step |
| `bots`, `test` | bots in the test (0: no bot routes either), `{"seconds": 90}` |
| `notes` | a text of your own |

**A map again.** The manifest beside a pk3 holds the whole project, the centre, the fingerprints of the archives, the Studio, the
compiler, MapForge and the effect tools, what is not in the map, every packed file with its SHA-256, and what the map takes from
the original game's own files (`from_the_game`). `repeat <manifest>` makes the project again from it and says what is different on
this PC; `compare <manifest> <manifest>` says which files of two packages differ. A manifest that lacks something, or holds it in
another shape, is refused with the name of the key.

**What a preset changes** is told by `presets`, and by the table in the interface where every value can have an own one:

| | Fidelity | Optimised | Draft |
|---|---|---|---|
| largest side of a texture, `nicjk` / `base_ja` | 8192 / 2048 | 2048 / 1024 | 512 / 256 |
| a ground patch's texture, `nicjk` / `base_ja` | 2048 / 1024 | 1024 / 512 | 512 / 256 |
| the compiler's light step | fast | fast | quick |
| seconds of music, `nicjk` / `base_ja` | 600 / 120 | 600 / 120 | none |

Everything else is the same in all three: geometry, collision, places, layers.

A key that is not known is refused, not ignored. In the interface, Save writes over the project that is open and no other: a
new one gets a free id, and another name makes a copy of the open one.

## 4. Effects: `maps/<name>.swmap`

For NicJK the effects of the source are placed, not converted. The text file names each one:

```
swmap 1
map swtor_korriban_16
units 310
source a82ffcaebb045cbd
fallback maps/swtor_korriban_16.tfx
effects 4
fx "<path>" <key> <origin: 3> <axes: 9> <scale: 3> <respawn> <random> <near> <far> <record id>
```

The path is the canonical one, the key is the archives' own and names the file `swtorfx/<key>.swfx`. `axes` are three
unit vectors, where the source's x, y and z point in the map; a mirrored placement has a negative scale instead. The four
numbers of the placement are passed on as SWTOR has them. `mapforge/swtor/swmap.py` describes the format, writes it and
reads it; `python -m mapforge.swtor swmap <file>` checks a file.

`axes` always are a rotation. Something turned that hangs below something scaled unevenly is bent in SWTOR: its axes are no
longer at right angles. Such an effect gets the nearest rotation, and `effects.json` lists it under `effects.bent` with how
many degrees it is off. An effect that cannot be written at all is listed under `left_out` and does not stop the others.

**Never both.** `fallback` names the converted effects (`.tfx`) for a client without the native runtime. A client that
plays the `.swmap` must not load that file. With `"legacy_effects": false` it is not made.

The original game has neither: `base_ja` maps get the exporter's `.efx`, and `effects_replaced.json` lists every placement
of the source by its record id: under `replaced` with the file that plays it, under `left_out` with the reason (not in the
archives, hidden, not convertible, the same effect close beside it, too many files or emitters). The exporter gives sums only;
the reasons are read off its result.

The record id leads back to the source: `extract/records.jsonl` has the record's room, its parent and its fields. In the
interface the list of a project's effects marks the places of each on the plan and opens it in the effect workspace.

## 5. Checks

**Places.** MapForge works out by itself where a record stands, parents included, because effects, player starts and bot routes need
it. The convert step sets that against the place that the exporter took for each model, for both targets, in units of the map. One
model that is more than half a unit off, or turned or sized in another way, ends the conversion: `convert.json` then names it under
`compare.off_records`, and no later step runs. This compares what goes *into* the export. What came *out* is read back only for
NicJK, from the instances of the `.tworld`; models that are not found there are counted and stop nothing. The `.map` of the original
game holds its models melted together, so nothing is read back from it.

**What is not in the map.** `missing <project>`, or the button in the report, lists every record that is not in the finished map
with its id, layer and place, at which stage it was left out (by the project, not usable in the source, a kind that is never
converted, lost in the conversion, an effect that is not in the map) and why. The plan marks the places.

**The same place twice.** SWTOR keeps states of a place that it shows one at a time as rooms or records that lie on top of each
other. `doubles <project>` lists the records that show the same thing in the same place in the same turn, and says which
rooms look like two states of one place (30 % of the smaller one or more). Choose one of the rooms, or leave the second ones out
(`--exclude`, or the button). The extract step warns of them. States that differ in every model are not found by this.

**Limits.** `limits.py` checks the export before the compile and the `.bsp` after it, against the numbers of the original
game's source or NicJK's: entities, brush entities, models, sounds, effect files, the block of names that is sent to a
client, player starts, images, lengths of names, sizes of model surfaces, lightmaps, light grid, entity classes that the
game does not know; and the compiler's own: sides of a brush, sizes of curved surfaces, skies, areas, clusters, portals. A
broken one is named with its number, where the number comes from and the stage that would refuse it (the compiler's
surfaces, visibility or light, the server, what a client is sent, drawing, bots), and the map is not compiled. When the
compiler stops by itself, its log is read for the stage and the limit (`log <project>` shows it); when it came to its end,
the same line is told as a warning. No limit of an engine is raised. A *warning* is a number of the map format that neither
the game nor Duracrete checks, but older tools do. Solid models become brushes only in the compiler: those are in the count
of the `.bsp`, not in the one before the compile. `limits <project>` lists every number.

**Walking.** `walk.py` moves a player's box through the brushes of the compiled map by the game's own rules: player starts
inside something or over nothing, bot routes that run into a wall, over a gap or up a slope that nobody climbs, and walls that
stop a player but no shot. It is a warning, it does not stop the package, and it knows nothing of doors, lifts and NicJK's shared
collision files. The test in the game stays the proof.

**The finished pk3** is opened with nothing beside it but the original game's `assets*.pk3`, as a clean installation has
them: shaders of the `.bsp` and of the cooked world, their images, models, sounds and effects by name, the files of the
native effects by the list of the effect tool, names that are too long or take the place of a file of the game, folders of
this PC, player starts, and the manifest beside it. A file in it that cannot be read is named as damaged. `pk3 <file>` does
it for any package. What no other file names (collision, light) is known only from the manifest.

## 6. Command line

```
python -m mapforge.swtor check
python -m mapforge.swtor settings swtor_out "D:/maps"
python -m mapforge.swtor areas korriban
python -m mapforge.swtor rooms 4611686022825732973
python -m mapforge.swtor region 4611686022825732973 --rooms baseroom --box 0,0,16,16
python -m mapforge.swtor region 4611686022825732973 --rooms baseroom --squares 32
python -m mapforge.swtor assets 4611686022825732973
python -m mapforge.swtor new 4611686022825732973 --id korriban_16 --rooms baseroom --box 0,0,16,16 --targets nicjk,base_ja
python -m mapforge.swtor build korriban_16 --target nicjk --steps scan,extract,convert,effects,compile,package --wait 3600
python -m mapforge.swtor status korriban_16
python -m mapforge.swtor adopt korriban_16 --earlier
python -m mapforge.swtor missing korriban_16 --target nicjk
python -m mapforge.swtor set korriban_16 --preset fidelity --override nicjk.light=best
python -m mapforge.swtor pk3 zz_swtor_korriban_16.pk3
python -m mapforge.swtor repeat zz_swtor_korriban_16.json --id korriban_again
```

`python -m mapforge.swtor --help` lists all commands. `areas` finds an area by the places in it as well. `build` takes several
projects; one that fails does not stop the next. `--dry-run` says which steps would run and why. `--wait` is how many seconds a
step waits for `bench.lock`. `--steps all` is every step but install.

## 7. What it does not do

- Encounters, cinematic stages, cover points, map notes and the layout points of strongholds are listed in the extract
  and not converted. People are off by default; the game's own NPCs stand in for them.
- The exporter leaves out placements far from the rest of a room when there is no box. The report counts them.
- Sounds: the exporter makes speakers only of events whose name says that they go on and on, and of a second at least; the
  report names the others. Converted effects hold particles, not the lights, sounds and models of the original.
- Some models are never drawn in SWTOR (design stand-ins). They are in the collision and not in the `.tworld`; the report
  lists them as not found there.
- The units of the effects' delay and distance fields are not known for certain; they are passed on unchanged.
- The maps hold converted data of the game. They are for your own use, not for publishing.

## 8. Tests

`python -m unittest discover -s tests` needs no game, no Studio and no SWTOR data: `tests/swtor_synth.py` makes small
files in the same shapes, and `tests/made_up_studio/` stands in for the Studio's modules, so that the worker process runs for
real. It works out coordinates in its own way, and the tests compare them with `space.py`. `tests/test_swtor_checks.py` tests
section 5, the commands and the calls of the page; `tests/test_swtor_safety.py` what must not go wrong unseen (two runs at once, a
Studio that places things in another way, a patch of the game, old reports, damaged files, wrong calls); `tests/test_swtor_docs.py`
that every function named in section 9 exists.

Made for real, with the preset `draft`: Korriban, room `baseroom`, box 16 x 16 (213 of 213 models, 4 effects), converted,
compiled and packaged for both targets: 22 MB for NicJK, 16 MB for Base Jedi Academy, 4 of 4 player starts on the bots'
routes. The game test and the install step have run only with stand-ins, not with a real game.

Later than these conversions, and tried on their finished maps on 23 December: the step effects as a step of its own (without the
effect tools, so placements only; the effect files in the packages of 22 December were still made by the convert step), `adopt` with
and without `--earlier`, the walk, the check of the finished pk3 and the lists of section 5. The effects step together with the effect
tools has run on made-up data only.

## 9. The reference, stage by stage

The reference is **Durasteel Studio** (c) Mauii with its compiler **Duracrete**, as read on 2026-12-23. What the Studio does
is told here in our own words. MapForge runs the user's copy and holds none of its code.

**How:** *run* = the reference's own stage, run by the worker process with the options that MapForge passes on. *Adapter* =
the same, and MapForge changes or reads what goes in or comes out. *Own* = written for MapForge. *Missing* = not there, and why.
**Seen:** *T* = tested with made-up data and a made-up Studio (`tests/`). *R* = gave its result in the conversions of real rooms
of 22 December 2026 (section 8). *F* = came later and was tried on the finished maps, sources and reports of those conversions, never
inside a conversion of real data. *U* = never came up in any of them, so only the call is known to be right.

This says which code does a stage. It is **no claim of equal results**: the only thing compared with maps of the reference by
numbers is the conversion of coordinates (62 of 62 player starts and 13,122 of 13,302 placements of its Korriban, by the audit
of the same day). Looks, light, sounds and play were not compared.

### Source

| Stage of the reference | In MapForge | How | Seen |
|---|---|---|---|
| Find the installation | `source.py: detect, assets_of` | own | T R |
| Know when the game was patched | `source.py: archives, fingerprint` | own (names, sizes and dates of all archives) | T R |
| Open the archives, read a file by its path | `worker.py: Studio` | run | R |
| Find the files' names once, in a process of its own | `worker.py: _names` | adapter: the list is kept in MapForge's work folder | R |
| The areas with the names of the game's map | `worker.py: do_areas`, `build.py: list_areas` | adapter, kept until a patch | T R |
| An area's rooms, their names, groups, indoors or outdoors | `worker.py: rooms, do_scan`, `build.py: scan_area` | adapter: a source index with every asset and effect | T R |
| A room's records | `worker.py: _Filter` | run, with the id of each record kept | T R |
| Where a record stands, parents included | `space.py: matrix, worlds` | own, compared with the reference in every conversion (`scene.py: compare`) | T R |
| Placeables: which model or effect they show | `worker.py: placeable` | run | T R |
| People: which name and kind | `worker.py: _exporter` | run, only with the layer People on | U |
| Notes of the codex, steps of stories | - | missing: the reference reads them and shows none in a map either (only inner names) | |
| The game's own map pages below the plan | - | missing: the plan shows positions, no pictures of the game | |
| 3D view of a room or area with sky and light | `ui/swtor.js: swDraw` | missing: a plan from above stands in for it. A 3D view needs the models in the browser | |
| - | `audit.py: assets, used_assets` | own: what an area or a project needs of the archives and what they do not have; the reference tells it at the export | T F |

### Choosing

| Stage of the reference | In MapForge | How | Seen |
|---|---|---|---|
| Whole area, outdoors, one place, single rooms | `project.py: check` (`region.rooms`), `worker.py: _spec` | adapter | T R |
| A box cut out | `project.py: check` (`region.box`), `space.py: inside` | adapter, by the same rule (a placement's origin; ground by the middle of a patch) | T R |
| Memory that the compile will need | `worker.py: do_estimate`, `build.py: estimate` | run | R |
| Leave out what stands far from the rest | `worker.py: do_convert`, `scene.py: compare` | run; MapForge names the records | T R |
| Single doors open, closed or left out | `project.py: check` (`doors`), `worker.py: _Filter` | adapter, by record id instead of by place | T |
| Change or take out single records | `project.py: check` (`excluded`), `worker.py: objects` | own: any record, not only doors and people | T |
| - | `audit.py: region, squares` | own: what a box holds before any export, and an area cut into squares | T F |
| - | `audit.py: overlaps` | own: records that stand in the same place twice, rooms that look like two states of one place | T F |
| - | `audit.py: diagnostic, summary` | own: every record that is not in the map, at which stage and why; the reference gives sums and notes | T F |
| Turn a person into a player start | - | missing: own starts (`spawns`) do the same by coordinates | |
| Every interior a map of its own inside the outdoor map | - | missing: it needs parts that are compiled and packed together (`misc_bsp`). One room or box is one map here | |

### Geometry, light, content

| Stage of the reference | In MapForge | How | Seen |
|---|---|---|---|
| One conversion of coordinates | `space.py: point, placement, centre_of` | own for effects, starts, routes; the reference's for its geometry. A conversion stops when the two differ (section 5) | T R |
| Models, their dyes and textures; materials as shaders | `worker.py: do_convert` | run | R |
| Ground: patches, layers of texture baked into one | `worker.py: do_convert`, `targets.py: OVERRIDES` (`groundres`) | run | R |
| Collision of models: own meshes, simplified, stairs as ramps, gratings, plants not solid | `worker.py: do_convert` | run | R |
| Collision shared by all copies of a model (files beside the .bsp) | `targets.py: TARGETS` (`shared_col`), `nav.py: read_tcol, read_theight` | adapter: read back for routes and starts | T R |
| Parts of models as brushes, faces that nobody sees taken out | `targets.py: TARGETS` (`base_ja`) | run | R |
| Lower levels of detail for models as entities | - | missing for `base_ja`: that maker needs the Studio's page around it. The models are compiled into the .bsp instead | |
| Doors, lifts, trains | `worker.py: movers`, `layers.py: LAYERS` | run | T U |
| Breakables | `worker.py: do_convert`, `targets.py: TARGETS` (`no_breakables`) | adapter: a plain model in `base_ja`, whose game does not know them | T U |
| Rides between taxi stops | `worker.py: _spec` | missing by choice: always off, the reference has it off as well | |
| Water | `worker.py: do_convert`, `scene.py: losses` | run | U |
| Sky out of the area's sky room, its sun | `worker.py: _spec` (`sky`) | run, always the first sky of the area; no choice among several, no settings for the sun | R |
| Far surroundings drawn small behind the map (sky portal) | - | missing: not asked of the exporter, it was never tried | |
| Fog, how far is drawn | `targets.py: OVERRIDES` (`fog`, `fog_scale`) | run: one fog for the whole map | R |
| Lamps, light of the rooms | `targets.py: OVERRIDES` (`light_scale`, `ambient`) | run | R |
| Player starts, stood on the floor | `worker.py: do_convert`, `build.py: suggest_spawns`, `nav.py: spread` | adapter: own starts are added; better places for areas without any | T R |
| People as the game's own NPCs | `layers.py: LAYERS` (`npcs`), `targets.py: OVERRIDES` (`npc_max`) | run, off by default | U |
| Names of places | `layers.py: LAYERS` (`zones`) | run, off by default | U |
| Doorways as hints for the visibility | `layers.py: LAYERS` (`portals`) | run | R |
| Sounds, ambience | `worker.py: do_convert`, `scene.py: losses` | run; MapForge names those without a speaker | T U |
| Music | `targets.py: OVERRIDES` (`music`) | run | U |
| Effects as files of the old game | `worker.py: _Effects` | adapter: says what became of each | T R |
| The same, played by the client from a list | `worker.py: _Effects`, `project.py: check` (`legacy_effects`) | adapter: only the fallback for clients without the native ones | T R |
| Effects as SWTOR has them | `build.py: step_effects, _effect_files`, `swmap.py: write` | own (NicJK's own tool makes the files, that part with made-up data only); the reference has nothing like it | T F |
| - | `library.py: read, collections, chosen, told` | own: collections of the effect workspace, packed with a map | T |
| Loading picture from the game | `worker.py: _spec` (`loadscreen`) | missing: no project key for it yet | |
| Check of the textures that a map names | `package.py: closure` | adapter: the reference's sum is shown as a note, the package check names the files | T F |

### World, compile, package

| Stage of the reference | In MapForge | How | Seen |
|---|---|---|---|
| Cooked world: every model once, all its places | `worker.py: do_convert`, `scene.py: tworld_instances` | adapter: read back and compared | T R |
| Its sun shadows, sky occlusion, lamp shadows | `worker.py: do_convert` | run | R |
| Surfaces, visibility and light by Duracrete, two threads, below normal priority | `worker.py: do_compile`, `targets.py: PRESETS` (`light`) | run | R |
| What the compiler said, and what it stopped at | `worker.py: do_compile`, `limits.py: compiler_fault`, `build.py: compiler_log` | adapter: its log is kept and read for the stage and the limit | T |
| Memory and time that a stage took | `studio.py: Memory` | own | T |
| Again without the doorway hints when the map leaks | `worker.py: do_compile` | run | U |
| Light by Intel Embree | `worker.py: _spec` (`embree`) | missing by choice: always off, the usual build does not hold it | |
| Compressed textures for the renderer | `worker.py: do_compile` | run | R |
| Numbers of the compiled map against the limits | `limits.py: check_export, check_bsp` | own: before the compile as well, for each target, with the stage that would refuse it | T R F |
| - | `walk.py: check` | own: player starts, bot routes and walls against the brushes of the compiled map | T F |
| Package | `package.py: wanted, check, write` | own: the reference packs a first one, MapForge packs again from the files | T R |
| - | `package.py: check_pk3` | own: the finished file opened with nothing but the original game's files beside it | T F |
| - | `repeat.py: project_of, compare`, `build.py: manifest, adopt` | own: a map again from its manifest, two packages compared, a finished export taken over, also of the game before a patch. A project from a real manifest was not tried | T F |
| Several maps in one package | - | missing: belongs to the maps of several parts | |
| Copy into the game | `build.py: step_install` | own: only the package that passed its test, only when asked for | T |
| The .map with its files put into the game for an editor | - | missing: they stay in the output folder, which is a complete base folder | |
| Progress, stop | `jobs.py: _swtor`, `procs.py: kill_tree` | own: the queue of MapForge | T |
| Bot routes | `nav.py: routes`, `build.py: _routes` | own; the reference makes none | T R |
| Test in the game | `gametest.py: run, judge` | own | T U |
| Editing a map afterwards, recovering a .map from a .bsp, playing scripts | - | missing: no part of a conversion. The exported .map can be opened with any editor | |
