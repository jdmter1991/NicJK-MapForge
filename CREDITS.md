# Credits and licences

NicJK MapForge is licensed under the **GNU General Public License, version 2** (see `LICENSE`), because it combines
and ships GPL-2.0 work. The pieces it drives or includes:

| Piece | Author / origin | Licence | How MapForge uses it |
|---|---|---|---|
| [wow.export](https://github.com/Kruithne/wow.export) and our fork with the Jedi Academy tworld exporter (`JATWorldBuilder.js`) | Kruithne and contributors; fork by the NicJK project | MIT | Not included. MapForge starts a wow.export build and drives it over its DevTools port (`wowexport_scripts/*.js` are run inside it). No GPL code goes into wow.export. |
| Collision BSP writer (`vendor/ja_map/write_collision_bsp_wow.py`), player starts (`vendor/ja_map/fix_spawns.py`) | NicJK project (from NicJK's Naboo pipeline) | GPL-2.0 | Included as a snapshot; the Settings can point at a newer copy. |
| DevoGI light transport (`bake_devogi_tworld`, used by `wow_bake.py`) and DevoQ3Map2 (`mapcompiler -devogi`) | **Devoted** (DevoJK, DevoQ3Map2) | GPL-2.0 | Not included; run from the folders set in Settings. DevoQ3Map2 is itself based on q3map2 (id Software, NetRadiant, id-tech-3-tools). |
| NicJK / EternalJK / OpenJK engine | OpenJK, EternalJK and NicJK contributors; Raven Software | GPL-2.0 | Not included; the test step runs your NicJK build. |
| World of Warcraft data | Blizzard Entertainment | proprietary | Not included. Maps you export are for your own use. |

Jedi Academy is a trademark of Lucasfilm / Disney; World of Warcraft is a trademark of Blizzard Entertainment.
This project is not affiliated with either.
