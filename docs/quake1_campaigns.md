# Quake 1 single-player campaigns → Jedi Academy single player: status and plan

Status 2026-12-18: **not started beyond geometry.** Every campaign map goes through the same importer as the
multiplayer maps: brushes, materials in both profiles, the compiled BSP and the entity report, in which monsters,
keys and level changes are listed as `sp-only`. None of the six campaigns is playable in JA single player yet, and
the inventory marks no campaign map complete.

## Campaigns found in the install

The first column is the inventory campaign id.

| Campaign | Source | Maps |
|---|---|---|
| `base` (Quake) | `rerelease/id1` (default), `id1` | 32 SP + `start`/`end`; dm1–dm8 |
| `hipnotic` (Scourge of Armagon) | `rerelease/hipnotic`, `hipnotic` | 16 SP + hipdm1 |
| `rogue` (Dissolution of Eternity) | `rerelease/rogue`, `rogue` | 16 SP + DM/CTF |
| `dotp` (Dimension of the Past) | `rerelease/dopa` | 12 SP + e5dm |
| `dotm` (Dimension of the Machine) | `rerelease/mg1` | 14 SP + hub, 7 horde, mgdm1–4 |
| `dawn` (Dawn of the Machine) | `mg3`, `rerelease/mg3` | 19 SP (hub, map1–8, map2b, boss, boss2, secret1–6, start) + dm1 |

## What the adapter has to do

It runs on the JA single-player runtime, not NicJK multiplayer. Which SP engine to target is an open decision:
the original `jasp`, MovieDuels SP and SerenityJediEngine SP are all in the Steam install.

1. **SP entity table** (`entities.py`, mode `sp`). Doors with gold and silver keys map to JA's security-key
   doors. `trigger_changelevel` → `target_level_change`. `trigger_secret` gets a counter. Each map that needs
   scripted logic gets an ICARUS script.
2. **Monsters.** The Quake MDL models are converted to Ghoul2 or MD3 NPC models with their animations, plus NPC
   definitions (`ext_data/npcs/q1_*.npc`) giving each one's role:
   - melee: knight, ogre's chainsaw, fiend leap;
   - ranged: grunt, enforcer, ogre grenades, scrag, vore homing balls;
   - heavy: shambler, death knight;
   - flying: scrag;
   - bosses: Chthon, Shub-Niggurath, and each expansion's bosses.
   Behaviour beyond JA's NPC classes needs new SP game code. Quake's monster AI from
   `id-Software/quake-rerelease-qc` (GPL-2.0) is the behavioural reference. Before any of that code is carried
   over, its licence has to be checked against the target engine's.
3. **Weapons.** The Quake arsenal as JA SP weapons: weapon data, projectiles and view models converted from
   `v_*.mdl`. Then the mission-pack and Dawn variants: Laser Cannon, Mjolnir, Proximity Gun, Super Axe.
4. **Progression.** Episode select, hubs (start/hub maps), secret exits, runes, end-game gates, and carrying
   health and ammo across maps through JA's SP save and level-change persistence.
5. **Dawn of the Machine.** The looping episode structure, persistent health and ammo upgrades, runes that
   unlock paths, map states that change on revisits, and the new enemy and weapon variants. Its QuakeC
   (`quake-rerelease-qc`, the Dawn codebase) is to be read for the exact rules before building it.
6. **Testing.** Each campaign played from its first map to its ending, with save and load, before any of its
   maps is marked complete.

This is a multi-session project. Its order, after the multiplayer library:

| Step | Work |
|---|---|
| A | SP entity table, keys and level changes. Proof: base e1m1 → e1m2 with doors, keys and items, no monsters. |
| B | Converting monster models and animations. |
| C | NPC behaviour. |
| D | Weapons. |
| E | Campaign progression and hubs. |
| F | The expansions' own mechanics. |
| G | Dawn of the Machine's systems. |
| H | Playing through every campaign. |
