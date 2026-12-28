import os

import numpy as np

MERGE_UNITS = 64.0


class EffectMaker:
    def __init__(self, base, folder):
        self.base, self.folder, self.made = base, folder, {}

    def effect(self, name):
        if name not in self.made:
            self.made[name] = None
            if "gone" not in name and "point" not in name:
                rel = "%s/%s" % (self.folder, name.strip("\\/"))
                os.makedirs(os.path.join(self.base, "effects", self.folder), exist_ok=True)
                with open(os.path.join(self.base, "effects", *rel.split("/")) + ".efx", "w") as f:
                    f.write("Particle\n{\n}\n")
                self.made[name] = (rel, 500.0)
        return self.made[name]


def place(effects, maker, to_game, angles, lo, hi, stats, limit=0, files_max=None, collect=None):
    kept, sums = [], dict(effects_not_made=0, effects_merged=0, effect_files_left_out=0)
    for e in effects:
        o = to_game(np.array(e["matrix"][12:15]))
        if (o < np.asarray(lo) + 16).any() or (o > np.asarray(hi) - 16).any():
            continue
        got = maker.effect(e["name"])
        if not got:
            sums["effects_not_made"] += 1
        elif any(k[1] == got[0] and np.abs(k[0] - o).max() < MERGE_UNITS for k in kept):
            sums["effects_merged"] += 1
        else:
            kept.append((o, got[0], got[1]))
    if files_max is not None:
        names = []
        for k in kept:
            if k[1] not in names:
                names.append(k[1])
        sums["effect_files_left_out"] = len(names[files_max:])
        kept = [k for k in kept if k[1] in names[:files_max]]
    if limit:
        kept = kept[:limit]
    stats.update({k: v for k, v in sums.items() if v})
    if collect is not None:
        collect += [(tuple(o), (0.0, 0.0, 0.0), rel, delay, 0.0) for o, rel, delay in kept]
        stats.update(effects=0, effects_client=len(kept))
        return []
    stats["effects"] = len(kept)
    return ['{\n"classname" "fx_runner"\n"origin" "%.3f %.3f %.3f"\n"angles" "0 0 0"\n"fxFile" "%s"\n"delay" "%d"\n}\n' % (*o, rel, delay) for o, rel, delay in kept]
