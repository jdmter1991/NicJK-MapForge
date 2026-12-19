# Baked lighting for WoW tworld maps (sun shadows, AO, DevoGI GI)

MapForge's copy (its *Lighting* step runs `wow_bake.py` from here). The test and comparison helpers named below (`devogi_game.sh`, `cams.txt`, `make_sheets.py`) stayed in the NicJK work folder: MapForge's own game test replaces them.

First test on `wow_seatofpantheon` (1 building + 84 doodads, 41.6k triangles, 32 materials), 2026-12-13.
User decision (2026-12-13): Naboo Theed keeps its own Blender-sourced bake. Every other tworld map (all WoW exports,
and any tworld map without source lighting) gets this as its **standard** lighting: sun shadow map + vertex AO +
DevoGI GI, made as a normal step after the map is compiled. Nothing here touches Naboo's files.

Credits: `bin/bake_devogi_tworld.exe` (`src/bake_devogi_tworld.cpp`) uses the light transport of DevoGI from
**DevoJK by Devoted, GPLv2** (https://github.com/Dadunito/DevoJK, master 26204bff): 8 bounces, its wide AO on
gathered light, its colour-bleeding saturation. The other tools are NicJK's Naboo pipeline tools.

## Files

| file | what |
|---|---|
| `wow_bake.py` | the driver: bake copy of the world file, shadow, AO, GI inputs, both GI transports, timings |
| `bake_sun_shadow.py` | copy of `devogi_src/tools/naboo/pipeline/bake_sun_shadow.py`; only its paths changed (`devogi_config.json`, `--tworld`, `--out`, `bin/`) |
| `pack_gix.py` | unchanged copy (per-placement GI -> `.tgix` v2 + `_gi.dds`) |
| `src/*.cpp`, `build.bat`, `bin/*.exe` | unchanged copies of `bake_vertex_ao`, `bake_vertex_gi`, `bake_devogi_tworld`, `shadow_raster` (branch devogi-experiment), built here with `build.bat` |
| `devogi_config.json` | settings (shadow size, which effect materials block no light, GI brightness target) |
| `devogi_config_wowviewport.json` | the same, GI brightness matched to the wow.export viewport formula instead |
| `devogi_game.sh` | `wow_work/tools/ja_game.sh` for this: test home `wow_work/ja_home_devogi`, installs one variant, honours `bench.lock` (waits), refuses while any nicjk*.exe runs |
| `cams.txt` | the 6 fixed cameras (noclip + setviewpos, third person) |
| `make_sheets.py` | side-by-side sheets + brightness / difference figures |

## Run it for any WoW map

```
cd wow_work/tools/ja_map/devogi
build.bat                                            # once (VS 2022 Build Tools)
py wow_bake.py <game dir with maps/ shaders/ textures/> <mapname> <out dir>   # e.g. ../../../devogi_bakes/<mapname>
# install: copy out/shadow/*, out/ao/*, out/devogi/* next to maps/<mapname>.tworld
```
Steps can be chosen with `--steps shadow,ao,devogi,plain`; `--rays` (128), `--shadow-size` (8192), `--ao-reach` (128
units), `--ao-rays` (32), `--detail` (finer second shadow map; needs `shadow.detail_box_units` in the config).
It never writes into the game dir: the bake reads a copy of the world file (`out/work/<map>.tworld`) in which the
materials that must not block light (glows, auras, clouds, orbs, stars, waterfall cards: `no_cast_substrings`) are
marked blended, which every baker already skips. wow.export writes material flags 0 for all of them.

To test: `bash devogi_game.sh <label> <map> <none|shadow_ao|devogi|plain|folder+folder> "$(cat cams.txt)"`, then
`py make_sheets.py <raw dir> <out dir> <cameras> label:title ...`. For another map, change the setviewpos lines.

## What the renderer needs (checked in `devogi_port/codemp/rd-vulkan/tr_tworld.cpp`)

Everything is found by the map name, no cvars needed (defaults: `r_tworldShadows 1`, `r_tworldAO 0.6`,
`r_tworldSourceLight 1`): `maps/<map>_shadow.dds` + `.tshadow`, `.tao`, `.tgi` (+ `.tgix`, `_gi.dds`). All loaded in
game (`R_LoadTWorldShadow: ... 6252 x 8192, 2.12 units per texel`, `.tao: ambient occlusion for 40195 vertices`,
`.tgi: baked sky and bounce light for 40195 vertices, 85 placements`, `.tgix: ... 12476 samples`).
Sun direction: `.tworld` header (0.5010, 0.3006, 0.8116) = the `.tshadow` sun row = the GI inputs' sun. NB: for this
map wow.export found no WoW Light data, so the header holds `write_tworld`'s "plain day" fallback (sun 0.62/0.57/0.52,
ambient 0.38/0.40/0.45, sky 0x5a8ccc / 0xc8d4e0); a map with Light data gets its own values with no change here.

Important: with a `.tgi` the renderer switches the map to the **source-light path** (linear light + Blender AgX tone
curve, bloom off). With a `.tgi` and `r_tworldSourceLight 0`, baked vertices lose their AO (the vertex slot holds the
light), so GI must be used with the source-light path.

## GI inputs from WoW's data (the counterpart of bake_gi_inputs.py)

- Materials: mean texture colour (the shader's `map` image) in linear light, opaque share of alphaFunc cut-outs,
  96 x 96 colour / solid maps per material, casts or not.
- Sun and sky: WoW's direct and ambient colours (linear hue). Their **brightness** is solved so that an open,
  upward surface of the map's area-weighted mean colour, put through the AgX path, shows the target brightness in
  shade and in full sun. Target `classic` (default): the renderer's own unbaked lighting of these maps
  (`texture * (ambient * 1.7 * hemi + sun * 1.2 * N.L)`). Target `wow_viewport`: the wow.export viewport
  (`mpv_light.inc.glsl`: `texture * (ambient + direct * N.L)`). Result (classic): sky radiance 0.51/0.56/0.72,
  sun E 2.28/1.89/1.55 (`out/work/gi_calibration.json`).
- Sky map: that radiance with the ambient's hue over the upper half, 0.6 of it below (WoW's horizon/ground ambient;
  the void under a floating map is not black).
- Placements made only of non-blocking effect materials get the mean baked placement light (the baker leaves them at
  0 and they drew black: seen in the first run, fixed in `wow_bake.py`).

## Timings and sizes (wow_seatofpantheon, 8 threads, other agent's game running at the same time)

| step | time | output |
|---|---|---|
| sun shadow, 8192 (6252 x 8192 texels, 2.12 units/texel) | 26.6 s | `_shadow.dds` 102.4 MB, `.tshadow` 2.1 MB |
| vertex AO (reach 128, 32 rays) | 2.1 s | `.tao` 40 KB |
| GI inputs | 2-3 s | `gi_inputs.txt` + `.maps` |
| DevoGI GI (8 bounces, 128 rays, 27.4 M rays) | 57-88 s (71 s idle-ish) | `.tgi` 161 KB, `.tgix` 0.4 KB, `_gi.dds` 66 KB |
| plain GI (2 bounces + gains 1.10 / 1.80, 14.4 M rays) | 38-48 s | same sizes |

The shadow map is the only big file: 102 MB for a 1.7 MB map. `--shadow-size 4096` gives 25 MB at ~4.2 units/texel.

## Results (sheets: `wow_work/shots/devogi_wow/side_01..06.jpg`, `vs_wow/side_01..06.jpg`, `stats.json`)

Six fixed cameras; 2x2 sheets: current | + sun shadows + AO | + DevoGI GI | + plain GI.

| variant | mean luma over the 6 cams | clipped pixels (any channel >= 250) |
|---|---|---|
| current (live sun + ambient) | 164-204 | 34-78 % |
| + sun shadows + AO | 131-202 | 23-77 % |
| + DevoGI GI (classic target) | 103-161 | 0.05-0.13 % |
| + plain GI | 105-162 | 0.05-0.13 % |

- Shadows + AO: real cast shadows of pillars, thrones and the ring (cams 3 and 6 change by 29-33 / 255), darker
  creases; the open floor stays as blown out as before (the classic path clips most of the yellow floor to white).
- GI (AgX path): the clipping disappears, the floor and walls show their texture detail, shade gets sky/bounce
  colour and occlusion; same mean brightness target as today, but the picture is darker overall (no clipping, no
  bloom) and the sky box looks greyer because bloom is off with source light.
- DevoGI vs plain transport: 0.8-3.8 / 255 apart. On an open floating platform there is little to bounce between;
  the transport choice barely matters here (as on Naboo's open streets).
- Against WoW's own look (`vs_wow/`): matched to the viewport formula the map is much darker (luma 62-94 / 255
  below current) and browner. The viewport formula has no shadows and no tone curve; with this map's fallback
  "plain day" light (no WoW Light data) no real in-WoW reference exists. No live viewport screenshot was taken.

## Open points

- The renderer's source-light path was made for Naboo (AgX, no bloom, sky reflection numbers). For WoW maps as the
  standard path, a WoW-specific display curve (or AgX with exposure) and keeping bloom may suit better.
- Sky box brightness under source light; light-direction data missing for maps whose Light table is not read.
- `no_cast_substrings` is a name heuristic; wow.export could write blend/effect flags into the materials instead.
- Hooking `wow_bake.py` into `JATWorldBuilder` (after `write_tworld`) so every export gets it: not done here.
