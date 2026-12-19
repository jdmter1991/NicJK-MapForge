# WoW maps in MapForge

Every WoW map is made with MapForge's **WoW map** tab (or its batch list). Nothing is exported by hand any more: the
look of WoW (light, day, sky, weather, terrain, effects) is written by the exporter MapForge drives, packed by its
package step and checked by its game test with the NicJK build that plays it.

## What a WoW map carries

`JATWorldBuilder` (our wow.export fork, `src/js/3D/exporters/`) writes, besides the world file and the collision BSP:

| file | what | engine side |
|---|---|---|
| `maps/<name>.twlight` | WoW's light at the map's centre for WoW's whole day (direct, ambient, sky, fog, sun direction) | `r_tworldWoWLight`, `r_tworldWoWTime` (-2 = the host's real time of day), `r_tworldWoWDayLength` |
| `maps/<name>.twvl` | WoW's baked vertex light of buildings | `r_tworldWoWVertexLight` |
| sky box with day slices, `maps/<name>.twsky` | WoW's sky through the day; the live WoW sky model | `r_tworldWoWSky` (0 = sky box) |
| `maps/<name>.twweather`, weather effects and `sound/wow/weather/*.wav` | WoW's weather kinds for the zone (`WOW_ZONE_CLIMATE`), light/medium/heavy rain, snow, sand, fog, storms with their light, fog and sky | `r_tworldWoWWeather*`, game `g_wowWeather` (real = the host's real weather from open-meteo), `g_wowLocation`, `g_wowWeatherClimate`, `g_wowWeatherIntensity`, `g_wowWeatherRefresh` |
| WoW terrain texturing (the layered tiles) | WoW's own terrain blend at full texture quality; the baked tiles stay as the fallback | `r_tworldWoWTerrain`, `r_tworldWoWTerrainAO` (0 = no baked occlusion on WoW terrain, as in WoW) |
| `maps/<name>.twpfx`, `effects/…efx`, `….m2fx`, effect shaders, textures and models | the particle and ribbon emitters of the placed models (torches, braziers, the smoke of Sargeras' sword): the stock `.efx` and WoW's exact emitter data | cgame `cg_m2fx`, `cg_m2fxMap`, `cg_m2fxMapDistance` (`cg_m2fx 0` plays the `.efx`) |

The build report (`maps/<name>_tworld_report.json`) lists every file the map wrote (`files`); the package step packs
that list, so a pk3 carries the effects, weather, sky and terrain with the map. Maps built before the list existed
are packed from their own folders only and lose those: export them again.

The **Lighting** step bakes the sun shadow, vertex AO and DevoGI GI with `vendor/ja_map/devogi/wow_bake.py` (DevoGI
light transport from DevoJK by Devoted, GPLv2).

## The engine

The WoW side of the engine is on NicJK_Unlimited since `0ea001e43` (branch wow-lighting: renderer, cgame, game).
If the *NicJK build* in Settings is older, set *NicJK build for WoW maps* to a build that has it; WoW map tests then
copy that build into the test home (and the next other job copies its own back).

The game test of a WoW map runs at noon with WoW's lighting, weather and effects on. The real weather is looked up
for a fixed place (`g_wowLocation 51.5,-0.13`), never the machine's own location.

## Adding a zone

1. Check WoW's weather for the zone (which kinds its servers give it) and add it to `WOW_ZONE_CLIMATE` in
   `JATWorldBuilder.js` (sources: the emulators' zone weather tables, warcraft.wiki.gg's Weather effects list); a
   zone with none listed stays fine whatever the real weather is (with `g_wowWeatherClimate 1`, the default).
2. Add the map to the WoW map tab's list or the batch list; texture quality 2048 unless the map is too big.
3. Run the job with lighting *devogi* and the game test on, and compare the shots with the wow.export viewport from
   the same place: the export must look like WoW.

## Queue

After Naboo Theed: Silvermoon (clean rebuild, about 6-8 hours), Suramar, Dalaran, Ulduar, Dragonblight, Icecrown.
