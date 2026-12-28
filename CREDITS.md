# Credits and licences

NicJK MapForge is licensed under the **GNU General Public License, version 2** (see `LICENSE`), because it combines
and ships GPL-2.0 work. The pieces it drives or includes:

| Piece | Author / origin | Licence | How MapForge uses it |
|---|---|---|---|
| [wow.export](https://github.com/Kruithne/wow.export) and our fork with the Jedi Academy tworld exporter (`JATWorldBuilder.js`) | Kruithne and contributors; fork by the NicJK project | MIT | Not included. MapForge starts a wow.export build and drives it over its DevTools port (`wowexport_scripts/*.js` are run inside it). No GPL code goes into wow.export. |
| Collision BSP writer (`vendor/ja_map/write_collision_bsp_wow.py`), player starts (`vendor/ja_map/fix_spawns.py`) | NicJK project (from NicJK's Naboo pipeline) | GPL-2.0 | Included as a snapshot; the Settings can point at a newer copy. |
| DevoGI light transport (`bake_devogi_tworld`, used by `wow_bake.py`) and DevoQ3Map2 (`mapcompiler -devogi`) | **Devoted** (DevoJK, DevoQ3Map2) | GPL-2.0 | Not included; run from the folders set in Settings. DevoQ3Map2 is itself based on q3map2 (id Software, NetRadiant, id-tech-3-tools). |
| NicJK / EternalJK / OpenJK engine | OpenJK, EternalJK and NicJK contributors; Raven Software | GPL-2.0 | Not included; the test step runs your NicJK build. |
| Durasteel Studio | **Mauii**, all rights reserved | proprietary, used from the user's own copy | Not included, no code taken. `mapforge/swtor/worker.py` runs it in a process of its own to read SWTOR's archives and export maps. |
| [Duracrete](https://github.com/Mauii/Duracrete), the map compiler for SWTOR maps | **Mauii**, from q3map2 / NetRadiant-custom | GPL-2.0 | Not included; run through the Studio's exporter from the folder set in Settings. |
| lookup3 hash (the archive keys in `mapforge/swtor/swmap.py`) | Bob Jenkins | public domain | Written anew in Python. |
| Star Wars: The Old Republic data | BioWare / Electronic Arts, Lucasfilm | proprietary | Not included. Maps you make are for your own use. |
| World of Warcraft data | Blizzard Entertainment | proprietary | Not included. Maps you export are for your own use. |

Jedi Academy and Star Wars: The Old Republic are trademarks of Lucasfilm / Disney; World of Warcraft is a trademark of
Blizzard Entertainment. This project is not affiliated with any of them.
